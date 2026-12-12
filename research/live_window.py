"""Run two competing consultations in the actual economy of unmodified OpenRA maps."""
import csv
import json
import os
import random
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from field_slot import OUT as FIELD, LIVE, GROUPS, CAPACITY, LiveQwen, ask, values, snapshot, key_for, read, write
from field_transfer import mode
from queue_window import MAPS, build_orders, lines

OUT=FIELD.parent/"live-window"
ARMS=("SharedFirst","CapacityFirst","WindowOrder","WindowLookup")
SERVICE="http://127.0.0.1:{}/v1/chat/completions"
END=2700


def register():
    path=OUT/"registration.json"
    if path.exists():return
    OUT.mkdir(exist_ok=True)
    # Time from the first operating refinery to the next native BUILD.
    tails=[]
    for s in range(919001,919009):
        root=LIVE/"field-slot"/f"{s}-Keep"
        second=build_orders(root/"events.jsonl")[1]
        first=next(r["tick"] for r in lines(root/"legal-observations.jsonl.gz")
                   if any(b["type"]=="proc" for b in r["view"]["buildings"]))
        tails.append(second-first)
    lag=[r["delay_ticks"] for r in read(FIELD.parent/"queue-window"/"registration.json")["receipts"]]
    cases=[dict(seed=924101+i,map=MAPS[i%3],progress=(.05,.65)[(i//3)%2],
                order=[ARMS[(i+j)%4] for j in range(4)]) for i in range(12)]
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),cases=cases,tails=tails,lags=lag,
        protocol="Prospective online study on unmodified native maps. Twelve fresh seeds, 3 maps x 2 first-refinery construction progress gates (5%,65%) x 2 replicates. At the first observed gate both the existing two-recipient economy assessment and the single capacity assessment become eligible. One real local Qwen worker admits one now and the other 750 ticks later, always on the latest actual public economic state. Same prompts, lookup tables, executor and action authority across conditions. SharedFirst and CapacityFirst are fixed orders, WindowOrder runs shared first only when at least half the five historic restrictive service lags would still clear the estimated next BUILD after waiting one more 750-tick slot. Estimated remaining window=current public first-refinery remaining_ticks + median of the eight no-call first-to-second BUILD lags. Strong zero-call WindowLookup binds modal values of both available questions immediately at the first gate, using the frozen historical three-neighbor model (both questions discharged). No primary goal, reference advice or answer is predetermined. After play a fresh greedy local assessor labels each distinct typed first-offer public snapshot once, in random order, with no arm or future outcome. Primary physical endpoint is whether the number of completed refineries at common tick 2700 equals the root capacity recommendation; compare WindowOrder vs SharedFirst by all twelve paired seeds, exact two-sided sign test. Also report stock vectors and shared-field compliance 600 ticks after the gate, calls, actual reply lags and late or failed jobs as acquired; retain every run. Expected benefit normative only for specified advisor target. If labels are constant, the free and capacity-first comparators are necessary to evaluate value of model and state predictor. The second live question sees changed state when it is deferred, so pairwise policy effects combine interpretation and timing. Same service fingerprint and weights, freshly sampled service delays."))


