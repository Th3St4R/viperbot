import base64
from providers import headers, Error
from suite.files import post


def convert(provider, operation, settings, text="", data=None):
    if provider["kind"] not in ("chat","responses"):
        raise Error("برای این ابزار سرویس سازگار با OpenAI انتخاب کن.")
    root=provider["base"]
    auth=headers(provider)
    if operation=="transcribe":
        result=post(root+"/audio/transcriptions",{"model":settings.get("stt","whisper-1")},
                    {"file":("voice.ogg","audio/ogg",data)},auth)
        return result["text"]
    if operation=="speak":
        return post(root+"/audio/speech",{"model":settings.get("tts","tts-1"),
                    "voice":settings.get("voice","alloy"),"input":text[:4000]},headers=auth,raw=True)
    spec={"model":settings.get("image","gpt-image-1"),"prompt":text,"n":1}
    if data:
        result=post(root+"/images/edits",spec,{"image":("image.jpg","image/jpeg",data)},auth)
    else:
        result=post(root+"/images/generations",spec,headers=auth)
    return base64.b64decode(result["data"][0]["b64_json"])
