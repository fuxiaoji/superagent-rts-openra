"""Prospective online acceptance gates for cross-version responses in native V9 openings."""
import csv
import gzip
import hashlib
import inspect
import json
import os
import random
import subprocess
import sys
import textwrap
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from math import comb
from pathlib import Path

from shared_slot import BASE, read, write

OUT = BASE / "online-revision-gate"
ARMS = ("Usual", "Strict", "Objective")
END = 6000
CAP = 15


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT / "registration.json").exists():
        return
    rng = random.Random(929811)
    orders = [list(ARMS[i:]+ARMS[:i]) for i in range(3)]
    orders += [x[::-1] for x in orders]
    rng.shuffle(orders)
    cases = [dict(seed=929801+i,order=orders[i%6]) for i in range(8)]
    write(OUT / "registration.json",dict(utc=datetime.now(timezone.utc).isoformat(),cases=cases,arms=ARMS,
          model="glm-5.3-flash",workers=3,call_cap=CAP,output_cap=8192,endpoint=END,
          protocol="Eight fresh stock Crossfire starts paired across three otherwise identical native three-role V9 macro controllers, stock Rush, 25 ticks/s, genuine GLM code-writing service, low reasoning, temperature zero, 8192 output tokens/call, shared 15-call ceiling and three model workers. Live model-generated wake, all three initial requests and all later receipts subject to the same gate. No staged strategy change or induced service delay. At the one base-controller commit point, identity/lifetime/role/plan and DSL checks have succeeded, the pending request has been released and no returned macro or code has been installed. For downstream logistics/tactics only, Usual preserves admission; Strict discards when the request's strategy version predates current accepted strategy; Objective discards a cross-version reply only when its request's coarse objective differs from the current objective. Record exact case-sensitive changes to the recipient's own strategy directive separately; equality is a coarse filter, not general equivalence. Discard preserves resident action and code, records one rejection and makes the role dirty just as an ordinary rejection; normal cooldown, heartbeat and admission remain. The starting three roles plan concurrently on version zero in every arm. Keep first-call and post-opening receipts separately. Primary physical endpoint is engine-reported asset value at tick 6000, paired Strict and Objective versus Usual with exact sign tests and Holm adjustment across the two contrasts. Also report economic stocks (refineries, harvesters, credits and total standing buildings), submitted construction orders, actual native program installations, changed effective macro settings, same-objective stale acceptances and differences in calls/resources. At the gate count changed effective core plan fields with respect to the resident state immediately before the return: five economic keys after native economic normalization, or mode/target/unit IDs/squad size after native legality checks; optional programs accounted for separately. Field changes describe a candidate and do not attribute subsequent physical commands to one model call. No forced state pairing after actions diverge. Common native horizon is an opening, not a win experiment. Keep errors, early terminations and missing endpoints; no model substitution, outcome-based restarts or seed replacement. A setup-only retry may be recorded if no legal observation occurred. No early stopping based on results."))


def digest(value):
    payload = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def core_tactics(plan):
    # The resident stores target as a pair; the wire plan stores x and y separately.
    plan=plan or {}
    target=plan.get("target")
    if isinstance(target,dict):
        target=[target.get("x"),target.get("y")]
    x,y=(list(target)[:2] if target else [None,None])
    return dict(mode=plan.get("mode"), target_x=plan.get("target_x",x),
                target_y=plan.get("target_y",y),unit_ids=sorted(plan.get("unit_ids") or []),
                squad_size=plan.get("squad_size"))


def gate_at_commit(controller, request, plans, tick):
    role=request["role"]
    if role=="strategy":
        return None
    assert role in ("logistics","tactics")
    from research.red_alert.programmable_command_v8 import normalize_campaign_economy
    old=request["state"]["strategy"]
    now=controller.strategy
    directive="logistics_directive" if role=="logistics" else "tactical_directive"
    old_version=request["based_on_strategy_version"]
    current=controller.strategy_version
    crossed=old_version<current
    obj_changed=old["objective"]!=now["objective"]
    arm=os.environ["ONLINE_GATE_ARM"]
    if role=="logistics":
        offered=normalize_campaign_economy(plans[role])[0]
        resident=controller.economy.snapshot()["plan"]
        keys=("harvester_target","refinery_target","reserve","unit_targets","tech_level")
    else:
        offered=core_tactics(plans[role])
        resident=core_tactics(controller.tactics.snapshot()["plan"])
        keys=tuple(offered)
    return dict(tick=tick, role=role, arm=arm, old=old_version, current=current, crossed=crossed,
                objective_before=old["objective"], objective_now=now["objective"],
                directive_before=digest(old[directive]), directive_now=digest(now[directive]),
                first=request["task_version"]==1,
                changed_fields=[k for k in keys if offered[k]!=resident[k]],
                resident_core={k:resident[k] for k in keys}, proposed_core={k:offered[k] for k in keys},
                block=bool(crossed and (arm=="Strict" or (arm=="Objective" and obj_changed))))


