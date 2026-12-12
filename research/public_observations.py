"""Export the figure's legal snapshots and count simultaneous economic-state reads."""
import argparse
import csv
import gzip
import json
import zipfile
from collections import defaultdict
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream",type=Path)
    parser.add_argument("out",type=Path)
    a=parser.parse_args()
    batch=a.upstream/"artifacts/red_alert/research-v32/winrate-01"
    selected=batch/"95204-S"
    static_map=a.upstream/"artifacts/red_alert/g0/20261111-native/source/OpenRA/mods/ra/maps/crossfire.oramap"
    with zipfile.ZipFile(static_map) as z:
        (a.out/"crossfire-preview.png").write_bytes(z.read("map.png"))
    samples=[]
    with gzip.open(selected/"legal-observations.jsonl.gz","rt",encoding="utf8") as f:
        for line in f:
            row=json.loads(line)
            if row["tick"]>1135:break
            if row["tick"]<1075:continue
            unit=next(u for u in row["view"]["units"] if u["actor_id"]==290)
            samples.append([row["tick"],unit["cell_x"],unit["cell_y"]])
    (a.out/"case-motion.json").write_text(json.dumps(samples))
    groups=defaultdict(list)
    for p in sorted(batch.glob("95???-[PES]/research-*-request.json")):
        req=json.loads(p.read_text(encoding="utf8"))["request"]
        if req["wake_reason"]=="initial":continue
        state=req["state"]
        econ=state["economy"]
        facts=tuple(econ[k] for k in ["cash","ore","harvester_count","power_provided","power_drained"])
        facts+=(sum(b["type"]=="proc" for b in state["buildings"]),)
        groups[p.parent.name,req["observation_tick"]].append((req["role"],facts))
        if p.parent==selected and req["request_id"]=="research-00004-logistics":
            frame=dict(tick=req["observation_tick"],cash=econ["cash"],
                       loss=state["metrics"]["harvester_loss"],base_drop=state["metrics"]["base_hp_drop"])
            for name in ("buildings","units"):
                frame[name]=[{k:x[k] for k in ("type","cell_x","cell_y")} for x in state[name]]
            (a.out/"case-frame.json").write_text(json.dumps(frame,indent=2))
    with (a.out/"same-tick-economic-reads.csv").open("w",newline="") as f:
        writer=csv.writer(f);writer.writerow(["case","tick","roles","requests","distinct_economic_tuples"])
        for (case,tick),rows in sorted(groups.items()):
            if len(rows)>1:
                writer.writerow([case,tick,"+".join(r for r,_ in rows),len(rows),len({facts for _,facts in rows})])


if __name__=="__main__":
    main()
