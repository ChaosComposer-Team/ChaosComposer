"""Paced concurrency test. Each game runs until every game is active, so all overlap.
usage: paced_test.py <out_dir> <games> [local]"""
import sys, os, json, time, threading, random, csv
sys.dont_write_bytecode=True; sys.path.insert(0, os.getcwd())
from datetime import datetime, timezone
from uuid import uuid4
import load_test as L
OUT,N=sys.argv[1],int(sys.argv[2]); LOCAL=len(sys.argv)>3
AGAIN='/play-again'
URL='https://func-groupt-chaoscomposer-dev-cke4ctd3aefgfjgq.germanywestcentral-01.azurewebsites.net'
PROMPT_GAP=60/85 if not LOCAL else .05      # 85 prompt checks a minute, under the AI limit of 100
LEAD=12 if not LOCAL else 1; PLATEAU=80 if not LOCAL else 6; TAIL=30 if not LOCAL else 2
MAX_REQ=50*N+300; control=[]
random.seed(N)
ramp=N*3*PROMPT_GAP; P0=LEAD+ramp+(10 if not LOCAL else 1); P1=P0+PLATEAU
rows=[]; lock=threading.Lock(); stop=threading.Event(); why=[]; games=[]
T0=time.perf_counter(); WALL=time.time()
now=lambda: time.perf_counter()-T0
iso=lambda t: datetime.fromtimestamp(WALL+t,timezone.utc).isoformat()
if LOCAL:
    rr,cr=L.InMemoryRoomRepository(),L.InMemoryChainRepository(); inner=L.InProcessFunctionTransport(rr,cr)
    class LT:
        def request(s,m,p,**k): return (200,{}) if p.endswith(('/end',AGAIN)) else inner.request(m,p,**k)
    make=LT
else:
    import http.client, socket
    class KeepAlive:
        """One reused connection per game; a new one after 30 idle seconds or an error."""
        def __init__(s): s.c=None; s.used=0
        def request(s,m,p,headers=None,json_body=None):
            if s.c is None or time.time()-s.used>30:
                if s.c: s.c.close()
                s.c=http.client.HTTPSConnection(URL[8:],timeout=30)
            h={'Accept':'application/json',**(headers or {})}; d=None
            if json_body is not None: d=json.dumps(json_body).encode(); h['Content-Type']='application/json'
            try: s.c.request(m,p,d,h); q=s.c.getresponse(); raw=q.read()
            except Exception:
                s.c.close(); s.c=None; raise
            s.used=time.time()
            try: b=json.loads(raw) if raw else None
            except ValueError: b={'detail':'not json'}
            return q.status,b
    make=KeepAlive
def abort(r):
    if not stop.is_set(): why.append(r); stop.set(); print('ABORT',r,round(now()),flush=True)
class Game:
    def __init__(s,i): s.i=i; s.t=make(); s.players=[]; s.code=None; s.start=s.finish=None; s.rounds=0; s.ok=False; s.ended=s.reset=None; s.late=0
    def one(s,op,m,p,tok=None,body=None,ok=(200,),attempt=1):
        t=now()
        try: st,b=s.t.request(m,p,headers={'X-Player-Token':tok} if tok else None,json_body=body)
        except Exception as e: st,b=0,{'detail':type(e).__name__}
        ms=(now()-t)*1000; good=st in ok
        err='' if good else str((b or {}).get('error') or (b or {}).get('code') or (b or {}).get('detail'))[:80]
        with lock:
            rows.append((s.i,op,round(t,3),round(ms,1),st,int(good),attempt,err))
            last=rows[-200:]
            if len(rows)>MAX_REQ: over=True
            else: over=False
        if over: abort('request budget')
        if len(last)==200 and sum(1-r[5] for r in last)>20: abort('over 10% of the last 200 requests failed')
        return good,st,b
    def call(s,*a,**k):
        for n in range(1,5):
            good,st,b=s.one(*a,attempt=n,**k)
            if good: return b
            if st not in (0,429,500,502,503,504,409): break
            if stop.wait(2**n*.5+random.random()): break
        raise RuntimeError(f'{a[0]} {st}')
    def until(s,t):
        d=t-now()
        if d>0 and stop.wait(d): raise RuntimeError('stopped')
        if d<-2: s.late+=1
    def run(s):
        try: s.play()
        except Exception as e: s.err=str(e)[:120]
        if s.start is not None and s.finish is None: s.finish=now()
        if s.code and s.start is not None: 
            for n in range(1,6):
                s.ended=s.one('end','POST',f'/api/sessions/{s.code}/end',s.players[0][1],{},attempt=n)[1]
                if s.ended in (200,409): break
                time.sleep(3*n)
    def play(s):
        start=LEAD+s.i*3*PROMPT_GAP
        s.until(max(0,start-6 if not LOCAL else 0))
        b=s.call('create','POST','/api/sessions',body={'player_name':f'LoadHost{s.i}','max_players':3},ok=(201,))
        s.code=b['session_code']; s.players=[(b['player_id'],b['player_token'])]; base=f'/api/sessions/{s.code}'
        for k in (2,3):
            b=s.call('join','POST',base+'/players',body={'player_name':f'Load{s.i}P{k}'},ok=(201,)); s.players.append((b['player_id'],b['player_token']))
        for _,t in s.players: st=s.call('ready','PUT',base+'/players/me/ready',t,{'is_ready':True})
        s.until(start)
        st=s.call('start','POST',base+'/start',s.players[0][1],{'expected_state_version':st['state_version'],'relay_circles':1,'game_mode':'player_created'}); s.start=now()
        for k,(_,t) in enumerate(s.players):
            s.until(start+k*PROMPT_GAP+.3)
            st=s.call('prompt','POST',base+'/prompts',t,{'prompt':f'A cheerful robot parade, take {s.i}-{k}'})
        F=P1+2+random.random()*TAIL if not LOCAL else P1+random.random()*TAIL
        r0=now(); step=(F-r0)/3; polls=[P0+random.random()*17 if not LOCAL else P0+random.random()*2 for _ in s.players]
        for r in range(1,4):
            a=r0+(r-1)*step; z=r0+r*step
            for _ in range(20):
                if st.get('status')=='composing' and st.get('current_round')==r: break
                time.sleep(.5); st=s.call('get_room','GET',base,s.players[0][1])
            ev=[]
            order=random.sample(range(3),3)
            for j,k in enumerate(order):
                ev+= [(now()+random.random()*min(3,step*.1),'a',k),(z if j==2 else a+step*random.uniform(.55,.93),'s',k)]
            ch={}
            for k in range(3):
                while polls[k]<min(z,P1): 
                    if polls[k]>=a: ev.append((polls[k],'p',k))
                    polls[k]+=random.uniform(15,20) if not LOCAL else 2
            for t,kind,k in sorted(ev):
                s.until(t); pid,tok=s.players[k]
                if kind=='p': s.call('get_room','GET',base,tok)
                elif kind=='a': ch[k]=s.call('assignment','GET',base+'/assignment',tok)['assignment']['chain_id']
                else: st=s.call('submit','POST',base+'/submissions',tok,{'chain_id':ch[k],'expected_round':r,'submission_id':f'{s.code}-r{r}-{pid}-{uuid4().hex[:8]}','pattern':L._sample_pattern(110+r)})
            s.rounds=r
        s.finish=now(); s.ok=st.get('status')=='listening'
