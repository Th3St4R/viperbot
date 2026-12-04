import asyncio, copy, json, time
import httpx, pytest
from app.core import *
from app.bot import Bot

def run(c): return asyncio.run(c)
def sample(i='r1',addr='192.0.2.1'):
    return dict(id=i,zone_id='z',zone_name='example.com',name=i+'.example.com',type='A',content=addr,ttl=1,proxied=True,comment='keep',tags=['x:y'],modified_on='old')
class Fake:
    def __init__(self): self.r={x['id']:x for x in (sample(),sample('r2'))}; self.patches=[]; self.fail=set()
    async def get(self,z,r): return copy.deepcopy(self.r[r])
    async def patch(self,z,r,p):
        self.patches.append((r,p)); self.r[r].update(p,modified_on='new')
        if r in self.fail: raise CFError('ambiguous')
        return copy.deepcopy(self.r[r])
    async def records(self,z): return list(self.r.values())
    async def create(self,z,p): self.r['new']={**p,'id':'new'}; return self.r['new']
    async def delete(self,z,r): del self.r[r]; return {'id':r}

@pytest.mark.parametrize('value,typ,want',[('192.0.2.1','A','192.0.2.1'),('2001:0db8::1','AAAA','2001:db8::1')])
def test_ip(value,typ,want): assert ip(value,typ)==want
@pytest.mark.parametrize('value,typ',[('999.0.0.1','A'),('::1','A'),('192.0.2.1','AAAA')])
def test_ip_bad(value,typ):
    with pytest.raises(ValueError): ip(value,typ)
def test_hostname():
    assert hostname('@','example.com')=='example.com'
    assert hostname('*.a','example.com')=='*.a.example.com'
    with pytest.raises(ValueError): hostname('bad name','example.com')

def test_claim_and_rollback(tmp_path):
    s=Store(tmp_path/'a.db'); f=Fake(); e=Engine(f,s)
    j=s.create_job(1,'ip',[operation_item(sample(),{'content':'198.51.100.2'})]); assert not s.claim(j,2); assert s.claim(j,1); assert not s.claim(j,1)
    run(e.run(j)); assert s.get(j)['state']=='completed'; assert f.patches==[('r1',{'content':'198.51.100.2'})]; assert f.r['r1']['comment']=='keep'; assert f.r['r1']['proxied']
    plan,skipped=run(e.rollback_plan(j)); assert skipped==0 and plan[0]['patch']=={'content':'192.0.2.1'}
    f.r['r1']['comment']='external'; assert run(e.rollback_plan(j))==([],1)

def test_conflict_partial_ambiguous(tmp_path):
    s=Store(tmp_path/'a.db'); f=Fake(); e=Engine(f,s); f.r['r1']['comment']='external'; f.fail.add('r2')
    j=s.create_job(1,'ip',[operation_item(sample(x),{'content':'198.51.100.2'}) for x in ('r1','r2')]); assert s.claim(j,1); run(e.run(j))
    assert [r['state'] for r in s.results(j)]==['conflict','uncertain']; assert s.get(j)['state']=='partial'; assert len(f.patches)==1

def test_restart(tmp_path):
    p=tmp_path/'a.db'; s=Store(p); j=s.create_job(1,'ip',[operation_item(sample(),{'content':'198.51.100.2'})]); assert s.claim(j,1); s.set_item(j,0,'running',{}); s.db.close()
    s=Store(p); assert s.get(j)['state']=='interrupted'; assert s.results(j)[0]['state']=='uncertain'; assert not s.claim(j,1)

def test_create_delete(tmp_path):
    s=Store(tmp_path/'a.db'); f=Fake(); e=Engine(f,s); z={'id':'z','name':'example.com'}; p={'name':'new.example.com','type':'A','content':'192.0.2.4','ttl':1}
    assert run(e.one(create_item(z,p)))[0]=='ok'; assert run(e.one(create_item(z,p)))[0]=='conflict'; assert run(e.one(operation_item(sample(),action='delete')))[0]=='ok'

