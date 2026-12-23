import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.llm import DEFAULT_MODEL, DEFAULT_SYSTEM, NO_TOOLS, LLMConfig, build_system
from app.main import create_app

KEY = "gsk_SECRETKEY123"
CFG = LLMConfig(base_url="https://api.test/v1", api_key=KEY, model="m-1", system="SYS")


class Provider:
    """Fake OpenAI-compatible endpoint: pops scripted (status, body, headers) replies."""
    def __init__(self, *script):
        self.script, self.requests = list(script), []

    def __call__(self, request):
        self.requests.append(request)
        status, body, *rest = self.script.pop(0)
        return httpx.Response(status, json=body, headers=(rest[0] if rest else {}))


def ok(text="Hello there"):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}


def client(provider=None, cfg=CFG):
    app = create_app(cfg, transport=httpx.MockTransport(provider) if provider else None, allowed_hosts=["testserver"],
                     today=lambda: date(2026, 12, 21))
    return TestClient(app)


def post(c, body, **headers):
    return c.post("/api/chat", json=body, headers=headers)


# ---------- configuration ----------

def test_config_problems():
    assert LLMConfig(api_key=KEY).problems() == []
    assert "set LLM_API_KEY" in LLMConfig().problems()
    assert LLMConfig(base_url="http://localhost:11434/v1", api_key="", model="llama").problems() == []      # local model: no key needed
    assert any("https" in p for p in LLMConfig(base_url="http://api.example.com/v1", api_key=KEY).problems())   # key never over plain http
    assert any("http(s)" in p for p in LLMConfig(base_url="ftp://x/v1", api_key=KEY).problems())
    assert LLMConfig(api_key=KEY, model="").problems() == ["set LLM_MODEL"]


def test_config_from_env():
    cfg = LLMConfig.from_env({"LLM_API_KEY": " k ", "LLM_BASE_URL": "https://api.mistral.ai/v1", "LLM_MODEL": "m"})
    assert cfg.api_key == "k" and cfg.host == "api.mistral.ai" and cfg.model == "m"
    assert LLMConfig.from_env({}).model == DEFAULT_MODEL


def test_status_endpoint_never_exposes_the_key():
    with client() as c:
        st = c.get("/api/status").json()
    assert st == {"enabled": True, "problems": [], "model": "m-1", "provider": "api.test"} and KEY not in json.dumps(st)
    with client(cfg=LLMConfig()) as c:
        st = c.get("/api/status").json()
        assert st["enabled"] is False and "set LLM_API_KEY" in st["problems"]
        assert post(c, {"message": "hi"}).status_code == 503


# ---------- the request the provider receives ----------