class LiveWindow:
    def __init__(self,out,arm):
        self.arm=arm
        self.reg=read(OUT/"registration.json")
        self.case=next(c for c in self.reg["cases"] if c["seed"]==int(out.name.split("-")[0]))
        port=33219+(self.case["seed"]+ARMS.index(arm))%2
        self.client=LiveQwen(out/"live-window-calls.jsonl",url=SERVICE.format(port),cache_prompt=False)
        self.pool=ThreadPoolExecutor(1)
        self.log=(out/"live-window.jsonl").open("w")
        self.gate=None;self.job=None;self.admitted=0;self.mid=False;self.end=False
        self.train=read(FIELD/"calibration.json")

    def emit(self,**r):
        self.log.write(json.dumps(r)+"\n");self.log.flush()

    def step(self,obs,coordinator):
        t=obs.tick
        snap=snapshot(obs);plan=coordinator.economy.plan
        fields=lambda:{k:plan[k] for k in ("reserve","harvester_target","refinery_target")}
        if self.job is not None and self.job.done():
            try:
                cid,label=self.job.result()
                plan.update(values(self.group,label))
                self.emit(event="apply",tick=t,group=self.group,label=label,fields=fields(),call=cid)
            except Exception as e:self.emit(event="failure",tick=t,error=type(e).__name__)
            self.job=None
        if self.gate is None:
            q=next((v for v in obs.production if v.item=="proc" and v.progress>=self.case["progress"] and not snap["refineries"]),None)
            if q is None:return
            self.gate=t
            slack=q.remaining_ticks+statistics.median(self.reg["tails"])
            wait=sum(750+l<=slack for l in self.reg["lags"])/len(self.reg["lags"])
            shared=self.arm=="SharedFirst" or self.arm=="WindowOrder" and wait>=.5
            self.order=list(GROUPS if shared else reversed(GROUPS))
            self.emit(event="gate",tick=t,snap=snap,remaining=q.remaining_ticks,progress=q.progress,wait=wait,order=self.order,fields=fields())
            if self.arm=="WindowLookup":
                for group in GROUPS:plan.update(values(group,mode(group,snap,self.train,3)))
                self.emit(event="bind",tick=t,fields=fields())
        if t>=self.gate+600 and not self.mid:
            self.emit(event="mid",tick=t,fields=fields());self.mid=True
        if t>=END and not self.end:
            self.emit(event="end",tick=t,snap=snap,fields=fields());self.end=True
        if self.arm!="WindowLookup" and self.admitted<2 and self.job is None and t>=self.gate+750*self.admitted:
            self.group=self.order[self.admitted];self.admitted+=1
            self.emit(event="offer",tick=t,group=self.group,snap=snap)
            self.job=self.pool.submit(ask,self.client,self.group,snap,dict(group=self.group,tick=t))

    def close(self):
        self.pool.shutdown();self.log.close()
        return dict(calls=self.client.count,endpoint=self.end)


def run():
    cases=read(OUT/"registration.json")["cases"]
    jobs=[(c,a) for c in cases for a in c["order"]]
    def one(i,c,a):
        d=LIVE/"live-window"/f"{c['seed']}-{a}"
        d.parent.mkdir(exist_ok=True)
        if (OUT/(d.name+".json")).exists():return
        if not (d/"report.json").exists():
            with (d.parent/(d.name+".log")).open("a") as f:
                subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("live_match.py")),"--mode","scripted",
                    "--architecture","scripted","--execution","v52","--scripts","off","--economic-arm",a,"--seed",str(c["seed"]),
                    "--map",c["map"]+".oramap","--port",str(42210+i),"--max-seconds","118","--out",str(d)],stdout=f,stderr=subprocess.STDOUT)
        ev=list(lines(d/"live-window.jsonl"))
        ends={r["tick"] for r in ev if r["event"] in ("end","gate","mid")}
        assert any(r["event"]=="end" for r in ev)
        native=[]
        for r in lines(d/"legal-observations.jsonl.gz"):
            if r["tick"] in ends:
                v=r["view"]
                native.append(dict(tick=r["tick"],economy=v["economy"],refineries=sum(b["type"]=="proc" for b in v["buildings"]),production=v["production"]))
        calls=list(lines(d/"live-window-calls.jsonl")) if a!="WindowLookup" else []
        write(OUT/(d.name+".json"),dict(seed=c["seed"],arm=a,map=read(d/"report.json")["map"],events=ev,calls=calls,native=native,builds=build_orders(d/"events.jsonl")))
    with ThreadPoolExecutor(12) as pool:
        fs=[]
        for i,(c,a) in enumerate(jobs):
            fs.append(pool.submit(one,i,c,a));time.sleep(.7)
        for f in fs:f.result()


def assess():
    reg=read(OUT/"registration.json")
    jobs={}
    for c in reg["cases"]:
        for a in ARMS:
            ev=read(OUT/f"{c['seed']}-{a}.json")["events"]
            snap=next(r["snap"] for r in ev if r["event"]=="gate")
            for group in GROUPS:jobs[key_for(group,snap)]=(group,snap)
    client=LiveQwen(OUT/"blind-calls.jsonl",url=SERVICE.format(33219),cache_prompt=False)
    keys=sorted(jobs);random.Random(924199).shuffle(keys)
    done={r["context"]["key"] for r in lines(client.path) if "choice" in r} if client.path.exists() else set()
    for k in keys:
        if k not in done:ask(client,*jobs[k],dict(key=k))


