"""Provider-neutral chat client for any OpenAI-compatible endpoint (Groq, Mistral, OpenRouter, Ollama, ...)."""
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_SYSTEM = (
    "You are a helpful assistant for job applications: resumes, cover letters and emails. "
    "Be concise and concrete, and ask for any detail you are missing. "
    "You cannot send email or save files in this chat, so never claim that you did."
)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class LLMError(RuntimeError):
    """A failure whose message is safe to show to the person using the chat."""


@dataclass
class LLMConfig:
    base_url: str = DEFAULT_BASE
    api_key: str = ""
    model: str = DEFAULT_MODEL
    system: str = DEFAULT_SYSTEM

    @classmethod
    def from_env(cls, env=os.environ) -> "LLMConfig":
        return cls(base_url=env.get("LLM_BASE_URL", DEFAULT_BASE).strip(), api_key=env.get("LLM_API_KEY", "").strip(),
                   model=env.get("LLM_MODEL", DEFAULT_MODEL).strip(), system=env.get("LLM_SYSTEM_PROMPT", DEFAULT_SYSTEM))

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or ""

    @property
    def is_local(self) -> bool:
        return self.host in LOCAL_HOSTS

    def problems(self) -> list:
        out = []
        parts = urlsplit(self.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            out.append("LLM_BASE_URL must be an http(s) URL")
        elif parts.scheme == "http" and not self.is_local:
            out.append("LLM_BASE_URL must use https unless it points to this computer")
        if not self.api_key and not self.is_local:      # a local model (Ollama) needs no key
            out.append("set LLM_API_KEY")
        if not self.model:
            out.append("set LLM_MODEL")
        return out


def _redact(text: str, cfg: LLMConfig) -> str:
    return text.replace(cfg.api_key, "[redacted]") if cfg.api_key else text


def _api_error(resp: httpx.Response, cfg: LLMConfig) -> LLMError:
    code = resp.status_code
    if code in (401, 403):
        return LLMError("the model provider rejected the API key (check LLM_API_KEY)")
    if code == 404:
        return LLMError("the model or endpoint was not found (check LLM_MODEL and LLM_BASE_URL)")
    if code == 429:
        wait = resp.headers.get("retry-after", "")
        hint = f"; try again in about {wait} seconds" if wait.isdigit() and int(wait) <= 3600 else "; try again shortly"
        return LLMError("the free-tier rate limit was reached" + hint)
    if code >= 500:
        return LLMError("the model provider is unavailable right now")
    detail = ""
    try:
        detail = str((resp.json().get("error") or {}).get("message", ""))
    except (ValueError, AttributeError):
        pass
    return LLMError("the model provider rejected the request: " + (_redact(detail, cfg)[:200] or f"HTTP {code}"))


async def complete(cfg: LLMConfig, messages: list, *, transport=None, max_tokens: int = 1024) -> str:
    """Send the conversation and return the model's reply text."""
    headers = {"Content-Type": "application/json"}
    if cfg.api_key:
        headers["Authorization"] = f"Bearer {cfg.api_key}"
    body = {"model": cfg.model, "temperature": 0.4, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": cfg.system}, *messages]}
    try:
        async with httpx.AsyncClient(transport=transport, timeout=90.0) as client:
            resp = await client.post(cfg.base_url.rstrip("/") + "/chat/completions", headers=headers, json=body)
    except httpx.HTTPError:
        raise LLMError("could not reach the model provider") from None
    if resp.status_code != 200:
        raise _api_error(resp, cfg)
    try:
        content = resp.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("the model provider returned an unreadable response") from None
    if not isinstance(content, str) or not content.strip():
        raise LLMError("the model returned an empty answer; try rephrasing")
    return content.strip()