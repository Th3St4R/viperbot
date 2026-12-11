"""Button-first UI. Persistent, expiring, owner-scoped input sessions."""
import json, time, secrets, os
import presentation, billing
from store import MailError
from webapp import read_text

def b(t,d): return {"text":t,"callback_data":d}
HOME=b("🏠 منوی اصلی","nav:home")
def send(tg,u,t,rows=()):
    return tg.api("sendMessage",chat_id=u,text=t[:3900],link_preview_options={"is_disabled":True},reply_markup={"inline_keyboard":list(rows)})
def init(s):
    with s.db(True) as c:
        c.execute("CREATE TABLE IF NOT EXISTS ui_sessions(owner INTEGER PRIMARY KEY, nonce TEXT, state TEXT, expires INTEGER)")
def clear(s,u):
    init(s)
    with s.db(True) as c: c.execute("DELETE FROM ui_sessions WHERE owner=?",(u,))
def load(s,u):
    init(s)
    with s.db() as c:
        r=c.execute("SELECT nonce,state FROM ui_sessions WHERE owner=? AND expires>?",(u,int(time.time()))).fetchone()
        return (r["nonce"],json.loads(r["state"])) if r else (None,None)
def prompt(tg,s,u,state,text,opts=()):
    init(s); n=secrets.token_hex(5)
    with s.db(True) as c:
        c.execute("INSERT INTO ui_sessions VALUES(?,?,?,?) ON CONFLICT(owner) DO UPDATE SET nonce=excluded.nonce,state=excluded.state,expires=excluded.expires",(u,n,json.dumps(state),int(time.time())+900))
    rows=[[b(t,"w:"+n+":"+v)] for t,v in opts]
    rows.append([b("↩️ انصراف","nav:admin" if state["step"].startswith("admin_") else "nav:home")])
    send(tg,u,text,rows)
def home(tg,s,u,a):
    clear(s,u); presentation.start(tg,s,u,admin=u==a)
def admin(tg,s,u):
    clear(s,u)
    send(tg,u,"⚙️ مدیریت",[[b("👥 آمار","adm:stats"),b("💎 ظرفیت","adm:grant")],[b("✏️ متن و دکمه","adm:text"),b("✨ ایموجی پرمیوم","adm:emoji")],[b("💰 فروش","adm:sales"),b("🌐 دامنه‌ها","nav:domains")],[HOME]])
def domain(tg,s,u):
    ds=sorted(s.domains)
    prompt(tg,s,u,{"step":"domain","domains":ds},"دامنه را انتخاب کنید:",[(d,str(i)) for i,d in enumerate(ds)])
def sub(tg,s,u,st):
    st["step"]="sub"
    prompt(tg,s,u,st,"نوع ساب‌دامین:",[("بدون ساب‌دامین","none"),("🎲 رندوم","random"),("💎 اختصاصی","custom")])
def confirm(tg,s,u,st):
    st["step"]="confirm"
    prompt(tg,s,u,st,"نام: "+(st.get("local") or "رندوم")+"\nساب‌دامین: "+(st.get("sub") or "ندارد")+"\nدامنه: "+st["domain"],[("✅ ساخت ایمیل","yes")])
