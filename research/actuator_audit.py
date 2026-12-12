"""Score the two economic command types and the opening reserve clamp."""
import argparse
import csv
import json
from collections import Counter

from field_slot import OUT,LIVE,ARMS,LOCAL,GROUPS,key_for,read,write,values
from field_transfer import SEEDS,TRANSFER


def conditions():
    return [(s,a) for s in read(OUT/"registration.json")["seeds"] for a in (*ARMS,*LOCAL)]+[(s,a) for s in SEEDS for a in TRANSFER]


def export():
    groups=[]
    for s,a in conditions():
        cmds=[]
        for r in map(json.loads,(LIVE/"field-slot"/f"{s}-{a}"/"events.jsonl").open()):
            if r["kind"]!="submission" or r["tick"]>4500:continue
            for c in r["commands"]:
                if c.get("item_type") in ("proc","harv"):
                    cmds.append(dict(tick=r["tick"],item=c["item_type"],action=c["action"],actor=c["actor_id"]))
        groups.append(dict(seed=s,arm=a,commands=cmds))
    write(OUT/"native-production.json",groups)


def score():
    refs={}
    for filename in ("blind-calls.jsonl","transfer-blind-calls.jsonl"):
        refs[filename]={r["context"]["key"]:r["choice"] for r in map(json.loads,(OUT/filename).open()) if "choice" in r}
    rows=[]
    for cu in read(OUT/"native-production.json"):
        seed=cu["seed"];arm=cu["arm"]
        data=read(OUT/f"{seed}-{arm}.json")
        labels=refs["transfer-blind-calls.jsonl" if seed in SEEDS else "blind-calls.jsonl"]
        by_frame={r["frame"]:r for r in data["events"] if r["kind"]=="return"}
        native={r["tick"]:r for r in data["native"]}
        equal=effective=0
        for r in data["events"]:
            if r["kind"]!="offer":continue
            after=r.get("after",by_frame.get(r["frame"],{}).get("after",r["before"]))
            for g in GROUPS:
                for k,target in values(g,labels[key_for(g,r["snapshot"])]).items():
                    actual=after[k];equal+=int(actual==target)
                    if k=="reserve" and native[r["tick"]]["wall_s"]<180:
                        target=min(150,target);actual=min(150,actual)
                    effective+=int(actual==target)
        counts=Counter((r["item"],r["action"]) for r in cu["commands"])
        rows.append(dict(seed=seed,arm=arm,nominal=equal,with_reserve_clamp=effective,
                         refinery_build=counts["proc",6],refinery_place=counts["proc",11],
                         harvester_orders=sum(v for (item,_),v in counts.items() if item=="harv")))
    with (OUT/"actuators.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    print("Scored",len(rows),"native production windows")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=["export","score"]);globals()[p.parse_args().command]()
