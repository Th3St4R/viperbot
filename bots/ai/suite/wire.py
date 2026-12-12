import json
import urllib.request
import urllib.error


def augment(kind, body, p):
    limit = p.get("limit", 300)
    images = p.get("images", [])
    if kind == "gemini":
        body["generationConfig"] = {"maxOutputTokens": limit}
        for data in images:
            body["contents"][-1]["parts"].append({"inline_data":{"mime_type":"image/jpeg","data":data}})
        return
    if kind == "responses":
        body["max_output_tokens"] = limit
    elif kind == "chat" and p["base"].startswith("https://api.openai.com/"):
        body["max_completion_tokens"] = limit
    else:
        body["max_tokens"] = limit
    if not images:
        return
    messages = body.get("input",body.get("messages"))
    m = messages[-1]
    parts = [{"type":"input_text" if kind=="responses" else "text","text":m["content"]}]
    for data in images:
        url = "data:image/jpeg;base64,"+data
        if kind == "claude":
            parts.append({"type":"image","source":{"type":"base64","media_type":"image/jpeg","data":data}})
        elif kind == "responses":
            parts.append({"type":"input_image","image_url":url})
        else:
            parts.append({"type":"image_url","image_url":{"url":url}})
    messages[-1] = dict(m, content=parts)


def account(data, stats):
    u = data.get("usage") or data.get("usageMetadata") or {}
    for key in ("input_tokens","prompt_tokens","promptTokenCount"):
        if isinstance(u.get(key),int):
            stats["i"] = u[key] + sum(u.get(k,0) or 0 for k in ("cache_creation_input_tokens","cache_read_input_tokens"))
            break
    for key in ("output_tokens","completion_tokens","candidatesTokenCount"):
        if isinstance(u.get(key),int):
            stats["o"] = u[key] + (u.get("thoughtsTokenCount") or 0)
            break


def stream(url, body, headers, progress, stats):
    from providers import NoRedirect, Error
    req = urllib.request.Request(url, json.dumps(dict(body,stream=True)).encode(),
                                 {"Content-Type":"application/json",**headers})
    answer = ""
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=90) as r:
            for line in r:
                if not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    break
                data = json.loads(raw)
                account(data,stats)
                if data.get("error"):
                    raise Error("خطای سرویس هنگام دریافت پاسخ.")
                if data.get("choices"):
                    answer += data["choices"][0]["delta"].get("content") or ""
                    if not answer.lstrip().startswith(("{","`")):
                        progress(answer)
    except (OSError,ValueError,KeyError):
        raise Error("دریافت زنده قطع شد. حالت زنده را خاموش کن.") from None
    if not answer.strip():
        raise Error("پاسخ خالی بود. حالت زنده یا مدل را تغییر بده.")
    return answer.strip()