def install_gate():
    root=Path(os.environ["OPENRA_RESEARCH_ROOT"]).resolve()
    sys.path.insert(0,str(root))
    from research.red_alert.research_coordinator import ResearchCoordinator
    original=ResearchCoordinator.apply_response
    source=textwrap.dedent(inspect.getsource(original))
    anchor="        if self.authority=='macro':"
    replacement="""        audit=gate_at_commit(self, request, plans, obs.tick)
        if audit and audit['block']:
            state['rejected']+=1
            state['dirty']=True
            return dict(accepted=False, reason='registered_online_gate', gate_audit=audit)
"""
    success="return dict(accepted=True,reason=response['reason'],applied_plan=plans"
    assert source.count(anchor)==source.count(success)==1
    source=source.replace(anchor,replacement+anchor).replace(success,
             "return dict(accepted=True,gate_audit=audit,reason=response['reason'],applied_plan=plans")
    scope=dict(original.__globals__,gate_at_commit=gate_at_commit)
    exec(compile(source,inspect.getfile(original),"exec"),scope)
    ResearchCoordinator.apply_response=scope["apply_response"]


def child():
    import multimodel_match as mm
    install_gate()
    source=Path(mm.__file__).read_text(encoding="utf8")
    edits={"LIMIT=2048":"LIMIT=8192", "urlopen(req,timeout=70)":"urlopen(req,timeout=110)",
           "        body=json.dumps(payload":"        payload['reasoning_effort']='low'\n        body=json.dumps(payload",
           "    for old,new in edits.items()":"    edits['                if obs.done:'] = endpoint_code\n    for old,new in edits.items()"}
    for old,new in edits.items():
        assert source.count(old)==1
        source=source.replace(old,new)
    endpoint_code=("                if obs.tick >= 6000:\n"
                   "                    report['status']='registered_horizon'\n"
                   "                    break\n                if obs.done:")
    scope=dict(__name__="gate_provider",__file__=mm.__file__,endpoint_code=endpoint_code)
    exec(compile(source,mm.__file__,"exec"),scope)
    sys.argv.pop(1)
    return scope["main"]()


def run():
    reg=read(OUT/"registration.json")
    folder=OUT/"runs"
    folder.mkdir(exist_ok=True)
    jobs=[(c["seed"],a) for c in reg["cases"] for a in c["order"]]
    def play(i,seed,arm):
        dest=folder/f"{seed}-{arm}"
        if (dest/"report.json").exists():
            return
        cmd=[sys.executable,"-B",str(Path(__file__).resolve()),"child","--mode","deepseek","--architecture","multi",
             "--execution","v9","--task-code","--scripts","on","--wake","program","--authority","macro","--workers","3",
             "--max-requests",str(CAP),"--opponent","rush","--map","crossfire.oramap","--seed",str(seed),
             "--port",str(43910+i),"--max-seconds","252","--out",str(dest)]
        env=dict(os.environ,RA_STUDY_MODEL=reg["model"],ONLINE_GATE_ARM=arm)
        with (folder/(dest.name+".log")).open("a") as log:
            proc=subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT)
        if not (dest/"report.json").exists():
            raise RuntimeError(f"{dest.name} exited {proc.returncode} without report")
    with ThreadPoolExecutor(12) as pool:
        runs=[]
        for i,(seed,arm) in enumerate(jobs):
            runs.append(pool.submit(play,i,seed,arm))
            time.sleep(.7)
        for future in runs:
            future.result()


