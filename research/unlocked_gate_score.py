"""Extract compact native records; score frozen records with the Python standard library."""
import argparse
import collections
import csv
import gzip
import hashlib
import json
import math
import os
from pathlib import Path

DEFAULT=Path(__file__).resolve().parents[1]/"multi-model/model-extension/unlocked-gate"
ARMS=("StrictWait","StrictRefresh")

def read(path):
    opener=gzip.open if path.suffix==".gz" else open
    with opener(path,"rt",encoding="utf8") as f:return json.load(f)

def stream(path):
    if not path.exists():return
    opener=gzip.open if path.suffix==".gz" else open
    with opener(path,"rt",encoding="utf8") as f:
        try:
            for line in f:
                if line.strip():yield json.loads(line)
        except EOFError:
            return

def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()

def sha_file(path):
    with path.open("rb") as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(1048576),b""):h.update(block)
        return h.hexdigest()

def canonical(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def save(path,obj):
    temp=path.with_suffix(path.suffix+".tmp")
    data=canonical(obj).encode()
    temp.write_bytes(gzip.compress(data,mtime=0) if path.suffix==".gz" else data)
    temp.replace(path)

def state(view):
    data={k:(sorted(v,key=canonical) if isinstance(v,list) else v) for k,v in view.items() if k!="episode_id"}
    return dict(tick=view["tick"],hash=sha_bytes(canonical(data).encode()),economy=view["economy"],
                units=dict(collections.Counter(v["type"] for v in view["units"])),
                buildings=dict(collections.Counter(v["type"] for v in view["buildings"])),queue=view["production"])

def sample_core(controller):
    raw=controller.get("python_runtime",{}).get("programs",{})
    return [(p["request_id"],p["sha256"],p.get("calls",0),p.get("failures",0))
            for p in (raw or {}).values() if isinstance(p,dict) and p.get("request_id")]

def extract_one(folder,case,arm,reg):
    path=folder/f"{case['seed']}-{arm}"
    rp=path/"report.json"
    report=read(rp) if rp.exists() else {}
    if report:
        assert (report["seed"],report["map"],report["execution"],report["study_model"],report["request_budget"])==(
            case["seed"],case["map"],"v9",reg["model"],reg["cap"])
    issued={};returned={};samples={};refresh=[];installs=[];orders=[];activations=0;unlock=None
    checkpoints={}
    for i,e in enumerate(stream(path/"events.jsonl")):
        k=e["kind"]
        if k=="unlocked_trial_start":
            assert unlock is None
            unlock=e["tick"]
        elif k=="model_request":
            rid=e["request_id"]
            req=read(path/(rid+"-request.json"))["request"]
            issued[rid]=dict(seq=i,role=req["role"],tick=req["observation_tick"],version=req["based_on_strategy_version"],
                first=req["task_version"]==1,unlocked=req["state"]["v9_campaign_unlock"]["unlocked"],wake=req["wake_reason"])
        elif k=="model_result":
            audit=e.get("gate_audit")
            # Include numeric native version, accepted versus offered normalized intent, and changed fields.
            returned[e["request_id"]]=dict(seq=i,tick=e.get("completion_tick"),role=e["role"],accepted=e["accepted"],
                reason=None if e["accepted"] else e["reason"],audit=audit,latency=e.get("latency_s"))
        elif k=="python_program_installed":
            installs.append(dict(tick=e["tick"],id=e["request_id"],role=e["role"],sha=e["source_sha256"]))
        elif k=="python_task_activated":
            activations+=1
        elif k=="revision_refresh_dispatched":
            refresh.append({v:e[v] for v in ("tick","role","request_id","origin","version")})
        elif k=="submission":
            for c in e["commands"]:
                if c["action"] in (6,7,11):orders.append([e["tick"],c["action"],c["item_type"]])
        elif k=="control_state":
            for rid,sha,calls,fail in sample_core(e["controller"]):
                p=samples.setdefault(rid,dict(sha=sha,calls=0,failures=0,last_tick=None))
                assert p["sha"]==sha
                if calls>p["calls"] or p["last_tick"] is None:p["last_tick"]=e["tick"]
                p["calls"]=max(p["calls"],calls);p["failures"]=max(p["failures"],fail)
            value=(e.get("military_outcome") or {}).get("assets_value")
            if value is not None and abs(e["tick"]-15000)<=150:
                checkpoints[e["tick"]]=value
    # On a native exception, finished workers can be recorded in the final report
    # after the event stream has closed; their replies were never committed.
    seq_after=max([q["seq"] for q in issued.values()]+[q["seq"] for q in returned.values()]+[-1])+1
    for offset,e in enumerate(report.get("results",[])):
        rid=e["request_id"]
        if rid in returned:continue
        if rid not in issued:raise ValueError("Native report has a result without a dispatched request")
        if e["accepted"]:raise ValueError("Acceptance needs its native event")
        returned[rid]=dict(seq=seq_after+offset,tick=e.get("completion_tick"),role=e["role"],accepted=False,
            reason=e.get("reason"),audit=e.get("gate_audit"),latency=e.get("latency_s"),source="native_final_report")
    for rid,sha,calls,fail in sample_core(report.get("final_controller",{})):
        p=samples.setdefault(rid,dict(sha=sha,calls=0,failures=0,last_tick=None))
        assert p["sha"]==sha
        if calls>p["calls"]:p["last_tick"]=report.get("last_observed_tick")
        p["calls"]=max(p["calls"],calls);p["failures"]=max(p["failures"],fail)
    wire={}
    for rec in stream(path/"model-calls.jsonl"):
        rid=rec["request_id"]
        assert rid in issued and rid not in wire and rec["requested_model"]==reg["model"]
        payload=rec["request"]
        req=read(path/(rid+"-request.json"))
        assert payload["messages"]==req["messages"] and json.loads(req["messages"][-1]["content"])==req["request"]
        assert payload["temperature"]==reg.get("temperature",0) and payload["reasoning_effort"]=="low" and payload["max_tokens"]==8192
        if reg["model"]=="MiniMax-M3.1-Flash":
            assert rec["provider_route"]=="minimax-official-subscription" and payload["model"]==reg["model"]
        reply=rec.get("reply",{})
        usage=reply.get("usage",{});account=usage.get("opencode",{})
        response=path/(rid+"-response.json")
        wire[rid]=dict(receipt=reply.get("id"),model=reply.get("model"),error=rec.get("error"),
            finish=(reply.get("choices") or [{}])[0].get("finish_reason"),prompt=usage.get("prompt_tokens"),
            provider_route=rec.get("provider_route","opencode-go"),business_status=rec.get("service_status_code"),
            http_status=rec.get("http_status"),meter=rec.get("meter"),
            queue_seconds=rec["wire_started"]-rec["started"] if "wire_started" in rec else None,
            completion=usage.get("completion_tokens"),cost=usage.get("cost"),billing=account.get("billing_source"),
            list_cost=account.get("list_cost"),allowance=account.get("allowance"),
            input_hash=sha_file(path/(rid+"-request.json")),output_hash=sha_file(response) if response.exists() else None)
    # Five-tick legal snapshots from the pinned unmodified observer.
    wanted={15000}
    if unlock is not None:wanted.update([unlock,unlock+125,unlock+reg["grace"]])
    snapshots={};last=None;first=None;episode=None
    for row in stream(path/"legal-observations.jsonl.gz"):
        tick=row["tick"];view=row["view"];last=view
        if first is None:first=state(view);episode=row["episode_id"]
        if tick in wanted:snapshots[tick]=state(view)
    if report.get("status","").startswith("terminal_"):
        terminal=report.get("terminal") or {}
    else:terminal={}
    hashes={}
    derived=list((path/"support").rglob("unlocked-*.oramap"))
    map_members={}
    if derived:
        import zipfile
        assert len(derived)==1
        with zipfile.ZipFile(derived[0]) as z:
            map_members={key:sha_bytes(z.read(key)) for key in sorted(z.namelist())}
    files=[rp,path/"events.jsonl",path/"model-calls.jsonl",path/"legal-observations.jsonl.gz",path/"manifest.json"]
    files.extend(sorted(path.rglob("*.orarep")))
    for p in files:
        if p.is_file():hashes[p.relative_to(path).as_posix()]=sha_file(p)
    return dict(seed=case["seed"],map=case["map"],arm=arm,episode=episode,status=report.get("status","no_report"),
        error_type=report.get("error_type") or (type(report["error"]).__name__ if report.get("error") else None),
        unlock=unlock,first=first,checkpoints=snapshots,last=state(last) if last else None,
        asset_samples=checkpoints,final_military=report.get("military_outcome",{}),
        last_tick=report.get("last_observed_tick"),terminal=terminal,peak=report.get("peak_overlapping_model_workers"),
        clock=report.get("clock",{}),engine=report.get("runtime_check",{}).get("engine_commit"),
        issued=issued,returned=returned,receipts=wire,refresh=refresh,installs=installs,samples=samples,
        activations=activations,orders=orders,hashes=hashes,map_members=map_members)

def extract(out,raw,allow_missing=False,refresh=False):
    reg=read(out/"registration.json")
    dest=out/"compact";dest.mkdir(exist_ok=True)
    for case in reg["cases"]:
        for arm in case["order"]:
            name=f"{case['seed']}-{arm}"
            target=dest/(name+".json.gz")
            if target.exists() and not refresh:continue
            if not (raw/name/"report.json").exists() and not allow_missing:continue
            save(target,extract_one(raw,case,arm,reg))
            print(name,flush=True)

def native_outcome(d,reg):
    if d["status"] in ("terminal_state","terminal_observation"):
        return {"Multi1":"win","Multi0":"loss"}.get(d["terminal"].get("winner"),"unknown")
    last=d["last"]
    if d["status"]=="registered_horizon" and last and last["tick"]==reg["end"]==d["last_tick"]:return "horizon"
    return "unknown"

def sign_test(positive,negative):
    n=positive+negative
    return min(1.,2*sum(math.comb(n,i) for i in range(min(positive,negative)+1))/2**n) if n else None

def exact_binomial_interval(k,n,alpha=.05):
    if not n:return None
    def upper_tail(p,cut):
        return sum(math.comb(n,j)*p**j*(1-p)**(n-j) for j in range(cut,n+1))
    def invert_tail(cut,target):
        lo,hi=0.,1.
        for _ in range(55):
            mid=(lo+hi)/2
            if upper_tail(mid,cut)<target:lo=mid
            else:hi=mid
        return (lo+hi)/2
    return [0 if k==0 else invert_tail(k,alpha/2),
            1 if k==n else invert_tail(k+1,1-alpha/2)]

def recovery_summary(anchors):
    import statistics
    result={}
    for role in ("all","logistics","tactics"):
        subset=[r for r in anchors if role=="all" or r["role"]==role]
        complete=[r for r in subset if r["window_complete"]]
        result[role]=dict(denials=len(subset),complete_750_tick_windows=len(complete),
            budget_exhausted_at_denial=sum(r["budget_left"]<=0 for r in subset))
        for label,key in (("request","next_request_wait"),("accept","next_accept_wait"),("install","next_install_wait")):
            observed=[r[key] for r in subset if r[key] is not None]
            result[role][label]=dict(observed_eventually=len(observed),
                no_observed_followup=len(subset)-len(observed),median_wait_ticks_if_observed=statistics.median(observed) if observed else None,
                within_750_among_complete=sum(r[key] is not None and r[key]<=750 for r in complete))
    return result

def csv_write(path,rows):
    with path.open("w",newline="",encoding="utf8") as f:
        if not rows:return
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)

