from suite.files import fetch, read, upload
from providers import Error


def receive(api, document):
    try:
        return read(document.get("file_name",""), fetch(api,document))
    except Error:
        raise
    except Exception:
        raise Error("فایل معتبر نیست یا خوانده نشد.") from None


def deliver(api, admin, name, content, **kwargs):
    return upload(api, admin, name, content, **kwargs)
