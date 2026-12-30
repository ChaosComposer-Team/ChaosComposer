import sys,json,time,subprocess; sys.dont_write_bytecode=True; sys.path.insert(0,'infra/monitoring'); import check_monitoring as c
E=sys.argv[1]
tok=c.az("account","get-access-token","--resource",c.API,"--query","accessToken","-o","tsv")
app=json.loads(c.az("resource","list","-g","rg-groupt-chaoscomposer-dev","--resource-type","microsoft.insights/components","-o","json"))[0]["id"]
q=lambda s:c.run_query(tok,app,s,'P1D')
H="isnotempty(tostring(customDimensions.HttpMethod))"; RU="extend ru=todouble(extract(@\"'x-ms-request-charge': '([0-9.]+)'\",1,message))"
out={}
for n in (100,250):
    g=json.load(open(f'{E}/games_{n}.json')); a,b=[f'datetime({x})' for x in g['full_load']]; t0=f"datetime({g['t0']})"
    want=sum(1 for _ in open(f'{E}/requests_{n}.csv'))-1; end=f"{t0}+{int(max(p['finish_s'] for p in g['per_game'])+40)}s"
    for _ in range(14):
        got=q(f"requests|where timestamp between({t0}..({end})) and {H}|count")[0]['Count']
        if got>=want*.998: break
        time.sleep(20)
    r={'client_requests':want,'azure_requests':got}
    for k,w in (('whole',f"timestamp between({t0}..({end}))"),('full',f"timestamp between({a}..{b})")):
        r[k]=q(f"requests|where {w} and {H}|summarize n=count(),e4=countif(toint(resultCode) between(400..499)),e5=countif(toint(resultCode)>=500),avg_ms=avg(duration),p50=percentile(duration,50),p95=percentile(duration,95),p99=percentile(duration,99),instances=dcount(cloud_RoleInstance,4),billed_s=sum(max_of(duration,1000.0))/1000")[0]
        r[k].update(q(f"traces|where {w} and message startswith 'Response status:' and message has 'x-ms-request-charge'|{RU}|summarize db_ops=sum(itemCount),RU=sum(ru*itemCount),db429=countif(message startswith 'Response status: 429')")[0])
        r[k].update(q(f"traces|where {w} and message startswith 'Response status:' and message has 'x-ms-request-charge'|{RU}|summarize s=sum(ru*itemCount) by bin(timestamp,1s)|summarize peakRU=max(s),p95RU=percentile(s,95)")[0])
        r[k].update(q(f"requests|where {w} and {H}|summarize s=count() by bin(timestamp,1s)|summarize peak_rps=max(s)")[0])
    r['ai']=q(f"traces|where timestamp between({t0}..({end}+5m)) and message startswith 'ai_request '|summarize n=count(),i=sum(toint(extract('prompt_tokens=([0-9]+)',1,message))),o=sum(toint(extract('completion_tokens=([0-9]+)',1,message))) by f=tostring(extract('feature=([a-z_]+)',1,message))")
    r['ai429']=q(f"traces|where timestamp between({t0}..({end})) and message startswith 'ai_rate_limit '|count")
    r['timer']=q(f"requests|where timestamp between({t0}..({end})) and not({H})|summarize n=count(),p95=percentile(duration,95),bad=countif(success==false),billed_s=sum(max_of(duration,1000.0))/1000 by name")
    r['new_instances']=q(f"requests|where timestamp>{t0}-20m and {H}|summarize born=min(timestamp) by inst=cloud_RoleInstance|where born between({t0}..({end}))|count")
    r['series']=q(f"requests|where timestamp between({t0}..({end})) and {H}|summarize n=count(),inst=dcount(cloud_RoleInstance,4),rooms=dcount(toupper(extract('/sessions/([A-Za-z0-9]{{4}})',1,url)),4),p95=percentile(duration,95) by s=toint((timestamp-{t0})/20s)*20|order by s asc")
    r['rooms_full_load']=q(f"requests|where timestamp between({a}..{b}) and {H}|summarize rooms=dcount(toupper(extract('/sessions/([A-Za-z0-9]{{4}})',1,url)),4) by bin(timestamp,20s)")
    r['by_op']=q(f"requests|where timestamp between({a}..{b}) and {H}|summarize n=count(),p95=round(percentile(duration,95)) by name")
    r['exceptions']=q(f"exceptions|where timestamp between({t0}..({end}))|summarize count() by type")
    out[n]=r; print(n,json.dumps({k:v for k,v in r.items() if k!='series'}),flush=True); print([(x['s'],x['n'],x['inst'],x['rooms']) for x in r['series']])
json.dump(out,open(f'{E}/azure_logs.json','w'),indent=1)
