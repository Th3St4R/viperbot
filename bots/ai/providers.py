"""Small adapters for text generation APIs. All returned strings are plain text."""
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

DEFAULTS = {
    "chat": "https://api.openai.com/v1",
    "responses": "https://api.openai.com/v1",
    "claude": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}


class Error(Exception):
    """Only safe, local messages may be displayed."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, data=None, headers=None, timeout=100):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            result = json.loads(response.read(8_000_000))
            if isinstance(result, dict):
                return result
    except urllib.error.HTTPError as exc:
        hint = {400: "مدل، قالب درخواست یا طول گفتگو را بررسی کن.",
                401: "کلید API را بررسی کن.", 403: "دسترسی سرویس را بررسی کن.",
                404: "آدرس سرویس یا شناسه مدل را بررسی کن.",
                429: "سقف مصرف یا محدودیت درخواست را بررسی کن."}
        err = Error(f"خطای {exc.code} • " + hint.get(exc.code, "بعداً دوباره امتحان کن."))
        err.retry = exc.code in (429, 502, 503, 504)
        raise err from None
    except (OSError, ValueError):
        raise Error("ارتباط با سرویس برقرار نشد یا پاسخ معتبر نبود.") from None
    raise Error("قالب پاسخ پشتیبانی نمی‌شود.")


def contains_credential(profiles, token, *parts):
    """Catch paste mistakes in chat without logging or echoing matched credentials."""
    secrets = [token] + [profile.get("key") for profile in profiles.values()]
    return any(secret and len(secret) >= 8 and secret in part
               for part in parts if isinstance(part, str) for secret in secrets)


def base_url(kind, value):
    url = (value or DEFAULTS[kind]).rstrip("/")
    parts = urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment
            or not url.isascii() or re.search(r'[\s\\?#]', url)
            or not (parts.scheme == "https" or local and parts.scheme == "http")):
        raise ValueError("Use HTTPS without credentials or query parameters")
    _ = parts.port
    for suffix in {"chat": ("/chat/completions",), "responses": ("/responses",),
                   "claude": ("/messages",), "gemini": ("/models",)}[kind]:
        url = url.removesuffix(suffix)
    return url


def model_id(kind, value):
    if kind == "gemini":
        value = value.removeprefix("models/")
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", value):
            raise ValueError
    if not value or len(value) > 160 or any(c.isspace() for c in value):
        raise ValueError
    return value


def headers(p):
    key = p["key"]
    if p["kind"] == "claude":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if p["kind"] == "gemini":
        return {"x-goog-api-key": key}
    return {"Authorization": "Bearer " + key} if key else {}


def models(p):
    result = request(p["base"] + "/models", headers=headers(p), timeout=15)
    gem = p["kind"] == "gemini"
    names = []
    for item in result.get("models" if gem else "data", []):
        if gem and "generateContent" not in item.get("supportedGenerationMethods", []):
            continue
        try:
            names.append(model_id(p["kind"], item["name" if gem else "id"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return sorted(set(names))


def generate(p, model, messages, instruction=""):
    kind = p["kind"]
    model = model_id(kind, model)
    body = {"model": model}
    if kind == "gemini":
        path = "/models/" + model + ":generateContent"
        body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user",
                              "parts": [{"text": m["content"]}]} for m in messages]}
        if instruction:
            body["systemInstruction"] = {"parts": [{"text": instruction}]}
    elif kind == "claude":
        path = "/messages"
        body.update(messages=messages, max_tokens=4096)
        if instruction:
            body["system"] = instruction
    elif kind == "responses":
        path = "/responses"
        body.update(input=messages, store=False)
        if instruction:
            body["instructions"] = instruction
    else:
        path = "/chat/completions"
        prefix = [{"role": "system", "content": instruction}] if instruction else []
        body["messages"] = prefix + messages
    from suite.wire import account, augment, stream
    augment(kind, body, p)
    stats = p.get("stats", {})
    if kind == "chat" and p.get("progress"):
        return stream(p["base"]+path, body, headers(p), p["progress"], stats)
    data = request(p["base"] + path, body, headers(p))
    account(data, stats)
    try:
        if kind == "gemini":
            parts = data["candidates"][0]["content"]["parts"]
            lines = [v["text"] for v in parts if "text" in v and not v.get("thought")]
        elif kind == "claude":
            lines = [v["text"] for v in data["content"] if v["type"] == "text"]
        elif kind == "responses":
            lines = [v["text"] for item in data["output"] if item["type"] == "message"
                     for v in item["content"] if v["type"] == "output_text"]
        else:
            lines = [data["choices"][0]["message"]["content"]]
        answer = "\n".join(lines).strip()
        if answer:
            return answer
    except (IndexError, KeyError, TypeError, AttributeError):
        pass
    raise Error("پاسخ متنی دریافت نشد. مدل یا قالب API را بررسی کن.")
