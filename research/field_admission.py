"""Audit admitted simultaneous requests and two live economic subscribers."""
import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

from shared_slot import BASE, read, write

ROOT=BASE.parents[1]
OUT=BASE/"field-admission"
FIELDS=("cash","ore","harvester_count","power_provided","power_drained")
GROUPS=("periodic","event","program")


def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def rows_to_csv(path,rows):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)


def export():
    OUT.mkdir(exist_ok=True)
    admissions=[]
    for seed in range(880301,880325):
        for arm in GROUPS:
            d=ROOT/"multi-model/wake-full"/f"{seed}-{arm}"
            results={}
            dispatch={}
            for line in (d/"events.jsonl").open(encoding="utf-8"):
                e=json.loads(line)
                if e["kind"]=="model_result": results[e["request_id"]]=e
                if e["kind"]=="model_request": dispatch[e["request_id"]]=e
            for rid,q in dispatch.items():
                request=read(d/f"{rid}-request.json")
                req=request["request"]; state=req["state"]; role=req["role"]
                result=results.get(rid,{})
                accepted=bool(result.get("accepted"))
                plan=result.get("applied_plan",{}).get(role,{}) if accepted else {}
                if role=="strategy":
                    prior=state["strategy"]
                    keys=["objective"]
                elif role=="logistics":
                    prior=state["economy_plan"]
                    keys=["harvester_target","refinery_target","reserve","unit_targets","tech_level"]
                else:
                    prior=dict(state["tactics_plan"])
                    target=prior.get("target")
                    if isinstance(target,dict):
                        coords=[target.get("x"),target.get("y")]
                    else:
                        coords=target or [None,None]
                    prior.update(target_x=coords[0],target_y=coords[1])
                    keys=["mode","target_x","target_y","unit_ids","squad_size"]
                fields=[k for k in keys if k in plan and plan[k]!=prior.get(k)]
                previous=state.get("python_programs") or {}
                new_program=any(v["sha256"]!=(previous.get(r) or {}).get("sha256")
                                for r,v in (result.get("installed_python_programs") or {}).items() if v and v.get("sha256"))
                eco={k:state["economy"].get(k) for k in FIELDS}
                eco["refineries"]=sum(b.get("type")=="proc" for b in state["buildings"])
                admissions.append(dict(seed=seed,arm=arm,id=rid,tick=req["observation_tick"],role=role,
                    reason=req["wake_reason"],prompt_hash=digest(request["messages"]),economy_hash=digest(eco),
                    result=int(bool(result)),accepted=int(accepted),fields="|".join(fields),
                    new_program=int(new_program),changed=int(bool(fields or new_program)),
                    worker_wait=round(result["worker_started_wall_s"]-q["wall_s"],4) if "worker_started_wall_s" in result else "",
                    service=round(result["worker_finished_wall_s"]-result["worker_started_wall_s"],4) if "worker_started_wall_s" in result else "",
                    delivery=round(result["wall_s"]-result["worker_finished_wall_s"],4) if "worker_finished_wall_s" in result else ""))
    rows_to_csv(OUT/"admissions.csv",admissions)
    economy=[]
    for seed in [97201,97202]:
        for arm in ["Join","Shared"]:
            d=ROOT/"live-llm/crossfire"/f"{seed}-{arm}"
            ev=[json.loads(x) for x in (d/"economic-events.jsonl").read_text().splitlines()]
            calls={r["call"]:r for r in map(json.loads,(d/"economic-calls.jsonl").open())}
            ticks={r["tick"] for r in ev if r["event"]=="apply"}
            at={}
            for row in map(json.loads,gzip.open(d/"legal-observations.jsonl.gz","rt")):
                if row["tick"] not in ticks: continue
                v=row["view"]
                at[row["tick"]]={**{k:v["economy"][k] for k in FIELDS},"refineries":sum(b["type"]=="proc" for b in v["buildings"])}
            for r in ev:
                if r["event"]!="apply":continue
                call=calls[r["call"]]
                original=call["context"]["snapshot"]
                now=at.get(r["tick"])
                economy.append(dict(seed=seed,arm=arm,call=r["call"],id=call["reply"]["id"],
                    dispatch=r["dispatch_tick"],tick=r["tick"],role=r["role"],field=r["field"],
                    before=r["before"],after=r["after"],old=digest(original),current=digest(now) if now else "",
                    changed_fields="|".join(k for k in original if now and original[k]!=now[k])))
    rows_to_csv(OUT/"economic-applications.csv",economy)


def score():
    rows=list(csv.DictReader((OUT/"admissions.csv").open()))
    groups=defaultdict(list);train=defaultdict(list)
    for r in rows:
        groups[r["seed"],r["arm"],r["tick"]].append(r)
        if int(r["seed"])<=880312:
            train[r["arm"],r["role"]].append(r)
    def rate(row,key):
        sample=train[row["arm"],row["role"]]
        return (1+sum(int(r[key]) for r in sample))/(2+len(sample))
    sessions=[rr for rr in groups.values() if len(rr)>1]
    test=[rr for rr in sessions if int(rr[0]["seed"])>880312]
    choices=[]
    for rr in test:
        first=rr[0]
        out=dict(seed=first["seed"],arm=first["arm"],tick=first["tick"],requests=len(rr))
        for name,key in [("accepted","accepted"),("change","changed"),("recorded",None)]:
            pick=max(rr,key=lambda r:rate(r,key)) if key else first
            out[name]=int(pick["changed"]);out[name+"_id"]=pick["id"]
        choices.append(out)
    rows_to_csv(OUT/"opportunities.csv",choices)
    ec=list(csv.DictReader((OUT/"economic-applications.csv").open()))
    joined=defaultdict(list)
    for r in ec:
        if r["arm"]=="Join":joined[r["seed"],r["tick"],r["call"]].append(r)
    def dist(k):
        return {a:round(sorted(float(r[k]) for r in rows if r["arm"]==a and r[k])[int(.95*(sum(r["arm"]==a and bool(r[k]) for r in rows)-1))],3) for a in GROUPS}
    out=dict(requests=len(rows),ticks=len(groups),multi=len(sessions),admitted_multi=sum(map(len,sessions)),
             matched_economy=sum(len({r["economy_hash"] for r in rr})==1 for rr in sessions),
             exact_share=sum(len({r["prompt_hash"] for r in rr})<len(rr) for rr in sessions),
             missing_results=sum(r["result"]=="0" for r in rows),test=len(test),
             changes={k:sum(r[k] for r in choices) for k in ("recorded","accepted","change")},
             test_by_seed={s:sum(r["change"]-r["accepted"] for r in choices if r["seed"]==s) for s in sorted({r["seed"] for r in choices})},
             request_to_start_p95=dist("worker_wait"),service_p95=dist("service"),return_p95=dist("delivery"),
             applications=len(ec),setting_changes=sum(r["before"]!=r["after"] for r in ec),
             located=sum(bool(r["current"]) for r in ec),version_changed=sum(r["current"]!=r["old"] and bool(r["current"]) for r in ec),
             joined_groups=len(joined),joined_changes=dict(Counter(sum(r["before"]!=r["after"] for r in rr) for rr in joined.values())))
    write(OUT/"summary.json",out)
    print(json.dumps(out,indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["export","score"])
    {"score":score,"export":export}[parser.parse_args().command]()
