"""Bounded conversion of user files. Never unpack archives onto the filesystem."""
import base64
import csv
import html
import io
import json
import re
import secrets
import urllib.request
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import PurePosixPath

from providers import Error, NoRedirect, request

OFFICE = {"xlsx","docx","pptx","pdf"}
TEXT = set("txt md csv tsv json py html js css sql yaml yml sh ts go rs java php c cpp xml log toml".split())


def fetch(api, file, limit=5000000):
    if file.get("file_size",0)>limit:
        raise Error("حجم فایل بیشتر از حد مجاز است.")
    path = request(api+"getFile", {"file_id":file["file_id"]})["result"]["file_path"]
    if not re.fullmatch(r"[a-zA-Z0-9_/-]+\.[a-zA-Z0-9]+",path):
        raise Error("مسیر فایل معتبر نیست.")
    url = api.replace("telegram.org/bot","telegram.org/file/bot")+path
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=30) as resp:
        data = resp.read(limit+1)
    if not 0<len(data)<=limit:
        raise Error("حجم فایل بیشتر از حد مجاز است.")
    return data


def check(archive):
    items = archive.infolist()
    if len(items)>500 or sum(x.file_size for x in items)>16000000:
        raise Error("آرشیو بزرگ است.")
    for x in items:
        path = PurePosixPath(x.filename)
        if (path.is_absolute() or ".." in path.parts or "\\" in x.filename or ":" in x.filename
                or x.flag_bits & 1 or (x.external_attr>>28)==10):
            raise Error("مسیر یا قالب آرشیو مجاز نیست.")


def read(name, data):
    ext = name.rsplit(".",1)[-1].lower()
    doc = {"name":name[-100:]}
    stream = io.BytesIO(data)
    if ext in ("docx","pptx","xlsx","zip"):
        with ZipFile(stream) as z:
            check(z)
            if ext=="zip":
                parts = []
                for item in z.infolist():
                    if item.filename.rsplit(".",1)[-1].lower() in TEXT and item.file_size<150000:
                        parts.append("## "+item.filename+"\n"+z.read(item).decode("utf8","replace"))
                doc["archive"] = base64.b64encode(data).decode()
                text = "\n".join(parts)
    if ext=="xlsx":
        import openpyxl
        book = openpyxl.load_workbook(stream, read_only=True, data_only=True)
        out = io.StringIO()
        csv.writer(out).writerows(book.active.iter_rows(max_row=min(book.active.max_row or 2000,2000),
                                                       max_col=min(book.active.max_column or 80,80),values_only=True))
        book.close()
        text = out.getvalue()
    elif ext=="docx":
        from docx import Document
        obj = Document(stream)
        text = "\n".join([p.text for p in obj.paragraphs]+["\t".join(c.text for c in r.cells)
                         for t in obj.tables for r in t.rows])
    elif ext=="pptx":
        from pptx import Presentation
        text = "\n".join(q.text for slide in Presentation(stream).slides for q in slide.shapes if q.has_text_frame)
    elif ext=="pdf":
        import fitz as pymupdf
        with pymupdf.open(stream=data,filetype="pdf") as pdf:
            text = "\n".join(pdf[i].get_text()[:20000] for i in range(min(40,len(pdf))))
    elif ext in TEXT:
        text = data.decode("utf-8-sig")
    elif ext!="zip":
        raise Error("فایل متنی، ZIP، PDF یا آفیس بفرست.")
    if not text.strip() or "\x00" in text:
        raise Error("متنی پیدا نشد. برای اسکن، عکس بفرست.")
    doc["text"] = text[:150000]
    if len(text)>150000:
        doc["partial"]=True
    return doc


def patch_zip(doc, path, old, new):
    raw = io.BytesIO(base64.b64decode(doc["archive"]))
    out = io.BytesIO()
    if not old or path.rsplit(".",1)[-1].lower() not in TEXT:
        raise ValueError
    with ZipFile(raw) as z, ZipFile(out,"w",compression=ZIP_DEFLATED) as dest:
        check(z)
        if z.namelist().count(path)!=1:
            raise ValueError
        for item in z.infolist():
            data = z.read(item)
            if item.filename==path:
                if data.count(old.encode())!=1:
                    raise ValueError
                data = data.replace(old.encode(),new.encode(),1)
            dest.writestr(item,data)
    doc["archive"] = base64.b64encode(out.getvalue()).decode()
    return out.getvalue()


def render(name, content):
    if isinstance(content,bytes):
        return content
    ext = name.rsplit(".",1)[-1]
    if ext not in OFFICE:
        return content.encode()
    out = io.BytesIO()
    if ext=="xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.sheet_view.rightToLeft=True
        for row in csv.reader(io.StringIO(content)):
            wb.active.append([("'" + v if v.lstrip().startswith(("=","+","@")) else v) for v in row])
        wb.save(out)
    elif ext=="docx":
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        d = Document()
        for line in content.splitlines():
            p=d.add_paragraph(line)
            p.alignment=WD_ALIGN_PARAGRAPH.RIGHT
        d.save(out)
    elif ext=="pptx":
        from pptx import Presentation
        prs = Presentation()
        for block in content.split("\n---\n")[:40]:
            title,_,body = block.partition("\n")
            slide=prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text=title
            slide.placeholders[1].text=body
        prs.save(out)
    else:
        import fitz as pdf
        story=pdf.Story(html='<div dir="rtl" lang="fa">'+html.escape(content).replace("\n","<br>")+'</div>')
        writer=pdf.DocumentWriter(out)
        box=pdf.paper_rect("a4")
        for _ in range(80):
            device=writer.begin_page(box)
            more,_=story.place(box+(40,40,-40,-40))
            story.draw(device)
            writer.end_page()
            if not more:
                break
        writer.close()
        if more:
            raise Error("متن برای خروجی PDF طولانی است.")
    return out.getvalue()


def jpeg(data):
    from PIL import Image,ImageOps
    image=Image.open(io.BytesIO(data))
    if image.width*image.height>20000000:
        raise Error("ابعاد تصویر بزرگ است.")
    image.thumbnail((1280,1280))
    out=io.BytesIO()
    ImageOps.exif_transpose(image).convert("RGB").save(out,"JPEG",quality=82)
    return base64.b64encode(out.getvalue()).decode()


def post(url, fields, files=None, headers=None, raw=False):
    headers = dict(headers or {})
    if files:
        boundary=secrets.token_hex(18)
        parts=[]
        for k,v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for k,(name,mime,data) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()+data+b"\r\n")
        payload=b"".join(parts)+f'--{boundary}--\r\n'.encode()
        headers["Content-Type"]="multipart/form-data; boundary="+boundary
    else:
        payload=json.dumps(fields).encode()
        headers["Content-Type"]="application/json"
    req=urllib.request.Request(url,payload,headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=140) as r:
            data=r.read(24000001)
            if len(data)>24000000:
                raise ValueError
            return data if raw else json.loads(data)
    except (OSError,ValueError):
        raise Error("ارسال یا دریافت رسانه ناموفق بود. مدل و دسترسی سرویس را بررسی کن.") from None


def upload(api,chat,name,content,field="document",extra=None):
    data=render(name,content)
    method="send"+field.capitalize()
    mime={"audio":"audio/mpeg","photo":"image/png"}.get(field,"application/octet-stream")
    result=post(api+method,{"chat_id":chat,**(extra or {})},{field:(name,mime,data)})["result"][field]
    return (result[-1] if isinstance(result,list) else result)["file_id"]
