"""Private, local daily brief. No calls to a model or access to guest conversations."""
import json
from datetime import datetime
from suite.usage import TZ


def summary(bot, inbox, current):
    # Use a complete, atomically saved snapshot while another thread may be editing.
    state=json.loads(bot.path.read_text()) if bot.path.exists() else {}
    tasks=state.get("tasks",{})
    day=current.date().isoformat()
    lines=[f"📋 گزارش روزانه  •  {day}",f"پروژه {state.get('project','اصلی')}  •  {len(tasks)} کار باز"]
    for title in list(tasks.values())[:6]:
        lines.append("▫️ "+" ".join(title.split())[:85])
    if len(tasks)>6:
        lines.append(f"و {len(tasks)-6} کار دیگر")
    upcoming=sorted(v[0] for v in bot.meter.get("alarms",{}).values() if v[0]>=current.timestamp())
    if upcoming:
        lines.append("⏰ یادآوری بعدی  •  "+datetime.fromtimestamp(upcoming[0],TZ).strftime("%Y-%m-%d %H:%M"))
    pending=inbox.query("SELECT count(*) FROM receipts WHERE status='pending'")[0][0]
    with bot.meter.db() as db:
        calls,tokens=db.execute("SELECT count(*),coalesce(sum(i+o),0) FROM calls WHERE day=?",(day,)).fetchone()
    lines.extend(["",f"🧾 {pending} مورد در انتظار بررسی",f"📊 امروز تا این لحظه  •  {calls:,} درخواست مدل  •  {tokens:,} توکن"])
    return "\n".join(lines)
