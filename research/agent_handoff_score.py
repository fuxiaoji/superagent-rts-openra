"""Offline score for private observations, actual model handoffs, and native arrival."""
import csv
import json
import math
import random
import statistics
import sys
from collections import Counter
from pathlib import Path
from agent_handoff import BASE,ARMS,ROLES,SIGNS,read,write,bulletin,sheet


def score(folder):
    seeds=read(folder/"registration.json")["cases"]
    rows=[];edges=[];ids=set()
    for c in seeds:
        for arm in ARMS:
            path=folder/f"{c['seed']}-{arm}.json"
            d=read(path);obs=d["observations"];ev=d["events"];limit=c["deadline"]*25
            assert d["arm"]==arm and d["seed"]==c["seed"] and obs[-1][0]>limit and all(i[0]<j[0] for i,j in zip(obs,obs[1:]))
            assert all(r["checkpoint"]==c["sheets"][r["role"]][c["old"]] and r["tick"]==0 for r in d["initial"])
            records=list(map(json.loads,path.with_name(path.stem+"-calls.jsonl").open(encoding="utf8"))) if arm!="Rule" else []
            reqs={r["context"]["role"]:r for r in records}
            assert len(records)==d["calls"]==(1 if arm=="CentralBatch" else 0 if arm=="Rule" else 3)
            prompt=completion=cost=0;overlap=0;durations=[];success=0
            for rec in records:
                assert rec["context"]["seed"]==c["seed"] and rec["context"]["arm"]==arm
                if "reply" in rec:
                    reply=rec["reply"]
                    assert reply["id"] not in ids
                    ids.add(reply["id"])
                    u=reply["usage"];prompt+=u["prompt_tokens"];completion+=u["completion_tokens"]
                    if rec.get("choice"):success+=1
                durations.append(rec["finished"]-rec["started"])
            if "A" in reqs and "B" in reqs:
                left,right=reqs["A"],reqs["B"]
                overlap=max(0,min(left["finished"],right["finished"])-max(left["started"],right["started"]))
            for r in [e for e in ev if e["kind"]=="inbox"]:
                target=r["role"];up=reqs["dispatcher"]
                text=reqs[target]["request"]["messages"][-1]["content"]
                assert sheet(c,target) in text and ('"ticket": "'+r["payload"]+'"') in text
                assert r["sender_call"]==(up["call"] if up.get("choice") else None)
                assert r["payload"]==(up.get("choice","no update") if arm in ("TeamAsync","TeamSerial","PooledAsync") else "no update")
                if arm!="PooledAsync":
                    assert bulletin(c) not in text and sheet(c,next(k for k in ROLES if k!=target)) not in text
                edges.append(dict(seed=c["seed"],arm=arm,from_role="dispatcher",to_role=target,source_id=up.get("reply",{}).get("id"),
                    received=r["payload"],receiver_id=reqs[target].get("reply",{}).get("id"),tick=r["tick"]))
            decisions=[r for r in ev if r["kind"]=="decision"]
            assert [(r["role"],r["label"],r["tick"]) for r in decisions if r["issued"]]==[(r["role"],r["checkpoint"],r["tick"]) for r in d["commands"]]
            correct=arrived=movements=0;perrole=[]
            for i,r in enumerate(ROLES):
                goal=c["sheets"][r][c["ticket"]];cell=d["cells"][r][goal]
                ok=int(any(o[0]<=limit and o[i+1]==cell for o in obs));arrived+=ok;perrole.append(ok)
                correct+=int(any(z["role"]==r and z["label"]==goal for z in decisions))
                movements+=int(any(z["role"]==r and z["issued"] and z["label"]==goal for z in decisions))
            rows.append(dict(pair=c["pair"],seed=c["seed"],arm=arm,changed=int(c["ticket"]!=c["old"]),deadline=c["deadline"],
                tickets_correct=int(reqs.get("dispatcher",{}).get("choice")==c["ticket"]),correct=correct,issued_correct=movements,
                arrived=arrived,both=int(arrived==2),calls=len(records),valid=success,prompt_tokens=prompt,completion_tokens=completion,
                overlap_seconds=overlap,service_seconds=sum(durations),last_return=max([z["tick"] for z in ev if z["kind"]=="return"] or [0])))
    for name,data in [("episodes",rows),("handoffs",edges)]:
        with (folder/(name+".csv")).open("w",newline="",encoding="utf8") as f:
            w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
    groups={a:[r for r in rows if r["arm"]==a] for a in ARMS}
    totals={a:{k:sum(r[k] for r in rs) for k in ("tickets_correct","correct","issued_correct","arrived","both","calls","valid","prompt_tokens","completion_tokens")} for a,rs in groups.items()}
    for a,rs in groups.items():
        totals[a].update(overlap_runs=sum(r["overlap_seconds"]>0 for r in rs),median_last_s=statistics.median(r["last_return"]/25 for r in rs))
    rng=random.Random(925771);contrasts={}
    pairs=sorted({c["pair"] for c in seeds})
    for name,pos,neg in [("handoff",("TeamAsync","TeamSerial"),("MaskedAsync","MaskedSerial")),("parallel",("TeamAsync","MaskedAsync"),("TeamSerial","MaskedSerial"))]:
        differences=[]
        for pair in pairs:
            def mean(arms):return statistics.mean(r["arrived"] for r in rows if r["pair"]==pair and r["arm"] in arms)
            differences.append(mean(pos)-mean(neg))
        boot=sorted(statistics.mean(rng.choices(differences,k=len(pairs))) for _ in range(10000))
        contrasts[name]=dict(per_pair=differences,mean=statistics.mean(differences),interval=[boot[124],boot[9874]])
    # In a balanced 2x2 design the two marginal effect estimates share their
    # diagonal cells. Their difference equals visible-serial minus masked-parallel.
    differences = [h - t for h, t in zip(contrasts["handoff"]["per_pair"], contrasts["parallel"]["per_pair"])]
    for pair, difference in zip(pairs, differences):
        def arrivals(arm):
            return statistics.mean(r["arrived"] for r in rows if r["pair"] == pair and r["arm"] == arm)
        assert difference == arrivals("TeamSerial") - arrivals("MaskedAsync")
    positive = sum(value > 0 for value in differences)
    negative = sum(value < 0 for value in differences)
    n = positive + negative
    sign_p = min(1., 2 * sum(math.comb(n, j) for j in range(min(positive, negative) + 1)) / 2**n)
    write(folder/"factor-difference.json", dict(
        design_note="post hoc difference of registered factorial contrasts, visibility minus concurrency",
        unit="timely stations per two-station episode", per_pair=differences,
        positive=positive, negative=negative, tied=len(pairs)-n,
        mean=statistics.mean(differences), exact_two_sided_sign_p=sign_p))
    result=dict(seeds=len(seeds),pairs=len(pairs),trials=len(rows),unique_ids=len(ids),routed_edges=len(edges),totals=totals,contrasts=contrasts)
    write(folder/"summary.json",result);print(folder.name,result["unique_ids"],contrasts)


if __name__=="__main__":score(BASE/(sys.argv[1] if len(sys.argv)>1 else "agent-handoff"))
