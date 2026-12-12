"""Prospective forecast of a refinery commitment from the currently visible queue."""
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
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from field_slot import LIVE, OUT as FIELD, read, write

OUT = FIELD.parent / "queue-window"
ARMS = ("Window0", "Window60", "Window120", "WindowNone")
MAPS = ("crossfire", "dual-cold-front", "keep-off-the-grass-2")
INTERMEDIATE = {"tent", "barr"}
HORIZON = 1900


def lines(path):
    source = gzip.open(path, "rt") if path.suffix == ".gz" else path.open(encoding="utf8")
    with source:
        yield from map(json.loads, source)


def build_orders(path):
    return [r["tick"] for r in lines(path) if r["kind"] == "submission" for c in r["commands"]
            if c["action"] == 6 and c["item_type"] == "proc"]


def register():
    path = OUT / "registration.json"
    if path.exists():
        return
    OUT.mkdir(exist_ok=True)
    training = []
    for s in range(919001,919009):
        root = LIVE / "field-slot" / f"{s}-Keep"
        build = build_orders(root/"events.jsonl")[1]
        start=None
        for r in lines(root/"legal-observations.jsonl.gz"):
            q = next((v for v in r["view"]["production"] if v["item"] in INTERMEDIATE),None)
            if q and start is None:
                start=r["tick"]
            if q and q["remaining_ticks"] > 5:
                training.append(dict(seed=s,start=start,sampled=r["tick"],remaining=q["remaining_ticks"],build=build))
                break
    service = read(FIELD.parent/"commit-window"/"registration.json")["cases"]
    receipts = list({c["receipt"]["id"]:c["receipt"] for c in service}.values())
    rng=random.Random(923177)
    cases=[]
    for rep in range(2):
        for m,mapname in enumerate(MAPS):
            for speed,duration in enumerate((210,325,445)):
                order=list(ARMS)
                rng.shuffle(order)
                cases.append(dict(seed=923101+len(cases),map=mapname,duration=duration,
                        review_age=(15,35,55)[(m+speed+rep)%3],receipt=receipts[(m+2*speed+rep)%len(receipts)],order=order))
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),training=training,receipts=receipts,cases=cases,
        protocol="Prospective near-boundary test. Three native map geometries crossed with three controlled construction durations of the intervening building and two seeds per cell. Other rules, prices and resident actions unchanged. Native duration variation is experimental and unrepresentative of default openings. No test outcomes used for calibration. First eligible intermediate queue entry releases a capacity consultation after a prespecified short age. At release, freeze legal remaining ticks, start time, and tick since match start. The state model adds the median default-game residual to remaining native ticks. Compare to the fixed absolute build tick and elapsed time since intermediate queue entry (calibrated on the identical eight zero-call openings). All use the same empirical five prior restrictive service lags, without seeing the assigned receipt. From every seed physically run no call and offers at offsets 0/60/120 under the same assigned restrictive advice and measured delay. Primary endpoint is Brier score of predicting that no-call would build a second refinery by tick 1900 and the intervention prevents native second queue entry by 1900, averaged within seed over three offsets. Primary paired contrast state minus queue-entry clock, 10000 seed-bootstrap draws stratified by duration. Report absolute clock and empirical group means too. Secondary decision picks one of the offsets to maximize predicted prevention probability plus an explicit rent of .15 per 60 ticks of freed early capacity; present physical preventions and time separately. No competing job is run and no win/utility is inferred. Secondary objective is replay evaluated for each alternative using matched native resets, not three simultaneous live predictions. Record all forecasts, predictions, observed stock and orders. If the initial declared variation produces no physical discordance report inconclusive. Shared maps and controlled production rates limit inference."))


