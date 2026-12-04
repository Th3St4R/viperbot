import asyncio, ipaddress, json, os, re, sqlite3, time, uuid
from pathlib import Path
import httpx

class CFError(Exception): pass
class Conflict(Exception): pass

class Cloudflare:
    def __init__(self, token, transport=None):
        self.http = httpx.AsyncClient(base_url='https://api.cloudflare.com/client/v4/', headers={'Authorization': 'Bearer '+token}, timeout=25, transport=transport)
        self.slots=asyncio.Semaphore(4)
    async def request(self, method, path, **kw):
        for attempt in range(4 if method=='GET' else 1):
            try:
                async with self.slots: r=await self.http.request(method,path,**kw)
                if method=='GET' and r.status_code in (429,500,502,503,504) and attempt<3:
                    try: delay=min(30,max(1,float(r.headers.get('Retry-After',2**attempt))))
                    except ValueError: delay=2**attempt
                    await asyncio.sleep(delay); continue
                j=r.json()
                if not r.is_success or not j.get('success'):
                    codes=', '.join(str(e.get('code','?')) for e in j.get('errors',[]) if isinstance(e,dict))
                    raise CFError(f'Cloudflare HTTP {r.status_code} / {codes}')
                return j
            except (httpx.RequestError, ValueError):
                if method=='GET' and attempt<3: await asyncio.sleep(2**attempt); continue
                raise CFError('پاسخ شبکه نامشخص است؛ وضعیت رکورد را بررسی کنید.') from None
    async def pages(self,path,params=None):
        result=[]; page=1
        while True:
            j=await self.request('GET',path,params={**(params or {}),'page':page,'per_page':50})
            rows=j['result']; result.extend(rows); info=j.get('result_info') or {}
            if not rows or (page>=info['total_pages'] if info.get('total_pages') is not None else len(rows)<50): return result
            page+=1
            if page>10000: raise CFError('Pagination limit exceeded')
    async def verify(self): return (await self.request('GET','user/tokens/verify'))['result']
    async def zones(self): return await self.pages('zones')
    async def records(self,z): return await self.pages(f'zones/{z}/dns_records')
    async def get(self,z,r): return (await self.request('GET',f'zones/{z}/dns_records/{r}'))['result']
    async def create(self,z,data): return (await self.request('POST',f'zones/{z}/dns_records',json=data))['result']
    async def patch(self,z,r,data): return (await self.request('PATCH',f'zones/{z}/dns_records/{r}',json=data))['result']
    async def delete(self,z,r): return (await self.request('DELETE',f'zones/{z}/dns_records/{r}'))['result']
    async def inventory(self,zones):
        # bounded at HTTP level; zones processed sequentially to limit load
        rows=[]
        for z in zones:
            rows.extend(dict(r,zone_id=z['id'],zone_name=z['name']) for r in await self.records(z['id']))
        return rows

def ip(value,typ=None):
    a=ipaddress.ip_address(value.strip())
    if typ and a.version != (4 if typ=='A' else 6): raise ValueError('نسخه IP با نوع رکورد سازگار نیست.')
    return str(a)

def same_ip(a,b):
    try: return ip(a)==ip(b)
    except ValueError: return False

def hostname(value,zone):
    v=value.strip().rstrip('.').lower(); zone=zone.lower().rstrip('.')
    if v=='@': return zone
    if not v: raise ValueError('نام خالی است.')
    if not (v==zone or v.endswith('.'+zone)): v+='.'+zone
    labels=v.split('.'); out=[]
    for i,label in enumerate(labels):
        if label=='*' and i==0: out.append(label); continue
        s=label.encode('idna').decode('ascii')
        if not re.fullmatch(r'[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?',s): raise ValueError('نام رکورد نامعتبر است.')
        out.append(s)
    v='.'.join(out)
    if len(v)>253: raise ValueError('نام بیش از حد طولانی است.')
    return v

