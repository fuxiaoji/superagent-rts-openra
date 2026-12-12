"""Held-out map transfer for an economy-state predictor and a zero-call lookup."""
import argparse
import csv
import json
import random
import statistics
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone

from field_slot import (OUT, ARMS, GROUPS, OPTIONS, CAPACITY, URL, LiveQwen, ask, key_for,
                        values, games, extract, read, write)

SEEDS=list(range(920101,920109))
TRANSFER=("Gross","Oldest","State","StateLookup")
MAPS=("keep-off-the-grass-2.oramap","dual-cold-front.oramap")


def neighbors(snapshot,training,k):
    def distance(row):
        other=row["snapshot"]
        structural=sum(abs(other[f]-snapshot[f]) for f in ("refineries","harvester_count"))
        under=lambda s:s["power_drained"]>s["power_provided"]
        credits=lambda s:s["cash"]+s["ore"]
        return structural,under(other)!=under(snapshot),abs(credits(other)-credits(snapshot))
    return sorted(training,key=distance)[:k]


def posterior(g,snap,training,k):
    rows=neighbors(snap,training,k)
    freq=Counter(r[g] for r in rows)
    names=OPTIONS if g=="economy" else CAPACITY
    return {label:(1+freq[label])/(len(rows)+len(names)) for label in names}


def choose(candidates,snap,current,training,k):
    def score(g):
        return sum(p*sum(current[key]!=v for key,v in values(g,label).items()) for label,p in posterior(g,snap,training,k).items())
    return min(candidates,key=lambda g:(-round(score(g),10),candidates[g],g))


def mode(g,snap,training,k):
    ps=posterior(g,snap,training,k)
    return min(ps,key=lambda label:(-ps[label],label))


def register():
    path=OUT/"transfer-registration.json"
    if path.exists():return
    training=read(OUT/"calibration.json")
    loss={}
    for k in (1,3,5):
        errs=[]
        for row in training:
            others=[r for r in training if r["seed"]!=row["seed"]]
            for g in GROUPS:
                ps=posterior(g,row["snapshot"],others,k)
                errs.append(sum((p-int(row[g]==label))**2 for label,p in ps.items()))
        loss[k]=statistics.mean(errs)
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),seeds=SEEDS,maps=MAPS,arms=TRANSFER,
        k=min(loss,key=lambda k:(loss[k],k)),calibration_brier=loss,
        protocol="Specified after observing that the binary-refinery marginal policy never selected capacity in its eight Crossfire runs, before collecting transfer starts or loading transfer outcomes. Same two question types, six epochs, actuators and stock Rush opponent. Eight fresh seeds alternating between two native maps absent from training. Four arms rotate within seed. State ranks expected field changes from equal-weight nearest historical states: first absolute refinery plus harvester distance, then equality of power deficit flag, then absolute total-credit distance, ties preserve original order. k chosen from 1,3,5 strictly by leave-one-calibration-seed-out multiclass Brier using only the historical 24 snapshots and corresponding two real labels. Add-one label smoothing. StateLookup sets the eligible fields to modes of this same calibration, with zero online calls. Gross and oldest remain active baselines. Primary endpoint: all three resident fields compared with the fixed greedy assessor on every one of six epochs per opening, using one fresh blinded post-play call per distinct (typed question,snapshot), independent of field-arm selection. Seed-paired State-minus-Gross mean in matched fields over 18 opportunities with paired seed bootstrap within map; oldest and lookup are required descriptive comparators. Report whether choices differ, root-state coverage, actual real service calls, late returns and native endpoint stocks. Retain every registered seed, no tuning following data collection. Number of independent maps two."))


def run():
    games(arms=TRANSFER,seeds=SEEDS,maps=MAPS,port_base=41620,workers=8)


def gather():
    extract(arms=TRANSFER,seeds=SEEDS)


def evaluate(seeds=None):
    client=LiveQwen(OUT/"transfer-blind-calls.jsonl",url=URL,cache_prompt=False)
    done={r["context"]["key"] for r in map(json.loads,client.path.open()) if "choice" in r} if client.path.exists() else set()
    jobs={}
    for s in (seeds or SEEDS):
        for arm in TRANSFER:
            for r in read(OUT/f"{s}-{arm}.json")["events"]:
                if r["kind"]!="offer":continue
                for g in GROUPS:
                    key=key_for(g,r["snapshot"])
                    if key not in done:jobs[key]=(g,r["snapshot"],dict(key=key))
    order=sorted(jobs);random.Random(920177).shuffle(order)
    with ThreadPoolExecutor(2) as pool:
        pending=[pool.submit(ask,client,*jobs[key]) for key in order]
        for j in pending:j.result()