def lines(path):
    if not path.exists():
        return []
    opener=gzip.open if path.suffix==".gz" else open
    rows=[]
    with opener(path,"rt",encoding="utf-8") as stream:
        try:
            rows.extend(json.loads(line) for line in stream if line.strip())
        except EOFError:
            # Keep intact observations preceding a technically interrupted gzip stream.
            pass
    return rows


def physical(view):
    if view is None:
        return None
    counts=Counter(b["type"] for b in view["buildings"])
    return dict(tick=view["tick"],cash=view["economy"]["cash"],ore=view["economy"]["ore"],
                harvesters=view["economy"]["harvester_count"],refineries=counts["proc"],
                buildings=len(view["buildings"]),building_types=dict(counts),
                power=view["economy"]["power_provided"],drain=view["economy"]["power_drained"])


def extract():
    for case in read(OUT/"registration.json")["cases"]:
        seed=case["seed"]
        for arm in ARMS:
            path=OUT/"runs"/f"{seed}-{arm}"
            report=read(path/"report.json")
            assert report["seed"]==seed and report["architecture"]=="multi" and report["execution"]=="v9"
            assert report["study_model"]=="glm-5.3-flash" and report["request_budget"]==CAP
            events=lines(path/"events.jsonl")
            reqs={q["request_id"]:q for q in events if q["kind"]=="model_request"}
            wire={q["request_id"]:q for q in lines(path/"model-calls.jsonl")}
            requests={}
            for rid,event in reqs.items():
                raw=read(path/(rid+"-request.json"))
                r=raw["request"]
                role=r["role"]
                assert r["observation_tick"]==event["observation_tick"]
                q=wire.get(rid,{})
                if q:
                    provider=q["request"]
                    assert provider["messages"]==raw["messages"] and json.loads(provider["messages"][-1]["content"])==r
                    assert provider["model"]=="glm-5.3-flash" and provider["max_tokens"]==8192
                response=q.get("reply",{})
                usage=response.get("usage",{})
                if response:
                    assert response["model"]=="glm-5.3-flash"
                requests[rid]=dict(role=role,tick=r["observation_tick"],first=r["task_version"]==1,
                    based_on=r["based_on_strategy_version"],strategy=r["state"]["strategy"],worker_seen=bool(q),
                    reply=response.get("id"),returned_model=response.get("model"),failure=q.get("error"),
                    finish_reason=(response.get("choices") or [{}])[0].get("finish_reason"),
                    prompt_tokens=usage.get("prompt_tokens",0),completion_tokens=usage.get("completion_tokens",0),
                    duration_s=q["finished"]-q["started"] if q else None)
            result_rows=[]
            live_results=[e for e in events if e["kind"]=="model_result"]
            all_results=report.get("results",live_results)
            assert [e["request_id"] for e in all_results[:len(live_results)]]==[e["request_id"] for e in live_results]
            for e in all_results:
                r={k:e.get(k) for k in ("request_id","role","completion_tick","accepted","gate_audit")}
                r["reason"]=None if e["accepted"] else e.get("reason")
                r["plan"]=e.get("applied_plan",{}).get(e["role"])
                r["run_ended"]=r["reason"]=="game_already_terminal"
                result_rows.append(r)
            orders=[dict(tick=e["tick"],action=c["action"],item=c["item_type"]) for e in events
                    if e["kind"]=="submission" and e["tick"]<=END for c in e["commands"] if c["action"] in (6,7,11)]
            installs=[{k:e.get(k) for k in ("tick","role","request_id","source_sha256")} for e in events
                      if e["kind"]=="python_program_installed" and e["tick"]<=END]
            trace=lines(path/"legal-observations.jsonl.gz")
            endpoint=next((r["view"] for r in trace if r["tick"]==END),None)
            initial_state={k:v for k,v in trace[0]["view"].items() if k!="episode_id"} if trace else None
            if initial_state:
                for k,v in list(initial_state.items()):
                    if isinstance(v,list):
                        initial_state[k]=sorted(v,key=lambda x:json.dumps(x,sort_keys=True))
            files=[path/n for n in ("report.json","events.jsonl","model-calls.jsonl","legal-observations.jsonl.gz")]
            files.extend(path.rglob("*.orarep"))
            asset=report.get("military_outcome",{}).get("assets_value") if report.get("last_observed_tick")==END else None
            write(OUT/(path.name+".json"),dict(seed=seed,arm=arm,status=report["status"],
                native_episode=trace[0]["episode_id"] if trace else None,initial=physical(trace[0]["view"]) if trace else None,
                initial_state_hash=digest(initial_state) if initial_state else None,
                endpoint=physical(endpoint),assets=asset,clock=report.get("clock",{}),engine=report["runtime_check"]["engine_commit"],
                native_gate_base_sha256=next((r["sha256"] for r in report.get("source_snapshot",[])
                    if r["source"]=="research/red_alert/research_coordinator.py"),None),
                requests=requests,results=result_rows,orders=orders,installs=installs,
                hashes={p.relative_to(path).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.exists()}))


