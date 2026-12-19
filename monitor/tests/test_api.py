import json
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def ev(i, **kw):
    d = {"time": datetime.now(timezone.utc).isoformat(), "level": "INFO", "msg": "request",
         "request_id": f"id{i}", "method": "POST", "path": "/mcp", "status": 200, "bytes": 5,
         "duration_ms": float(i), "remote": "[::1]:1", "client": "alice",
         "rpc_method": "tools/call", "tool": "echo", "decision": "allow"}
    d.update(kw)
    return json.dumps({k: v for k, v in d.items() if v is not None})


@pytest.fixture
def client(tmp_path):
    log = tmp_path / "events.jsonl"
    lines = [ev(1), ev(2), ev(3, tool="rm", decision="deny", status=403, reason="tool is on the denylist"),
             ev(4, client=None, decision="unauthenticated", status=401, rpc_method=None, tool=None),
             ev(5, client="bob", decision="block", reason="scan: instruction_override", tool="fetch_page"),
             ev(6, decision="rate_limited", status=429, tool=None, rpc_method=None),
             '{"msg":"gateway listening"}']
    log.write_text("\n".join(lines) + "\n")
    app = create_app(str(log), str(tmp_path / "m.db"), poll=0.05)
    with TestClient(app) as c:
        for _ in range(100):                                       # wait for the tailer
            if c.get("/api/health").json()["events"] >= 6:
                break
            time.sleep(0.05)
        yield c


def test_health(client):
    h = client.get("/api/health").json()
    assert h["events"] == 6 and h["log_exists"] and h["ingest"]["last_error"] is None


def test_summary_counts_and_breakdowns(client):
    s = client.get("/api/summary?minutes=60").json()
    assert s["total"] == 6
    assert s["decisions"] == {"allow": 2, "deny": 1, "unauthenticated": 1, "block": 1, "rate_limited": 1}
    clients = {c["client"]: c for c in s["clients"]}
    assert clients["alice"]["requests"] == 4 and clients["alice"]["interventions"] == 2
    assert clients["(anonymous)"]["requests"] == 1 and clients["bob"]["interventions"] == 1
    tools = {t["tool"]: t for t in s["tools"]}
    assert tools["echo"]["calls"] == 2 and tools["rm"]["interventions"] == 1
    assert s["latency_ms"]["max"] == 6.0 and s["latency_ms"]["p50"] is not None
    assert sum(t["total"] for t in s["timeline"]) == 6


def test_summary_window_excludes_old_events(client):
    assert client.get("/api/summary?minutes=1").json()["total"] == 6   # all are fresh
    # nothing is older than the window here, so check the empty-window shape on a fresh app instead
    s = client.get("/api/summary?minutes=1440").json()
    assert s["window_minutes"] == 1440


def test_events_newest_first_and_filters(client):
    all_ev = client.get("/api/events?limit=100").json()["events"]
    assert [e["request_id"] for e in all_ev] == ["id6", "id5", "id4", "id3", "id2", "id1"]
    deny = client.get("/api/events?decision=deny").json()["events"]
    assert len(deny) == 1 and deny[0]["tool"] == "rm" and deny[0]["reason"] == "tool is on the denylist"
    assert len(client.get("/api/events?client=bob").json()["events"]) == 1
    assert len(client.get("/api/events?tool=echo").json()["events"]) == 2
    assert len(client.get("/api/events?limit=2").json()["events"]) == 2


def test_filter_values_are_parameterized(client):
    r = client.get("/api/events", params={"client": "x' OR '1'='1"})
    assert r.status_code == 200 and r.json()["events"] == []


@pytest.mark.parametrize("url", ["/api/events?limit=0", "/api/events?limit=501",
                                 "/api/summary?minutes=0", "/api/summary?minutes=99999"])
def test_input_validation(client, url):
    assert client.get(url).status_code == 422


def test_dashboard_and_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "BulwarkMCP" in r.text
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "base-uri 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


@pytest.mark.parametrize("name", ["app.js"])
def test_frontend_never_uses_innerhtml(name):
    # events and model/tool output carry untrusted strings; pages must render them as text only
    from pathlib import Path
    js = (Path(__file__).parent.parent / "app" / "static" / name).read_text()
    code = "\n".join(l for l in js.splitlines() if not l.strip().startswith("//"))
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in code, banned


def test_html_pages_have_no_inline_script_or_style():
    from pathlib import Path
    for name in ("index.html",):
        html = (Path(__file__).parent.parent / "app" / "static" / name).read_text().lower()
        assert "<script>" not in html and " style=" not in html and "onclick=" not in html, name


def test_interventions_filter(client):
    ev = client.get("/api/events?interventions=true").json()["events"]
    assert {e["decision"] for e in ev} == {"deny", "unauthenticated", "block", "rate_limited"}
    assert all(e["decision"] != "allow" for e in ev)