def prepare_map(support,engine,case):
    src=engine/"mods/ra/maps"/(case["map"]+".oramap")
    folder=support/"maps/ra/{DEV_VERSION}"
    folder.mkdir(parents=True,exist_ok=True)
    name=f"queue-duration-{case['map']}-{case['duration']}.oramap"
    with zipfile.ZipFile(src) as original,zipfile.ZipFile(folder/name,"w",zipfile.ZIP_DEFLATED) as out:
        for key in original.namelist():
            data=original.read(key)
            if key=="map.yaml":
                data=data.rstrip()+b"\nRules: queue-duration.yaml\n"
            out.writestr(key,data)
        rules="".join(f"{actor}:\n\tBuildable:\n\t\tBuildDuration: {case['duration']}\n\t\tBuildDurationModifier: 100\n" for actor in ("TENT","BARR"))
        out.writestr("queue-duration.yaml",rules)
    return name


def forecast(reg,start,release,remaining):
    train=reg["training"]
    times=dict(State=release+remaining+statistics.median(r["build"]-r["sampled"]-r["remaining"] for r in train),
               Event=start+statistics.median(r["build"]-r["start"] for r in train),
               Clock=statistics.median(r["build"] for r in train))
    return {method:[sum(release+offset+r["delay_ticks"]<=future<=HORIZON for r in reg["receipts"])/len(reg["receipts"])
                    for offset in (0,60,120)] for method,future in times.items()}


class WindowReview:
    def __init__(self,out,arm):
        self.arm=arm
        self.reg=read(OUT/"registration.json")
        self.case=next(c for c in self.reg["cases"] if c["seed"]==int(out.name.split("-")[0]))
        self.log=(out/"window.jsonl").open("w")
        self.start=self.release=self.due=None
        self.applied=False

    def record(self,**data):
        self.log.write(json.dumps(data)+"\n")
        self.log.flush()

    def step(self,obs,coordinator):
        tick=obs.tick
        inter=next((q for q in obs.production if q.item in INTERMEDIATE),None)
        if inter is not None and self.start is None:
            self.start=tick
        if inter is not None and self.release is None and tick>=self.start+self.case["review_age"]:
            self.release=tick
            self.record(event="release",tick=tick,start=self.start,remaining=inter.remaining_ticks,
                        forecast=forecast(self.reg,self.start,tick,inter.remaining_ticks))
            if self.arm!="WindowNone":
                self.due=tick+int(self.arm[6:])+self.case["receipt"]["delay_ticks"]
        if self.due is not None and not self.applied and tick>=self.due:
            coordinator.economy.plan["refinery_target"]=1
            self.record(event="apply",tick=tick)
            self.applied=True

    def close(self):
        self.log.close()
        return dict(arm=self.arm,calls=0)


def run():
    cases=read(OUT/"registration.json")["cases"]
    tasks=[(c,arm) for c in cases for arm in c["order"]]
    def one(i,c,arm):
        d=LIVE/"queue-window"/f"{c['seed']}-{arm}"
        if (OUT/(d.name+".json")).exists():return
        d.parent.mkdir(exist_ok=True)
        if not (d/"report.json").exists():
            with (d.parent/(d.name+".log")).open("a") as f:
                subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("live_match.py")),
                    "--mode","scripted","--architecture","scripted","--execution","v52","--scripts","off",
                    "--economic-arm",arm,"--seed",str(c["seed"]),"--map",c["map"]+".oramap",
                    "--port",str(42010+i),"--max-seconds","85","--out",str(d)],stdout=f,stderr=subprocess.STDOUT)
        traj=[]
        for r in lines(d/"legal-observations.jsonl.gz"):
            v=r["view"]
            traj.append([r["tick"],sum(b["type"]=="proc" for b in v["buildings"]),
                         [[q["item"],q["remaining_ticks"]] for q in v["production"] if q["queue_type"]=="Building"]])
            if r["tick"]>=HORIZON:break
        assert traj[-1][0]>=HORIZON
        write(OUT/(d.name+".json"),dict(seed=c["seed"],arm=arm,events=list(lines(d/"window.jsonl")),
            orders=build_orders(d/"events.jsonl"),trace=traj,map=read(d/"manifest.json")["engine_command"][-3]))
    with ThreadPoolExecutor(12) as pool:
        futures=[]
        for i,(c,a) in enumerate(tasks):
            futures.append(pool.submit(one,i,c,a))
            time.sleep(.6)
        for f in futures:f.result()


