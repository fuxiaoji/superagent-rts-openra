"""Held-out placement-time forecasting over the full native matches."""
import csv
import gzip
import hashlib
import json
import random
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from queue_window import FIELD, OUT, lines, read, write

ROOT=FIELD.parents[1]/"wake-full"
WIDTH=1200
ARMS=("periodic","event","program")


def register():
    path=OUT/"placement-registration.json"
    if path.exists():return
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),train=list(range(880301,880313)),test=list(range(880313,880325)),arms=ARMS,
        protocol="Retrospective archived full-match transfer, protocol written before exporting or scoring these placement windows. Within each maximal observed Building-queue item spell select one review at an age drawn independently by stable SHA256 of seed, arm, spell index modulo 226 plus 15 ticks. Keep observed active reviews with positive initialized remaining time. The first matching PLACE submission during the same spell gives the logged decision deadline; loss of the item without a PLACE or a natural terminal produces a non-event. Censor unresolved truncated spells when the remaining 1200-tick horizon exceeds trace coverage. Probe offsets 0/60/120 and bank of five service lags, score whether receipt precedes or coincides with that first placement within 1200 ticks. No hypothetical intervention executed. Train first 12 seeds across wake arms; test last 12 seeds across arms as paired clusters. Clock forecast empirical item-specific total time from first observed queue entry to placement, conditioned on survival to current age. State forecast empirical item-specific residual from the public remaining_ticks counter; same training endpoints for both methods. A missing placement remains a no-event atom. Fallback to all training spells for types with fewer than 12 samples. Primary Brier difference (state minus age clock), equal test-seed weight then equal observed spells within seed, mean over offsets and fixed service lags. 10000 paired-seed percentile bootstrap. Also report opportunities, cancellations, censoring, number of types, default second-refinery result, and predictive endpoints separately from live physical interventions. These source files include command submissions which need not be accepted by the engine."))


def native_record(pair):
    seed,arm=pair
    dst=OUT/f"placement-native-{seed}-{arm}.json.gz"
    if dst.exists():return
    root=ROOT/f"{seed}-{arm}"
    placements=[]
    for r in lines(root/"events.jsonl"):
        if r["kind"]=="submission":
            placements.extend([r["tick"],c["item_type"]] for c in r["commands"] if c["action"]==11)
    samples=[]
    for r in lines(root/"legal-observations.jsonl.gz"):
        q=next((q for q in r["view"]["production"] if q["queue_type"]=="Building"),None)
        samples.append([r["tick"],q["item"],q["remaining_ticks"]] if q else [r["tick"]])
    data=dict(seed=seed,arm=arm,terminal=read(root/"report.json").get("status")=="terminal_state",samples=samples,placements=placements)
    dst.write_bytes(gzip.compress(json.dumps(data,separators=(",",":")).encode(),mtime=0))


def native():
    reg=read(OUT/"placement-registration.json")
    jobs=[(s,a) for s in reg["train"]+reg["test"] for a in ARMS]
    with ProcessPoolExecutor(4) as pool:list(pool.map(native_record,jobs))


def export_one(pair):
    seed,arm=pair
    data=json.loads(gzip.decompress((OUT/f"placement-native-{seed}-{arm}.json.gz").read_bytes()))
    assert data["seed"]==seed and data["arm"]==arm
    placements={}
    for tick,item in data["placements"]:placements.setdefault(item,[]).append(tick)
    spells=[]
    active=None
    last=0
    for row in data["samples"]:
        last=row[0]
        item=row[1] if len(row)>1 else None
        if not item or active is None or active["item"]!=item:
            if active is not None:
                active["observed_exit"]=last
                spells.append(active)
                active=None
            if item:
                start_age=15+int.from_bytes(hashlib.sha256(f"{seed}-{arm}-{len(spells)}".encode()).digest()[:4],"big")%226
                active=dict(item=item,start=last,age=start_age,release=None)
        if active and active["release"] is None and last>=active["start"]+active["age"] and row[2]>1:
            active.update(release=last,remaining=row[2])
    if active is not None:spells.append(active)
    terminal=data["terminal"]
    for sp in spells:
        end=sp.get("observed_exit",last)
        ticks=[t for t in placements.get(sp["item"],[]) if sp["start"]<=t<end]
        sp.update(place=min(ticks,default=None),censored="observed_exit" not in sp and not terminal and
            sp["release"] is not None and last<sp["release"]+WIDTH and not ticks)
    return dict(seed=seed,arm=arm,terminal=terminal,last=last,spells=spells)


def export():
    register()
    reg=read(OUT/"placement-registration.json")
    jobs=[(s,a) for s in reg["train"]+reg["test"] for a in ARMS]
    with ProcessPoolExecutor(4) as pool:
        rows=list(pool.map(export_one,jobs))
    write(OUT/"placement-spells.json",rows)


def score():
    reg=read(OUT/"placement-registration.json")
    lags=[x["delay_ticks"] for x in read(OUT/"registration.json")["receipts"]]
    games=read(OUT/"placement-spells.json")
    training=[];test=[]
    for game in games:
        for s in game["spells"]:
            if s["release"] is None or s["censored"] or (s["place"] is not None and s["place"]<s["release"]):continue
            (training if game["seed"] in reg["train"] else test).append(dict(s,seed=game["seed"],arm=game["arm"]))
    rows=[]
    for r in test:
        train=[s for s in training if s["item"]==r["item"]]
        if len(train)<12:train=training
        elapsed=r["release"]-r["start"]
        targets={k:[] for k in ("Clock","State")}
        for s in train:
            t=s["place"]
            from_start=t-s["start"] if t is not None else None
            if from_start is None or from_start>=elapsed:
                targets["Clock"].append(None if t is None else from_start-elapsed)
            targets["State"].append(None if t is None else t-s["release"]-s["remaining"]+r["remaining"])
        scores={k:[] for k in targets}
        for off in (0,60,120):
            labels=[int(r["place"] is not None and off+l<=r["place"]-r["release"]<=WIDTH) for l in lags]
            for k,model in targets.items():
                prob=sum(x is not None and off+l<=x<=WIDTH for x in model for l in lags)/(max(len(model),1)*len(lags))
                scores[k].extend((prob-y)**2 for y in labels)
        rows.append(dict(seed=r["seed"],arm=r["arm"],item=r["item"],start=r["start"],release=r["release"],remaining=r["remaining"],place=r["place"],
                        **{k:statistics.mean(val) for k,val in scores.items()}))
    with (OUT/"placement-scores.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    means={k:[statistics.mean(r[k] for r in rows if r["seed"]==s) for s in reg["test"]] for k in ("State","Clock")}
    d=[a-b for a,b in zip(means["State"],means["Clock"])]
    rng=random.Random(923343);bs=sorted(statistics.mean(rng.choices(d,k=len(d))) for _ in range(10000))
    out=dict(training=len(training),test=len(test),types=sorted({r["item"] for r in test}),no_place=sum(r["place"] is None for r in test),
             censored=sum(s["censored"] for g in games if g["seed"] in reg["test"] for s in g["spells"]),
             brier={k:statistics.mean(v) for k,v in means.items()},difference=statistics.mean(d),interval=[bs[249],bs[9749]],paired=d)
    write(OUT/"placement-summary.json",out)
    print(out)


if __name__=="__main__":globals()[sys.argv[1]]()
