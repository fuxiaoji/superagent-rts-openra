"""Held-out test of the outcome-dependent cost of waiting for a correct reply."""
import argparse
import csv
import json
import random
import statistics
from datetime import datetime,timezone
from pathlib import Path

from resident_slot import CELLS,prepared
from shared_slot import BASE,collect,holds,read,write

OUT=BASE/"renewal-test"
PROBS=(.05,.60)


def register():
    OUT.mkdir(exist_ok=True)
    path=OUT/"registration.json"
    if path.exists():return
    original=read(BASE/"resident-controls"/"summary.json")["confirmed"]
    d0=(original["(0, 'park')"]-original["(0, 'moving')"])/original["(0, 'tasks')"]
    d1=(original["(1, 'park')"]-original["(1, 'moving')"])/original["(1, 'tasks')"]
    threshold=d0/(d0-d1)
    bank=[(r["load"],g) for r in prepared() if r["partition"]=="test" for name,g in r["groups"].items() if name!="none"]
    cases=[]
    for i in range(48):
        seed=921001+i;rng=random.Random(seed);load=("solo","paired")[i%2]
        old,alt=rng.sample(list(CELLS),2)
        roles=[dict(board=b,deadline=rng.randint(5,13),dwell=rng.randint(0,3)) for b in "AB"]
        groups={}
        for event,label in (("renew",old),("revise",alt)):
            answer=rng.choice([g for l,g in bank if l==load and g["expected"]==label])
            for action in ("park","move"):
                groups[event+"-"+action]=dict(roles=roles,expected=label,label=answer["label"],delay=answer["delay"],id=answer["id"])
        order=list(groups);rng.shuffle(order)
        cases.append(dict(seed=seed,old=old,load=load,groups=groups,order=order))
    write(path,dict(time=datetime.now(timezone.utc).isoformat(),threshold=threshold,probs=PROBS,cases=cases,
        protocol="Independent physical confirmation following exploratory parking experiment. Freeze its implied population break-even probability from observed conditional rates. New 48 independently generated geometries with two independent native subscribers, 96 tasks, each reset and run under ALL FOUR distinct controlled alternatives: renewal/redirection crossed with keeping the standing movement/parking until reply. New deadlines and dwells follow the original design. At each outcome independently select a real Qwen service record with the matching label and preassigned solo/paired load from the earlier 128-response test bank, independent of delay. This controls semantic accuracy and conditions inference on the fixed verified answer bank. Commands use the recorded label and its actual delay. Before seeing these new holds, predict a sign reversal: parking minus continued movement positive at renewal probability .05 and negative at .60. Exact expectation at each hypothetical prior combines the observed two outcomes per seed, without resampling which label was true. Each case contributes both priors, same prior is not imputed to field games. Primary report both deltas, bootstrap paired seeds within load, 10000 draws, simultaneous 95 percent Bonferroni percentile bands for two comparisons. Report both signs and bands even if inconclusive, plus the observed break-even and its uncertainty. Fixed 48 starts and no optional stopping. No new model calls attributed to this replay."))


def play(c,b,env):
    info=c["groups"][b];state=env.reset_episode()
    trace=[[0,state["positions"]["A"],state["positions"]["B"]]]
    old=[env.visit(r["board"],c["old"]) for r in info["roles"]] if b.endswith("move") else []
    cmds=[];horizon=max(r["deadline"] for r in info["roles"])
    while trace[-1][0]<=25*horizon:
        s=env.observe()
        if s["tick"]<=trace[-1][0]:continue
        trace.append([s["tick"],s["positions"]["A"],s["positions"]["B"]])
        if not cmds and s["tick"]>=25*info["delay"]:
            cmds=[env.visit(r["board"],info["label"]) for r in info["roles"]]
    return dict(seed=c["seed"],branch=b,observations=trace,cells=env.checkpoints,commands=cmds,initial=old,
                episode=env.episode_id,engine_start_tick=state["engine_tick"])


def score():
    reg=read(OUT/"registration.json")
    bank={g["id"]:g for c in prepared() for name,g in c["groups"].items() if name!="none"}
    rows=[]
    for c in reg["cases"]:
        row=dict(seed=c["seed"],load=c["load"])
        for arm,info in c["groups"].items():
            orig=bank[info["id"]]
            assert all(orig[k]==info[k] for k in ("delay","label","expected")) and orig["label"]==orig["expected"]
            tr=read(OUT/f"{c['seed']}-{arm}.json")
            obs=tr["observations"]
            assert tr["seed"]==c["seed"] and tr["branch"]==arm and obs[0]==[0,[8,8],[24,8]]
            assert all(a[0]<b[0] for a,b in zip(obs,obs[1:])) and obs[-1][0]>25*max(r["deadline"] for r in info["roles"])
            assert [r["role"] for r in tr["initial"]]==(list("AB") if arm.endswith("move") else [])
            assert all(r["checkpoint"]==c["old"] and r["tick"]==0 for r in tr["initial"])
            assert [r["role"] for r in tr["commands"]]==(list("AB") if obs[-1][0]>=25*info["delay"] else [])
            assert all(r["checkpoint"]==info["label"] and r["tick"]>=25*info["delay"] for r in tr["commands"])
            row[arm]=len(holds(c,arm,obs,tr["cells"]))
        rows.append(row)
    with (OUT/"decisions.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    def effects(rr):
        return [sum(r[e+"-park"]-r[e+"-move"] for r in rr)/(2*len(rr)) for e in ("revise","renew")]
    a,b=effects(rows);rng=random.Random(921551)
    draws=[effects(rng.choices(rows[::2],k=24)+rng.choices(rows[1::2],k=24)) for _ in range(10000)]
    summaries={}
    for p in reg["probs"]:
        values=sorted((1-p)*x+p*y for x,y in draws)
        summaries[str(p)]=dict(delta=(1-p)*a+p*b,simultaneous_interval=[values[124],values[9874]])
    cutoffs=sorted(x/(x-y) for x,y in draws if x>0>y)
    out=dict(priors=summaries,threshold_train=reg["threshold"],threshold_test=a/(a-b) if a>0>b else None,
             threshold_interval_conditional=[cutoffs[int(.025*len(cutoffs))],cutoffs[int(.975*len(cutoffs))]] if cutoffs else None,
             bootstrap_interior=len(cutoffs),n=48,effects=[a,b],
             totals={arm:sum(r[arm] for r in rows) for arm in reg["cases"][0]["groups"]})
    write(OUT/"summary.json",out);print(json.dumps(out,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("cmd",choices=["register","collect","score"]);p.add_argument("--engines",type=Path);a=p.parse_args()
    if a.cmd=="collect":collect(read(OUT/"registration.json"),a.engines,OUT,play)
    else:{"register":register,"score":score}[a.cmd]()