def csv_out(name,rows):
    with (OUT/name).open("w",newline="",encoding="utf8") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def scoped_flags(arm,request,result,current,version):
    role=request["role"]
    audit=result.get("gate_audit")
    downstream=role in ("logistics","tactics")
    valid=bool(audit)
    crossed=downstream and version>request["based_on"]
    old=request["strategy"]
    key="logistics_directive" if role=="logistics" else "tactical_directive"
    diff_objective=old["objective"]!=current["objective"]
    diff_text=old[key]!=current[key] if downstream else False
    if valid:
        assert audit["role"]==role and audit["arm"]==arm and audit["tick"]==result["completion_tick"]
        assert audit["first"]==request["first"] and audit["old"]==request["based_on"] and audit["current"]==version
        assert audit["crossed"]==crossed and audit["objective_before"]==old["objective"] and audit["objective_now"]==current["objective"]
        assert audit["directive_before"]==digest(old[key]) and audit["directive_now"]==digest(current[key])
        blocked=bool(crossed and (arm=="Strict" or (arm=="Objective" and diff_objective)))
        assert audit["block"]==blocked and result["accepted"]!=blocked
        assert set(audit["changed_fields"])=={k for k,v in audit["proposed_core"].items() if v!=audit["resident_core"][k]}
        if result["accepted"]:
            installed=core_tactics(result["plan"]) if role=="tactics" else result["plan"]
            assert all(installed[k]==v for k,v in audit["proposed_core"].items())
    return dict(downstream=int(downstream),eligible=int(valid),crossed=int(crossed),
                objective_changed=int(crossed and diff_objective),directive_changed=int(crossed and diff_text),
                blocked=int(bool(audit and audit["block"])),changed_candidate=int(bool(audit and audit["changed_fields"])),
                changed_applied=int(bool(audit and audit["changed_fields"] and result["accepted"])))


def sign(ds):
    n=sum(d!=0 for d in ds)
    m=min(sum(d<0 for d in ds),sum(d>0 for d in ds))
    return min(1.,2*sum(comb(n,j) for j in range(m+1))/2**n)