def summarize_game(d,reg):
    issued=d["issued"];returned=d["returned"];wire=d["receipts"]
    unlock=d["unlock"];opened=None if unlock is None else unlock+reg["grace"]
    assert len(issued)<=reg["cap"] and (d["peak"] or 0)<=reg["workers"]
    assert set(wire)<=set(issued) and set(returned)<=set(issued)
    version=0;rejections=[];log_changes=collections.Counter();accepted=0
    for rid,e in sorted(returned.items(),key=lambda item:item[1]["seq"]):
        req=issued[rid]
        if req["role"]=="strategy":
            if e["accepted"]:version+=1
            continue
        a=e["audit"]
        if e["accepted"]:assert a
        if not a:continue
        assert a["old"]==req["version"] and a["current"]==version and a["crossed"]==(a["old"]<version)
        assert a["unlocked"] and req["unlocked"] and a["first"]==req["first"]
        should=bool(opened is not None and e["tick"]>=opened and not req["first"] and a["crossed"])
        assert a["block"]==should and e["accepted"]!=should
        assert set(a["changed_fields"])=={k for k,v in a["resident_core"].items() if a["proposed_core"][k]!=v}
        if e["accepted"]:
            accepted+=1
            if req["role"]=="logistics":log_changes.update(a["changed_fields"])
        else:rejections.append((rid,e))
    for r in issued.values():
        assert unlock is not None and r["tick"]>=unlock+125 and r["unlocked"]
        if r["tick"]<opened:assert r["first"]
    for rid,q in wire.items():
        if q["receipt"]:assert q["model"]==reg["model"]
        assert q["billing"] in ("go",None)
        if reg["model"]=="MiniMax-M3.1-Flash":
            assert q["provider_route"]=="minimax-official-subscription"
            if q["receipt"] and not q["error"]:
                assert q["business_status"] in (None,0) and q["http_status"]==200
                assert min(q["meter"]["current_interval_remaining_percent"],q["meter"]["current_weekly_remaining_percent"])>=10
    refresh_sent=set()
    for q in d["refresh"]:
        rid=q["request_id"];r=issued[rid];origin=returned[q["origin"]]
        assert d["arm"]=="StrictRefresh" and r["wake"]=="rejected_version_refresh"
        assert origin["audit"]["block"] and r["role"]==q["role"]==origin["role"]
        assert r["version"]==q["version"]>=origin["audit"]["current"]
        assert (r["role"],r["version"]) not in refresh_sent
        refresh_sent.add((r["role"],r["version"]))
    assert len(refresh_sent)==sum(r["wake"]=="rejected_version_refresh" for r in issued.values())
    use=0
    for p in d["installs"]:
        rid=p["id"]
        assert rid in returned and returned[rid]["accepted"]
        s=d["samples"].get(rid)
        if s and s["sha"]==p["sha"] and s["calls"]>0:use+=1
    index=dict(seed=d["seed"],map=d["map"],arm=d["arm"])
    anchors=[]
    for rid,e in rejections:
        a=e["audit"];t=e["tick"]
        fresh=[key for key,r in sorted(issued.items(),key=lambda item:item[1]["seq"])
               if r["seq"]>e["seq"] and r["role"]==e["role"] and r["version"]>=a["current"]]
        accepted_ticks=[returned[key]["tick"] for key in fresh if key in returned and returned[key]["accepted"]]
        installed=[p["tick"] for p in d["installs"] if p["id"] in fresh]
        req=issued[fresh[0]]["tick"] if fresh else None
        wait=lambda tick:None if tick is None else tick-t
        anchors.append(dict(**index,id=rid,role=e["role"],tick=t,version=a["current"],
            budget_left=reg["cap"]-sum(r["seq"]<e["seq"] for r in issued.values()),window_complete=int((d["last_tick"] or 0)>=t+750),
            next_request_wait=wait(req),next_accept_wait=wait(min(accepted_ticks,default=None)),
            next_install_wait=wait(min(installed,default=None))))
    rs=list(wire.values())
    orders=collections.Counter(row[1] for row in d["orders"])
    outcome=native_outcome(d,reg)
    final=d["final_military"].get("assets_value")
    cap_asset=final if outcome=="horizon" and d["last_tick"]==reg["end"] else None
    ticks=[int(t) for t in d["asset_samples"]]
    t10=min(ticks,key=lambda t:(abs(t-15000),t),default=None)
    check=d["checkpoints"]
    before_initial=check.get(str(unlock+125)) if unlock is not None else None
    before_gate=check.get(str(opened)) if opened is not None else None
    initial=d["first"] or {}
    receipts=[q["receipt"] for q in rs if q["receipt"]]
    assert len(set(receipts))==len(receipts)
    def duration(d):return d["terminal"].get("tick") or d["last_tick"]
    game=dict(**index,outcome=outcome,status=d["status"],error_type=d.get("error_type"),endpoint_tick=duration(d),last_observation=d["last_tick"],
        unlocked_tick=unlock,first_hash=initial.get("hash"),unlocked_warm_hash=(before_initial or {}).get("hash"),
        warm_inventory_hash=sha_bytes(canonical([before_initial["units"],before_initial["buildings"]]).encode()) if before_initial else None,
        warm_economy_hash=sha_bytes(canonical(before_initial["economy"]).encode()) if before_initial else None,
        warm_queue_hash=sha_bytes(canonical(before_initial["queue"]).encode()) if before_initial else None,
        gate_open_hash=(before_gate or {}).get("hash"),opening_tick=opened,cap_assets=cap_asset,last_assets=final,
        assets_10m_nearest_tick=t10,assets_10m_nearest=d["asset_samples"].get(str(t10)),exact_assets_10m=bool(t10==15000),
        cash_10m=(check.get("15000") or {}).get("economy",{}).get("cash"),
        ore_10m=(check.get("15000") or {}).get("economy",{}).get("ore"),
        last_cash=(d["last"] or {}).get("economy",{}).get("cash"),last_ore=(d["last"] or {}).get("economy",{}).get("ore"),
        issued=len(issued),receipts=len(receipts),provider_errors=sum(bool(q["error"]) for q in rs),
        missing_receipt=len(issued)-len(receipts),budget_exhausted=len(issued)==reg["cap"],
        prompt_tokens=sum(q["prompt"] or 0 for q in rs),completion_tokens=sum(q["completion"] or 0 for q in rs),
        billed_receipts=sum(q["cost"] is not None for q in rs),
        cost=sum(q["cost"] for q in rs if q["cost"] is not None) if any(q["cost"] is not None for q in rs) else None,
        business_success=sum(q.get("business_status")==0 for q in rs),
        business_code_missing=sum(q.get("business_status") is None for q in rs),
        direct_subscription_receipts=sum(q.get("provider_route")=="minimax-official-subscription" and bool(q["receipt"]) for q in rs),
        go_receipts=sum(q["billing"]=="go" for q in rs),
        allowance=sum(q["allowance"] or 0 for q in rs) if any(q["allowance"] is not None for q in rs) else None,
        list_cost=sum(q["list_cost"] or 0 for q in rs) if any(q["list_cost"] is not None for q in rs) else None,preunlock_requests=0,
        peak=d["peak"],clock_pass=d["clock"].get("passed"),denials=len(rejections),
        logistics_denials=sum(e["role"]=="logistics" for _,e in rejections),refreshes=len(d["refresh"]),
        recover30s=sum(q["next_request_wait"] is not None and q["next_request_wait"]<=750 for q in anchors),
        accept30s=sum(q["next_accept_wait"] is not None and q["next_accept_wait"]<=750 for q in anchors),
        install30s=sum(q["next_install_wait"] is not None and q["next_install_wait"]<=750 for q in anchors),
        accepted_downstream=accepted,accepted_logistics_changes=sum(bool(e["audit"].get("changed_fields")) for e in returned.values()
             if e["role"]=="logistics" and e["accepted"] and e["audit"]),
        changed_harvesters=log_changes["harvester_target"],changed_refineries=log_changes["refinery_target"],
        changed_reserve=log_changes["reserve"],changed_units=log_changes["unit_targets"],changed_tech=log_changes["tech_level"],
        installed=len(d["installs"]),observed_used=use,sampled_calls=sum(p["calls"] for p in d["samples"].values()),
        native_build_orders=orders[6],native_unit_orders=orders[7],native_placement_orders=orders[11])
    return game,anchors

