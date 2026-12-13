"""Plain-httpx generateContent client.

The google-genai SDK (2.19.0) fails on this box: its httpx transport stalls on
TLS handshakes to generativelanguage.googleapis.com (ConnectTimeout) while
plain httpx/curl complete the same connections in <1s and return 200. So all
Gemini traffic goes through direct REST calls here instead of the SDK.

Errors raise google.genai.errors.APIError (synthetic) so the shared
core.rate_limiter.classify_gemini_error() mapping -- rate_limit / quota /
overload / bad_model -- keeps working unchanged.
"""

import httpx
from types import SimpleNamespace

import config
from google.genai import errors as genai_errors

_BASE = "https://generativelanguage.googleapis.com/v1beta"
_API_KEY = ""


def _get_api_key():
    global _API_KEY
    if not _API_KEY:
        import os
        _API_KEY = os.environ.get("GEMINI_API_KEY") or getattr(config, "GEMINI_API_KEY", "") or ""
    return _API_KEY


def build_contents(message, history=None):
    """Gemini's "contents": the earlier conversation, then this message.

    history is the bot's own format: [{"role": "user"|"assistant", "content": ...}].
    Gemini calls the bot's side "model", wants turns to alternate user/model
    and to start with the user, so back-to-back turns from the same side are
    joined and a leading bot turn is dropped.
    """
    turns = []
    for m in history or []:
        if not isinstance(m, dict):
            continue
        role = {"user": "user", "assistant": "model", "model": "model"}.get(m.get("role"))
        text = str(m.get("content") or "").strip()
        if not role or not text:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            turns.append({"role": role, "parts": [{"text": text}]})
    while turns and turns[0]["role"] == "model":
        turns.pop(0)
    if turns and turns[-1]["role"] == "user":
        turns[-1]["parts"][0]["text"] += "\n\n" + message
    else:
        turns.append({"role": "user", "parts": [{"text": message}]})
    return turns


def generate_text(
    model,
    contents,
    system_prompt=None,
    timeout=None,
    history=None,
):
    """POST a generateContent call over httpx and return the response text.

    Keyword args mirror the google-genai semantics used by the bot:
      - system_prompt -> systemInstruction
      - history -> earlier turns, sent before `contents` so Gemini can follow
        the conversation (without it every message looked like the first)
    API/transport errors are raised; the caller's classify/rotate logic (which
    catches google.genai.errors.APIError AND httpx transport errors) handles
    retries and channel rotation.
    """
    key = _get_api_key()
    url = f"{_BASE}/models/{model}:generateContent"
    body = {"contents": build_contents(contents, history)}
    if system_prompt:
        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    deadline = timeout or config.GEMINI_REQUEST_TIMEOUT_S or 45
    # The key goes in a header (Google's documented x-goog-api-key), not in
    # the URL: URLs end up in logs, proxy records and error messages.
    headers = {"x-goog-api-client": "ai-cohost"}
    if key:
        headers["x-goog-api-key"] = key
    resp = httpx.post(
        url,
        json=body,
        timeout=deadline,
        headers=headers,
    )

    if resp.status_code >= 400:
        err_json = None
        try:
            err_json = resp.json()
        except Exception:
            err_json = {
                "error": {
                    "code": resp.status_code,
                    "message": resp.text[:300] or str(resp.status_code),
                    "status": "",
                }
            }
        raise genai_errors.APIError(resp.status_code, err_json, resp)

    data = resp.json()
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError) as e:
        raise genai_errors.APIError(
            502,
            {"error": {"code": 502, "message": f"Malformed response: {data}", "status": "INTERNAL"}},
        ) from e

    usage = None
    meta = data.get("usageMetadata")
    if isinstance(meta, dict):
        usage = SimpleNamespace(
            prompt_token_count=meta.get("promptTokenCount") or 0,
            candidates_token_count=meta.get("candidatesTokenCount") or 0,
            total_token_count=meta.get("totalTokenCount") or 0,
        )
    return SimpleNamespace(text=text, usage_metadata=usage)