def score():
    reg=read(OUT/"transfer-registration.json");train=read(OUT/"calibration.json");k=reg["k"]
    refs={r["context"]["key"]:r for r in map(json.loads,(OUT/"transfer-blind-calls.jsonl").open()) if "choice" in r}
    rows=[]
    for i,s in enumerate(SEEDS):
        for arm in TRANSFER:
            d=read(OUT/f"{s}-{arm}.json")
            offers=[r for r in d["events"] if r["kind"]=="offer"]
            assert [r["frame"] for r in offers]==list(range(6))
            ret={r["frame"]:r for r in d["events"] if r["kind"]=="return"}
            end=next(r for r in d["events"] if r["kind"]=="endpoint")
            native={r["tick"]:r for r in d["native"]}
            assert d["map"]==MAPS[i%2] and end["snapshot"]["refineries"]==native[end["tick"]]["refineries"]
            assert end["snapshot"]["harvester_count"]==native[end["tick"]]["economy"]["harvester_count"]
            matched=0;contests=0;differences=0
            for r in offers:
                v=native[r["tick"]]
                assert all(v["economy"][a]==b for a,b in r["snapshot"].items() if a!="refineries") and v["refineries"]==r["snapshot"]["refineries"]
                state=choose(r["candidates"],r["snapshot"],r["before"],train,k)
                assert state==r["policies"]["State"]
                contests+=int(len(r["candidates"])==2);differences+=int(state!=r["policies"]["Gross"])
                after=r.get("after",ret.get(r["frame"],{}).get("after",r["before"]))
                if arm=="StateLookup":
                    check=dict(r["before"])
                    for g in r["candidates"]:check.update(values(g,mode(g,r["snapshot"],train,k)))
                    assert check==after and not d["calls"]
                else:
                    assert r["selected"] in (None,r["policies"][arm])
                    if r["frame"] in ret:
                        served=ret[r["frame"]]
                        rec=next(x for x in d["calls"] if x["context"]==dict(frame=r["frame"],group=r["selected"]))
                        assert rec["choice"]==served["choice"] and json.loads(rec["request"]["messages"][1]["content"])==r["snapshot"]
                        if served["timely"]:assert after==dict(served["before"],**values(r["selected"],served["choice"]))
                for g in GROUPS:
                    ref=refs[key_for(g,r["snapshot"])]
                    assert json.loads(ref["request"]["messages"][-1]["content"])==r["snapshot"]
                    matched+=sum(after[key]==val for key,val in values(g,ref["choice"]).items())
            rows.append(dict(seed=s,map=MAPS[i%2],arm=arm,matched=matched,possible=18,contested=contests,
                        disagreement=differences,calls=len(d["calls"]),capacity=sum(r["selected"]=="capacity" for r in offers),
                        timely=sum(r["timely"] for r in ret.values()),refineries=end["snapshot"]["refineries"],
                        harvesters=end["snapshot"]["harvester_count"]))
    with (OUT/"transfer.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    by={a:[r for r in rows if r["arm"]==a] for a in TRANSFER}
    ds=[r["matched"]-base["matched"] for r,base in zip(by["State"],by["Gross"])]
    rng=random.Random(920165)
    samples=sorted(statistics.mean(rng.choices(ds[::2],k=4)+rng.choices(ds[1::2],k=4)) for _ in range(10000))
    result=dict(k=k,nref=len(refs),totals={a:{f:sum(r[f] for r in rr) for f in ("matched","calls","capacity","contested","disagreement","timely","refineries","harvesters")} for a,rr in by.items()},
                paired=ds,mean=statistics.mean(ds),interval=[samples[249],samples[9749]])
    write(OUT/"transfer-summary.json",result);print(json.dumps(result,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("cmd",choices=["register","run","gather","evaluate","score"])
    globals()[p.parse_args().cmd]()
