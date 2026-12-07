"""Explicit dry-run by default; dedicated domain only, never overwrite DNS."""
import argparse,getpass,ipaddress,json,urllib.parse,urllib.request
from store import domain_name
BASE="https://api.cloudflare.com/client/v4/"
def call(token,path,method="GET",body=None):
    req=urllib.request.Request(BASE+path,method=method,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req,timeout=20) as res: data=json.load(res)
    if not data.get("success"): raise RuntimeError("Cloudflare request failed")
    return data
def records(token,zone,name):
    result=[];page=1
    while True:
        d=call(token,"zones/"+zone+"/dns_records?"+urllib.parse.urlencode({"name":name,"page":page,"per_page":100}))
        result.extend(d["result"])
        if page>=d.get("result_info",{}).get("total_pages",1): return result
        page+=1
def desired(domain,ip):
    mx="mx."+domain
    return [{"type":"A","name":mx,"content":ip,"ttl":300,"proxied":False},{"type":"MX","name":domain,"content":mx,"priority":10,"ttl":300},{"type":"MX","name":"*."+domain,"content":mx,"priority":10,"ttl":300}]
def plan(token,domain,ip):
    zones=call(token,"zones?"+urllib.parse.urlencode({"name":domain}))["result"]
    zone=next((x["id"] for x in zones if x["name"]==domain and x["status"]=="active"),None)
    if not zone: raise RuntimeError("Dedicated active zone not found")
    pending=[]
    for want in desired(domain,ip):
        existing=records(token,zone,want["name"])
        relevant=[x for x in existing if x["type"] in (("A","AAAA","CNAME") if want["type"]=="A" else ("MX","CNAME"))]
        if relevant:
            def same(x): return all(x.get(k)==v for k,v in want.items() if k not in ("ttl",))
            if len(relevant)!=1 or not same(relevant[0]): raise RuntimeError("Conflicting records at "+want["name"]+"; refusing changes")
        else: pending.append(want)
    return zone,pending
def main():
    p=argparse.ArgumentParser();p.add_argument("domain");p.add_argument("ipv4");p.add_argument("--apply",action="store_true");a=p.parse_args()
    domain=domain_name(a.domain);ip=str(ipaddress.IPv4Address(a.ipv4))
    token=getpass.getpass("Scoped Cloudflare API token: ")
    try:
        zone,items=plan(token,domain,ip)
        print(json.dumps(items,indent=2))
        if a.apply and items and input("Type "+domain+" to create missing DNS records: ")==domain:
            for item in items:
                call(token,"zones/"+zone+"/dns_records","POST",item)
                print("Created",item["type"],item["name"])
    except Exception as err:
        # Never print HTTP response, URL or bearer token.
        print("DNS operation stopped:",str(err) if isinstance(err,RuntimeError) else type(err).__name__)
        raise SystemExit(1) from None
if __name__=="__main__": main()
