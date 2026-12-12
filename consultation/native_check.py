"""Time a consultation policy on the native OpenRA clock with archived labels."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from itertools import product
import argparse
import json
from os import environ
from math import ceil
from pathlib import Path
import random
import statistics
import sys
import time

from consultation import Problem, episode, read, write, reply_bank, ci, SOURCE, HORIZON

OUT = Path(__file__).resolve().parent / "native"
ENGINE = Path(environ.get("EVC_NATIVE_ROOT", Path(__file__).resolve().parents[1] / "native-project"))
HZ = 25
STEP = 100
DWELL = 20
ARMS = ("reserve", "rollout")
BUDGET = 2
CPU_CAP = .080


def load_bank():
    folder = SOURCE / "factor-confirmation/answer-bank"
    source = read(folder / "registration.json")["cases"]
    labels = defaultdict(list)
    for row in source[len(source)//2:]:
        for model, role in product(("glm-5.3-flash","minimax-m3.1-flash"),"AB"):
            rec=read(folder / f"{row['seed']}-{model}-{role}.json")
            expected=next(k["expected"] for k in row["checkpoints"] if k["role"]==role)
            if rec.get("compiled_sign") != expected:
                continue
            latency=rec["finished"]-rec["started"]
            labels[expected].append({
                "model":model,"provider_id":rec["reply"]["id"],"bank_seed":row["seed"],"bank_role":role,
                "text":next(e["request"] for e in row["events"] if e["role"]==role),
                "label":expected,"latency_s":latency,"service":max(1,ceil(latency/4))
            })
    return labels


def register(pilot):
    OUT.mkdir(exist_ok=True)
    design=OUT/("pilot-design.json" if pilot else "design.json")
    if design.exists():
        return read(design)
    bank=load_bank()
    original_fit,_=reply_bank()
    freq=Counter(d for d,ok in original_fit if ok)
    fit=[[d,n/sum(freq.values())] for d,n in sorted(freq.items())]
    scenes=[]
    filled=Counter()
    for seed in range(81100 if pilot else 81800, 85000):
        s=episode(seed,"informative")
        if len(s.first)!=2:
            continue
        keys=sorted({c.key for c in s.first+s.later})
        shared=any(x.key==y.key for x in s.later for y in s.first if x.role!=y.role)
        family="cross-role" if shared else "separate"
        if filled[family]>=(1 if pilot else 16):
            continue
        filled[family]+=1
        rng=random.Random(582 ^ seed)
        signs=dict(zip(keys,rng.sample(sorted(bank),len(keys)),strict=True))
        replies={str(k):rng.choice(bank[sign]) for k,sign in signs.items()}
        resident={}
        for t in s.first:
            old=signs[t.key] if rng.random()<t.resident else rng.choice([l for l in sorted(bank) if l!=signs[t.key]])
            resident["AB"[t.role]]=old
        order=list(ARMS)
        rng.shuffle(order)
        scenes.append(dict(seed=seed,family=family,order=order,resident=resident,replies=replies))
        if len(scenes)==(2 if pilot else 32):
            break
    doc={"design":"Native original two-courier civilian map. The first eligible test templates in two frozen families, counted irrespective of results. Budget two, one worker, identical archived typed answers and delays per request. Simulated estimator uses publicly forecast event probability, independent of realized revision.",
         "fit":fit,"cases":scenes,"success_threshold_per_100":5,"cpu_cap_s":CPU_CAP,"sample_size_reason":"Simulation with two roles gave 0/19 discordant paired count differences in the cross-role family and SD 0.441 visits in 29 separate templates. At 16 seeds per family the normal 95% half width in the latter is about 10.8 visits per 100 goals. This fixed native screen targets large effects, not equivalence around a 5-per-100 threshold.","arms":list(ARMS),"discretization":"4 s per slot at 25 native ticks/s. Commands use the raw archived duration and the observed native return tick, and are checked against the actual release and cutoff. The worker is reconsidered at the following four-second decision boundary. The controller charges measured decision wall time before dispatch.",
         "primary":"Native final continuous dwell completions, paired by template, rollout minus budget reservation. Both use same memo and validity. Prospective test distinct from engineering pilot.",
         "note":"This is a replay of real unambiguous provider responses into continuing native actors. It conditions on valid correct interpretations."}
    write(design,doc)
    return doc


def replay(template,arm,fit,env):
    scene=episode(template["seed"],"informative")
    truth=int(scene.arrived)
    returns={int(k):v for k,v in template["replies"].items()}
    dist=tuple(((d,True),p) for d,p in fit)
    model=Problem(scene,dist)
    real=Problem(scene,dist,clairvoyant=truth,
                 actual={(phase,k):(r["service"],True) for phase in range(2) for k,r in returns.items()})
    state=(0,BUDGET,0,0,-1,0)
    select=model.solve("follow",cpu_cap=CPU_CAP) if arm=="rollout" else model.reserve
    env.reset_episode()
    for role,label in template["resident"].items():
        env.visit(role,label)
    samples=[]
    trace=[]
    observed=env.observe()

    def advance(tick):
        nonlocal observed
        while True:
            now=observed["tick"]
            if not samples or now>samples[-1][0]:
                samples.append((now,observed["positions"]))
            if now>=tick:
                return now
            observed=env.observe()

    def apply(now,cache,won):
        current=truth if now>=scene.reveal*STEP else -1
        for i in real.active(current):
            item=real.tasks[i]
            if (not (won>>i&1) and (cache>>item.key&1)
                    and item.release*STEP<=now<=item.cutoff*STEP):
                label=returns[item.key]["label"]
                receipt=env.visit("AB"[item.role],label)
                trace.append({"kind":"order","goal":i,"label":label,"tick":receipt["tick"],"queued":receipt["queued"]})
                won|=1<<i
        return won

    compute=[]
    timeouts=0
    compute_misses=0
    while state[0]<HORIZON:
        slot,budget,cache,won,world,attempted=state
        tick=advance(slot*STEP)
        start=time.perf_counter()
        try:
            key=select(state)
            if time.perf_counter()-start>CPU_CAP:
                raise TimeoutError
        except TimeoutError:
            timeouts+=1
            key=model.greedy(state,"greedy")
        elapsed=time.perf_counter()-start
        compute.append(elapsed)
        dispatch_tick=advance(tick+ceil(elapsed*HZ))
        boundary=(slot+1)*STEP
        events=[]
        if key>=0:
            receipt=returns[key]
            # Query duration is an archived wall latency. Reconsider at slot boundaries.
            raw_ticks=ceil(receipt["latency_s"]*HZ)
            returned=dispatch_tick+raw_ticks
            nominal=5*ceil((tick+raw_ticks)/5)
            charged=5*ceil(returned/5)
            for i in real.active(truth if nominal>=scene.reveal*STEP else -1):
                task=real.tasks[i]
                if task.key==key and not (won>>i&1) and task.release*STEP<=nominal<=task.cutoff*STEP<charged:
                    compute_misses+=1
            boundary=max(boundary,ceil(returned/STEP)*STEP)
            trace.append({"kind":"consult","key":key,"tick":dispatch_tick,"source":receipt["provider_id"],
                          "latency_s":receipt["latency_s"]})
            events.append((returned,key))
            budget-=1
            attempted|=1<<(key+10*int(slot>=scene.reveal))
        if slot*STEP<scene.reveal*STEP<=boundary:
            events.append((scene.reveal*STEP,-1))
        for scheduled,result in sorted(events):
            native=advance(scheduled)
            if result>=0:
                cache|=1<<result
                trace.append({"kind":"return","key":result,"tick":native})
            won=apply(native,cache,won)
        next_tick=advance(boundary)
        won=apply(next_tick,cache,won)
        world=truth if next_tick>=scene.reveal*STEP else -1
        state=(min(HORIZON,boundary//STEP),budget,cache,won,world,attempted)

    active=real.active(truth)
    horizon=max(real.tasks[i].deadline for i in active)*STEP
    advance(horizon)
    goals=[]
    for i in active:
        task=real.tasks[i]
        role="AB"[task.role]
        target=env.checkpoints[role][returns[task.key]["label"]]
        last=began=None
        done=False
        for tick,positions in samples:
            if tick>task.deadline*STEP:
                break
            if tick<task.release*STEP:
                continue
            if list(positions[role])==list(target):
                if last is None or tick-last>10:
                    began=tick
                last=tick
                if tick-began>=DWELL:
                    done=True
                    break
            else:
                last=began=None
        goals.append({"task":asdict(task),"target":target,"completed":done})
    assert all(e["queued"] for e in trace if e["kind"]=="order")
    return {"seed":template["seed"],"arm":arm,"family":template["family"],"revised":truth,
            "snapshot_count":len(samples),"samples":samples,"goals":goals,"trace":trace,
            "completed":sum(r["completed"] for r in goals),"calls":BUDGET-state[1],"compute_s":compute,"timeouts":timeouts,"compute_missed_cutoff":compute_misses}


def run_native(design,pilot,workers):
    sys.path.insert(0,str(ENGINE))
    from research.embodied_openra.adapter import PuzzleEnvironment
    from adapters.openra import stream_bridge
    import grpc
    old=stream_bridge.StreamBridge
    class Ready(old):
        def __init__(self,address,source):
            stop=time.monotonic()+45
            while True:
                try:
                    with grpc.insecure_channel(address, options=[("grpc.enable_http_proxy",0)]) as channel:
                        channel.unary_unary("/openra.rl.RLBridge/GetState")(b"",timeout=1)
                    break
                except grpc.RpcError:
                    if time.monotonic()>=stop:
                        raise
                    time.sleep(.3)
            super().__init__(address,source)
    stream_bridge.StreamBridge=Ready
    def worker(index):
        time.sleep(index*.6)
        cases=design["cases"][index::workers]
        if not cases:
            return
        with PuzzleEnvironment(OUT/"engines"/f"{time.time_ns()}-{index}",42200+index,
                               seed=361111+index,startup_timeout=70) as env:
            for c in cases:
                for arm in c["order"]:
                    path=OUT/f"{c['seed']}-{arm}.json"
                    if not path.exists():
                        row=replay(c,arm,design["fit"],env)
                        write(path,row)
                        print(c["seed"],arm,row["completed"],row["calls"],flush=True)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        list(executor.map(worker,range(workers)))


def score(design,pilot):
    rows={group:[] for group in ("all","cross-role","separate")}
    for c in design["cases"]:
        a,b=[read(OUT/f"{c['seed']}-{arm}.json") for arm in ARMS]
        assert len(a["goals"])==len(b["goals"])
        for r in (a,b):
            assert r["calls"]<=BUDGET
            assert all(x[0]<y[0] for x,y in zip(r["samples"],r["samples"][1:]))
            assert r["completed"]==sum(g["completed"] for g in r["goals"])
        rows["all"].append((a,b))
        rows[c["family"]].append((a,b))
    summary={}
    for group,pairs in rows.items():
        diffs=[b["completed"]-a["completed"] for a,b in pairs]
        per_policy={arm:[t for pair in pairs for t in pair[i]["compute_s"]] for i,arm in enumerate(ARMS)}
        summary[group]={"seeds":len(pairs),"available":sum(len(a["goals"]) for a,b in pairs),
                        "reserve":sum(a["completed"] for a,b in pairs),"rollout":sum(b["completed"] for a,b in pairs),
                        "paired_win":sum(x>0 for x in diffs),"paired_loss":sum(x<0 for x in diffs),
                        "delta95_per_template":ci(diffs,6060),
                        "compute_p50_ms":{arm:1000*statistics.median(xs) for arm,xs in per_policy.items()},
                        "compute_missed_cutoff":{arm:sum(pair[i].get("compute_missed_cutoff",0) for pair in pairs)
                                                  for i,arm in enumerate(ARMS)},
                        "timeouts":{arm:sum(pair[i].get("timeouts",0) for pair in pairs)
                                    for i,arm in enumerate(ARMS)},
                        "calls":{arm:sum(pair[i]["calls"] for pair in pairs) for i,arm in enumerate(ARMS)},
                        "compute_p95_ms":{arm:1000*statistics.quantiles(
                            [t for pair in pairs for t in pair[i]["compute_s"]],n=20,method="inclusive")[-1]
                            for i,arm in enumerate(ARMS)}}
    diagnostics=[]
    for a,b in rows["all"]:
        paths=[[e["key"] for e in row["trace"] if e["kind"]=="consult"] for row in (a,b)]
        diagnostics.append({"seed":a["seed"],"family":a["family"],"paths":paths,
                            "delta":b["completed"]-a["completed"],"revised":a["revised"]})
    write(OUT/("pilot-differences.json" if pilot else "differences.json"),diagnostics)
    write(OUT/("pilot-summary.json" if pilot else "summary.json"),summary)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("action",choices=("collect","score"))
    ap.add_argument("--pilot",action="store_true")
    ap.add_argument("--workers",type=int,default=4)
    a=ap.parse_args()
    d=register(a.pilot)
    if a.action=="collect":
        run_native(d,a.pilot,a.workers)
    score(d,a.pilot)


