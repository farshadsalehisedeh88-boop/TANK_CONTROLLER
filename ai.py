"""هوش مصنوعی: تبدیل جمله کاربر به برنامه زمان‌بندی‌شده برای ربات."""
from typing import NamedTuple

import requests

from automation import compile_plan, extract_json

TIMEOUT_SEC = 25
MAX_PROMPT_CHARS = 500

PROVIDER_GEMINI = "gemini"
PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_OPENROUTER = "openrouter"
PROVIDER_CUSTOM = "custom"

PROVIDERS = [PROVIDER_GEMINI, PROVIDER_OPENAI, PROVIDER_ANTHROPIC, PROVIDER_OPENROUTER, PROVIDER_CUSTOM]

PROVIDER_NAMES = {
    PROVIDER_GEMINI: "Google Gemini",
    PROVIDER_OPENAI: "OpenAI (GPT)",
    PROVIDER_ANTHROPIC: "Anthropic (Claude)",
    PROVIDER_OPENROUTER: "OpenRouter",
    PROVIDER_CUSTOM: "Custom (OpenAI-compatible)",
}

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_MODELS = {
    PROVIDER_GEMINI: ["gemini-flash-latest", "gemini-2.5-flash"],
    PROVIDER_OPENAI: ["gpt-4o-mini", "gpt-4o"],
    PROVIDER_ANTHROPIC: ["claude-haiku-4-20250414", "claude-sonnet-4-20250514"],
    PROVIDER_OPENROUTER: ["google/gemini-flash-1.5", "openai/gpt-4o-mini"],
    PROVIDER_CUSTOM: ["gpt-3.5-turbo"],
}

SYSTEM_PROMPT = """You convert a user's request (in any language) into a JSON plan for a small tank robot.
Reply with JSON only, no explanations: {"steps": [ ... ]}

Allowed steps:
{"do":"drive","dir":"forward|back|left|right|forward_left|forward_right|back_left|back_right","sec":0.1-10}
{"do":"wait","sec":0.1-10}
{"do":"light","value":true|false}
{"do":"horn"}
{"do":"spin"}   (one full 360-degree spin in place, takes about 2 seconds)
{"do":"spin","deg":30-360}   (spin in place by the given degrees)
{"do":"stop"}
{"do":"repeat","times":1-50,"steps":[ ...steps above, but no nested repeat... ]}

Rules:
- "left" and "right" turn the robot in place; "forward_left" etc. move while turning.
- Use "wait" for pauses. A drive step stops the robot by itself when its time ends.
- Keep the whole plan under 60 seconds. Never invent other step types.
- If the request is unrelated, impossible, or unsafe, return {"steps": [], "note": "<short reason in English>"}.
Example: "blink the light every second 3 times" ->
{"steps":[{"do":"repeat","times":3,"steps":[{"do":"light","value":true},{"do":"wait","sec":1},{"do":"light","value":false},{"do":"wait","sec":1}]}]}"""


class AIError(Exception):
    """پیام کوتاه انگلیسی برای نمایش در برنامه."""


class PlanResult(NamedTuple):
    events: list
    warnings: list
    note: str


def default_models(provider):
    return list(DEFAULT_MODELS.get(provider, []))


def _error_text(resp):
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                return str(err.get("message", ""))[:100]
            if err:
                return str(err)[:100]
    except Exception:
        pass
    return resp.text[:120]


def _post(url, headers, body, timeout):
    try:
        return requests.post(url, headers=headers, json=body, timeout=timeout)
    except requests.exceptions.Timeout:
        raise AIError("AI: timeout")
    except requests.exceptions.RequestException:
        raise AIError("AI: no internet connection")


def _http_check(resp, provider):
    if resp.status_code == 404:
        raise AIError("AI: model not found (check the model name)")
    if resp.status_code in (400, 401, 403):
        message = _error_text(resp)
        if "api key" in message.lower() or "authentication" in message.lower() or resp.status_code in (401, 403):
            raise AIError("AI: API key rejected")
        raise AIError(f"AI: {message[:80]}")
    if resp.status_code == 429:
        raise AIError("AI: rate limit, wait a bit")
    if resp.status_code >= 500:
        raise AIError("AI: server busy, retry")
    if resp.status_code != 200:
        raise AIError(f"AI: error {resp.status_code}")


def _ask_gemini(api_key, model, user_text, timeout):
    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    resp = _post(GEMINI_URL.format(model=model), headers, body, timeout)
    _http_check(resp, PROVIDER_GEMINI)
    try:
        candidates = resp.json().get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except AIError:
        raise
    except Exception:
        raise AIError("AI: could not read the answer")
    if not text.strip():
        raise AIError("AI: empty answer")
    return text


def _ask_openai_compat(url, api_key, model, user_text, timeout, extra_headers=None):
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        "temperature": 0,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    resp = _post(url, headers, body, timeout)
    _http_check(resp, "openai-compatible")
    try:
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
    except AIError:
        raise
    except Exception:
        raise AIError("AI: could not read the answer")
    if not str(text).strip():
        raise AIError("AI: empty answer")
    return str(text)


def _ask_anthropic(api_key, model, user_text, timeout):
    body = {
        "model": model,
        "max_tokens": 1500,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": user_text}],
    }
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    resp = _post(ANTHROPIC_URL, headers, body, timeout)
    _http_check(resp, PROVIDER_ANTHROPIC)
    try:
        blocks = resp.json().get("content") or []
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict))
    except AIError:
        raise
    except Exception:
        raise AIError("AI: could not read the answer")
    if not text.strip():
        raise AIError("AI: empty answer")
    return text


def ask(provider, api_key, model, text, timeout=TIMEOUT_SEC, custom_url=""):
    if provider == PROVIDER_GEMINI:
        return _ask_gemini(api_key, model, text, timeout)
    if provider == PROVIDER_OPENAI:
        return _ask_openai_compat(OPENAI_URL, api_key, model, text, timeout)
    if provider == PROVIDER_ANTHROPIC:
        return _ask_anthropic(api_key, model, text, timeout)
    if provider == PROVIDER_OPENROUTER:
        return _ask_openai_compat(
            OPENROUTER_URL, api_key, model, text, timeout,
            extra_headers={"HTTP-Referer": "https://tank-controller.local", "X-Title": "Tank Controller"},
        )
    if provider == PROVIDER_CUSTOM:
        url = (custom_url or "").strip()
        if not url:
            raise AIError("AI: enter the custom API URL")
        return _ask_openai_compat(url, api_key, model, text, timeout)
    raise AIError("AI: unknown provider")


def request_plan(api_key, text, provider=PROVIDER_GEMINI, model="", custom_url="", timeout=TIMEOUT_SEC):
    if not api_key:
        raise AIError("AI: enter API key")
    text = text.strip()[:MAX_PROMPT_CHARS]
    if not text:
        raise AIError("AI: empty request")
    if not model:
        model = (default_models(provider) or ["gemini-flash-latest"])[0]

    last = "AI: model not found"
    models = [model] + [m for m in default_models(provider) if m != model]
    for m in models:
        try:
            return extract_json(ask(provider, api_key, m, text, timeout, custom_url))
        except AIError as exc:
            message = str(exc)
            if "model not found" in message or "not allowed" in message:
                last = message
                continue
            raise
    raise AIError(last)


def make_plan(api_key, text, provider=PROVIDER_GEMINI, model="", custom_url=""):
    plan = request_plan(api_key, text, provider, model, custom_url)
    note = str(plan.get("note", ""))[:120] if isinstance(plan, dict) else ""
    events, warnings = compile_plan(plan)
    return PlanResult(events, warnings, note)