def score():
    reg=read(OUT/"registration.json")
    rows=[]
    choices=[]
    for c in reg["cases"]:
        branches={}
        for arm in ARMS:
            d=read(OUT/f"{c['seed']}-{arm}.json")
            assert d["seed"]==c["seed"] and d["arm"]==arm and f"{c['map']}-{c['duration']}.oramap" in d["map"]
            tr=d["trace"]
            assert tr[-1][0]>=HORIZON and all(x[0]<y[0] for x,y in zip(tr,tr[1:]))
            release=next(r for r in d["events"] if r["event"]=="release")
            inter=[(tick,q[1]) for tick,_,queue in tr for q in queue if q[0] in INTERMEDIATE]
            assert inter[0][0]==release["start"]
            assert (release["tick"],release["remaining"]) in inter
            pred=forecast(reg,release["start"],release["tick"],release["remaining"])
            assert pred==release["forecast"]
            # Additional informed calendar given the experimental map rule.
            overhead=statistics.median(r["build"]-r["sampled"]-r["remaining"] for r in reg["training"])
            recipe_deadline=release["start"]+c["duration"]+overhead
            pred["Recipe"]=[sum(release["tick"]+off+q["delay_ticks"]<=recipe_deadline<=HORIZON for q in reg["receipts"])/len(reg["receipts"]) for off in (0,60,120)]
            applied=[r["tick"] for r in d["events"] if r["event"]=="apply"]
            if arm=="WindowNone":
                assert not applied
            else:
                due=release["tick"]+int(arm[6:])+c["receipt"]["delay_ticks"]
                assert applied==[next(x[0] for x in tr if x[0]>=due)]
            queued=any(n>=1 and any(q[0]=="proc" for q in queue) for tick,n,queue in tr if tick<=HORIZON)
            built=sum(x<=HORIZON for x in d["orders"])>=2
            assert queued==built
            branches[arm]=(release,pred,queued)
        reference,pred0,baseline=branches["WindowNone"]
        outcomes=[int(baseline and not branches[a][2]) for a in ARMS[:3]]
        for i,arm in enumerate(ARMS[:3]):
            release,pred,_=branches[arm]
            rows.append(dict(seed=c["seed"],map=c["map"],duration=c["duration"],offset=60*i,
                  release=release["tick"],remaining=release["remaining"],lag=c["receipt"]["delay_ticks"],
                  no_call=int(baseline),prevented=outcomes[i],**{k:v[i] for k,v in pred.items()}))
        policies={k:max(range(3),key=lambda j:(round(v[j]+.15*j,8),j)) for k,v in pred0.items()}
        policies.update(Immediate=0,Late=2,Oracle=max(range(3),key=lambda j:(outcomes[j]+.15*j,j)))
        for k,j in policies.items():
            choices.append(dict(seed=c["seed"],method=k,offset=60*j,prevented=outcomes[j],score=outcomes[j]+.15*j))
    for name,data in [("decisions",rows),("choices",choices)]:
        with (OUT/(name+".csv")).open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
    brier={k:statistics.mean((r[k]-r["prevented"])**2 for r in rows) for k in ("State","Event","Clock","Recipe")}
    clusters={d:[] for d in (210,325,445)}
    for c in reg["cases"]:
        rr=[r for r in rows if r["seed"]==c["seed"]]
        clusters[c["duration"]].append(statistics.mean((r["State"]-r["prevented"])**2-(r["Event"]-r["prevented"])**2 for r in rr))
    rng=random.Random(923199)
    bs=sorted(statistics.mean(x for values in clusters.values() for x in rng.choices(values,k=len(values))) for i in range(10000))
    acts={}
    for method in dict.fromkeys(c["method"] for c in choices):
        rr=[c for c in choices if c["method"]==method]
        acts[method]=dict(prevented=sum(c["prevented"] for c in rr),offset_sum=sum(c["offset"] for c in rr),score=sum(c["score"] for c in rr))
    out=dict(brier=brier,difference=brier["State"]-brier["Event"],interval=[bs[249],bs[9749]],actions=acts,
            by_offset=[sum(r["prevented"] for r in rows if r["offset"]==i) for i in (0,60,120)],
            by_duration={d:[sum(r["prevented"] for r in rows if r["offset"]==i and r["duration"]==d) for i in (0,60,120)] for d in clusters},
            rows=len(rows),seeds=len(reg["cases"]))
    write(OUT/"summary.json",out)
    print(out)


