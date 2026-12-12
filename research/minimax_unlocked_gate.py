"""Independent MiniMax subscription replication of the frozen native gate experiment."""
import contextlib
import inspect
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import unlocked_gate as original
from shared_slot import BASE, read, write

OUT=BASE/"minimax-unlocked-gate"
MODEL="MiniMax-M3.1-Flash"
END,CAP=original.END,original.CAP
ARMS,MAPS=original.ARMS,original.MAPS
ENDPOINT="https://api.minimax.cn/v1/chat/completions"
METER="https://www.minimaxi.com/v1/token_plan/remains"
SLOTS=4

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None

def allowance(key):
    if not key.startswith("sk-cp"):raise RuntimeError("A subscription-scoped key is required")
    request=urllib.request.Request(METER,headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
    with urllib.request.build_opener(NoRedirect).open(request,timeout=15) as response:
        data=json.load(response)
    assert data["base_resp"]["status_code"]==0
    meter=next(item for item in data["model_remains"] if item["model_name"]=="general")
    return {k:meter[k] for k in ("current_interval_remaining_percent","current_weekly_remaining_percent","end_time","weekly_end_time")}

@contextlib.contextmanager
def service_slot():
    # Account-wide cap shared by both concurrently running cold and mature studies.
    import msvcrt
    folder=Path(os.environ["MINIMAX_GATE_SLOT_ROOT"])
    folder.mkdir(parents=True,exist_ok=True)
    deadline=time.monotonic()+240
    while time.monotonic()<deadline:
        for slot in range(SLOTS):
            f=(folder/f"slot-{slot}.lock").open("a+b")
            if f.tell()==0:f.write(b"0");f.flush()
            f.seek(0)
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:f.close();continue
            try:yield slot
            finally:
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1);f.close()
            return
        time.sleep(.12)
    raise TimeoutError("subscription inference slots busy")

class SubscriptionProvider:
    def __init__(self,config,ledger):
        self.path=Path(ledger).with_name("model-calls.jsonl")
        self.key=os.environ["MINIMAX_CODING_API_KEY"]
        if not self.key.startswith("sk-cp"):raise ValueError("Expected a subscription-scoped credential")
        self.lock=threading.Lock();self.disabled=False;self.count=0;self.next_check=0.;self.meter=None

    def __call__(self,messages):
        request=json.loads(messages[-1]["content"])
        payload=dict(model=MODEL,messages=messages,max_tokens=8192,temperature=1,reasoning_effort="low",
                     response_format={"type":"json_object"})
        with self.lock:
            self.count+=1;counter=self.count
        row=dict(call=counter,request_id=request["request_id"],role=request["role"],observation_tick=request["observation_tick"],
                 requested_model=MODEL,provider_route="minimax-official-subscription",request=payload,started=time.monotonic())
        try:
            with service_slot() as slot:
                with self.lock:
                    if time.monotonic()>=self.next_check:
                        self.meter=allowance(self.key);self.next_check=time.monotonic()+90
                    meter=self.meter.copy()
                row["meter"]=meter
                if min(meter["current_interval_remaining_percent"],meter["current_weekly_remaining_percent"])<10:
                    raise RuntimeError("subscription allowance below registered guard")
                row.update(slot=slot,wire_started=time.monotonic())
                req=urllib.request.Request(ENDPOINT,data=json.dumps(payload,ensure_ascii=False).encode(),
                    headers={"Authorization":"Bearer "+self.key,"Content-Type":"application/json","User-Agent":"SuperAgent-OpenRA/1.0"})
                with urllib.request.build_opener(NoRedirect).open(req,timeout=110) as response:
                    obj=json.load(response);row["http_status"]=response.status
            status=(obj.get("base_resp") or {}).get("status_code")
            row["service_status_code"]=status
            row["reply"]={k:obj[k] for k in ("id","model","usage","base_resp") if k in obj}
            choices=obj.get("choices") or []
            if status not in (0,None) or not choices:raise ValueError("MiniMax service error "+str(status))
            choice=choices[0];content=choice["message"]["content"].strip()
            if "</think>" in content:content=content.rsplit("</think>",1)[1].strip()
            if content.startswith("```") and content.endswith("```"):content=content.split("\n",1)[1][:-3].strip()
            row["reply"]["choices"]=[dict(finish_reason=choice["finish_reason"],message=dict(role="assistant",content=content))]
            if choice["finish_reason"]!="stop":raise ValueError("incomplete generation")
            plan=json.loads(content)
            if not isinstance(plan,dict):raise ValueError("expected JSON object")
            return plan
        except urllib.error.HTTPError as e:
            row["http_status"]=e.code;row["error"]="HTTP "+str(e.code)
            if e.code in (401,402,403):self.disabled=True
            raise RuntimeError(row["error"]) from None
        except Exception as e:
            row["error"]=type(e).__name__+": "+str(e)[:160]
            raise
        finally:
            row["finished"]=time.monotonic()
            with self.lock,self.path.open("a",encoding="utf8") as f:f.write(json.dumps(row,ensure_ascii=False)+"\n")

    def usage_snapshot(self):
        with self.lock:return dict(model=MODEL,calls=self.count,disabled=self.disabled,conservative_cost_cny=None)
    def close(self):pass

