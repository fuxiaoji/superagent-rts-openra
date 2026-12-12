"""Case-level paired statistics for the actual civilian checkpoint arrivals."""
from __future__ import annotations

import argparse
import csv
import itertools
import json
from collections import Counter
from pathlib import Path

import numpy as np


def _interval(delta, families, rng):
    strata = [np.flatnonzero(families == family) for family in sorted(set(families))]
    draws = np.concatenate([rng.choice(idx, (20000, len(idx)), replace=True) for idx in strata], axis=1)
    return np.quantile(delta[draws].mean(axis=1), [.025,.975]).tolist()


def _sign_flip(delta, rng):
    observed = abs(delta.mean())
    if len(delta) <= 16:
        # Enumerate the paired-label exchangeability null for small pilots.
        signs = np.array(list(itertools.product((-1.,1.), repeat=len(delta))))
        simulated = np.abs((signs*delta).mean(axis=1))
        return float(np.count_nonzero(simulated >= observed-1e-12)/len(simulated)), "exact_sign_flip"
    n=100000
    signs = rng.choice([-1,1], (n,len(delta)))
    simulated = np.abs((signs*delta).mean(axis=1))
    return float((1+np.count_nonzero(simulated >= observed-1e-12))/(n+1)), "mc_sign_flip_100000"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def analyze(batch: Path) -> dict:
    reg=_read(batch/"registration.json")
    cases=reg["cases"]
    arms=reg["arms"]
    rng=np.random.default_rng(825321)
    families=np.array([c["family"] for c in cases])
    records={}
    checkpoints=[]
    missing=[]
    ledger=batch/"ledger.jsonl"
    actual_calls=Counter()
    spend_by_arm=Counter()
    origin={}
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            rec=json.loads(line)
            if rec["event"]=="dispatch":
                origin[rec["call"]]=rec["context"]["arm"]
                actual_calls[rec["context"]["arm"]]+=1
            elif rec["event"]=="result" and rec["call"] in origin:
                spend_by_arm[origin[rec["call"]]]+=rec["cost_upper"]

    for case in cases:
        for arm in arms:
            path=batch/f"{case['seed']}-{case['family']}-{arm}"/"result.json"
            if path.exists():
                rec=_read(path)
                if len(rec["checkpoints"])!=len(case["checkpoints"]):
                    raise ValueError(f"missing scored task {path}")
            else:
                # A missing session remains explicitly missing in the report,
                # with no observed arrivals in the conservative all-registered
                # outcome. A separate paired complete-case sensitivity follows.
                rec=dict(seed=case["seed"],family=case["family"],arm=arm,
                         checkpoints=[dict(x,correct=False,first_arrival_tick=None) for x in case["checkpoints"]],
                         trace=[],total=len(case["checkpoints"]),correct=0,all_correct=False,
                         calls=0,cache_hits=0,cross_tab_hits=0,failure="missing_result",
                         ticks_per_second=None)
                missing.append(str(path.parent.name))
            records[(case["seed"],arm)]=rec
            installations={(e["role"],e["version"]):e for e in rec["trace"]
                           if e["kind"] in ("local_install","model_install","cache_hit")}
            for j, item in enumerate(rec["checkpoints"]):
                t=(item["first_arrival_tick"]/25 if item["first_arrival_tick"] is not None else None)
                final=next(e for e in case["events"] if e["role"]==item["role"] and e["version"]==item["version"])
                install=installations.get((item["role"],item["version"]))
                # Direct compiled label is diagnostic; a prior continuing plan
                # can satisfy a new task independently of final compilation.
                exact=bool(install and install["game_s"]<=item["time"] and install["checkpoint"]==item["expected"])
                checkpoints.append(dict(seed=case["seed"],family=case["family"],arm=arm,checkpoint=j,
                        role=item["role"],version=item["version"],phase=int(final["time"]//case["phase_s"]),
                        release=item["release"],deadline=item["time"],expected=item["expected"],
                        correct=int(item["correct"]),exact_install=int(exact),arrival_s=t,
                        elapsed_to_arrival_s=t-item["release"] if t is not None else None,
                        restricted_elapsed_s=t-item["release"] if t is not None else item["time"]-item["release"],
                        failure=rec.get("failure")))

    with (batch/"checkpoints.csv").open("w",encoding="utf-8",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=list(checkpoints[0]))
        writer.writeheader()
        writer.writerows(checkpoints)

    methods={}
    per_case={}
    per_case_perfect={}
    for arm in arms:
        rows=[records[(c["seed"],arm)] for c in cases]
        outcomes=[r for r in checkpoints if r["arm"]==arm]
        rates=np.array([r["correct"]/r["total"] for r in rows])
        per_case[arm]=rates
        perfect=np.array([int(r["all_correct"]) for r in rows],dtype=float)
        per_case_perfect[arm]=perfect
        clocks=[r["ticks_per_second"] for r in rows if r.get("ticks_per_second") is not None]
        hits=Counter(e.get("origin") for r in rows for e in r["trace"] if e["kind"]=="cache_store")
        dispositions=Counter(e["disposition"] for r in rows for e in r["trace"] if e["kind"]=="return")
        hit_origin=Counter()
        by_case_failure=Counter(r["failure"] for r in rows if r.get("failure"))
        for row in rows:
            stores={e.get("call"):e.get("origin") for e in row["trace"] if e["kind"]=="cache_store"}
            for e in row["trace"]:
                if e["kind"]=="cache_hit":
                    hit_origin[stores.get(e.get("origin_call"),"unknown_origin")]+=1
        mean_time=float(np.mean([p["restricted_elapsed_s"] for p in outcomes]))
        successes=[p["elapsed_to_arrival_s"] for p in outcomes if p["elapsed_to_arrival_s"] is not None]
        methods[arm]=dict(score=float(rates.mean()),correct=sum(r["correct"] for r in rows),
                          opportunities=sum(r["total"] for r in rows),perfect=int(perfect.sum()),
                          perfect_rate=float(perfect.mean()),exact_installs=sum(p["exact_install"] for p in outcomes),
                          calls_attempted=sum(r["calls"] for r in rows),actual_calls=actual_calls[arm],
                          cost_upper=spend_by_arm[arm],cache_hits=sum(r["cache_hits"] for r in rows),
                          cross_tab_hits=sum(r["cross_tab_hits"] for r in rows),cache_store_origins=dict(hits),
                          cache_hit_origins=dict(hit_origin),dispositions=dict(dispositions),
                          failures=dict(by_case_failure),completed_sessions=len(rows)-sum(by_case_failure.values()),
                          restricted_mean_elapsed_s=mean_time,
                          mean_success_elapsed_s=float(np.mean(successes)) if successes else None,
                          family={f:float(rates[families==f].mean()) for f in sorted(set(families))},
                          phase=[float(np.mean([p["correct"] for p in outcomes if p["phase"]==i])) for i in range(3)],
                          ci=_interval(rates,families,rng),perfect_ci=_interval(perfect,families,rng),
                          tps_min=min(clocks) if clocks else None,tps_max=max(clocks) if clocks else None)

    tests={}
    if "Shared" in arms:
        for arm in arms:
            if arm=="Shared":
                continue
            delta=per_case["Shared"]-per_case[arm]
            p,test=_sign_flip(delta,rng)
            valid=[i for i,c in enumerate(cases) if not records[(c["seed"],"Shared")].get("failure")
                   and not records[(c["seed"],arm)].get("failure")]
            perfect_delta=per_case_perfect["Shared"]-per_case_perfect[arm]
            tests[arm]=dict(delta=float(delta.mean()),ci=_interval(delta,families,rng),p=p,test=test,
                            wins=int((delta>1e-12).sum()),ties=int((np.abs(delta)<=1e-12).sum()),losses=int((delta< -1e-12).sum()),
                            joint_success_delta=float(perfect_delta.mean()),
                            joint_success_ci=_interval(perfect_delta,families,rng),
                            complete_case_n=len(valid),
                            complete_case_delta=float(delta[valid].mean()) if valid else None)
        maximum=0.0
        for rank,name in enumerate(sorted(tests,key=lambda x:tests[x]["p"])):
            maximum=max(maximum,(len(tests)-rank)*tests[name]["p"])
            tests[name]["p_holm"]=min(1.,maximum)
    result=dict(n_cases=len(cases),opportunities_per_case=len(cases[0]["checkpoints"]),
                scheduled_sessions=len(cases)*len(arms),missing_sessions=missing,
                methods=methods,paired_shared=tests,calls=sum(actual_calls.values()),
                cost_upper=sum(spend_by_arm.values()),
                denominator="all registered cases; unobserved arrivals count as not achieved; failures and missing sessions separately retained",
                time_metric="restricted elapsed time from final release to first actual observed arrival, otherwise full available interval",
                complete_case_sensitivity="pairwise complete sessions with no recorded failure; descriptive comparison")
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    args=parser.parse_args()
    result=analyze(args.batch)
    (args.batch/"analysis.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(result,indent=2,ensure_ascii=False))


if __name__=="__main__":
    main()