def content(value,typ):
    v=value.strip()
    if not v: raise ValueError('مقدار خالی است.')
    if typ in ('A','AAAA'): return ip(v,typ)
    if typ in ('CNAME','MX','NS','PTR'):
        v=v.rstrip('.').encode('idna').decode('ascii').lower()
        if len(v)>253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x) for x in v.split('.')): raise ValueError('مقصد دامنه نامعتبر است.')
    if len(v)>4096: raise ValueError('مقدار طولانی است.')
    return v

TYPES=('A','AAAA','CNAME','MX','TXT','NS','PTR')
PROXY=('A','AAAA','CNAME')
FIELDS=('id','name','type','content','ttl','proxied','priority','comment','tags','data','settings','modified_on','comment_modified_on','tags_modified_on')
def snapshot(r): return {k:r[k] for k in FIELDS if k in r}
def matches(a,b): return snapshot(a)==snapshot(b)
def changed_value(r,p): return all(r.get(k)==v or (k=='content' and r.get('type') in ('A','AAAA') and same_ip(r.get(k,''),v)) for k,v in p.items())
def operation_item(r, patch=None, action='patch'):
    return {'zone_id':r['zone_id'],'zone_name':r['zone_name'],'record_id':r['id'],'before':snapshot(r),'patch':patch or {},'action':action}
def create_item(z,payload): return {'zone_id':z['id'],'zone_name':z['name'],'record_id':None,'before':{},'patch':payload,'action':'create'}

class Store:
    def __init__(self,path):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path); self.db.row_factory=sqlite3.Row
        self.db.executescript('''PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, owner INTEGER, label TEXT, state TEXT, created REAL, plan TEXT);
        CREATE TABLE IF NOT EXISTS items(job TEXT, idx INTEGER, state TEXT, result TEXT, PRIMARY KEY(job,idx));
        CREATE TABLE IF NOT EXISTS backups(id TEXT PRIMARY KEY, created REAL, data TEXT);
        CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY,value TEXT);''')
        with self.db:
            self.db.execute("UPDATE jobs SET state='interrupted' WHERE state='running'")
            self.db.execute("UPDATE items SET state='uncertain' WHERE state='running'")
    def create_job(self,owner,label,plan):
        jid=uuid.uuid4().hex[:16]
        with self.db:
            self.db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?)',(jid,owner,label,'draft',time.time(),json.dumps(plan)))
            self.db.executemany('INSERT INTO items VALUES(?,?,?,?)',[(jid,i,'pending','{}') for i in range(len(plan))])
        return jid
    def get(self,jid):
        row=self.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        return dict(row,plan=json.loads(row['plan'])) if row else None
    def jobs(self): return [dict(r) for r in self.db.execute('SELECT id,owner,label,state,created FROM jobs ORDER BY created DESC LIMIT 200')]
    def claim(self,jid,owner):
        with self.db:
            return self.db.execute("UPDATE jobs SET state='running' WHERE id=? AND owner=? AND state='draft' AND created>? AND NOT EXISTS(SELECT 1 FROM jobs WHERE state='running')",(jid,owner,time.time()-900)).rowcount==1
    def set_job(self,jid,state):
        with self.db: self.db.execute('UPDATE jobs SET state=? WHERE id=?',(state,jid))
    def set_item(self,jid,i,state,result):
        with self.db: self.db.execute('UPDATE items SET state=?,result=? WHERE job=? AND idx=?',(state,json.dumps(result),jid,i))
    def results(self,jid): return [dict(r,result=json.loads(r['result'])) for r in self.db.execute('SELECT * FROM items WHERE job=? ORDER BY idx',(jid,))]
    def save_backup(self,data):
        bid=uuid.uuid4().hex[:12]
        with self.db: self.db.execute('INSERT INTO backups VALUES(?,?,?)',(bid,time.time(),json.dumps(data)))
        return bid
    def backups(self): return [dict(r) for r in self.db.execute('SELECT id,created FROM backups ORDER BY created DESC LIMIT 200')]
    def backup(self,bid):
        r=self.db.execute('SELECT data FROM backups WHERE id=?',(bid,)).fetchone(); return json.loads(r[0]) if r else None
    def kv_get(self,key,default=None):
        r=self.db.execute('SELECT value FROM kv WHERE key=?',(key,)).fetchone(); return json.loads(r[0]) if r else default
    def kv_set(self,key,val):
        with self.db: self.db.execute('INSERT OR REPLACE INTO kv VALUES(?,?)',(key,json.dumps(val)))