def test_api_pages_patch():
    seen=[]
    def handler(req):
        seen.append(req); page=int(req.url.params.get('page','1'))
        if req.method=='PATCH': return httpx.Response(200,json={'success':True,'result':{'id':'r'}})
        return httpx.Response(200,json={'success':True,'result':[{'id':str(page)}],'result_info':{'total_pages':2}})
    async def go():
        c=Cloudflare('fake',httpx.MockTransport(handler)); assert len(await c.zones())==2; await c.patch('z','r',{'content':'192.0.2.1'}); await c.http.aclose()
    run(go()); assert seen[-1].method=='PATCH' and json.loads(seen[-1].content)=={'content':'192.0.2.1'}

def test_api_envelope():
    async def go():
        c=Cloudflare('fake',httpx.MockTransport(lambda r:httpx.Response(200,json={'success':False,'errors':[{'code':1000,'message':'secret'}]})))
        with pytest.raises(CFError,match='1000') as e: await c.zones()
        assert 'secret' not in str(e.value); await c.http.aclose()
    run(go())

class TG:
    def __init__(self): self.calls=[]
    async def call(self,m,**kw): self.calls.append((m,kw)); return {'message_id':7}

def test_access_and_menu(tmp_path):
    tg=TG(); b=Bot(tg,Fake(),Store(tmp_path/'a.db'),[1]);
    def upd(u,kind='private'): return {'message':{'from':{'id':u},'chat':{'id':u,'type':kind},'text':'/start'}}
    run(b.handle(upd(2))); run(b.handle(upd(1,'group'))); assert not tg.calls
    run(b.handle(upd(1))); assert '<b>VIPER CLOUD</b>' in tg.calls[-1][1]['text']; keyboard=tg.calls[-1][1]['reply_markup']['inline_keyboard']; assert any('IP' in x['text'] for row in keyboard for x in row); assert all(len(x['callback_data'].encode())<=64 for row in keyboard for x in row)
    run(b.handle({'callback_query':{'id':'a','from':{'id':1},'message':{'chat':{'id':1,'type':'private'},'message_id':7},'data':'invalid'}})); assert 'منقضی' in tg.calls[-1][1]['text']

def test_backup(tmp_path):
    s=Store(tmp_path/'a.db'); data={'records':[sample()]}; bid=s.save_backup(data); assert s.backup(bid)==data


def test_category_navigation(tmp_path):
    tg=TG(); b=Bot(tg,Fake(),Store(tmp_path/'navigation.db'),[1])
    async def go():
        await b.home(1)
        def buttons():
            return {x['text']:x['callback_data'] for row in tg.calls[-1][1]['reply_markup']['inline_keyboard'] for x in row}
        async def click(label):
            await b.handle({'callback_query':{'id':'click','from':{'id':1},'message':{'chat':{'id':1,'type':'private'},'message_id':7},'data':buttons()[label]}})
        assert set(buttons())=={'🌐 دامنه‌ها و DNS','⚡ مدیریت IP سرورها','🛠 عملیات گروهی','📁 گزارش‌ها و پشتیبان','⚙️ تنظیمات'}
        await click('🌐 دامنه‌ها و DNS')
        assert {'🌐 فهرست دامنه‌ها','➕ ساخت رکورد جدید','🔍 جست‌وجوی سراسری'}<=set(buttons())
        await click('⌂ منوی اصلی')
        await click('⚡ مدیریت IP سرورها')
        assert {'⚡ جایگزینی IP قدیمی','☑️ انتخاب دستی رکوردها','📋 فهرست IPهای سرورها'}<=set(buttons())
        await click('⌂ منوی اصلی')
        await click('🛠 عملیات گروهی')
        assert '🗑 حذف گروهی رکوردها' in buttons()
        await click('🛡 مدیریت پروکسی')
        assert {'🟠 فعال‌سازی پروکسی','⚪ غیرفعال‌سازی پروکسی'}<=set(buttons())
        await click('‹ بازگشت')
        assert '⏱ تغییر TTL' in buttons()
        await click('⌂ منوی اصلی')
        await click('📁 گزارش‌ها و پشتیبان')
        assert {'📊 آمار زیرساخت','📜 تاریخچه عملیات','💾 پشتیبان‌گیری و بازیابی'}<=set(buttons())
        await click('⌂ منوی اصلی')
        assert len(buttons())==5
    run(go())
