"""Descriptive interactions and sensitivity checks on recorded native outcomes."""
import csv
import json
import statistics
import random
from pathlib import Path
from shared_slot import actions

BASE = Path(__file__).resolve().parents[1]/"multi-model/model-extension"
SLOT = BASE/"shared-slot"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def csvrows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def conditional_effects():
    folder=BASE/"factor-confirmation"
    cases=read(folder/"answer-bank/registration.json")["cases"]
    outcome={(int(r["seed"]),r["model"],r["arm"],int(r["delay_s"])):int(r["reached"])
             for r in csvrows(folder/"trials.csv")}
    results={}
    for model in ["glm-5.3-flash","minimax-m3.1-flash"]:
        for family in ["tight","generous"]:
            seeds=[c["seed"] for c in cases if c["family"]==family]
            def avg(arm,delay):
                return statistics.mean(outcome[s,model,arm,delay] for s in seeds)
            select={d:avg("Coverage",d)-avg("EDF",d) for d in (1,8)}
            repair={True:[],False:[]}
            for case in (c for c in cases if c["seed"] in seeds):
                s=case["seed"]
                roles=sorted(case["events"],key=lambda e:(e["deadline"],e["role"]))
                for arm in ("EDF","Coverage"):
                    selected=roles[0] if arm=="EDF" else min(roles,key=lambda e:(-(e["deadline"]-e["time"]>=8.156),e["deadline"],e["role"]))
                    role=selected["role"]
                    answer=read(folder/"answer-bank"/f"{s}-{model}-{role}.json").get("compiled_sign")
                    expected=next(c["expected"] for c in case["checkpoints"] if c["role"]==role)
                    for d in (1,8):
                        repair[answer==expected].append(outcome[s,"oracle",arm,d]-outcome[s,model,arm,d])
            results[f"{family}/{model}"]=dict(seeds=len(seeds),choice_at_1=select[1],choice_at_8=select[8],
                speed_edf=avg("EDF",1)-avg("EDF",8),speed_coverage=avg("Coverage",1)-avg("Coverage",8),
                choice_delay_interaction=select[8]-select[1],
                repair_by_correctness={str(k):dict(cells=len(v),change=statistics.mean(v) if v else None) for k,v in repair.items()})
    return results


def sensitivity():
    reg=read(SLOT/"registration.json")
    rows={int(r["seed"]):r for r in csvrows(SLOT/"decisions.csv")}
    results={}
    for name in ["stratified","independent","all"]:
        cases=[c for c in reg["cases"] if name=="all" or c["workload"]==name]
        totals={str(t):0 for t in [6,8.156,10]}
        totals["expected"]=0
        totals["any_feasible"]=0
        totals["strict_disagreements"]=0
        for c in cases:
            choices=c["groups"]
            for t in [6,8.156,10]:
                g=actions(c,t)["Coverage"]
                totals[str(t)]+=int(rows[c["seed"]][g])
            counts={g:sum(r["deadline"]-r["dwell"]>=8.156 for r in choices[g]["roles"]) for g in choices}
            earliest={g:min(r["deadline"] for r in choices[g]["roles"]) for g in choices}
            possible=min(choices,key=lambda g:(-bool(counts[g]),earliest[g],g))
            totals["any_feasible"]+=int(rows[c["seed"]][possible])
            totals["strict_disagreements"]+=int(possible!=actions(c)["Coverage"])
            def rank(g):
                roles=choices[g]["roles"]
                predicted=sum(r["deadline"]-r["dwell"]>=delay+3 for delay in (3,5,7) for r in roles)
                return -predicted,min(r["deadline"] for r in roles),g
            totals["expected"]+=int(rows[c["seed"]][min(choices,key=rank)])
        results[name]=totals
    return results


def wake_windows():
    folder=BASE.parent/"wake-full"
    matches=csvrows(folder/"matches.csv")
    calls=csvrows(folder/"calls.csv")
    published={(int(r["seed"]),r["arm"]):int(r["calls"]) for r in csvrows(folder/"matched-window.csv")}
    seeds=sorted({int(r["seed"]) for r in matches})
    counts={}
    for seed in seeds:
        stop=min([15000]+[int(r["tick"]) for r in matches if int(r["seed"])==seed])
        for arm in ("program","event","periodic"):
            counts[seed,arm]=sum(int(r["seed"])==seed and r["arm"]==arm and int(r["tick"])<=stop for r in calls)
    assert counts==published
    results={}
    for arm in ("periodic","event"):
        def saving(sample):
            return 100*(1-sum(counts[s,"program"] for s in sample)/sum(counts[s,arm] for s in sample))
        rng=random.Random(20261123)
        values=sorted(saving(rng.choices(seeds,k=len(seeds))) for _ in range(10000))
        results[arm]=dict(reduction=saving(seeds),interval=[values[249],values[9749]])
    return results


def main():
    out=dict(answer_delay=conditional_effects(),duration_sensitivity=sensitivity(),wake_openings=wake_windows())
    (SLOT/"sensitivity.json").write_text(json.dumps(out,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
