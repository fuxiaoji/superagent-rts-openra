"""Rebuild full-game mechanism evidence from request envelopes and runner events."""
import argparse
import csv
import json
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from pathlib import Path


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def write_csv(path, rows):
    with path.open("w", encoding="utf8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def extract(d):
    events = defaultdict(list)
    with (d/"events.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row["kind"] in {"model_request","model_result","python_program_wake","submission"}:
                events[row["kind"]].append(row)
    envelopes = {req["request_id"]:req for req in
                 (read(p)["request"] for p in d.glob("research-*-request.json"))}
    results = {r["request_id"]:r for r in events["model_result"]}
    wakes = {(r["tick"],r["role"]) for r in events["python_program_wake"]}
    command_ticks = sorted(o["tick"] for o in events["submission"] if o["commands"])
    calls = []
    for dispatch in events["model_request"]:
        rid = dispatch["request_id"]
        env = envelopes[rid]
        outcome = results.get(rid,{})
        tick = dispatch["observation_tick"]
        assert (env["role"],env["observation_tick"]) == (dispatch["role"],tick)
        end = outcome.get("completion_tick")
        calls.append(dict(case=d.name, arm=d.name[-1], role=env["role"], request=rid,
                          reason=env["wake_reason"], tick=tick, end=end, release=env["created_wall_s"],
                          start=outcome.get("worker_started_wall_s"), finish=outcome.get("worker_finished_wall_s"),
                          accepted=outcome.get("accepted"), installed=bool(outcome.get("installed_python_programs")),
                          same_tick_wake=(tick,env["role"]) in wakes,
                          command_batches_inside=bisect_left(command_ticks,end)-bisect_right(command_ticks,tick) if end and end>tick else 0))
    finished = [r for r in calls if r["start"] is not None and r["finish"] is not None]
    for r in calls:
        r["overlap_other_role"] = bool(r in finished and any(s["role"]!=r["role"] and
            max(r["start"],s["start"]) < min(r["finish"],s["finish"]) for s in finished))
    report = read(d/"report.json") if (d/"report.json").exists() else {}
    terminal = report.get("terminal") or {}
    status = report.get("status","missing_report")
    classification = ("win" if terminal.get("winner")=="Multi1" else "loss" if terminal.get("winner")=="Multi0"
                      else "missing" if status=="missing_report" else "timeout")
    row = dict(case=d.name, seed=int(d.name.split("-")[0]), arm=d.name[-1], status=classification,
               terminal_tick=terminal.get("tick"), wakes=len(events["python_program_wake"]), dispatches=len(calls),
               completed=len(finished), rate=(report.get("clock") or {}).get("observed_tps"),
               buildings_lost=(report.get("military_outcome") or {}).get("buildings_lost"),
               buildings_killed=(report.get("military_outcome") or {}).get("buildings_killed"))
    return row,calls


def replay(jobs, worker_count):
    # Open-loop capacity comparison, holding observed releases and service times fixed.
    free = [0.0]*worker_count
    waits = []
    for r in sorted(jobs,key=lambda x:(x["release"],x["request"])):
        slot = min(range(worker_count),key=free.__getitem__)
        start = max(free[slot],r["release"])
        free[slot] = start+r["finish"]-r["start"]
        waits.append((r["reason"],start-r["release"]))
    return waits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    parser.add_argument("out",type=Path)
    a=parser.parse_args()
    a.out.mkdir(exist_ok=True,parents=True)
    cases, jobs, panels = [],[],[]
    for folder in sorted(a.batch.glob("95???-[PES]")):
        case,calls=extract(folder)
        cases.append(case)
        jobs.extend(calls)
        if case["status"]!="missing":
            settled=[r for r in calls if r["start"] is not None and r["finish"] is not None]
            for w in (1,2,3):
                delays=replay(settled,w)
                post=[v for reason,v in delays if reason!="initial"]
                panels.append(dict(case=folder.name,workers=w,post_opening=len(post),
                                   queued=sum(v>0.001 for v in post),queue_seconds=sum(post)))
    write_csv(a.out/"matches.csv",cases)
    write_csv(a.out/"calls.csv",jobs)
    write_csv(a.out/"capacity-replay.csv",panels)
    for arm in "PES":
        sub=[r for r in jobs if r["arm"]==arm]
        script=[r for r in sub if r["reason"]=="model_written_script"]
        print(arm,Counter(r["reason"] for r in sub),"script same tick",sum(r["same_tick_wake"] for r in script),
              "script installs",sum(r["installed"] for r in script),"script accepted",sum(r["accepted"] is True for r in script),
              "script movement",sum(r["command_batches_inside"]>0 for r in script),
              "post overlap",sum(r["reason"]!="initial" and r["overlap_other_role"] for r in sub))
    for w in (1,2,3):
        sub=[r for r in panels if r["workers"]==w]
        print("capacity",w,sum(r["post_opening"] for r in sub),sum(r["queued"] for r in sub),round(sum(r["queue_seconds"] for r in sub),2))


if __name__=="__main__":
    main()
