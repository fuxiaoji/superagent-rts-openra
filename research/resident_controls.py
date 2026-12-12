"""Paired physical interventions following the registered resident-slot result."""
import argparse
import csv
import json
import random
import statistics
from datetime import datetime,timezone
from pathlib import Path

from resident_slot import OUT as FIRST, prepared
from shared_slot import BASE,collect,holds,read,write

OUT=BASE/"resident-controls"


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT/"registration.json").exists():return
    arms=[f"{g}-{condition}" for g in ("single","shared") for condition in ("park","instant")]
    cases=[]
    for c in prepared():
        if c["partition"]!="test":continue
        order=list(arms);random.Random(3*c["seed"]+1).shuffle(order)
        cases.append(dict(seed=c["seed"],order=order))
    write(OUT/"registration.json",dict(registered_utc=datetime.now(timezone.utc).isoformat(),cases=cases,
         protocol="Exploratory paired follow-up specified after the original 130 vs 130 totals, before any new physical interventions. Use the identical 64 held-out workloads, recorded labels and durations. For each group run two new reset branches in seed-randomized order. Park leaves consulted couriers at their spawn until the recorded reply, then executes it. Instant issues the same correct or incorrect recorded label at release with zero service delay; this is a service intervention, not a fresh model call. Unconsulted roles keep their actual recorded resident branch. Compare best hindsight one-call with two independent simultaneous calls at observed service, and with instantaneous service; the latter two are upper-bound resource interventions with exogenous latency. On the originally selected marginal dispatch compare always continuing while waiting with parking for a reply. Report confirmed and redirected targets separately, and according to observable prior 0.25/0.75. No fitting on the new outcomes. Record a public conditional execution rule that parks selected couriers if their renewal prior is strictly below 0.5, else continues; fixed dispatch. Conclusions conditional on original finite workload; no fresh population replication. Retain all native misses."))


def play(c,branch,env):
    g,condition=branch.split("-")
    info=c["groups"][g]
    origin=env.reset_episode()
    trace=[[0,origin["positions"]["A"],origin["positions"]["B"]]]
    delay=0 if condition=="instant" else info["delay"]
    cmds=[]
    def issue():
        return [env.visit(r["board"],info["label"]) for r in info["roles"]]
    if delay==0:cmds=issue()
    horizon=max(r["deadline"] for r in info["roles"])
    while trace[-1][0]<=25*horizon:
        o=env.observe()
        if o["tick"]<=trace[-1][0]:continue
        trace.append([o["tick"],o["positions"]["A"],o["positions"]["B"]])
        if not cmds and o["tick"]>=25*delay:cmds=issue()
    return dict(seed=c["seed"],branch=branch,observations=trace,cells=env.checkpoints,commands=cmds,
                episode=env.episode_id,engine_start_tick=origin["engine_tick"])


def collect_all(engine):
    reg=read(OUT/"registration.json")
    src={c["seed"]:c for c in prepared()}
    cases=[]
    for spec in reg["cases"]:
        c=src[spec["seed"]]
        for arm in spec["order"]:c["groups"][arm]={}
        c["order"]=spec["order"];cases.append(c)
    collect(dict(cases=cases),engine,OUT,play)


def score():
    initial={int(r["seed"]):r for r in csv.DictReader((FIRST/"decisions.csv").open())}
    rows=[]
    for c in prepared():
        if c["seed"] not in initial:continue
        orig=initial[c["seed"]];selected=orig["marginal_choice"]
        row=dict(seed=c["seed"],selected=selected,actual=int(orig["marginal"]),no_call=int(orig["never"]),
                 oracle_one=int(orig["hindsight"]))
        for g in ("shared","single"):
            i=c["groups"][g]
            row["base_"+g]=int(orig["base_"+g]);row["moving_"+g]=int(orig["served_"+g])
            row["confirmed_"+g]=int(i["expected"]==c["old"]);row["prior_"+g]=i["repeat_prior"]
            for cond in ("park","instant"):
                branch=f"{g}-{cond}"
                log=read(OUT/f"{c['seed']}-{branch}.json")
                obs=log["observations"];assert obs[0]==[0,[8,8],[24,8]] and log["branch"]==branch and log["seed"]==c["seed"]
                assert all(a[0]<b[0] for a,b in zip(obs,obs[1:])) and obs[-1][0]>25*max(r["deadline"] for r in i["roles"])
                delay=0 if cond=="instant" else i["delay"]
                assert [q["role"] for q in log["commands"]]==([r["board"] for r in i["roles"]] if obs[-1][0]>=25*delay else [])
                assert all(x["checkpoint"]==i["label"] and x["tick"]>=25*delay for x in log["commands"])
                row[cond+"_"+g]=len(holds(c,g,obs,log["cells"]))
        other="single" if selected=="shared" else "shared"
        row["park_selected"]=row["park_"+selected]+row["base_"+other] if selected!="none" else row["no_call"]
        row["conditional"]=row["park_selected"] if selected!="none" and row["prior_"+selected]<.5 else row["actual"]
        row["joint_one"]=max([row["no_call"]]+[row[act+"_"+g]+row["base_"+o] for act in ("park","moving")
                              for g,o in [("shared","single"),("single","shared")]])
        row["joint_two"]=sum(max(row[t+"_"+g] for t in ("park","moving","base")) for g in ("shared","single"))
        row["instant_one"]=max(row["no_call"],row["instant_shared"]+row["base_single"],row["instant_single"]+row["base_shared"])
        rows.append(row)
    with (OUT/"decisions.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    totals={k:sum(r[k] for r in rows) for k in ("no_call","actual","oracle_one","park_selected","conditional","joint_one","joint_two","instant_one")}
    both={k:sum(r[k+"_shared"]+r[k+"_single"] for r in rows) for k in ("moving","park","instant")}
    cells={}
    for label in (0,1):
        cells[label,"tasks"]=sum((2 if g=="shared" else 1) for r in rows for g in ("shared","single") if r["confirmed_"+g]==label)
        for condition in ("moving","park"):
            cells[label,condition]=sum(r[condition+"_"+g] for r in rows for g in ("shared","single") if r["confirmed_"+g]==label)
    contrasts={}
    for mode in ("conditional","park_selected"):
        ds=[r[mode]-r["actual"] for r in rows]
        rng=random.Random(918131)
        boot=sorted(statistics.mean(rng.choices(ds,k=len(ds))) for _ in range(10000))
        contrasts[mode]=dict(positive=sum(d>0 for d in ds),negative=sum(d<0 for d in ds),
                             mean=statistics.mean(ds),interval=[boot[249],boot[9749]])
    summary=dict(n=len(rows),totals=totals,both=both,confirmed={str(k):v for k,v in cells.items()},contrasts=contrasts)
    write(OUT/"summary.json",summary);print(json.dumps(summary,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("cmd",choices=["register","collect","score"]);p.add_argument("--engines",type=Path)
    a=p.parse_args()
    if a.cmd=="collect":collect_all(a.engines)
    else:{"register":register,"score":score}[a.cmd]()
