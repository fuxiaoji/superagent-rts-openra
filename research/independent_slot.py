"""Prospective census of independent schedules with paired native branches for every disagreement."""
import argparse
import csv
import math
import random
import statistics
from datetime import datetime, timezone
from pathlib import Path

from shared_slot import BANK, BASE, read, write, collect, holds, actions

OUT=BASE/"independent-slot"
N=2048


def boolean_choice(groups):
    return min(groups,key=lambda g:(-any(r["deadline"]-r["dwell"]>=8.156 for r in groups[g]["roles"]),
                                     min(r["deadline"] for r in groups[g]["roles"]),g))


def register():
    OUT.mkdir(exist_ok=True)
    path=OUT/"registration.json"
    if path.exists():
        return
    sources=read(BANK/"registration.json")["cases"]
    cases=[]
    for index in range(N):
        seed=896001+index
        rng=random.Random(seed)
        roles=[dict(deadline=rng.randint(5,18),dwell=rng.randint(0,6)) for _ in range(3)]
        rng.shuffle(roles)
        shared_boards=["A","B"]
        rng.shuffle(shared_boards)
        for r,board in zip(roles,[*shared_boards,rng.choice("AB")]):
            r["board"]=board
        old=rng.choice(sources)
        model=rng.choice(["glm-5.3-flash","minimax-m3.1-flash"])
        source_roles=["A","B"]
        rng.shuffle(source_roles)
        groups={}
        for g,selected,role in zip(["shared","single"],[roles[:2],roles[2:]],source_roles):
            receipt=read(BANK/f"{old['seed']}-{model}-{role}.json")
            event=next(e for e in old["events"] if e["role"]==role)
            expected=next(e["expected"] for e in old["checkpoints"] if e["role"]==role)
            groups[g]=dict(roles=selected,bank_role=role,question=event["request"],label=receipt.get("compiled_sign"),
                           expected=expected,provider_id=receipt["reply"]["id"],delay=receipt["finished"]-receipt["started"])
        order=["single","shared"];rng.shuffle(order)
        cases.append(dict(seed=seed,model=model,bank_seed=old["seed"],groups=groups,order=order))
    reg=dict(registered_utc=datetime.now(timezone.utc).isoformat(),cases=cases,
             protocol="New fixed independent sample of 2,048 schedules, independent integer deadline U[5,18] and dwell U[0,6] for each of three subscribers; seeds 896001..898048. Assign one of two recorded services and a pair of prompts from the previous answer bank uniformly, ignoring their labels and latency. Replay each branch's actual recorded label (including invalid or wrong) and its own recorded service duration as native ticks at 25Hz. Neither policy accesses these records when ranking. Compare coverage to the Boolean feasible-group rule with identical tie order. Both policies can reuse a reply. Execute BOTH counterfactual branches of EVERY disagreement from reset. A policy agreement has identically zero paired difference under the common-branch comparison, regardless of unknown absolute reward. No absolute success rate can be calculated over unplayed agreements. No optional stopping. Primary: mean signed difference in timely subscribers per schedule across all 2,048, include all structural zeros. Report conditional difference too. Two-sided exact paired sign test, zeros omitted. Technical acquisition failures only are retried. Model-specific differences are descriptive and conditional on these two fixed answer banks.")
    write(path,reg)


def differing(c):
    return actions(c)["Coverage"]!=boolean_choice(c["groups"])


def score(reg):
    cases=reg["cases"]
    assert len(cases)==N and len(set(c["seed"] for c in cases))==N
    rows=[]
    answer_cells={}
    service_times=[]
    for c in cases:
        groups=c["groups"]
        a=actions(c)["Coverage"]; b=boolean_choice(groups)
        row=dict(seed=c["seed"],model=c["model"],coverage=a,boolean=b,measured=int(a!=b),shared="",single="",delta=0)
        if a!=b:
            for g,info in groups.items():
                r=read(OUT/f"{c['seed']}-{g}.json")
                sample=read(BANK/f"{c['bank_seed']}-{c['model']}-{info['bank_role']}.json")
                assert info["provider_id"]==sample["reply"]["id"] and info["label"]==sample.get("compiled_sign")
                assert info["delay"]==sample["finished"]-sample["started"]
                obs=r["observations"]
                assert r["seed"]==c["seed"] and r["group"]==g
                assert all(x[0]<y[0] for x,y in zip(obs,obs[1:]))
                assert obs[-1][0]>25*max(o["deadline"] for o in info["roles"])
                served=info["roles"] if info["label"] is not None and obs[-1][0]>=25*info["delay"] else []
                assert sorted(o["role"] for o in r["commands"])==sorted(o["board"] for o in served)
                assert all(o["checkpoint"]==info["label"] and o["tick"]>=25*info["delay"] for o in r["commands"])
                row[g]=len(holds(c,g,obs,r["cells"]))
            row["delta"]=row[a]-row[b]
            pattern="/".join("correct" if groups[g]["label"]==groups[g]["expected"] else "other" for g in ("shared","single"))
            cell=answer_cells.setdefault(pattern,dict(n=0,delta=0))
            cell["n"]+=1
            cell["delta"]+=row["delta"]
            service_times.extend(info["delay"] for info in groups.values())
        rows.append(row)
    with (OUT/"decisions.csv").open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    ds=[r["delta"] for r in rows]; seen=[r for r in rows if r["measured"]]
    pos=sum(x>0 for x in ds);neg=sum(x<0 for x in ds);count=pos+neg
    m={d:sum(d-h>=8.156 for h in range(7)) for d in range(5,19)}
    numerator=sum(m[d]*sum(n for e,n in m.items() if e>d)**2 for d in m)
    rng=random.Random(893650)
    # Multinomial sampling of the observed paired differences using their full 2,048-row distribution.
    support=sorted(set(ds))
    draws=rng.choices
    weights=[ds.count(s) for s in support]
    samples=sorted(sum(draws(support,weights=weights,k=N))/N for _ in range(10000))
    out=dict(schedules=N,disagree=len(seen),agreements=N-len(seen),coverage=sum(r[r["coverage"]] for r in seen),
             boolean=sum(r[r["boolean"]] for r in seen),positive=pos,negative=neg,measured_ties=len(seen)-count,
             mean=statistics.mean(ds),conditional=sum(ds)/len(seen),interval=[samples[249],samples[9749]],
             sign_p=min(1,2*sum(math.comb(count,j) for j in range(min(pos,neg)+1))/2**count),
             exact_disagreements=numerator,exact_space=98**3,answer_cells=answer_cells,
             replay_latency_s=[min(service_times),statistics.median(service_times),max(service_times)],
             models={model:dict(n=sum(r["model"]==model for r in seen),delta=sum(r["delta"] for r in seen if r["model"]==model))
                     for model in ["glm-5.3-flash","minimax-m3.1-flash"]})
    write(OUT/"summary.json",out);print(out,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["register","collect","score"])
    parser.add_argument("--engines",type=Path)
    args=parser.parse_args()
    if args.command=="register":
        register()
    else:
        reg=read(OUT/"registration.json")
        if args.command=="collect":
            selected=[c for c in reg["cases"] if differing(c)]
            print("Native branch pairs required",len(selected),flush=True)
            collect(dict(cases=selected),args.engines,OUT)
        else:
            score(reg)