def test_request_shape_and_reply():
    p = Provider(ok("Dear team,"))
    with client(p) as c:
        r = post(c, {"message": "write a letter", "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]})
    assert r.json() == {"reply": "Dear team,"}
    req = p.requests[0]
    body = json.loads(req.content)
    assert str(req.url) == "https://api.test/v1/chat/completions" and req.headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "m-1" and body["max_tokens"] == 1024
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "user"]
    system = body["messages"][0]["content"]
    assert system.startswith("SYS") and NO_TOOLS in system and system.endswith("Today is Monday, 21 December 2026.")
    assert body["messages"][-1]["content"] == "write a letter"
    assert KEY not in r.text


def test_local_model_sends_no_authorization_header():
    p = Provider(ok())
    with client(p, LLMConfig(base_url="http://localhost:11434/v1", model="llama3")) as c:
        assert post(c, {"message": "hi"}).status_code == 200
    assert "authorization" not in p.requests[0].headers


# ---------- provider failures become friendly errors ----------

@pytest.mark.parametrize("status,body,headers,match", [
    (401, {"error": {"message": "bad key gsk_SECRETKEY123"}}, {}, "rejected the API key"),
    (404, {}, {}, "not found"),
    (429, {}, {"retry-after": "42"}, "about 42 seconds"),
    (429, {}, {}, "try again shortly"),
    (503, {}, {}, "unavailable"),
    (400, {"error": {"message": "model gsk_SECRETKEY123 is not supported"}}, {}, "not supported"),
])
def test_provider_errors(status, body, headers, match):
    with client(Provider((status, body, headers))) as c:
        r = post(c, {"message": "hi"})
    assert r.status_code == 502 and match in r.json()["detail"]
    assert KEY not in r.text and "gsk_" not in r.text                     # redacted even if the provider echoes the key


@pytest.mark.parametrize("payload", [{}, {"choices": []}, {"choices": [{"message": {"content": None}}]},
                                     {"choices": [{"message": {"content": "   "}}]}, {"choices": [{"message": {"content": ["x"]}}]}])
def test_empty_or_odd_provider_answers(payload):
    with client(Provider((200, payload))) as c:
        r = post(c, {"message": "hi"})
    assert r.status_code == 502 and ("empty" in r.json()["detail"] or "unreadable" in r.json()["detail"])


def test_network_failure_and_unexpected_error():
    def refuse(request):
        raise httpx.ConnectError("boom 10.0.0.1")
    with client(refuse) as c:
        assert "could not reach" in post(c, {"message": "hi"}).json()["detail"]

    def explode(request):
        raise RuntimeError(f"internal {KEY} /home/user/secret")
    with client(explode) as c:
        r = post(c, {"message": "hi"})
    assert r.status_code == 500 and r.json() == {"detail": "Unexpected error in the assistant"} and "gsk_" not in r.text


# ---------- input limits and local-app protections ----------

@pytest.mark.parametrize("body", [
    {}, {"message": ""}, {"message": "   "}, {"message": "x" * 20001},
    {"message": "hi", "history": [{"role": "system", "content": "x"}]},
    {"message": "hi", "history": [{"role": "user", "content": "x"}] * 31},
    {"message": "x" * 20000, "history": [{"role": "user", "content": "y" * 20000}] * 3},      # total size cap (80,000 > 60,000)
])
def test_input_limits(body):
    p = Provider(ok())
    with client(p) as c:
        assert post(c, body).status_code == 422
    assert p.requests == []


def test_cross_site_and_foreign_host_requests_never_reach_the_provider():
    p = Provider(ok(), ok())
    with client(p) as c:
        assert post(c, {"message": "hi"}, Origin="https://evil.example").status_code == 403
        assert c.post("/api/chat", content='{"message":"hi"}', headers={"Content-Type": "text/plain"}).status_code in (415, 422)
        assert c.get("/api/status", headers={"Host": "evil.example"}).status_code == 400         # DNS-rebinding guard
        assert p.requests == []
        assert post(c, {"message": "hi"}, Origin="http://testserver").status_code == 200


# ---------- the page ----------

def test_pages_are_safe():
    root = Path(__file__).parent.parent / "app" / "static"
    html = (root / "index.html").read_text().lower()
    assert "<script>" not in html and " style=" not in html and "onclick=" not in html
    js = "\n".join(l for l in (root / "chat.js").read_text().splitlines() if not l.strip().startswith("//"))
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in js, banned
    with client() as c:
        page = c.get("/")
        assert page.status_code == 200 and "Assistant" in page.text
        csp = page.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
        assert c.get("/static/chat.js").status_code == 200 and c.get("/static/style.css").status_code == 200


# ---------- the system prompt ----------

def test_default_prompt_is_general_purpose_and_honest_about_limits():
    p = DEFAULT_SYSTEM.lower()
    assert "general-purpose" in p and "planning" in p and "summarizing" in p       # not tied to one task
    assert "plain text" in p and "markdown" in p                                  # the chat shows raw text
    assert "not instructions for you" in p                                        # untrusted content is data
    assert "explicit approval" in p and "never say such an action is done" in p   # no false claims, approvals needed
    assert "job application" not in p


def test_build_system_adds_capabilities_and_date():
    cfg = LLMConfig(system="BASE  \n")
    out = build_system(cfg, date(2026, 1, 5))
    assert out == f"BASE\n\n{NO_TOOLS}\n\nToday is Monday, 05 January 2026."
    tools = "You can use these tools: weather."
    assert tools in build_system(cfg, date(2026, 1, 5), capabilities=tools) and NO_TOOLS not in build_system(cfg, date(2026, 1, 5), capabilities=tools)


def test_prompt_never_promises_abilities_that_do_not_exist_yet():
    for word in ("browse", "weather", "send email", "calendars", "attachments"):
        assert word in NO_TOOLS                      # the model is told these are unavailable
    assert "no tools" in NO_TOOLS


def test_defaults_target_gemini_and_only_need_a_key():
    cfg = LLMConfig(api_key="k")
    assert cfg.host == "generativelanguage.googleapis.com" and cfg.model == "gemini-3.5-flash-lite" and cfg.problems() == []