def group_summary(rows):
    counts=collections.Counter(r["rank"] for r in rows)
    wins,losses,ties,unknown=[counts[k] for k in (1,-1,0,None)]
    n=len(rows)
    return dict(n=n,favorable=wins,unfavorable=losses,tied=ties,unknown=unknown,p_sign=sign_test(wins,losses),
                net_bounds=[(wins-losses-unknown)/n,(wins-losses+unknown)/n] if n else None,
                exact95_favorable_fraction_among_nonties=exact_binomial_interval(wins,wins+losses))

def service_summary(wire,issued):
    receipts=[r for r in wire if r["receipt"]]
    waiting=sorted(r["queue_seconds"] for r in receipts if r.get("queue_seconds") is not None)
    token_records=[r for r in receipts if isinstance(r.get("prompt"),int) and isinstance(r.get("completion"),int)]
    failures=[r for r in wire if not r["receipt"]]
    http=collections.Counter(str(r["http_status"]) if r.get("http_status") is not None else "unobserved" for r in wire)
    failure_types=collections.Counter()
    for r in failures:
        error=r.get("error") or ""
        if "allowance below registered guard" in error:label="quota_guard"
        elif "subscription inference slots busy" in error:label="slot_timeout"
        elif r.get("http_status") is not None:label="http_response"
        elif r.get("queue_seconds") is None:label="pre_wire_connection_or_meter"
        else:label="wire_connection"
        failure_types[label]+=1
    input_tokens=sum(r["prompt"] for r in token_records)
    output_tokens=sum(r["completion"] for r in token_records)
    return dict(issued=issued,ledger_records=len(wire),unlogged_attempts=issued-len(wire),response_ids=len(receipts),
        http_statuses=dict(http),business_codes=dict(collections.Counter(str(r.get("business_status")) for r in wire)),
        no_receipt_reasons=dict(failure_types),quota_guard=sum("allowance below registered guard" in (r.get("error") or "") for r in wire),
        receipt_both_token_fields=len(token_records),receipt_missing_token_fields=len(receipts)-len(token_records),
        covered_input_tokens=input_tokens,covered_output_tokens=output_tokens,covered_total_tokens=input_tokens+output_tokens,
        receipt_pre_wire_seconds_n=len(waiting),receipt_pre_wire_seconds_p95=waiting[math.ceil(.95*len(waiting))-1] if waiting else None,
        p95_definition="Nearest-rank empirical percentile from worker start to the actual HTTP inference attempt, including slot wait and any subscription check, among responses with a service ID and both timing marks.")