def probe():
    while True:
        t=now()
        for h in ('github.com','www.microsoft.com'):
            a=time.perf_counter()
            try: socket.create_connection((h,443),10).close(); e=''
            except Exception as x: e=type(x).__name__
            control.append((round(t,1),h,round((time.perf_counter()-a)*1000),e))
        time.sleep(5)
def main():
    global games
    if not LOCAL: threading.Thread(target=probe,daemon=True).start()
    games=[Game(i) for i in range(N)]
    ts=[threading.Thread(target=g.run,daemon=True) for g in games]
    for t in ts: t.start()
    print(f'{N} games start {iso(0)} full load planned {P0:.0f}-{P1:.0f}s',flush=True)
    while any(t.is_alive() for t in ts):
        time.sleep(1 if LOCAL else 20)
        with lock: n=len(rows); bad=sum(1-r[5] for r in rows)
        act=sum(1 for g in games if g.start is not None and g.finish is None)
        print(f't={now():.0f} active={act} requests={n} failed={bad}',flush=True)
    if not LOCAL: json.dump([(g.code,g.players) for g in games],open(os.environ['CODES']+'.keys','w'))
    # finished rooms are kept 72 h; back in the lobby the app deletes them after 30 idle minutes
    def reset(g):
        if g.code and g.players: g.reset=g.one('cleanup','POST',f'/api/sessions/{g.code}{AGAIN}',g.players[0][1],{})[1]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex: list(ex.map(reset,games))
    os.makedirs(OUT,exist_ok=True)
    with open(f'{OUT}/requests_{N}.csv','w',newline='') as f:
        w=csv.writer(f); w.writerow('game,operation,start_s,latency_ms,status,ok,attempt,error'.split(',')); w.writerows(sorted(rows,key=lambda r:r[2]))
    json.dump(control,open(f'{OUT}/control_{N}.json','w'))
    json.dump({'games':N,'t0':iso(0),'full_load':[iso(P0),iso(P1)],'P0':P0,'P1':P1,'aborted':why,'per_game':[{'game':g.i,'start_s':g.start,'finish_s':g.finish,'rounds':g.rounds,'completed':g.ok,'end':g.ended,'reset':g.reset,'late_steps':g.late,'error':getattr(g,'err',None)} for g in games]},open(f'{OUT}/games_{N}.json','w'),indent=1)
    json.dump([g.code for g in games],open(os.environ['CODES'],'w'))
    pl=[r for r in rows if P0<=r[2]<P1 and r[1] not in('end','cleanup')]
    act=[sum(1 for g in games if g.start is not None and g.start<=t<(g.finish or 0)) for t in range(int(P0)+1,int(P1))]
    print('completed',sum(g.ok for g in games),'of',N,'| active in full load min/max',min(act),max(act),'| requests',len(rows),'failed',sum(1-r[5] for r in rows))
    print('full load rps',round(len(pl)/(P1-P0),1),'p95',round(L.compute_percentile([r[3] for r in pl],95)),'late steps',sum(g.late for g in games),'ended',{x:[g.ended for g in games].count(x) for x in {g.ended for g in games}},'reset',{x:[g.reset for g in games].count(x) for x in {g.reset for g in games}})
    from collections import Counter; print(Counter((r[1],r[4],r[7]) for r in rows if not r[5]).most_common(8)); print({getattr(g,'err',None) for g in games}); print('control probes',len(control),'failed',[c for c in control if c[3]][:6])
if LOCAL:
    with L.offline_prompt_check(): main()
else: main()