def child():
    source=inspect.getsource(original.child)
    marker="    sys.argv.pop(1)"
    assert source.count(marker)==1
    source=source.replace(marker,'    ns["MatchProvider"]=SubscriptionProvider\n'+marker)
    ns=dict(original.child.__globals__,SubscriptionProvider=SubscriptionProvider)
    exec(compile(source,__file__,"exec"),ns)
    return ns["child"]()

def run_one(seed,arm,mapname,port,*,cold=False,horizon=END,cap=CAP):
    if arm not in ARMS:raise ValueError(arm)
    root=Path(os.environ["OPENRA_MINIMAX_UNLOCKED_RUNS"]).resolve();root.mkdir(parents=True,exist_ok=True)
    name=f"{seed}-{arm}";dest=root/name
    if dest.exists():raise FileExistsError(name)
    cmd=[sys.executable,"-B",str(Path(__file__).resolve()),"child","--mode","deepseek","--architecture","multi",
         "--execution","v9","--task-code","--scripts","on","--wake","program","--authority","macro",
         "--workers","3","--max-requests",str(cap),"--opponent","rush","--map",mapname,"--seed",str(seed),
         "--port",str(port),"--max-seconds",str(horizon//25+180),"--out",str(dest)]
    env=dict(os.environ,RA_STUDY_MODEL=MODEL,ONLINE_GATE_ARM=arm,OPENRA_UNLOCKED_RUNS=str(root),
             OPENRA_UNLOCKED_PILOT="0",OPENRA_UNLOCKED_COLD=str(int(cold)),OPENRA_UNLOCKED_END=str(horizon))
    with (root/(name+".log")).open("a") as log:
        proc=subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
    return dict(id=name,code=proc.returncode,report=(dest/"report.json").is_file())

def register():
    OUT.mkdir(exist_ok=True)
    if (OUT/"registration.json").exists():raise FileExistsError("Existing registration")
    base=read(original.OUT/"registration.json");rng=random.Random(938444);orders={}
    for m in MAPS:
        orders[m]=[list(ARMS),list(reversed(ARMS))]*6;rng.shuffle(orders[m])
    cases=[dict(seed=938401+i,map=MAPS[i%2],order=orders[MAPS[i%2]][i//2]) for i in range(24)]
    write(OUT/"registration.json",dict(utc=original.utc(),suite="minimax-unlocked-gate",cases=cases,arms=ARMS,
        cap=CAP,workers=3,end=END,grace=base["grace"],model=MODEL,wire_model=MODEL,temperature=1,limit_tokens=8192,
        baseline_registration=original.digest(original.OUT/"registration.json"),primary=base["primary"],secondary=base["secondary"],
        design="Independent 24 paired seeds (12 per geometry), same fixture and original V9 gate/refresh logic as unlocked-gate. Same resident-only warm-up, real economic unlock, open at unlock+750 ticks with initial-job exemption, no model admissions until unlock+125. Shared cap 48 per arm, persistent native simulation until original win/loss or tick 75000. Subscription replication is analyzed independently from the GLM cohort. The two arms use independent true online replies. Four concurrent actual HTTP inferences account-wide across this and any registered natural replication; per-board three role workers can queue for those slots. Four simultaneous mature games initially, independently scheduled pairs and preserving registered within-map balanced order. Queue delay is part of online deployment. MiniMax official China endpoint, M3.1 Flash, temp=1, low reasoning, same 8192 output limit; subscription-scoped credential only, no fallback route. Recheck reported remaining general usage within 90s before inference; below 10% of either window stop new inference. All service failures/timeouts/unknown or missing costs retained, prior real training-free pilot fixtures validated twice. Same paired rank, monitoring, terminal and unknown rules; no realized GLM game replaced and no model pooling.",
        primary_parent_suite="unlocked-gate",fixtures=base["fixtures"],pilot_file="../unlocked-gate/pilots.json",
        runner_sha256=original.digest(Path(__file__)),base_runner_sha256=original.digest(Path(original.__file__)),
        quota_at_registration=allowance(os.environ["MINIMAX_CODING_API_KEY"]),cost_policy="Subscription credential required. No pay-as-you-go or credit purchases; report business codes; missing per-call billed amount stays unknown."))

def run():
    reg=read(OUT/"registration.json")
    with ThreadPoolExecutor(4) as pool:
        fs=[]
        for i,(c,a) in enumerate((c,a) for c in reg["cases"] for a in c["order"]):
            fs.append(pool.submit(run_one,c["seed"],a,c["map"],45020+i));time.sleep(.7)
        for f in fs:print(f.result(),flush=True)

if __name__=="__main__":
    if sys.argv[1]=="child":sys.exit(child())
    globals()[sys.argv[1]]()