def native_table(rows):
    table={a+"/"+b:0 for a in ("win","loss") for b in ("win","loss")}
    other=collections.Counter()
    for p in rows:
        cell=p["refresh"]+"/"+p["wait"]
        if cell in table:table[cell]+=1
        else:other[cell]+=1
    return dict(refresh_then_wait=table,other_states=dict(other),pairs=len(rows))

def score(out):
    reg=read(out/"registration.json")
    games=[];pairs=[];all_anchors=[];seen_receipts=set();wire_by_arm={arm:[] for arm in ARMS}
    for case in reg["cases"]:
        paired={};map_members=[]
        for arm in case["order"]:
            d=read(out/"compact"/f"{case['seed']}-{arm}.json.gz")
            assert (d["seed"],d["map"],d["arm"])==(case["seed"],case["map"],arm)
            game,anchors=summarize_game(d,reg);all_anchors.extend(anchors)
            ids={w["receipt"] for w in d["receipts"].values() if w["receipt"]}
            assert not ids&seen_receipts
            seen_receipts.update(ids)
            wire_by_arm[arm].extend(d["receipts"].values())
            games.append(game);paired[arm]=game;map_members.append(d.get("map_members"))
        w,r=paired["StrictWait"],paired["StrictRefresh"]
        rank={"win":2,"horizon":1,"loss":0}
        result=None
        if w["outcome"] in rank and r["outcome"] in rank:
            if r["outcome"]!=w["outcome"]:result=1 if rank[r["outcome"]]>rank[w["outcome"]] else -1
            elif r["outcome"]!="horizon":result=0
            elif r["cap_assets"] is not None and w["cap_assets"] is not None:
                result=(r["cap_assets"]>w["cap_assets"])-(r["cap_assets"]<w["cap_assets"])
        def compare(k):return w[k]==r[k] if w[k] is not None and r[k] is not None else None
        pairs.append(dict(seed=case["seed"],map=case["map"],wait=w["outcome"],refresh=r["outcome"],
            wait_asset=w["cap_assets"],refresh_asset=r["cap_assets"],rank=result,same_first_hash=compare("first_hash"),
            same_unlocked_warm_hash=compare("unlocked_warm_hash"),same_warm_inventory=compare("warm_inventory_hash"),
            same_warm_economy=compare("warm_economy_hash"),same_warm_queue=compare("warm_queue_hash"),
            same_gate_open_hash=compare("gate_open_hash"),both_had_denials=bool(w["denials"] and r["denials"]),
            same_unlock_tick=compare("unlocked_tick"),same_map_members=(map_members[0]==map_members[1]) if all(map_members) else None,delta_denials=r["denials"]-w["denials"],
            delta_admitted_30s=r["recover30s"]-w["recover30s"],delta_accepted_30s=r["accept30s"]-w["accept30s"],
            delta_installed_30s=r["install30s"]-w["install30s"]))
    by_arm={}
    fields=("issued","receipts","missing_receipt","provider_errors","prompt_tokens","completion_tokens","billed_receipts",
        "cost","go_receipts","business_success","business_code_missing","direct_subscription_receipts","allowance","list_cost","preunlock_requests","denials","logistics_denials","refreshes",
        "recover30s","accept30s","install30s","accepted_downstream","accepted_logistics_changes",
        "changed_harvesters","changed_refineries","changed_reserve","changed_units","changed_tech","installed",
        "observed_used","sampled_calls","native_build_orders","native_unit_orders","native_placement_orders")
    for arm in ARMS:
        block=[g for g in games if g["arm"]==arm]
        by_arm[arm]=dict(outcomes=dict(collections.Counter(g["outcome"] for g in block)),
            error_types=dict(collections.Counter(g["error_type"] for g in block if g["error_type"])),
            service=service_summary(wire_by_arm[arm],sum(g["issued"] for g in block)),
            rejection_followup=recovery_summary([x for x in all_anchors if x["arm"]==arm]),
            unlocked=sum(g["unlocked_tick"] is not None for g in block),no_rejection=sum(g["denials"]==0 for g in block),
            exhausted=sum(g["budget_exhausted"] for g in block),clock_passed=sum(g["clock_pass"] is True for g in block),
            totals={k:sum(g[k] for g in block if g[k] is not None) if any(g[k] is not None for g in block) else None for k in fields})
    summary=dict(suite=reg["suite"],primary=group_summary(pairs),arm=by_arm,
        by_map={m:group_summary([p for p in pairs if p["map"]==m]) for m in sorted({p["map"] for p in pairs})},
        paired_outcomes=dict(collections.Counter(p["refresh"]+"/"+p["wait"] for p in pairs)),
        by_map_native_terminal={m:native_table([p for p in pairs if p["map"]==m]) for m in sorted({p["map"] for p in pairs})},
        initialization_by_map={m:{k:dict(collections.Counter(str(p[k]) for p in pairs if p["map"]==m))
            for k in ("same_first_hash","same_unlocked_warm_hash","same_warm_inventory","same_warm_economy","same_warm_queue",
                      "same_gate_open_hash","same_unlock_tick","same_map_members")} for m in sorted({p["map"] for p in pairs})},
        initialization_both_had_denials={k:dict(collections.Counter(str(p[k]) for p in pairs if p["both_had_denials"]))
            for k in ("same_first_hash","same_unlocked_warm_hash","same_warm_inventory","same_gate_open_hash")},
        victory_only=dict(refresh_only=sum(p["refresh"]=="win" and p["wait"] in ("loss","horizon") for p in pairs),
            wait_only=sum(p["wait"]=="win" and p["refresh"] in ("loss","horizon") for p in pairs),
            both=sum(p["refresh"]==p["wait"]=="win" for p in pairs),
            neither=sum(p["refresh"] in ("loss","horizon") and p["wait"] in ("loss","horizon") for p in pairs),
            unknown=sum("unknown" in (p["refresh"],p["wait"]) for p in pairs)),
        initialization={k:dict(collections.Counter(str(row[k]) for row in pairs)) for k in
            ("same_first_hash","same_unlocked_warm_hash","same_warm_inventory","same_warm_economy","same_warm_queue","same_gate_open_hash","same_unlock_tick","same_map_members")},
        process_paired={k:dict(sum=sum(p[k] for p in pairs),p_sign=sign_test(sum(p[k]>0 for p in pairs),sum(p[k]<0 for p in pairs)))
            for k in ("delta_denials","delta_admitted_30s","delta_accepted_30s","delta_installed_30s")},
        registered_pairs=len(reg["cases"]),distinct_receipts=len(seen_receipts))
    csv_write(out/"games.csv",games);csv_write(out/"pairs.csv",pairs);csv_write(out/"rejections.csv",all_anchors)
    save(out/"summary.json",summary)
    return summary

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command",choices=["extract","score"]);cli.add_argument("--out",type=Path,default=DEFAULT)
    cli.add_argument("--raw",type=Path);cli.add_argument("--include-missing",action="store_true");cli.add_argument("--refresh",action="store_true")
    opts=cli.parse_args()
    if opts.command=="extract":
        root=opts.raw or Path(os.environ["OPENRA_UNLOCKED_RUNS"])
        extract(opts.out,root,opts.include_missing,opts.refresh)
    else: print(json.dumps(score(opts.out),ensure_ascii=False))
