"""Paired native timing intervention on a single restrictive refinery recommendation."""
import argparse
import csv
import gzip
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

from field_slot import LIVE,OUT as FIELD,read,write

OUT=FIELD.parent/"commit-window"
ARMS=("OnProducer","NextEpoch")
MAPS=("crossfire.oramap","dual-cold-front.oramap")


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT/"registration.json").exists():return
    receipts=[]
    for seed in read(FIELD/"registration.json")["seeds"]:
        d=read(FIELD/f"{seed}-Oldest.json")
        for q in d["calls"]:
            if q["context"]["group"]=="capacity" and q["choice"]=="one":
                frame=q["context"]["frame"]
                offer=next(r for r in d["events"] if r["kind"]=="offer" and r["frame"]==frame)
                ret=next(r for r in d["events"] if r["kind"]=="return" and r["frame"]==frame)
                receipts.append(dict(source=seed,frame=frame,delay_ticks=ret["tick"]-offer["tick"],id=q["reply"]["id"]))
    cases=[]
    rng=random.Random(922118);rng.shuffle(receipts)
    for i in range(8):
        cases.append(dict(seed=922101+i,map=MAPS[i%2],receipt=receipts[i%len(receipts)],
                          order=list(ARMS if (i//2)%2==0 else ARMS[::-1])))
    write(OUT/"registration.json",dict(time=datetime.now(timezone.utc).isoformat(),cases=cases,
        protocol="Mechanism test designed after observing the first capacity review in the prior Crossfire cohort followed a native refinery order. Eight new starts on two maps, two paired arms, unmodified resident economy defaults. Hold advice content fixed at refinery_target=1 using the earlier corpus of five actual capacity-one Qwen returns, conditioning on this restrictive recommendation. Assign their measured native admission-to-application delays in a shuffled cycle independent of the new starts. Both arms see the same first active refinery event. Apply after its recorded service lag from either the event itself or the first regular 750-tick epoch at/after the event. No knowledge of second investment time. Change that one field once and keep the resident controller active. Measure second refinery BUILD submission, first native queue evidence of that second investment, second installed refinery time, and native refinery and harvester stocks at tick 3200 (128s). Primary indicator is fewer than two completed refineries at the common endpoint, evaluated by seed for earlier vs periodic admission; report all pairs and exact paired sign test. The experiment tests controllability of a fixed investment decision, not desirability of suppressing production or the ability of a model to choose appropriate advice on a new snapshot. No fresh model calls."))


class CommitReview:
    def __init__(self,out,arm):
        self.arm=arm
        self.case=next(c for c in read(OUT/"registration.json")["cases"] if c["seed"]==int(out.name.split("-")[0]))
        self.log=(out/"commit-events.jsonl").open("w")
        self.release=self.due=None
        self.changed=False;self.ended=False

    def emit(self,**r):
        self.log.write(json.dumps(r)+"\n");self.log.flush()

    def step(self,obs,coordinator):
        t=obs.tick;n=sum(b.type=="proc" for b in obs.buildings)
        if self.release is None and n>=1:
            self.release=t
            offered=t if self.arm=="OnProducer" else ((t+749)//750)*750
            self.due=offered+self.case["receipt"]["delay_ticks"]
            self.emit(event="release",tick=t,offer=offered,due=self.due)
        if not self.changed and self.due is not None and t>=self.due:
            old=coordinator.economy.plan["refinery_target"];coordinator.economy.plan["refinery_target"]=1
            self.emit(event="apply",tick=t,before=old,after=1);self.changed=True
        if t>=3200 and not self.ended:
            self.emit(event="end",tick=t,refineries=n,harvesters=obs.economy.harvester_count);self.ended=True

    def close(self):
        self.log.close();return dict(arm=self.arm,endpoint=self.ended,calls=0)


def run():
    jobs=[(c,a) for c in read(OUT/"registration.json")["cases"] for a in c["order"]]
    dest=LIVE/"commit-window";dest.mkdir(exist_ok=True)
    def one(index,c,arm):
        d=dest/f"{c['seed']}-{arm}"
        with (dest/(d.name+".log")).open("a") as f:
            r=subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("live_match.py")),"--mode","scripted","--architecture","scripted",
                "--execution","v52","--scripts","off","--economic-arm",arm,"--seed",str(c["seed"]),"--map",c["map"],
                "--port",str(41710+index),"--max-seconds","141","--out",str(d)],stdout=f,stderr=subprocess.STDOUT)
        if not (d/"report.json").exists():raise RuntimeError((d.name,r.returncode))
    with ThreadPoolExecutor(6) as pool:
        futures=[]
        for j,(c,a) in enumerate(jobs):
            futures.append(pool.submit(one,j,c,a));time.sleep(1)
        for f in futures:f.result()


def extract():
    for c in read(OUT/"registration.json")["cases"]:
        for arm in ARMS:
            d=LIVE/"commit-window"/f"{c['seed']}-{arm}";events=[json.loads(x) for x in (d/"commit-events.jsonl").read_text().splitlines()]
            builds=[r["tick"] for r in map(json.loads,(d/"events.jsonl").open()) if r["kind"]=="submission" and r["tick"]<=3200
                    for cmd in r["commands"] if cmd["item_type"]=="proc" and cmd["action"]==6]
            trace=[]
            for r in map(json.loads,gzip.open(d/"legal-observations.jsonl.gz","rt")):
                v=r["view"];trace.append([r["tick"],sum(b["type"]=="proc" for b in v["buildings"]),
                    sum(q.get("item")=="proc" for q in v["production"]),v["economy"]["harvester_count"]])
                if r["tick"]>=3200:break
            write(OUT/(d.name+".json"),dict(arm=arm,seed=c["seed"],map=read(d/"report.json")["map"],events=events,builds=builds,trace=trace))


def score():
    rows=[]
    for c in read(OUT/"registration.json")["cases"]:
        src=read(FIELD/f"{c['receipt']['source']}-Oldest.json")
        q=next(x for x in src["calls"] if x["reply"]["id"]==c["receipt"]["id"])
        assert q["choice"]=="one" and q["context"]["frame"]==c["receipt"]["frame"]
        frame=q["context"]["frame"]
        src_ticks={x["kind"]:x["tick"] for x in src["events"] if x.get("frame")==frame}
        assert src_ticks["return"]-src_ticks["offer"]==c["receipt"]["delay_ticks"]
        for a in ARMS:
            d=read(OUT/f"{c['seed']}-{a}.json");tr=d["trace"]
            assert d["arm"]==a and d["map"]==c["map"] and d["seed"]==c["seed"]
            assert tr[-1][0]>=3200 and all(x[0]<y[0] for x,y in zip(tr,tr[1:]))
            ev={r["event"]:r for r in d["events"]}
            first=next(x[0] for x in tr if x[1]>=1)
            assert first==ev["release"]["tick"]
            offered=first if a=="OnProducer" else ((first+749)//750)*750
            assert offered==ev["release"]["offer"] and ev["apply"]["tick"]>=offered+c["receipt"]["delay_ticks"]
            assert ev["apply"]["before"]==3 and ev["apply"]["after"]==1
            assert tr[-1][1:4:2]==[ev["end"]["refineries"],ev["end"]["harvesters"]]
            queue=next((x[0] for x in tr if x[1]>=1 and x[2]>=1),None)
            rows.append(dict(seed=c["seed"],map=c["map"],arm=a,first=first,offer=offered,apply=ev["apply"]["tick"],
                second_build=(d["builds"][1] if len(d["builds"])>=2 else None),second_queue=queue,
                second_placed=next((x[0] for x in tr if x[1]>=2),None),refineries=tr[-1][1],harvesters=tr[-1][3]))
    with (OUT/"decisions.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    rr={a:[r for r in rows if r["arm"]==a] for a in ARMS}
    ds=[int(x["refineries"]<2)-int(y["refineries"]<2) for x,y in zip(*(rr[a] for a in ARMS))]
    from math import comb
    pos=ds.count(1);neg=ds.count(-1);n=pos+neg
    result=dict(pairs=ds,sign_p=min(1,2*sum(comb(n,j) for j in range(min(pos,neg)+1))/2**n),
                arms={a:dict(below_two=sum(r["refineries"]<2 for r in z),second_in_queue=sum(r["second_queue"] is not None for r in z),
                             stocks=sum(r["refineries"] for r in z)) for a,z in rr.items()})
    write(OUT/"summary.json",result);print(result)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=["register","run","extract","score"]);globals()[p.parse_args().command]()