def score():
    reg=read(OUT/"registration.json")
    episodes=[]
    calls=[]
    for case in reg["cases"]:
        for arm in ARMS:
            d=read(OUT/f"{case['seed']}-{arm}.json")
            assert (d["seed"],d["arm"])==(case["seed"],arm)
            req=d["requests"]
            assert len(req)<=CAP
            initial=next((r["strategy"] for r in req.values() if r["based_on"]==0),None)
            current=initial
            version=0
            by_id={}
            for result in d["results"]:
                rid=result["request_id"]
                r=req[rid]
                assert rid not in by_id
                f=scoped_flags(arm,r,result,current,version)
                by_id[rid]=f|dict(accepted=int(result["accepted"]),returned_tick=result["completion_tick"],
                    gate_considered=int(bool(result.get("gate_audit"))),current_version=version,
                    rejection=result.get("reason") if not result["accepted"] else None)
                if r["role"]=="strategy" and result["accepted"]:
                    current=result["plan"]
                    version+=1
            pack=[]
            for rid,r in req.items():
                assert r["tick"]<=END
                f=by_id.get(rid,{})
                row=dict(seed=d["seed"],arm=arm,request_id=rid,role=r["role"],first=int(r["first"]),
                    release_tick=r["tick"],return_tick=f.get("returned_tick"),request_version=r["based_on"],
                    evaluated_version=f.get("current_version"),receipt_id=r["reply"],provider_failure=r["failure"],
                    accepted=f.get("accepted",0),rejection=f.get("rejection"),**{k:f.get(k,0) for k in
                    ("eligible","crossed","objective_changed","directive_changed","blocked","changed_candidate","changed_applied")},
                    program_installs=sum(e["request_id"]==rid for e in d["installs"]),
                    prompt_tokens=r["prompt_tokens"],completion_tokens=r["completion_tokens"])
                pack.append(row)
            calls.extend(pack)
            endpoint=d["endpoint"] or {}
            episodes.append(dict(seed=d["seed"],arm=arm,native_status=d["status"],clock_passed=d["clock"].get("passed"),
                initial_state=d["initial_state_hash"],
                assets=d["assets"],refineries=endpoint.get("refineries"),harvesters=endpoint.get("harvesters"),
                buildings=endpoint.get("buildings"),cash=endpoint.get("cash"),ore=endpoint.get("ore"),
                builds=sum(x["action"]==6 for x in d["orders"]),placements=sum(x["action"]==11 for x in d["orders"]),
                production_orders=sum(x["action"]==7 for x in d["orders"]),program_installs=len(d["installs"]),
                calls=len(req),replies=sum(bool(q["receipt_id"]) for q in pack),accepted=sum(q["accepted"] for q in pack),
                eligible=sum(q["eligible"] for q in pack),valid_crossings=sum(q["eligible"]*q["crossed"] for q in pack),
                blocked=sum(q["blocked"] for q in pack),changed_applied=sum(q["changed_applied"] for q in pack)))
    ids=[r["receipt_id"] for r in calls if r["receipt_id"]]
    assert len(ids)==len(set(ids))
    csv_out("openings.csv",episodes)
    csv_out("arrivals.csv",calls)
    groups={}
    for arm in ARMS:
        rr=[r for r in episodes if r["arm"]==arm]
        cc=[r for r in calls if r["arm"]==arm]
        totals={k:sum(r[k] for r in rr if r[k] is not None) for k in
            ("assets","refineries","harvesters","buildings","cash","ore","builds","placements","production_orders",
             "program_installs","calls","replies","accepted","eligible","valid_crossings","blocked","changed_applied")}
        totals.update(measured_assets=sum(r["assets"] is not None for r in rr),prompt_tokens=sum(r["prompt_tokens"] for r in cc),
                      completion_tokens=sum(r["completion_tokens"] for r in cc),opening_returns={})
        for label,selected in (("all",cc),("initial",[r for r in cc if r["first"]]),("later",[r for r in cc if not r["first"]])):
            v=[r for r in selected if r["eligible"] and r["crossed"]]
            totals["opening_returns"][label]=dict(eligible=sum(r["eligible"] for r in selected),crossed=len(v),
                blocked=sum(r["blocked"] for r in v),accepted=sum(r["accepted"] for r in v),
                changed_objective=sum(r["objective_changed"] for r in v),changed_directive=sum(r["directive_changed"] for r in v),
                changed_candidate=sum(r["changed_candidate"] for r in v),changed_applied=sum(r["changed_applied"] for r in v))
        groups[arm]=totals
    baseline={r["seed"]:r["assets"] for r in episodes if r["arm"]=="Usual"}
    contrasts={}
    for arm in ARMS[1:]:
        ds=[r["assets"]-baseline[r["seed"]] for r in episodes if r["arm"]==arm and r["assets"] is not None and baseline[r["seed"]] is not None]
        contrasts[arm]=dict(differences=ds,mean=sum(ds)/len(ds) if ds else None,sign_p=sign(ds))
    low,high=sorted(contrasts,key=lambda a:contrasts[a]["sign_p"])
    contrasts[low]["holm_p"]=min(1,2*contrasts[low]["sign_p"])
    contrasts[high]["holm_p"]=max(contrasts[low]["holm_p"],contrasts[high]["sign_p"])
    matches=sum(len({r["initial_state"] for r in episodes if r["seed"]==c["seed"] and r["initial_state"]})==1
                and all(r["initial_state"] for r in episodes if r["seed"]==c["seed"]) for c in reg["cases"])
    result=dict(groups=groups,assets_vs_usual=contrasts,unique_provider_ids=len(ids),matched_initial_states=matches)
    write(OUT/"summary.json",result)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    sys.exit(globals()[sys.argv[1]]())
