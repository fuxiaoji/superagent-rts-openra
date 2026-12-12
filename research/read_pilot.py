"""Independently score each registered deadline from native positions."""
import argparse
import csv
import json
from pathlib import Path

root=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--study",choices=["native-pilot","wake-transfer-r2"],default="native-pilot")
study=parser.parse_args().study
base=root/study
reg=json.loads((base/"registration.json").read_text())
rows=[]
for case in reg["scenarios"]:
    for arm in reg["arms"]:
        r=json.loads((base/f"{case['seed']}-{arm}"/"result.json").read_text())
        assert len(r["checkpoints"])==len(case["checkpoints"])
        assert not r["failure"] and r["end_tick"]>=25*case["duration"]
        obs=r["observations"]
        assert all(a["tick"]<b["tick"] for a,b in zip(obs,obs[1:]))
        tasks=case["checkpoints"]
        delays=[]
        hits=0
        for check, scored in zip(tasks,r["checkpoints"]):
            role=check["role"]
            cell=case["checkpoints_by_role"][role][check["expected"]]
            ticks=[o["tick"] for o in obs if check["release"]<=o["tick"]/25<=check["time"] and o["positions"][role]==cell]
            assert bool(ticks)==scored["correct"]
            assert min(ticks,default=None)==scored["first_arrival_tick"]
            delays.append((ticks[0]/25 if ticks else check["time"])-check["release"])
            hits+=bool(ticks)
        misses=sum(e.get("error")=="no archived reply for this wording" for e in r["trace"] if e["kind"] in {"return","after_horizon"})
        rows.append(dict(service_misses=misses,seed=case["seed"],family=case["family"],arm=arm,correct=hits,total=len(tasks),
                         calls=r["calls"],tps=r["ticks_per_second"],mean_delay=sum(delays)/len(delays),
                         distinct_wave_delay=sum(delays[2:4])/2))
output="native-sessions.csv" if study=="native-pilot" else "transfer-sessions.csv"
with (root/"data"/output).open("w",newline="") as out:
    w=csv.DictWriter(out,fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
for family in sorted({r["family"] for r in rows}):
    for arm in reg["arms"]:
        sub=[r for r in rows if r["family"]==family and r["arm"]==arm]
        print(family,arm,sum(r["correct"] for r in sub),round(sum(r["mean_delay"] for r in sub)/len(sub),2),round(sum(r["distinct_wave_delay"] for r in sub)/len(sub),2))

