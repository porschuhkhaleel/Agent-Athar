import json
import os
from typing import Any
import httpx


NON_CHAT_PREFIXES = (
    "whisper",
    "orpheus",
    "playai",
    "distil-whisper",
    "prompt-guard",
    "safeguard",
)


def _pick_groq_chat_model(api_key: str, preferred: str) -> str:
    """Return preferred model if configured, or pick an available non-audio/guard model."""
    try:
        resp = httpx.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=8.0,
        )
        resp.raise_for_status()
        available = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
        chat_candidates = [
            m for m in available if not any(p in m.lower() for p in NON_CHAT_PREFIXES)
        ]
        if preferred and preferred in available:
            return preferred
        for fallback_pref in ("qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b", "allam-2-7b"):
            if fallback_pref in chat_candidates:
                return fallback_pref
        if chat_candidates:
            return chat_candidates[0]
    except Exception:
        pass
    return preferred or "qwen/qwen3.8-27b"


def _post_groq_chat(api_key: str, model: str, prompt: str) -> tuple[str, str]:
    chosen_model = _pick_groq_chat_model(api_key, model)
    resp = httpx.post(
        "https://api.groq.com/openai/v1/chat/completions",
        json={
            "model": chosen_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        },
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=15.0,
    )
    resp.raise_for_status()
    data = resp.json()
    content = (
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
        .strip()
    )
    return content, chosen_model


def generate_planner_summary(context: dict[str, Any]) -> dict[str, Any]:
    """
    Generate a concise operational summary via Groq (default), Gemini, or OpenRouter.
    Falls back cleanly to a deterministic summary when no key is set or on error.
    """
    fallback_text = (
        f"Trigger '{context.get('trigger_type')}' completed "
        f"{len(context.get('trace', []))} tool step(s) and created "
        f"{len(context.get('proposals_created', []))} approval item(s)."
    )

    provider = (os.getenv("LLM_PROVIDER") or "groq").strip().lower()
    compact_context = json.dumps(context, default=str)[:3500]
    prompt = (
        "You are Agent Athar's pharmacy operations assistant. Summarize this agent run in "
        "2-3 short sentences with no medical advice or fabricated numbers:\n"
        f"{compact_context}"
    )

    try:
        if provider == "groq":
            api_key = (os.getenv("GROQ_API_KEY") or "").strip()
            model = (os.getenv("GROQ_MODEL") or "qwen/qwen3.8-27b").strip()
            if not api_key or api_key == "your_groq_api_key_here":
                return {"summary": fallback_text, "source": "fallback_no_key"}

            text, used_model = _post_groq_chat(api_key, model, prompt)
            return {
                "summary": text or fallback_text,
                "source": f"groq:{used_model}" if text else "fallback_empty",
            }

        if provider == "openrouter":
            api_key = (os.getenv("OPENROUTER_API_KEY") or "").strip()
            model = (os.getenv("OPENROUTER_MODEL") or "openrouter/free").strip()
            if not api_key:
                return {"summary": fallback_text, "source": "fallback_no_key"}

            resp = httpx.post(
                "https://openrouter.ai/api/v1/chat/completions",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                },
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=15.0,
            )
            resp.raise_for_status()
            text = (
                resp.json()
                .get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
            )
            return {
                "summary": text or fallback_text,
                "source": f"openrouter:{model}" if text else "fallback_empty",
            }

        api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
        model = (os.getenv("GEMINI_MODEL") or "gemini-2.5-flash").strip()
        if not api_key or api_key == "your_gemini_api_key_here":
            return {"summary": fallback_text, "source": "fallback_no_key"}

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        resp = httpx.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15.0,
        )
        resp.raise_for_status()
        text = (
            resp.json()
            .get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        return {
            "summary": text or fallback_text,
            "source": f"gemini:{model}" if text else "fallback_empty",
        }

    except Exception as exc:
        return {
            "summary": fallback_text,
            "source": "fallback_error",
            "error": str(exc),
        }