def boxlist(tg,s,u,page=0):
    items=s.boxes(u); page=max(0,min(page,max(0,(len(items)-1)//8)))
    rows=[[b(x["address"][:60],"box:"+str(x["id"]))] for x in items[page*8:page*8+8]]
    nav=[]
    if page: nav.append(b("قبلی","boxes:"+str(page-1)))
    if (page+1)*8<len(items): nav.append(b("بعدی","boxes:"+str(page+1)))
    if nav: rows.append(nav)
    rows.append([HOME]); send(tg,u,"📧 ایمیل‌های من — "+str(len(items)),rows)
def inbox(tg,s,u):
    rows=[[b((x["sender"]+" → "+x["address"])[:60],"msg:"+str(x["id"]))] for x in s.inbox(u)]
    send(tg,u,"📬 صندوق دریافت",rows+[[b("🔄 تازه‌سازی","ui:inbox"),HOME]])
def message(tg,s,u,i):
    m=read_text(s.read(u,i))
    send(tg,u,"فرستنده: "+m["from"]+"\nموضوع: "+m["subject"]+"\n\n"+m["text"],[[b("🗑 حذف پیام","askmsg:"+str(i))],[b("↩️ صندوق دریافت","ui:inbox"),HOME]])
def wizard(tg,s,u,a,nonce,value):
    n,st=load(s,u)
    if n!=nonce or not st: raise MailError("این منو منقضی شده؛ دوباره شروع کنید.")
    step=st["step"]
    if step.startswith("admin_") and u!=a: return
    if step=="domain":
        i=int(value)
        if not 0<=i<len(st["domains"]): raise ValueError()
        st={"domain":st["domains"][i],"step":"name"}
        prompt(tg,s,u,st,"نوع نام ایمیل:",[("🎲 رندوم","random"),("✏️ اختصاصی","custom")])
    elif step=="name":
        if value=="custom":
            st["step"]="local_input";prompt(tg,s,u,st,"فقط نام دلخواه ایمیل را بنویسید.")
        elif value=="random": sub(tg,s,u,st)
    elif step=="sub":
        if value=="custom":
            st["step"]="sub_input";prompt(tg,s,u,st,"فقط نام ساب‌دامین را بنویسید.")
        elif value in ("random","none"):
            st["sub"]="*" if value=="random" else None;confirm(tg,s,u,st)
    elif step=="confirm" and value=="yes":
        clear(s,u)
        address=s.create(u,st["domain"],st.get("local"),st.get("sub"))
        send(tg,u,"✅ "+address,[[{"text":"📋 کپی ایمیل","copy_text":{"text":address}}],[b("📧 ایمیل‌های من","ui:boxes"),HOME]])
    elif step=="admin_key" and value in presentation.DEFAULT:
        st["key"]=value;st["step"]="admin_emoji_input" if st["mode"]=="emoji" else "admin_text_input"
        prompt(tg,s,u,st,"یک ایموجی پرمیوم بفرستید یا شناسه آن را وارد کنید." if st["mode"]=="emoji" else "متن جدید را ارسال کنید.")
def input_value(tg,s,u,a,msg):
    n,st=load(s,u)
    if not st: return False
    step=st["step"]; text=msg.get("text","").strip()
    if step.startswith("admin_") and u!=a: clear(s,u);return False
    if step=="local_input" and text:
        st["local"]=text;sub(tg,s,u,st)
    elif step=="sub_input" and text:
        st["sub"]=text;confirm(tg,s,u,st)
    elif step=="admin_text_input" and text:
        presentation.set_setting(s,st["key"],text);admin(tg,s,u)
    elif step=="admin_emoji_input":
        ids=[e["custom_emoji_id"] for e in msg.get("entities",[]) if e.get("type")=="custom_emoji"]
        presentation.set_setting(s,"emoji."+st["key"],ids[0] if ids else text);admin(tg,s,u)
    elif step=="admin_user" and text:
        st["user"]=int(text);st["step"]="admin_slots";prompt(tg,s,u,st,"تعداد ظرفیت اضافه را وارد کنید.")
    elif step=="admin_slots" and text:
        st["slots"]=int(text);st["step"]="admin_days";prompt(tg,s,u,st,"مدت اعتبار به روز را وارد کنید.")
    elif step=="admin_days" and text:
        s.grant(st["user"],st["slots"],int(text));admin(tg,s,u)
    else: return False
    return True
def callback(tg,s,u,a,d):
    try:
        if d=="nav:home": home(tg,s,u,a)
        elif d=="nav:admin" and u==a: admin(tg,s,u)
        elif d=="ui:new": domain(tg,s,u)
        elif d=="ui:boxes": clear(s,u);boxlist(tg,s,u)
        elif d=="ui:inbox": clear(s,u);inbox(tg,s,u)
        elif d=="ui:buy":
            clear(s,u);plan=billing.offer()
            send(tg,u,"خرید ظرفیت\n"+(f"{plan[1]} ظرفیت اضافه، {plan[2]} روز، {plan[0]} Stars" if plan else "خرید آنلاین هنوز فعال نیست."),([[b("💳 پرداخت","buy:confirm")]] if plan else [])+[[b("🎧 پشتیبانی پرداخت","nav:support"),HOME]])
        elif d=="buy:confirm": billing.invoice(tg,s,u)
        elif d=="nav:support": send(tg,u,os.getenv("PAY_SUPPORT","@vipersupp"),[[HOME]])
        elif d=="nav:domains": send(tg,u,"\n".join(sorted(s.domains)),[[HOME]])
        elif d.startswith("w:"):
            _,nonce,value=d.split(":",2);wizard(tg,s,u,a,nonce,value)
        elif d.startswith("boxes:"): boxlist(tg,s,u,int(d.split(":")[1]))
        elif d.startswith("box:"):
            i=int(d.split(":")[1]);x=next((x for x in s.boxes(u) if x["id"]==i),None)
            if not x: raise MailError("ایمیل یافت نشد.")
            send(tg,u,x["address"],[[{"text":"📋 کپی ایمیل","copy_text":{"text":x["address"]}}],[b("🗑 حذف ایمیل","askbox:"+str(i))],[b("↩️ ایمیل‌ها","ui:boxes"),HOME]])
        elif d.startswith("msg:"): message(tg,s,u,int(d.split(":")[1]))
        elif d.startswith(("askbox:","askmsg:")):
            kind,i=d.split(":");send(tg,u,"حذف دائمی انجام شود؟",[[b("✅ تأیید حذف",("delbox:" if kind=="askbox" else "delmsg:")+str(int(i)))],[b("انصراف","ui:boxes" if kind=="askbox" else "ui:inbox")]])
        elif d.startswith("delbox:"): s.delete(u,int(d.split(":")[1]));boxlist(tg,s,u)
        elif d.startswith("delmsg:"): s.delete_message(u,int(d.split(":")[1]));inbox(tg,s,u)
        elif d.startswith("adm:") and u==a:
            key=d.split(":")[1]
            if key=="grant": prompt(tg,s,u,{"step":"admin_user"},"آیدی عددی کاربر را وارد کنید.")
            elif key in ("text","emoji"): prompt(tg,s,u,{"step":"admin_key","mode":key},"بخش موردنظر:",[(k,k) for k in presentation.DEFAULT])
            elif key=="stats":
                with s.db() as c:
                    users=c.execute("SELECT COUNT(DISTINCT owner) FROM boxes").fetchone()[0];boxes=c.execute("SELECT COUNT(*) FROM boxes WHERE deleted IS NULL AND (expires IS NULL OR expires>?)",(int(time.time()),)).fetchone()[0]
                send(tg,u,f"کاربران دارای سابقه: {users}\nایمیل فعال: {boxes}",[[b("↩️ مدیریت","nav:admin"),HOME]])
            elif key=="sales":
                billing.init(s)
                with s.db() as c: n,total=c.execute("SELECT COUNT(*),COALESCE(SUM(stars),0) FROM invoices WHERE paid IS NOT NULL").fetchone()
                send(tg,u,f"پرداخت ثبت‌شده: {n}\nمجموع Stars: {total}",[[b("↩️ مدیریت","nav:admin"),HOME]])
    except (MailError,ValueError,TypeError):
        send(tg,u,"⚠️ درخواست معتبر نیست یا ظرفیت کافی ندارید.",[[HOME]])