class Engine:
    def __init__(self,cf,store): self.cf=cf; self.store=store; self.stop=set()
    async def one(self,item):
        z,r,p,a=item['zone_id'],item['record_id'],item['patch'],item['action']
        if a=='create':
            # Never blindly retry a create, even on an ambiguous response.
            rows=await self.cf.records(z)
            if item.get('missing_only') and any(x.get('name')==p['name'] and x.get('type')==p['type'] for x in rows): return 'conflict',{'error':'رکورد پس از پیش‌نمایش ایجاد شده است.'}
            if any(x.get('name')==p['name'] and x.get('type')==p['type'] and x.get('content')==p.get('content') and x.get('data')==p.get('data') for x in rows): return 'conflict',{'error':'رکورد مشابه موجود است.'}
            after=await self.cf.create(z,p)
            if not after.get('id'): raise CFError('شناسه رکورد جدید دریافت نشد.')
            verified=await self.cf.get(z,after['id'])
            if not changed_value(verified,p): return 'uncertain',{'observed':snapshot(verified),'error':'مقدار نهایی با درخواست متفاوت است.'}
            return 'ok',{'after':snapshot(verified)}
        current=await self.cf.get(z,r)
        if not matches(current,item['before']): return 'conflict',{'error':'رکورد از زمان پیش‌نمایش تغییر کرده است.'}
        if a=='delete':
            result=await self.cf.delete(z,r)
            if result.get('id')!=r: raise CFError('حذف تایید نشد.')
            return 'ok',{}
        if changed_value(current,p): return 'unchanged',{'after':snapshot(current)}
        try: await self.cf.patch(z,r,p)
        except CFError:
            # Ambiguous write: inspect, but do not assume attribution or retry.
            try: now=await self.cf.get(z,r)
            except CFError: now={}
            return 'uncertain',{'error':'نتیجه ارسال نامشخص؛ بررسی دستی لازم است.','observed':snapshot(now)}
        after=await self.cf.get(z,r)
        if not changed_value(after,p): return 'uncertain',{'error':'مقدار نهایی با درخواست یکسان نیست.','observed':snapshot(after)}
        return 'ok',{'after':snapshot(after)}
    async def run(self,jid,progress=None):
        job=self.store.get(jid); plan=job['plan']
        if job['state']!='running': raise Conflict('job not claimed')
        for i,item in enumerate(plan):
            if jid in self.stop: break
            self.store.set_item(jid,i,'running',{})
            try: state,res=await self.one(item)
            except CFError as e: state,res='uncertain',{'error':str(e)}
            except Exception: state,res='uncertain',{'error':'خطای داخلی؛ بررسی دستی لازم است.'}
            self.store.set_item(jid,i,state,res)
            if progress: await progress(i+1,len(plan))
        rows=self.store.results(jid)
        self.store.set_job(jid,'cancelled' if jid in self.stop else ('completed' if all(r['state'] in ('ok','unchanged') for r in rows) else 'partial'))
        self.stop.discard(jid)
    async def rollback_plan(self,jid):
        job=self.store.get(jid); out=[]; skipped=0
        for row in self.store.results(jid):
            item=job['plan'][row['idx']]
            if row['state']!='ok' or item['action']!='patch' or set(item['patch'])!={'content'} or item['before'].get('type') not in ('A','AAAA'): continue
            try: current=await self.cf.get(item['zone_id'],item['record_id'])
            except CFError: skipped+=1; continue
            if not matches(current,row['result']['after']): skipped+=1; continue
            out.append(operation_item(dict(current,zone_id=item['zone_id'],zone_name=item['zone_name']),{'content':item['before']['content']}))
        return out,skipped
