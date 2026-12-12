"""Re-score the exact-cache-scope controls and identify native transfer witnesses."""
from collections import Counter
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"cache-scope"
SOURCE=ROOT/"inputs/deepseek-checkpoints"


def read(path):
    return json.loads(path.read_bytes())


def write(name, value):
    (DATA/name).write_text(json.dumps(value,indent=2)+"\n",encoding="utf8")


def route(row, goal, target):
    first=last=None
    for tick,positions in row["observations"]:
        if tick/25>goal["time"]:
            break
        if tick/25<goal["release"]:
            continue
        if positions[goal["role"]]==target:
            if last is None or tick-last>10:
                first=tick
            last=tick
            if tick-first>=20:
                return tick
        else:
            first=last=None
    return None


def check():
    design=read(DATA/"design.json")
    led=[json.loads(l) for l in (SOURCE/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
    prompts={r["call"]:json.loads(r["request"]["messages"][-1]["content"])["request"]
             for r in led if r["event"]=="dispatch"}
    types={r["call"]:json.loads(r["content"])["checkpoint"]
           for r in led if r["event"]=="result" and r["finish_reason"]=="stop"}
    cases={}
    travel_witnesses=[]
    transfer_all=[]
    audits=Counter()
    for c in design["cases"]:
        seed=c["seed"]
        local=read(DATA/f"{seed}-local.json")
        team=read(DATA/f"{seed}-shared.json")
        events={(e["role"],e["version"]):e for e in c["events"]}
        final={(goal["role"],goal["version"]):i for i,goal in enumerate(c["checkpoints"])}
        for row in (local,team):
            endpoints=[route(row,g,c["cells"][g["role"]][g["expected"]]) for g in c["checkpoints"]]
            assert endpoints==row["arrivals"] and sum(v is not None for v in endpoints)==row["completed"]
            assert sum(x[1]=="dispatch" for x in row["trace"])==row["calls"]<=design["call_cap"]
            assert row["observations"][-1][0]>=25*c["duration"]
            assert 24.7 < row["clock_rate"] < 25.3
            for e in row["trace"]:
                if e[1]=="dispatch":
                    assert all(events[role,version]["request"]==prompts[e[3]] for role,version in e[2].items())
                if e[1]=="memo":
                    assert events[e[2],e[3]]["request"]==prompts[e[6]] and e[4]==types[e[6]]
                    if row["variant"]=="local":
                        assert e[2]==e[5]
            audits.update(sessions=1, goals=len(endpoints), observations=len(row["observations"]),calls=row["calls"])

        local_calls=[x for x in local["trace"] if x[1]=="dispatch"]
        shared_calls=[x for x in team["trace"] if x[1]=="dispatch"]
        cross=[]
        for e in team["trace"]:
            if e[1]!="memo":
                continue
            root=max((d for d in shared_calls if d[3]==e[6] and d[0]<e[7]),key=lambda d:d[0])
            if e[2] in root[2]:
                continue
            i=final.get((e[2],e[3]))
            avoided=next((d for d in local_calls if d[3]==e[6] and
                          d[2].get(e[2],-1)==e[3]),None)
            following=[]
            if avoided is not None and local_calls[-1]==avoided and local["calls"]==design["call_cap"]:
                for late in shared_calls:
                    if late[0]<e[0] or late[3]==e[6]:
                        continue
                    for recipient,version in late[2].items():
                        j=final.get((recipient,version))
                        if j is not None and team["arrivals"][j] is not None and local["arrivals"][j] is None:
                            transitions={"role":recipient,"version":version,"dispatch_tick":late[0],
                                         "source_call":late[3],"team_hold_tick":team["arrivals"][j]}
                            following.append(transitions)
                            travel_witnesses.append({"seed":seed,"reused_role":e[2],
                                "memo_tick":e[0],"local_duplicate":avoided,**transitions})
            cross.append({"seed":seed,"recipient":e[2],"version":e[3],"label":e[4],
                          "source_call":e[6],"other_role_dispatch":root,
                          "cache_tick":e[7],"memo_tick":e[0],"final_goal":i,
                          "shared_hold_tick":None if i is None else team["arrivals"][i],
                          "local_hold_tick":None if i is None else local["arrivals"][i],
                          "local_repeated_same_call":avoided,"later_goal_after_budget_release":following})
        transfer_all.extend(cross)
        cases[seed]={"family":c["cache_family"],"local":local["completed"],"shared":team["completed"],
                     "local_calls":local["calls"],"shared_calls":team["calls"],
                     "witnesses":len(cross)}
    counts={"verified":dict(audits),"cross_role_only_hits":len(transfer_all),
            "cross_role_final_goals":sum(r["final_goal"] is not None for r in transfer_all),
            "later_final_goals_after_budget_release":len(travel_witnesses),
            "direct_repeated_queries_avoided":sum(r["local_repeated_same_call"] is not None for r in transfer_all),
            "final_goals_completed_only_under_team_after_reuse":sum(
                r["shared_hold_tick"] is not None and r["local_hold_tick"] is None for r in transfer_all)}
    write("audit.json",counts)
    write("attribution.json",{"seed_pairs":cases,"cross_role_witnesses":transfer_all,"later_goal_witnesses":travel_witnesses})
    print(json.dumps(counts,indent=2))


if __name__=="__main__":
    check()
