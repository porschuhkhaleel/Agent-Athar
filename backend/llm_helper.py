"""LLM access for Agent Athar (Groq, Gemini or OpenRouter through their OpenAI-compatible APIs).

The app works without any key: `llm_status()` then reports offline mode and the
planner runs deterministically. Keys are read from the environment only, are never
logged, and never leave the backend.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

import httpx

TIMEOUT_S = 15.0
MAX_RETRIES = 1
MAX_RATE_LIMIT_WAIT_S = 20.0  # on HTTP 429, wait what the provider asks (capped), then the single retry

PROVIDERS = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model_env": "GROQ_MODEL",
        "default_model": "openai/gpt-oss-120b",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "model_env": "GEMINI_MODEL",
        "default_model": "gemini-2.5-flash",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "model_env": "OPENROUTER_MODEL",
        "default_model": "openrouter/auto",
    },
}

_PLACEHOLDER = re.compile(r"^(your_|changeme|xxx|<)", re.I)


class LLMUnavailable(RuntimeError):
    """Raised when the LLM cannot be used for this call (no key, HTTP error, timeout, bad response)."""


def _config() -> dict[str, Any] | None:
    provider = (os.getenv("LLM_PROVIDER") or "groq").strip().lower()
    spec = PROVIDERS.get(provider)
    if not spec:
        return None
    key = (os.getenv(spec["key_env"]) or "").strip()
    if not key or _PLACEHOLDER.match(key):
        return None
    model = (os.getenv(spec["model_env"]) or "").strip() or spec["default_model"]
    return {"provider": provider, "model": model, "base_url": spec["base_url"], "key": key}


def llm_status() -> dict[str, str]:
    """What mode the app is configured for. Contains no secret."""
    cfg = _config()
    if not cfg:
        return {"mode": "offline", "label": "Offline deterministic mode", "provider": "", "model": ""}
    return {
        "mode": "llm",
        "label": f"LLM mode ({cfg['provider']}/{cfg['model']})",
        "provider": cfg["provider"],
        "model": cfg["model"],
    }


def _scrub(text: str, key: str) -> str:
    text = text.replace(key, "***") if key else text
    return re.sub(r"(key=|Bearer\s+)[A-Za-z0-9_\-\.]+", r"\1***", text)[:300]


def _retry_after(resp: httpx.Response) -> float:
    """Seconds the provider asks us to wait (Retry-After header or 'try again in 7.5s' in the body), capped."""
    wait = 1.0
    try:
        if resp.headers.get("retry-after"):
            wait = float(resp.headers["retry-after"])
        else:
            m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", resp.text)
            if m:
                wait = float(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
    except ValueError:
        pass
    return max(0.5, min(wait, MAX_RATE_LIMIT_WAIT_S))


def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
         max_tokens: int = 600) -> dict[str, Any]:
    """One chat-completions call. Returns the assistant message dict. Raises LLMUnavailable."""
    cfg = _config()
    if not cfg:
        raise LLMUnavailable("no API key configured")
    body: dict[str, Any] = {"model": cfg["model"], "messages": messages, "temperature": 0.1, "max_tokens": max_tokens}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if "gpt-oss" in cfg["model"]:
        body["reasoning_effort"] = "low"  # reasoning models: keep hidden reasoning short (token budget, speed)
    last_err = "unknown error"
    wait = 1.0
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = httpx.post(
                f"{cfg['base_url']}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {cfg['key']}"},
                timeout=TIMEOUT_S,
            )
            if resp.status_code >= 400:
                last_err = f"HTTP {resp.status_code}: {_scrub(resp.text, cfg['key'])}"
                if resp.status_code in (401, 403, 404) or (resp.status_code == 400 and "tool_use_failed" not in resp.text):
                    break  # bad key / bad request: retrying will not help (a malformed model tool call may: retry once)
                wait = _retry_after(resp) if resp.status_code == 429 else 1.0
            else:
                msg = resp.json()["choices"][0]["message"]
                if not isinstance(msg, dict):
                    raise ValueError("malformed response")
                return msg
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            last_err = f"{type(exc).__name__}: {_scrub(str(exc), cfg['key'])}"
        if attempt < MAX_RETRIES:
            time.sleep(wait)
            wait = 1.0
    raise LLMUnavailable(last_err)
