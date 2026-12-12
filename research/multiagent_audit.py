"""Recipient-visible teammate artifacts in the unmodified full-match provider requests."""
import csv
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from shared_slot import BASE,read,write

OUT=BASE/"multiagent-audit"
HIST=BASE.parents[0]/"wake-full"


def extract():
    OUT.mkdir(exist_ok=True)
    games=[]
    for seed in range(880301,880325):
        for arm in ("periodic","event","program"):
            root=HIST/f"{seed}-{arm}"
            results=[e for e in map(json.loads,(root/"events.jsonl").open(encoding="utf8")) if e["kind"]=="model_result"]
            by_id={r["request_id"]:r for r in results}
            rows=[]
            for j in map(json.loads,(root/"model-calls.jsonl").open(encoding="utf8")):
                req=json.loads(j["request"]["messages"][-1]["content"])
                state=req["state"];rid=j["request_id"];role=j["role"];r=by_id.get(rid,{})
                source=[]
                for owner,prog in (state.get("python_programs") or {}).items():
                    if owner==role or not isinstance(prog,dict) or not prog.get("request_id"):continue
                    src=by_id.get(prog["request_id"],{})
                    source.append(dict(owner=owner,id=prog["request_id"],sha=prog.get("sha256"),installed_digest=(src.get("installed_python_programs") or {}).get(owner,{}).get("sha256"),enabled=prog.get("enabled"),output=list((prog.get("last_output") or {}).keys()),
                            install_tick=src.get("completion_tick"),source_accepted=src.get("accepted")))
                rows.append(dict(id=rid,role=role,tick=j["observation_tick"],version=req.get("based_on_strategy_version"),
                    current=state["strategy"].get("objective"),directive=state["strategy"].get("logistics_directive" if role=="logistics" else "tactical_directive","") if role!="strategy" else "",
                    returned=j.get("reply",{}).get("id"),accepted=r.get("accepted"),completed=r.get("completion_tick"),sources=source,
                    strategy_update=(r.get("applied_plan") or {}).get("strategy") if role=="strategy" and isinstance(r.get("applied_plan"),dict) else None,
                    start=r.get("worker_started_wall_s"),finish=r.get("worker_finished_wall_s")))
            games.append(dict(seed=seed,arm=arm,rows=rows))
    write(OUT/"recipient-views.json",games)


def score():
    games=read(OUT/"recipient-views.json")
    totals=Counter();arms={};edges=Counter();stale_cases=[]
    for game in games:
        rr=game["rows"];arm=game["arm"];ac=arms.setdefault(arm,Counter())
        changes=sorted(r["completed"] for r in rr if r["role"]=="strategy" and r["accepted"] and r["completed"] is not None)
        for r in rr:
            totals["provider_requests"]+=1;ac["provider_requests"]+=1
            if r["returned"]:totals["model_replies"]+=1
            downstream=r["role"] in ("logistics","tactics")
            if downstream:
                totals["downstream_requests"]+=1
                if r["version"] and r["directive"]:
                    totals["versioned_directive"]+=1;ac["versioned_directive"]+=1
                if r["completed"] is not None and any(r["tick"]<t<r["completed"] for t in changes):
                    totals["strategy_updated_inflight"]+=1
                    if r["accepted"]:
                        totals["old_snapshot_accepted"]+=1
                        updated=max((x for x in rr if x["role"]=="strategy" and x["accepted"] and r["tick"]<x["completed"]<r["completed"]),key=lambda x:x["completed"])
                        plan=updated["strategy_update"] or {}
                        if plan.get("objective") is not None:
                            same=plan["objective"]==r["current"]
                            totals["same_objective" if same else "changed_objective"]+=1
                            key="logistics_directive" if r["role"]=="logistics" else "tactical_directive"
                            if key in plan:
                                totals["both_fields_equal" if same and plan[key]==r["directive"] else "observable_text_or_objective_change"]+=1
                    stale_cases.append([game["seed"],arm,r["id"],r["tick"],r["completed"],r["accepted"]])
            if r["sources"]:
                totals["peer_artifact_exposed"]+=1;ac["peer_artifact_exposed"]+=1
            for p in r["sources"]:
                assert p["source_accepted"] and p["install_tick"]<=r["tick"] and p["sha"] and p["sha"]==p["installed_digest"]
                edges[p["owner"]+"->"+r["role"]]+=1
            if r["start"] is not None and r["finish"] is not None and any(q is not r and q["role"]!=r["role"] and q["start"] is not None and q["finish"] is not None and max(r["start"],q["start"])<min(r["finish"],q["finish"]) for q in rr):
                totals["overlapping_worker_calls"]+=1;ac["overlapping_worker_calls"]+=1
    result=dict(totals=dict(totals),by_arm=arms,directed_exposures=dict(edges),games=len(games))
    write(OUT/"summary.json",result)
    with (OUT/"version-crossings.csv").open("w",newline="") as f:
        w=csv.writer(f);w.writerow(["seed","wake","id","dispatch_tick","return_tick","accepted"]);w.writerows(stale_cases)
    print(result)


if __name__=="__main__":globals()[sys.argv[1]]()