def field_export():
    # Independent exposure cohort. Full games continued under their original deployed policy.
    hist=FIELD.parents[1]/"wake-full"
    directory=OUT/"field-registration.json"
    if not directory.exists():
        write(directory,dict(time=datetime.now(timezone.utc).isoformat(),seeds=list(range(880301,880325)),
            arms=["periodic","event","program"],age=35,offsets=[0,60,120],horizon=1900,
            protocol="Frozen default-rule transfer. All 72 original game starts, first intervening building queue visible after one refinery; offer 35 ticks later. Use every previously registered service lag at all three offsets. Reference is whether the logged second refinery BUILD falls after predicted receipt and before H, conditional on original live play. This endpoint evaluates timestamp forecasts and cannot observe prevention by a hypothetical new call. Label all unexposed/short traces. No new training or parameter selection. Summaries by seed, wake arm, only count acquired records."))
    reg=read(directory);rows=[]
    for seed in reg["seeds"]:
        for arm in reg["arms"]:
            root=hist/f"{seed}-{arm}"
            starts=None;release=None;last=0
            for r in lines(root/"legal-observations.jsonl.gz"):
                last=r["tick"];v=r["view"]
                if sum(b["type"]=="proc" for b in v["buildings"])==1:
                    q=next((q for q in v["production"] if q["item"] in INTERMEDIATE),None)
                    if q is not None:
                        if starts is None:starts=last
                        if release is None and last>=starts+reg["age"]:release=[last,q["remaining_ticks"]]
                if last>=HORIZON:break
            builds=[]
            for r in lines(root/"events.jsonl"):
                if r.get("tick",0)>HORIZON:break
                if r.get("kind")=="submission":
                    builds.extend(r["tick"] for c in r["commands"] if c.get("action")==6 and c.get("item_type")=="proc")
            rows.append(dict(seed=seed,arm=arm,start=starts,release=release,builds=builds,end=last))
    write(OUT/"field-traces.json",rows)


def field_score():
    reg=read(OUT/"registration.json");rs=read(OUT/"field-traces.json")
    output=[]
    for r in rs:
        if r["release"] is None or r["end"]<HORIZON:continue
        offer,rem=r["release"]
        pred=forecast(reg,r["start"],offer,rem)
        t=r["builds"][1] if len(r["builds"])>=2 else None
        for j,offset in enumerate((0,60,120)):
            probs=[int(t is not None and offer+offset+q["delay_ticks"]<=t<=HORIZON) for q in reg["receipts"]]
            output.append(dict(seed=r["seed"],arm=r["arm"],offset=offset,open_fraction=statistics.mean(probs),
                **{k:statistics.mean((v[j]-y)**2 for y in probs) for k,v in pred.items()}))
    by_arm={a:sum(r["release"] is not None and r["end"]>=HORIZON for r in rs if r["arm"]==a) for a in set(r["arm"] for r in rs)}
    out=dict(registered=len(rs),exposed=len(output)//3,by_arm=dict(sorted(by_arm.items())),
             brier={k:statistics.mean(r[k] for r in output) for k in ("State","Event","Clock")})
    write(OUT/"field-summary.json",out)
    print(out)


if __name__=="__main__":
    globals()[sys.argv[1]]()