def score():
    from math import comb
    reg=read(OUT/"registration.json")
    refs={r["context"]["key"]:r for r in lines(OUT/"blind-calls.jsonl") if "choice" in r}
    rows=[];lags=[];ids=set()
    for c in reg["cases"]:
        for a in ARMS:
            d=read(OUT/f"{c['seed']}-{a}.json")
            assert d["seed"]==c["seed"] and d["arm"]==a and d["map"]==c["map"]+".oramap"
            ev=d["events"]
            gate=next(r for r in ev if r["event"]=="gate")
            middle=next(r for r in ev if r["event"]=="mid")
            end=next(r for r in ev if r["event"]=="end")
            at={r["tick"]:r for r in d["native"]}
            for r in (gate,end):
                x=at[r["tick"]]
                assert x["refineries"]==r["snap"]["refineries"]
                assert all(v==x["economy"][k] for k,v in r["snap"].items() if k!="refineries")
            q=next(q for q in at[gate["tick"]]["production"] if q["item"]=="proc")
            assert q["progress"]>=c["progress"] and q["remaining_ticks"]==gate["remaining"]
            wait=sum(750+l<=gate["remaining"]+statistics.median(reg["tails"]) for l in reg["lags"])/len(reg["lags"])
            assert wait==gate["wait"]
            shared=a=="SharedFirst" or a=="WindowOrder" and wait>=.5
            assert gate["order"]==list(GROUPS if shared else reversed(GROUPS))
            bank={g:refs[key_for(g,gate["snap"])]["choice"] for g in GROUPS}
            awards=values("economy",bank["economy"])
            stock=at[end["tick"]]["refineries"]
            offers=[r for r in ev if r["event"]=="offer"]
            applies=[r for r in ev if r["event"]=="apply"]
            assert len(d["calls"])==len(offers)==(0 if a=="WindowLookup" else 2)
            for r,call in zip(offers,d["calls"]):
                assert call["context"]==dict(group=r["group"],tick=r["tick"])
                assert json.loads(call["request"]["messages"][-1]["content"])==r["snap"]
                if "choice" in call:
                    assert call["reply"]["id"] not in ids
                    ids.add(call["reply"]["id"])
                    apply=next(x for x in applies if x["call"]==call["call"])
                    assert apply["label"]==call["choice"]
                    assert all(apply["fields"][k]==v for k,v in values(r["group"],apply["label"]).items())
                    lags.append(apply["tick"]-r["tick"])
            if offers:assert [x["group"] for x in offers]==gate["order"]
            if a=="WindowLookup":
                train=read(FIELD/"calibration.json")
                bound=next(r["fields"] for r in ev if r["event"]=="bind")
                for g in GROUPS:
                    assert all(bound[k]==v for k,v in values(g,mode(g,gate["snap"],train,3)).items())
            rows.append(dict(seed=c["seed"],arm=a,progress=c["progress"],gate=gate["tick"],wait=wait,
                first=offers[0]["group"] if offers else "both",stock=stock,miners=end["snap"]["harvester_count"],
                target=CAPACITY[bank["capacity"]],physical=int(stock==CAPACITY[bank["capacity"]]),
                matched_shared=sum(middle["fields"][k]==v for k,v in awards.items()),calls=len(offers),
                capacity_label=next((x["label"] for x in applies if x["group"]=="capacity"),None),
                capacity_applied=next((x["tick"] for x in applies if x["group"]=="capacity"),None),
                second_build=d["builds"][1] if len(d["builds"])>1 else None))
    with (OUT/"decisions.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    by={a:[r for r in rows if r["arm"]==a] for a in ARMS}
    totals={a:{k:sum(r[k] for r in rs) for k in ("physical","stock","miners","matched_shared","calls")} for a,rs in by.items()}
    diffs=[x["physical"]-y["physical"] for x,y in zip(by["WindowOrder"],by["SharedFirst"])]
    n=sum(v!=0 for v in diffs);win=diffs.count(1)
    p=min(1,2*sum(comb(n,j) for j in range(min(win,n-win)+1))/2**n)
    result=dict(totals=totals,paired=diffs,sign_p=p,blinded=len(refs),unique_calls=len(ids),service_range=[min(lags),max(lags)],service_median=statistics.median(lags),
        descriptive={a:{str(g):[r["physical"] for r in rs if r["progress"]==g] for g in (.05,.65)} for a,rs in by.items()})
    write(OUT/"summary.json",result)
    print(result)


if __name__=="__main__":globals()[sys.argv[1]]()
