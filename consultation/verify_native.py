"""Re-score all native samples and verify recorded-response provenance."""
from collections import Counter
from math import ceil
from pathlib import Path

from native_check import OUT, SOURCE, ARMS, BUDGET, HZ, STEP, DWELL, episode, read, write


def reached(samples, role, release, cutoff, target):
    first=last=None
    for tick,positions in samples:
        if tick>cutoff:
            break
        if tick<release:
            continue
        if positions[role]==target:
            if last is None or tick-last>10:
                first=tick
            last=tick
            if tick-first>=DWELL:
                return True
        else:
            first=last=None
    return False


def audit():
    design=read(OUT/"design.json")
    counts=Counter()
    for item in design["cases"]:
        seed=item["seed"]
        scene=episode(seed,"informative")
        for record in item["replies"].values():
            path=SOURCE/"factor-confirmation/answer-bank"/(
                f"{record['bank_seed']}-{record['model']}-{record['bank_role']}.json")
            source=read(path)
            assert source["reply"]["id"]==record["provider_id"]
            assert source["compiled_sign"]==record["label"]
            assert source["finished"]-source["started"]==record["latency_s"]
        for arm in ARMS:
            row=read(OUT/f"{seed}-{arm}.json")
            trace=row["trace"]
            samples=row["samples"]
            saved={}
            consulted=[]
            all_tasks=scene.first+scene.later
            for event in trace:
                if event["kind"]=="consult":
                    assert not consulted, "worker overlapped"
                    consulted.append(event)
                    assert event["source"]==item["replies"][str(event["key"])]["provider_id"]
                elif event["kind"]=="return":
                    start=consulted.pop()
                    assert event["key"]==start["key"]
                    assert event["tick"]>=start["tick"]+ceil(start["latency_s"]*HZ)
                    saved[event["key"]]=event["tick"]
                else:
                    task=all_tasks[event["goal"]]
                    assert event["queued"] and task.key in saved and saved[task.key]<=event["tick"]
                    assert task.release*STEP<=event["tick"]<=task.cutoff*STEP
                    assert not (scene.arrived and event["tick"]>=scene.reveal*STEP and
                                task.role in scene.replaced and event["goal"]<len(scene.first))
            assert not consulted and row["calls"]==sum(e["kind"]=="consult" for e in trace)<=BUDGET
            goals=row["goals"]
            assert len(goals)==2
            for goal in goals:
                task=goal["task"]
                observed=reached(samples,"AB"[task["role"]],task["release"]*STEP,
                                 task["deadline"]*STEP,goal["target"])
                assert observed==goal["completed"]
            counts.update(sessions=1,positions=len(samples),goals=len(goals),replayed_calls=row["calls"])
    return dict(counts)


if __name__=="__main__":
    result=audit()
    print(result)
    write(OUT/"audit.json",result)
