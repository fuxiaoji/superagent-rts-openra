"""Native V9 follow-up: ordinary scheduling versus an immediate coalesced retry after a stale return."""
import csv
import gzip
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import online_revision_gate as previous
from shared_slot import BASE, read, write

OUT=BASE/"online-gate-recovery"
START,END,CAP=6000,18000,30
ARMS=("Usual","StrictWait","StrictRefresh")
MAPS=("keep-off-the-grass-2.oramap","dual-cold-front.oramap")
OLD_AUDIT=previous.gate_at_commit


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT/"registration.json").exists():
        return
    from itertools import permutations
    orders=[list(x) for x in permutations(ARMS)]
    rng=random.Random(932811)
    blocks=[]
    for mapname in MAPS:
        choices=orders.copy()
        rng.shuffle(choices)
        blocks.append(choices)
    cases=[dict(seed=932801+i,map=MAPS[i%2],order=blocks[i%2][i//2]) for i in range(12)]
    write(OUT/"registration.json",dict(utc=datetime.now(timezone.utc).isoformat(),suite="online-gate-recovery",
        cases=cases,arms=ARMS,model="glm-5.3-flash",workers=3,cap=CAP,max_output_tokens=8192,start=START,end=END,
        protocol="Independent prospective study, 12 new seeds with six per stock map, fixed stock Rush opponent. Three live original V9 role controllers per seed, identical existing GLM program-authoring subscription, low reasoning and temperature zero; 30 shared calls, 8192 output tokens per request, three workers. All arms run ordinary admission before native tick 6000; at return ticks 6000 and later StrictWait and StrictRefresh discard otherwise valid downstream replies when the current strategy version exceeds the version used to request them. Usual continues to accept and supplies descriptive would-reject anchors. No artificial release, overlap or strategy change. A rejection frees the role and preserves ongoing policies; Wait leaves ordinary wake/cooldown/heartbeat intact. Refresh can dispatch immediately independent of cooldown after a rejection; at most one successful additional admission per (role,current strategy version), coalescing outstanding refresh demand to the latest current strategy. If pool/cap prevents dispatch, retain one pending demand, never exceed the same budget and ordinary per-role outstanding limit. If the role is already ordinarily due, a single dispatch satisfies both demands. Only the two downstream roles can be refreshed. No fabricated provider response or substitute model. Primary process endpoint, per assigned seed, count of rejected downstream returns followed by a new same-role request on at least the rejection-time strategy version within 750 ticks; report StrictRefresh minus StrictWait paired, plus number of opportunities, full 750-tick observation denominators and event-conditional rates. Denials within 750 ticks of endpoint are right-censored for the complete-window conditional rates. Pairing is by seed; trajectories and opportunity counts can differ. For each anchor trace first subsequent fresh request, first accepted such request, first installation caused by such a request, elapsed ticks and right-censoring. Secondary physical endpoint is native standing assets at tick 18000 (12 game minutes) or last observed genuine terminal state earlier. Also report cash, ore, refineries, harvesters, structures, submitted production, code installations, sampled code executions, first permanently unlocked economic authority, post-unlock opportunity/acceptance denominators, acquired calls and input/output tokens. Keep natural terminal outcomes and durations. Early native loss with observed assets retains that value; no imputed zero. Missing terminal/horizon physical observations from technical failures remain missing and counts are explicit. Pairwise physical contrasts use complete matched seeds with two-sided sign tests, not wins. Split return-time diagnostics before versus after 6000 and by map. Fixed five-second controller samples and true source-linked task activations describe execution. Keep all first attempts and invalid/late receipts. A setup-only retry is allowed prior to any usable observation."))


def gate(controller,request,plans,tick):
    audit=OLD_AUDIT(controller,request,plans,tick)
    if audit is None:
        return None
    role=request["role"]
    unlocked=bool(controller._economy_unlocked)
    if role=="logistics" and not unlocked:
        from research.red_alert.programmable_command_v9 import _staged
        effective=_staged(plans[role])[0]
        audit["proposed_core"]={k:effective[k] for k in audit["resident_core"]}
        audit["changed_fields"]=[k for k,v in audit["resident_core"].items() if effective[k]!=v]
    audit["unlocked"]=unlocked
    audit["block"]=bool(tick>=START and audit["crossed"] and audit["arm"]!="Usual")
    if audit["block"] and audit["arm"]=="StrictRefresh":
        pending=getattr(controller,"_revision_refresh",{})
        pending[role]=request["request_id"]
        controller._revision_refresh=pending
    return audit


def install():
    previous.gate_at_commit=gate
    previous.install_gate()
    from research.red_alert.programmable_command_v9 import ProgrammableCoordinatorV9 as V9
    original_due,original_build,original_mark=V9.due_roles,V9.build_request,V9.mark_dispatched
    def refresh_roles(self):
        pending=getattr(self,"_revision_refresh",{})
        sent=getattr(self,"_revision_sent",set())
        return [role for role in self.active_roles if role in pending and self.roles[role]["pending"] is None
                and (role,self.strategy_version) not in sent]
    def due(self,now):
        ordinary=original_due(self,now)
        return list(dict.fromkeys(refresh_roles(self)+ordinary))
    def build(self,role,now):
        req=original_build(self,role,now)
        if role in refresh_roles(self):
            # Attribution is added only after the prompt builder has populated its ordinary state.
            # The real model is told that its new assignment follows a rejected prior version.
            req["wake_reason"]="rejected_version_refresh"
        return req
    def mark(self,req,now):
        role=req["role"]
        origin=getattr(self,"_revision_refresh",{}).pop(role,None)
        original_mark(self,req,now)
        if req["wake_reason"]=="rejected_version_refresh":
            assert origin
            sent=getattr(self,"_revision_sent",set())
            pair=(role,self.strategy_version)
            assert pair not in sent
            sent.add(pair)
            self._revision_sent=sent
            self._record(dict(kind="revision_refresh_dispatched",role=role,tick=self.view["tick"],
                              request_id=req["request_id"],origin=origin,version=self.strategy_version))
    V9.due_roles,V9.build_request,V9.mark_dispatched=due,build,mark


def child():
    import multimodel_match as mm
    install()
    src=Path(mm.__file__).read_text(encoding="utf8")
    storage_root=None
    route_file=OUT/"runs"/".storage-route.local.json"
    requested=Path(sys.argv[sys.argv.index("--out")+1])
    if route_file.exists():
        route=read(route_file)
        if requested.name in route["names"]:
            storage_root=Path(route["root"]).resolve()
            if requested.resolve()!=storage_root/requested.name or any(requested.iterdir()):
                raise RuntimeError("Preallocated output must resolve to its registered empty storage folder")
    storage_patch=("    if alternate_storage is not None:\n"
                   "        base=alternate_storage\n"
                   "        edits['    out.mkdir(parents=True, exist_ok=False)']="
                   "\"    if any(out.iterdir()): raise RuntimeError('Preallocated output is no longer empty')\"\n")
    edits={"LIMIT=2048":"LIMIT=8192","urlopen(req,timeout=70)":"urlopen(req,timeout=110)",
          "        body=json.dumps(payload":"        payload['reasoning_effort']='low'\n        body=json.dumps(payload",
          "    for old,new in edits.items()":storage_patch+"    edits['                if obs.done:']=stop_line\n    for old,new in edits.items()"}
    for old,new in edits.items():
        assert src.count(old)==1
        src=src.replace(old,new)
    stop=("                if obs.tick>=18000 and not obs.done:\n"
          "                    report['status']='registered_horizon'\n                    break\n                if obs.done:")
    scope=dict(__name__="recovery_provider",__file__=mm.__file__,stop_line=stop,alternate_storage=storage_root)
    exec(compile(src,mm.__file__,"exec"),scope)
    sys.argv.pop(1)
    return scope["main"]()


def run():
    reg=read(OUT/"registration.json")
    folder=OUT/"runs"
    folder.mkdir(exist_ok=True)
    jobs=[(c,a) for c in reg["cases"] for a in c["order"]]
    def play(i,c,a):
        dest=folder/f"{c['seed']}-{a}"
        if (dest/"report.json").exists():
            return
        cmd=[sys.executable,"-B",str(Path(__file__).resolve()),"child","--mode","deepseek","--architecture","multi",
             "--execution","v9","--task-code","--scripts","on","--wake","program","--authority","macro",
             "--workers","3","--max-requests",str(CAP),"--opponent","rush","--map",c["map"],"--seed",str(c["seed"]),
             "--port",str(44240+i),"--max-seconds","760","--out",str(dest)]
        with (folder/(dest.name+".log")).open("a") as log:
            proc=subprocess.run(cmd,env=dict(os.environ,RA_STUDY_MODEL=reg["model"],ONLINE_GATE_ARM=a),
                                stdout=log,stderr=subprocess.STDOUT)
        if not (dest/"report.json").exists():
            raise RuntimeError(f"{dest.name}: no report after return {proc.returncode}")
    with ThreadPoolExecutor(12) as pool:
        fs=[]
        for i,(case,arm) in enumerate(jobs):
            fs.append(pool.submit(play,i,case,arm));time.sleep(.65)
        for future in fs:
            future.result()


def records(path):
    if not path.exists():
        return
    opener=gzip.open if path.suffix==".gz" else open
    with opener(path,"rt",encoding="utf-8") as stream:
        try:
            for line in stream:
                if line.strip():
                    yield json.loads(line)
        except EOFError:
            # A truncated trace can retain a usable prefix but cannot imply a missing endpoint.
            pass


def strategy_fields(state):
    return dict(objective=state["objective"],
                logistics=previous.digest(state["logistics_directive"]),tactics=previous.digest(state["tactical_directive"]))


def sampled_programs(controller):
    runtime=controller.get("python_runtime",{})
    output={}
    for role,program in (runtime.get("programs") or {}).items():
        if isinstance(program,dict) and program.get("request_id"):
            output[role]=dict(id=program["request_id"],sha=program.get("sha256"),calls=program.get("calls",0),
                failures=program.get("failures",0),enabled=program.get("enabled",False),has_output="last_output" in program)
    return dict(unlocked=bool((runtime.get("v9_campaign_unlock") or {}).get("unlocked")),programs=output)


def extract_one(case,arm):
    path=OUT/"runs"/f"{case['seed']}-{arm}"
    report=read(path/"report.json")
    assert report["seed"]==case["seed"] and report["map"]==case["map"] and report["request_budget"]==CAP
    assert report["architecture"]=="multi" and report["execution"]=="v9" and report["study_model"]=="glm-5.3-flash"
    reqs={}
    positions={}
    installs=[]
    activations=[]
    refresh=[]
    samples=[]
    orders=[]
    for i,e in enumerate(records(path/"events.jsonl")):
        k=e["kind"]
        if k=="model_request":
            reqs[e["request_id"]]=dict(seq=i,role=e["role"],tick=e["observation_tick"])
        elif k=="model_result":
            positions[e["request_id"]]=i
        elif k=="revision_refresh_dispatched":
            refresh.append({key:e[key] for key in ("tick","role","request_id","origin","version")})
        elif k=="python_program_installed":
            installs.append(dict(tick=e["tick"],role=e["role"],id=e["request_id"],sha=e["source_sha256"]))
        elif k=="python_task_activated":
            activations.append(dict(tick=e["tick"],role=e["role"],sha=e.get("source_sha256")))
        elif k=="submission":
            orders.extend(dict(tick=e["tick"],item=c["item_type"],action=c["action"]) for c in e["commands"] if c["action"] in (6,7,11))
        elif k=="control_state":
            samples.append(dict(tick=e["tick"],**sampled_programs(e["controller"])))
    wire={q["request_id"]:q for q in records(path/"model-calls.jsonl")}
    assert set(wire)<=set(reqs)
    for rid,row in reqs.items():
        native=read(path/(rid+"-request.json"))
        req=native["request"]
        assert req["observation_tick"]==row["tick"] and req["role"]==row["role"]
        c=wire.get(rid,{})
        if c:
            assert c["request"]["messages"]==native["messages"] and json.loads(native["messages"][-1]["content"])==req
            assert c["request"]["model"]=="glm-5.3-flash" and c["request"]["max_tokens"]==8192
        reply=c.get("reply",{})
        usage=reply.get("usage",{})
        if reply:
            assert reply["model"]=="glm-5.3-flash" and reply["id"]
        row.update(version=req["based_on_strategy_version"],first=req["task_version"]==1,
            strategy=strategy_fields(req["state"]["strategy"]),unlocked=req["state"]["v9_campaign_unlock"]["unlocked"],
            reason=req["wake_reason"],provider_attempt=bool(c),receipt=reply.get("id"),
            served_model=reply.get("model"),finish=(reply.get("choices") or [{}])[0].get("finish_reason"),
            failure=c.get("error"),prompt_tokens=usage.get("prompt_tokens",0),completion_tokens=usage.get("completion_tokens",0))
    results=[]
    for e in report.get("results",[]):
        role=e["role"]
        plan=(e.get("applied_plan") or {}).get(role)
        if plan and role=="strategy":
            plan=strategy_fields(plan)
        elif plan and role=="tactics":
            plan=previous.core_tactics(plan)
        results.append(dict(id=e["request_id"],role=role,tick=e.get("completion_tick"),seq=positions.get(e["request_id"]),
             accepted=e["accepted"],reason=None if e["accepted"] else e.get("reason"),audit=e.get("gate_audit"),plan=plan))
    code=report["status"]
    terminal=report.get("terminal") or {}
    first=warm=end=None
    initial_hash=None
    first_episode=None
    last_t=0
    last_view=None
    terminal_tick=terminal.get("tick") if code in ("terminal_observation","terminal_state") else None
    for q in records(path/"legal-observations.jsonl.gz"):
        t,v=q["tick"],q["view"]
        last_t=t
        last_view=v
        if first is None:
            first=previous.physical(v);first_episode=q["episode_id"]
            fields={k:x for k,x in v.items() if k!="episode_id"}
            for k,x in list(fields.items()):
                if isinstance(x,list):
                    fields[k]=sorted(x,key=lambda y:json.dumps(y,sort_keys=True))
            initial_hash=previous.digest(fields)
        if t==START:
            warm=previous.physical(v)
        if t==END or (terminal_tick is not None and t==terminal_tick and v["done"]):
            end=previous.physical(v)
    last_asset=report.get("military_outcome",{}).get("assets_value") if last_t==report.get("last_observed_tick") else None
    asset=last_asset if end and end["tick"]==last_t else None
    if "final_controller" in report:
        samples.append(dict(tick=last_t,**sampled_programs(report["final_controller"])))
    paths=[path/n for n in ("report.json","events.jsonl","model-calls.jsonl","legal-observations.jsonl.gz")]
    paths.extend(path.rglob("*.orarep"))
    write(OUT/(path.name+".json"),dict(seed=case["seed"],arm=arm,map=case["map"],status=code,terminal=terminal,
        first=first,initial_hash=initial_hash,warm=warm,end=end,last_tick=last_t,asset=asset,episode=first_episode,
        last_stocks=previous.physical(last_view),last_asset=last_asset,
        clock=report.get("clock",{}),engine=report["runtime_check"]["engine_commit"],
        peak_workers=report.get("peak_overlapping_model_workers"),peak_pending=report.get("max_simultaneous_pending"),
        requests=reqs,results=results,orders=orders,refresh=refresh,installs=installs,activations=activations,samples=samples,
        hashes={p.relative_to(path).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.exists()}))


def extract():
    for case in read(OUT/"registration.json")["cases"]:
        for arm in ARMS:
            extract_one(case,arm)


def csv_out(name,rows):
    with (OUT/name).open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def commit_and_refresh_checks(d):
    reqs=d["requests"]
    assert len(reqs)<=CAP and len(set(reqs))==len(reqs)
    initial=next((r["strategy"] for r in reqs.values() if r["version"]==0),None)
    current=initial
    version=0
    by_id={}
    for e in d["results"]:
        rid=e["id"];r=reqs[rid]
        assert rid not in by_id
        a=e["audit"]
        if a:
            role=r["role"];old=r["strategy"]
            assert role in ("logistics","tactics") and a["role"]==role and a["arm"]==d["arm"]
            assert a["old"]==r["version"] and a["current"]==version and a["crossed"]==(r["version"]<version)
            assert a["objective_before"]==old["objective"] and a["objective_now"]==current["objective"]
            assert a["directive_before"]==old[role] and a["directive_now"]==current[role]
            expected=d["arm"]!="Usual" and e["tick"]>=START and a["crossed"]
            assert a["block"]==expected and e["accepted"]!=expected
            assert set(a["changed_fields"])=={k for k,v in a["resident_core"].items() if v!=a["proposed_core"][k]}
            if e["accepted"]:
                assert all(e["plan"][k]==v for k,v in a["proposed_core"].items())
        elif e["accepted"] and r["role"]!="strategy":
            raise AssertionError("Downstream acceptance bypassed the shared commit point")
        if r["role"]=="strategy" and e["accepted"]:
            current=e["plan"];version+=1
        by_id[rid]=e
    seen=set()
    refresh_ids=set()
    for q in d["refresh"]:
        rid=q["request_id"]
        r=reqs[rid]
        assert (r["role"],r["version"]) not in seen
        seen.add((r["role"],r["version"]))
        assert r["reason"]=="rejected_version_refresh" and r["tick"]==q["tick"]>=START
        assert d["arm"]=="StrictRefresh" and r["role"]==q["role"] and r["version"]==q["version"]
        origin=by_id[q["origin"]]
        assert origin["audit"]["block"] and origin["role"]==r["role"] and r["version"]>=origin["audit"]["current"]
        assert r["seq"]>origin["seq"]
        refresh_ids.add(rid)
    assert refresh_ids=={rid for rid,r in reqs.items() if r["reason"]=="rejected_version_refresh"}
    return by_id


def sampled_use(d,by_id):
    # Per source installation, the native runtime counter is cumulative. Use the largest
    # sampled count rather than summing successive observations of the same counter.
    sources={(e["role"],e["id"],e["sha"]):e["tick"] for e in d["installs"]}
    peaks={}
    for s in d["samples"]:
        for role,p in s["programs"].items():
            key=(role,p["id"],p["sha"])
            if key not in sources:
                continue
            assert sources[key]<=s["tick"] and by_id[p["id"]]["accepted"]
            peaks[key]=max(peaks.get(key,0),p["calls"])
    return peaks


def anchor_outcome(d,e,by_id):
    a=e["audit"];t=e["tick"];role=e["role"]
    subsequent=sorted(((r["seq"],rid,r) for rid,r in d["requests"].items() if r["role"]==role
        and r["seq"]>e["seq"] and r["version"]>=a["current"]),key=lambda x:x[0])
    fresh={rid for _,rid,_ in subsequent}
    accepted=sorted((r["tick"],rid) for rid,r in by_id.items() if rid in fresh and r["accepted"])
    installs=sorted((x["tick"],x["id"]) for x in d["installs"] if x["id"] in fresh)
    req_t=subsequent[0][2]["tick"] if subsequent else None
    req_id=subsequent[0][1] if subsequent else None
    spent=sum(r["seq"]<e["seq"] for r in d["requests"].values())
    return dict(seed=d["seed"],map=d["map"],arm=d["arm"],role=role,anchor_id=e["id"],tick=t,version=a["current"],
        calls_left=CAP-spent,
        blocked=int(a["block"]),unlocked=int(a["unlocked"]),full_window=int(d["last_tick"]>=t+750),
        censor_tick=d["last_tick"],next_request=req_id,request_wait_ticks=req_t-t if req_t is not None else None,
        next_accept=accepted[0][1] if accepted else None,accept_wait_ticks=accepted[0][0]-t if accepted else None,
        next_install=installs[0][1] if installs else None,install_wait_ticks=installs[0][0]-t if installs else None,
        fresh_within_30s=int(req_t is not None and req_t<=t+750),
        accepted_within_30s=int(bool(accepted) and accepted[0][0]<=t+750),
        installed_within_30s=int(bool(installs) and installs[0][0]<=t+750))


def terminal_class(game):
    if game["status"] in ("terminal_state","terminal_observation"):
        return {"Multi1":"native_win","Multi0":"native_loss"}.get(game["native_winner"],"unknown")
    if game["status"]=="registered_horizon" and game["last_tick"]>=END:
        return "at_horizon"
    return "unknown"


def terminal_sensitivity(games,reg):
    order={"native_loss":0,"at_horizon":1,"native_win":2}
    comparisons=(("StrictRefresh","StrictWait"),("StrictRefresh","Usual"),("StrictWait","Usual"))
    lookup={(r["seed"],r["arm"]):r for r in games}
    table={}
    pairs=[]
    aggregate={}
    for a in ARMS:
        table[a]={}
        for m in ("all",*MAPS):
            subset=[r for r in games if r["arm"]==a and (m=="all" or r["map"]==m)]
            counts=Counter(terminal_class(r) for r in subset)
            table[a][m]={key:counts[key] for key in (*order,"unknown")}
    for a,b in comparisons:
        block=[]
        for c in reg["cases"]:
            x,y=lookup[c["seed"],a],lookup[c["seed"],b]
            sx,sy=terminal_class(x),terminal_class(y)
            outcome=None
            if sx in order and sy in order:
                if sx!=sy:
                    outcome=1 if order[sx]>order[sy] else -1
                elif sx=="at_horizon":
                    if x["asset"] is not None and y["asset"] is not None:
                        outcome=int(x["asset"]>y["asset"])-int(x["asset"]<y["asset"])
                else:
                    outcome=0
            row=dict(seed=c["seed"],map=c["map"],arm=a,comparator=b,state=sx,reference_state=sy,
                     measured_asset=x["asset"],measured_reference_asset=y["asset"],rank_difference=outcome)
            pairs.append(row);block.append(row)
        aggregate[a+"-"+b]={}
        for m in ("all",*MAPS):
            selected=[r for r in block if m=="all" or r["map"]==m]
            subset=[r["rank_difference"] for r in selected]
            aggregate[a+"-"+b][m]=dict(better=subset.count(1),tied=subset.count(0),
                worse=subset.count(-1),unranked=subset.count(None),per_seed=subset,
                joint_states=dict(Counter(r["state"]+"/"+r["reference_state"] for r in selected)))
    csv_out("terminal-ranking.csv",pairs)
    return dict(design_note="Post hoc ordinal sensitivity requested after a native loss lacked a same-tick asset observation. "
                "Known engine win ranks above still playing at horizon, then known loss. Equal horizon states compare the "
                "registered observed asset values. Equal losses and equal wins tie. Unknown states and unresolved "
                "same-horizon asset comparisons remain unranked. No missing asset imputation.",
                terminal_counts=table,contrasts=aggregate)


def last_observation_sensitivity(games, cases):
    """Post hoc asset comparison allowing the final five ticks before a native terminal."""
    by_case = {(game["seed"], game["arm"]): game for game in games}
    rows = []
    for case in cases:
        pair = {}
        for arm in ("StrictRefresh", "StrictWait"):
            game = by_case[case["seed"], arm]
            value = game["asset"]
            lag = 0
            if value is None and game["native_terminal_tick"] is not None:
                lag = game["native_terminal_tick"] - game["last_tick"]
                if 0 <= lag <= 5:
                    value = game["last_observed_asset"]
            pair[arm] = dict(assets=value, ticks_before_endpoint=lag)
        left, right = (pair[arm]["assets"] for arm in ("StrictRefresh", "StrictWait"))
        delta = left - right if left is not None and right is not None else None
        rows.append(dict(seed=case["seed"], observations=pair, difference=delta))
    observed = [row["difference"] for row in rows if row["difference"] is not None]
    return dict(design_note="Post hoc. Use the registered endpoint when available, otherwise accept a measured "
                "asset value up to five ticks before a confirmed native terminal. No assumed value for a loss.",
                pairs=len(observed), mean=statistics.mean(observed) if observed else None,
                rows=rows)


def score():
    reg=read(OUT/"registration.json")
    games=[];anchors=[];calls=[];phases=[];program_rows=[]
    for case in reg["cases"]:
        for arm in ARMS:
            d=read(OUT/f"{case['seed']}-{arm}.json")
            assert d["seed"]==case["seed"] and d["arm"]==arm and d["map"]==case["map"]
            assert d["peak_workers"] is None or d["peak_workers"]<=reg["workers"]
            by_id=commit_and_refresh_checks(d)
            use=sampled_use(d,by_id)
            end=d["end"] or {}
            warm=d["warm"] or {}
            index=dict(seed=d["seed"],map=d["map"],arm=arm)
            for install in d["installs"]:
                key=install["role"],install["id"],install["sha"]
                readings=[]
                for s in d["samples"]:
                    p=s["programs"].get(install["role"],{})
                    if (p.get("id"),p.get("sha"))==(install["id"],install["sha"]):
                        readings.append((s["tick"],p["calls"],p["failures"]))
                early=[x for x in readings if x[0]<START]
                late=[x for x in readings if x[0]>=START]
                # For programs installed before 6000, discard the ambiguous sampling
                # interval spanning 6000 when assigning runtime calls specifically to late.
                baseline=late[0][1] if late and install["tick"]<START else 0
                program_rows.append(dict(**index,role=install["role"],request_id=install["id"],source=install["sha"],
                    installed_at=install["tick"],first_sample=readings[0][0] if readings else None,
                    last_sample=readings[-1][0] if readings else None,early_calls=max((x[1] for x in early),default=0),
                    observed_late_calls=max((x[1]-baseline for x in late),default=0),total_counter=use.get(key,0),
                    observed_failures=max((x[2] for x in readings),default=0)))
            why=d["terminal"]
            unlock_ticks=[s["tick"] for s in d["samples"] if s["unlocked"]]
            unlock_ticks.extend(r["tick"] for r in d["requests"].values() if r["unlocked"])
            unlock_ticks.extend(r["tick"] for r in by_id.values() if r["audit"] and r["audit"]["unlocked"])
            ag=[]
            for rid,r in d["requests"].items():
                e=by_id.get(rid,{})
                a=e.get("audit") or {}
                usage=sum(n for (role,owner,sha),n in use.items() if owner==rid)
                installs=sum(p["id"]==rid for p in d["installs"])
                ag.append(dict(**index,id=rid,role=r["role"],release=r["tick"],returned=e.get("tick"),
                    ingress_phase="early" if r["tick"]<START else "late",request_version=r["version"],
                    return_version=a.get("current"),audited=int(bool(a)),crossed=int(bool(a.get("crossed"))),
                    blocked=int(bool(a.get("block"))),accepted=int(bool(e.get("accepted"))),
                    returned_unlocked=int(bool(a.get("unlocked"))),dispatch_unlocked=int(r["unlocked"]),
                    macro_changed=int(bool(a.get("changed_fields")) and bool(e.get("accepted"))),
                    gate_changed=int(bool(a.get("changed_fields"))),wake=r["reason"],installs=installs,
                    sampled_program_calls=usage,provider_attempt=int(r["provider_attempt"]),receipt=r["receipt"],
                    provider_failure=r["failure"],native_rejection=e.get("reason"),prompt_tokens=r["prompt_tokens"],
                    completion_tokens=r["completion_tokens"]))
                if a.get("crossed") and e["tick"]>=START:
                    anchors.append(anchor_outcome(d,e,by_id))
            calls.extend(ag)
            per_anchor=[x for x in anchors if x["seed"]==d["seed"] and x["arm"]==arm]
            games.append(dict(**index,status=d["status"],last_tick=d["last_tick"],native_winner=why.get("winner"),
                native_terminal_tick=why.get("tick"),last_observed_asset=d["last_asset"],
                end_tick=end.get("tick"),asset=d["asset"],harvesters=end.get("harvesters"),refineries=end.get("refineries"),
                buildings=end.get("buildings"),cash=end.get("cash"),ore=end.get("ore"),initial_state=d["initial_hash"],
                end_early=int(bool(why) and d["last_tick"]<END),warm_stocks_observed=bool(warm),
                warm_cash=warm.get("cash"),warm_ore=warm.get("ore"),warm_harvesters=warm.get("harvesters"),
                warm_refineries=warm.get("refineries"),warm_buildings=warm.get("buildings"),
                unlocked=int(bool(unlock_ticks)),first_observed_unlock=min(unlock_ticks,default=None),
                dispatched=len(ag),replies=sum(bool(y["receipt"]) for y in ag),
                exhausted_cap=int(len(ag)==CAP),peak_workers=d["peak_workers"],
                refreshed=sum(y["wake"]=="rejected_version_refresh" for y in ag),accepted=sum(y["accepted"] for y in ag),
                late_anchors=len(per_anchor),denials=sum(x["blocked"] for x in per_anchor),
                within_30s=sum(x["blocked"]*x["fresh_within_30s"] for x in per_anchor),
                installs=len(d["installs"]),executed_installations=sum(v>0 for v in use.values()),
                sampled_source_calls=sum(use.values()),activations=len(d["activations"]),
                builds=sum(o["action"]==6 for o in d["orders"]),unit_orders=sum(o["action"]==7 for o in d["orders"]),
                placements=sum(o["action"]==11 for o in d["orders"]),
                prompt_tokens=sum(y["prompt_tokens"] for y in ag),completion_tokens=sum(y["completion_tokens"] for y in ag),
                clock_passed=d["clock"].get("passed")))
            for phase in ("early","late"):
                eligible=[r for r in ag if r["audited"] and ((r["returned"]<START)==(phase=="early"))]
                issued=[r for r in ag if r["ingress_phase"]==phase]
                active=[r for r in eligible if r["role"]=="logistics" and r["returned_unlocked"]]
                phases.append(dict(**index,phase=phase,issued=len(issued),audited=len(eligible),
                    prompt_tokens=sum(r["prompt_tokens"] for r in issued),completion_tokens=sum(r["completion_tokens"] for r in issued),
                    task_activations=sum((o["tick"]<START)==(phase=="early") for o in d["activations"]),
                    eligible_crossings=sum(r["crossed"] for r in eligible),denied=sum(r["blocked"] for r in eligible),
                    gross_accepts=sum(r["accepted"] for r in eligible),macro_changes=sum(r["macro_changed"] for r in eligible),
                    installations=sum((o["tick"]<START)==(phase=="early") for o in d["installs"]),
                    unlocked_logistics_eligible=len(active),unlocked_logistics_accepted=sum(r["accepted"] for r in active),
                    unlocked_logistics_crossings=sum(r["crossed"] for r in active),
                    unlocked_logistics_changes=sum(r["macro_changed"] for r in active)))
    csv_out("games.csv",games);csv_out("receipts.csv",calls);csv_out("phases.csv",phases)
    if program_rows:
        csv_out("executions.csv",program_rows)
    if anchors:
        csv_out("rejections.csv",anchors)
    ids=[r["receipt"] for r in calls if r["receipt"]]
    assert len(ids)==len(set(ids))
    byarm={}
    for a in ARMS:
        byarm[a]={}
        for m in ("all",*MAPS):
            rr=[g for g in games if g["arm"]==a and (m=="all" or g["map"]==m)]
            aa=[v for v in anchors if v["arm"]==a and (m=="all" or v["map"]==m)]
            totals={k:sum(r[k] for r in rr if r[k] is not None) for k in
                ("dispatched","replies","exhausted_cap","refreshed","accepted","denials","within_30s","asset","buildings","harvesters","refineries","cash","ore",
                 "installs","executed_installations","sampled_source_calls","activations","builds","placements","unit_orders",
                 "unlocked","end_early","prompt_tokens","completion_tokens")}
            full=[v for v in aa if v["full_window"]]
            totals.update(assigned=len(rr),known_assets=sum(r["asset"] is not None for r in rr),anchors=len(aa),
                complete_windows=len(full),anchors_at_exhausted_cap=sum(r["calls_left"]==0 for r in aa),fresh_in_30s_complete=sum(r["fresh_within_30s"] for r in full),
                accepted_in_30s_complete=sum(r["accepted_within_30s"] for r in full),
                installed_in_30s_complete=sum(r["installed_within_30s"] for r in full))
            for endpoint in ("request","accept","install"):
                waits=[r[endpoint+"_wait_ticks"]/25 for r in aa if r[endpoint+"_wait_ticks"] is not None]
                totals[endpoint+"_observed"]=len(waits)
                totals[endpoint+"_median_observed_s"]=statistics.median(waits) if waits else None
            totals["phases"]={}
            for part in ("early","late"):
                phase_rows=[r for r in phases if r["arm"]==a and r["phase"]==part and (m=="all" or r["map"]==m)]
                totals["phases"][part]={k:sum(r[k] for r in phase_rows) for k in
                         ("issued","audited","prompt_tokens","completion_tokens","task_activations",
                          "eligible_crossings","denied","gross_accepts","macro_changes",
                          "installations","unlocked_logistics_eligible","unlocked_logistics_accepted",
                          "unlocked_logistics_crossings","unlocked_logistics_changes")}
            byarm[a][m]=totals
    comparisons={}
    pair_rows=[]
    for positive,negative,metric in (("StrictRefresh","StrictWait","within_30s"),("StrictRefresh","StrictWait","asset"),
                                    ("StrictRefresh","Usual","asset"),("StrictWait","Usual","asset")):
        ds=[]
        for c in reg["cases"]:
            values={r["arm"]:r[metric] for r in games if r["seed"]==c["seed"]}
            if values[positive] is not None and values[negative] is not None:
                ds.append(values[positive]-values[negative])
                pair_rows.append(dict(seed=c["seed"],map=c["map"],metric=metric,arm=positive,comparator=negative,
                                      value=values[positive],reference=values[negative],difference=ds[-1]))
        comparisons[f"{positive}-{negative}-{metric}"]=dict(pairs=len(ds),differences=ds,mean=statistics.mean(ds) if ds else None,
                                                            sign_p=previous.sign(ds))
    csv_out("paired-seeds.csv",pair_rows)
    matched=sum(all(r["initial_state"] for r in games if r["seed"]==c["seed"]) and
                len({r["initial_state"] for r in games if r["seed"]==c["seed"]})==1 for c in reg["cases"])
    result=dict(unique_receipts=len(ids),matched_initial_states=matched,groups=byarm,contrasts=comparisons,
                posthoc_terminal_rank=terminal_sensitivity(games,reg),
                posthoc_near_terminal_assets=last_observation_sensitivity(games,reg["cases"]))
    write(OUT/"summary.json",result)
    print(json.dumps(comparisons,indent=2))


if __name__=="__main__":
    sys.exit(globals()[sys.argv[1]]())
