"""Real-time experiment on the isolated, unarmed OpenRA checkpoint puzzle.

The only model output is a logical checkpoint identifier. The native engine
performs movement, and the evaluator reads actual civilian game positions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from research.online_reports.client import ReportClient, MODEL
from .tasks import build_instance, lexical_target
from .adapter import PuzzleEnvironment, puzzle_layout

HERE=Path(__file__).resolve().parent
ARMS=("H","P","E","S","Shared","Local","Installed","Serial")
SYSTEM=("Interpret a complete natural-language request for a fictional "
        "civilian checkpoint puzzle. Use only the public checkpoint catalog. "
        "The latest request replaces earlier requests. Return exactly one JSON "
        "object with key checkpoint and one catalog identifier as its value. "
        "Do not output coordinates, movement plans, code, or other actions.")


@dataclass(frozen=True)
class Schedule:
    call_cap: int=6
    period: float=2.0
    quiet: float=.7
    allowance: float=5.0
    phase_s: float=19.


def decode(result, catalog):
    if "error" in result or result.get("finish_reason")!="stop":
        return None
    try:
        obj=json.loads(result["content"])
        if set(obj)=={"checkpoint"} and isinstance(obj["checkpoint"],str) and obj["checkpoint"] in catalog:
            return obj["checkpoint"]
    except (TypeError,ValueError,KeyError):
        pass
    return None


def run_case(case,arm,client,api_pool,out,env,worker,settings):
    out.mkdir(parents=True,exist_ok=False)
    state={role:dict(version=0,installed=0,request="",history=[],release=0.,deadline=0.,
                     attempted=set(),destination=None) for role in case["starts"]}
    cache={}
    in_flight={}
    trace=[]
    observations=[]
    scores=[dict(check,correct=False,first_arrival_tick=None) for check in case["checkpoints"]]
    events=iter(sorted(case["events"],key=lambda x:x["time"]))
    event=next(events,None)
    calls=0
    next_period=settings.period
    last_wall=None
    start=None
    failure=None
    end_tick=0
    reset_observation=None
    reset_index=None
    cached=arm in ("Shared","Local","Installed","Serial")
    workers=1 if arm=="Serial" else 2

    def emit(kind,now,**kw):
        trace.append(dict(kind=kind,game_s=round(now,5),
                          wall_s=round(time.monotonic()-start,5),**kw))

    def key(role,request):
        return (role if arm=="Local" else "all",request)

    def install(role,target,now,kind,**details):
        s=state[role]
        if s["installed"]==s["version"] or now>s["deadline"]:
            return False
        receipt=env.visit(role,target)
        s.update(installed=s["version"],destination=target)
        emit(kind,now,role=role,version=s["version"],checkpoint=target,
             receipt=receipt,**details)
        return True

    def use_cache(role,now):
        s=state[role]
        entry=cache.get(key(role,s["request"]))
        if entry:
            return install(role,entry["checkpoint"],now,"cache_hit",
                           origin_role=entry["role"],origin_call=entry["call"])
        return False

    def remember(role,request,target,result,now,disposition):
        k=key(role,request)
        if cached and target is not None and k not in cache:
            cache[k]=dict(checkpoint=target,role=role,call=result.get("call"),
                          disposition=disposition)
            emit("cache_store",now,role=role,checkpoint=target,call=result.get("call"),
                 origin=disposition)

    def compile_request(role,version,prompt):
        result=client.complete(SYSTEM,prompt,{"project":"unarmed-checkpoint-puzzle",
            "seed":case["seed"],"family":case["family"],"arm":arm,
            "role":role,"version":version})
        return result,time.monotonic()-start

    try:
        reset_observation=env.reset_episode()
        reset_index=env.reset_count
        start=time.monotonic()
        previous_tick=-1
        while True:
            obs=env.observe()
            tick=obs["tick"]
            now=tick/25.
            end_tick=tick
            last_wall=time.monotonic()-start
            if tick!=previous_tick:
                previous_tick=tick
                observations.append(dict(tick=tick,engine_tick=obs.get("engine_tick"),
                    wall_s=last_wall,positions=obs["positions"]))
                # The evaluator, separate from the decision loop, records real
                # presence within each registered final request's window.
                for score in scores:
                    if score["correct"] or not score["release"]<=now<=score["time"]:
                        continue
                    expected=case["checkpoints_by_role"][score["role"]][score["expected"]]
                    if list(obs["positions"][score["role"]])==list(expected):
                        score.update(correct=True,first_arrival_tick=tick)
            while event is not None and event["time"]<=now:
                role=event["role"]
                s=state[role]
                s.update(request=event["request"],version=event["version"],
                         release=event["time"],deadline=event["deadline"])
                s["history"].append(event["request"])
                target=lexical_target(s["request"],case["catalog"])
                emit("request",now,role=role,version=s["version"],local=target is not None,
                     deadline=s["deadline"])
                if target is not None:
                    install(role,target,now,"local_install")
                elif cached:
                    use_cache(role,now)
                event=next(events,None)

            for role,(version,request,future) in list(in_flight.items()):
                if not future.done():
                    continue
                del in_flight[role]
                result,returned=future.result()
                target=decode(result,case["catalog"])
                s=state[role]
                if target is None:
                    disposition="invalid_or_failed"
                elif s["version"]!=version:
                    disposition="superseded"
                elif now>s["deadline"]:
                    disposition="late"
                elif s["installed"]==version:
                    disposition="already_installed"
                elif install(role,target,now,"model_install",call=result.get("call")):
                    disposition="installed"
                else:
                    disposition="not_installed"
                if cached and (arm!="Installed" or disposition=="installed"):
                    remember(role,request,target,result,now,disposition)
                emit("return",now,role=role,version=version,returned_wall_s=returned,
                     call=result.get("call"),target=target,disposition=disposition,
                     error=result.get("error"))
            if cached:
                for role in state:
                    use_cache(role,now)

            if now>=case["duration"]:
                break
            is_period=now>=next_period
            if is_period:
                while next_period<=now:
                    next_period+=settings.period
            candidates=[]
            for role,s in state.items():
                if (role in in_flight or s["version"]==s["installed"]
                    or s["version"] in s["attempted"] or s["deadline"]<=now):
                    continue
                age=now-s["release"]
                slack=s["deadline"]-now
                allowed=(arm=="E" or arm=="P" and is_period or
                         arm not in ("H","E","P") and
                         (age>=settings.quiet or slack<=settings.allowance))
                if allowed:
                    candidates.append((s["deadline"],role))
            for _,role in sorted(candidates):
                if calls>=settings.call_cap or len(in_flight)>=workers:
                    break
                s=state[role]
                version=s["version"]
                request=s["request"]
                s["attempted"].add(version)
                calls+=1
                prompt=json.dumps(dict(catalog=case["catalog"],request=request,
                        recent_requests=s["history"][-6:]),ensure_ascii=False)
                future=api_pool.submit(compile_request,role,version,prompt)
                in_flight[role]=(version,request,future)
                emit("dispatch",now,role=role,version=version,deadline=s["deadline"])
            time.sleep(.035)
            if last_wall>case["duration"]*1.6+10:
                raise RuntimeError("game clock did not reach registered horizon")
    except Exception as exc:
        failure=f"{type(exc).__name__}: {exc}"
    finally:
        if start is not None:
            for role,(version,request,future) in in_flight.items():
                result,returned=future.result()
                emit("after_horizon",end_tick/25.,role=role,version=version,
                     call=result.get("call"),returned_wall_s=returned,error=result.get("error"))

    elapsed=last_wall or 0.
    rate=end_tick/elapsed if elapsed>0 else None
    row=dict(seed=case["seed"],family=case["family"],arm=arm,total=len(scores),
             correct=sum(x["correct"] for x in scores),all_correct=all(x["correct"] for x in scores),
             calls=calls,cache_hits=sum(x["kind"]=="cache_hit" for x in trace),
             cross_tab_hits=sum(x["kind"]=="cache_hit" and x["origin_role"]!=x["role"] for x in trace),
             end_tick=end_tick,elapsed_wall=elapsed,ticks_per_second=rate,
             engine_worker=worker,reset_index=reset_index,reset_observation=reset_observation,
             initial_engine_tick=reset_observation["engine_tick"] if reset_observation else None,
             failure=failure,checkpoints=scores,trace=trace,observations=observations)
    (out/"result.json").write_text(json.dumps(row,indent=2,ensure_ascii=False),encoding="utf-8")
    print(f"{out.name} {row['correct']}/{row['total']} calls={calls} TPS={rate} failure={failure}",flush=True)
    return {k:v for k,v in row.items() if k not in ("trace","observations","checkpoints")}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--start",type=int,required=True)
    p.add_argument("--n",type=int,required=True)
    p.add_argument("--arms",default="H,P,S,Shared")
    p.add_argument("--budget",type=float,required=True)
    p.add_argument("--parallel",type=int,default=4)
    p.add_argument("--port-base",type=int,default=25300)
    p.add_argument("--call-cap",type=int,default=6)
    p.add_argument("--period",type=float,default=2.)
    p.add_argument("--quiet",type=float,default=.7)
    p.add_argument("--allowance",type=float,default=5.)
    p.add_argument("--phase",type=float,default=19.)
    args=p.parse_args()
    arms=args.arms.split(",")
    if not set(arms)<=set(ARMS):
        raise ValueError("unknown arm")
    settings=Schedule(args.call_cap,args.period,args.quiet,args.allowance,args.phase)
    layout=puzzle_layout()
    cases=[]
    for i in range(args.n):
        case=build_instance(args.start+i,layout["checkpoints"],layout["starts"],
                            ("burst","late")[i%2],phase_s=settings.phase_s)
        case["checkpoints_by_role"]=layout["checkpoints"]
        case["starts"]=layout["starts"]
        cases.append(case)
    order=[]
    for case in cases:
        opts=arms[:]
        random.Random(case["seed"]+129).shuffle(opts)
        order.extend((case,a) for a in opts)
    args.out.mkdir(parents=True,exist_ok=False)
    files=[HERE/name for name in ("run.py","adapter.py","tasks.py","puzzle_map.py")]
    files.append(HERE.parent/"online_reports"/"client.py")
    worker_count=min(args.parallel,len(order))
    worker_seeds=[args.start+1000000+i for i in range(worker_count)]
    registration=dict(cases=cases,arms=arms,settings=asdict(settings),model=MODEL,
                      workers=worker_count,worker_seeds=worker_seeds,
                      budget=args.budget,sequence=[(c["seed"],a) for c,a in order],
                      source_hashes={str(x.relative_to(HERE.parent)):hashlib.sha256(x.read_bytes()).hexdigest() for x in files})
    (args.out/"registration.json").write_text(json.dumps(registration,indent=2,ensure_ascii=False),encoding="utf-8")
    client=ReportClient(args.out/"ledger.jsonl",args.budget)
    engines=[]
    rows=[]
    try:
        # Sequential native startups avoid simultaneous gRPC handshakes.
        for i,engine_seed in enumerate(worker_seeds):
            env=PuzzleEnvironment(args.out/"worker-engines"/str(i),args.port_base+i,seed=engine_seed)
            engines.append(env)
            env.start()
            print(f"Engine worker {i} ready",flush=True)
        with ThreadPoolExecutor(max_workers=worker_count) as sessions, ThreadPoolExecutor(max_workers=2*worker_count) as api:
            def work(i):
                return [run_case(c,a,client,api,args.out/f"{c['seed']}-{c['family']}-{a}",engines[i],i,settings)
                        for c,a in order[i::worker_count]]
            futures=[sessions.submit(work,i) for i in range(worker_count)]
            for f in futures:
                rows.extend(f.result())
    finally:
        for env in engines:
            env.close()
    (args.out/"summary.json").write_text(json.dumps(dict(rows=rows,calls=client.calls,
      cost_upper=client.spent,blocked=client.blocked),indent=2),encoding="utf-8")
    print(f"Closed {len(rows)} sessions, {client.calls} requests, upper cost {client.spent:.4f} CNY")


if __name__=="__main__":
    main()
