"""Matched native comparison of role-local and team-shared exact caches."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import math
from os import environ
from pathlib import Path
import random
import statistics
import sys
import time

SIBLING = Path(environ.get("EVC_NATIVE_ROOT", Path(__file__).resolve().parents[1] / "native-project"))
sys.path.insert(0, str(SIBLING))
from research.embodied_openra.tasks import build_instance, lexical_target

DEST = Path(__file__).resolve().parent / "cache-scope"
SOURCE = DEST.parent / "inputs/deepseek-checkpoints" if (DEST.parent / "inputs/deepseek-checkpoints").is_dir() else SIBLING / "artifacts/embodied_openra/confirm-01"
HZ = 25


ARMS = ("local","shared")
CALLS = 2
WORKERS = 1


@dataclass
class Role:
    event: dict | None = None
    matched: int = 0
    target: str | None = None
    attempted: int = 0
    retry_at: int = 0


@dataclass
class Job:
    text: str
    subscribers: dict
    result: dict
    delivery_tick: int


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    part.replace(path)


def registration():
    source=read(SOURCE/"registration.json")
    disk=DEST/"design.json"
    if disk.exists():
        return source["cases"],read(disk)["cases"]
    scene=source["cases"][0]
    known,_,_=recorded_service(source["cases"])
    cases=[]
    counts=Counter()
    for seed in range(86300, 99000):
        case=build_instance(seed,scene["cells"],scene["starts"],"burst" if seed%2==0 else "late")
        case["duration"]=38.
        case["events"]=[e for e in case["events"] if e["time"]<case["duration"]]
        case["checkpoints"]=[c for c in case["checkpoints"] if c["time"]<case["duration"]]
        assert len(case["checkpoints"])==4
        opaque=[e for e in case["events"] if not lexical_target(e["request"],case["catalog"])]
        if any(e["request"] not in known for e in opaque):
            continue
        role_text={role:{e["request"] for e in opaque if e["role"]==role} for role in "AB"}
        shared=role_text["A"]&role_text["B"]
        final={(g["role"],g["version"]) for g in case["checkpoints"]}
        possible=any((e["role"],e["version"]) in final and any(
            o["time"]<e["time"] and o["role"]!=e["role"] and o["request"]==e["request"]
            for o in opaque) for e in opaque)
        if shared and not possible:
            continue
        family="transfer-opportunity" if possible else "separate"
        if counts[family]>=16:
            continue
        counts[family]+=1
        case["cache_family"]=family
        cases.append(case)
        if len(cases)==32:
            break
    assert counts=={"transfer-opportunity":16,"separate":16}
    write(disk,{"cases":cases,"arms":list(ARMS),"call_cap":CALLS,"worker_cap":WORKERS,
                "protocol":"First 16 unseen seeds in each predeclared stratum, selected from exogenous generator fields with a complete exact-text response archive. Potential transfer means a final opaque request had an earlier matching request from the other role. Independent requests share no opaque full requests. Retain all assigned starts.",
                "endpoint":"Four final visits per template, at least 20 continuous ticks on the correct cell within the final window. Same EDF, literal parser, budgets, gate, and in-flight coalescing.",
                "replies":"Archived DeepSeek interpretations and durations are fixed per template and exact text, including repeated calls. Role-local application checks current version and local authority."})
    return source["cases"],cases


def recorded_service(train):
    rows = [json.loads(line) for line in (SOURCE / "ledger.jsonl").read_text(encoding="utf8").splitlines()]
    sent = {r["call"]: r for r in rows if r["event"] == "dispatch"}
    returned = {r["call"]: r for r in rows if r["event"] == "result"}
    train_ids = {c["seed"] for c in train}
    labels = Counter()
    latencies = []
    bank = defaultdict(list)
    for call, request in sent.items():
        text = json.loads(request["request"]["messages"][-1]["content"])["request"]
        reply = returned[call]
        label = json.loads(reply["content"])["checkpoint"] if reply["finish_reason"] == "stop" else None
        bank[text].append({"source_call": call, "label": label, "latency": reply["latency"]})
        if request["context"]["seed"] in train_ids:
            labels[label] += 1
            latencies.append(reply["latency"])
    for offers in bank.values():
        assert len({r["label"] for r in offers}) == 1
    latencies.sort()
    modeled = [latencies[int((i + .5) * len(latencies) / 16)] for i in range(16)]
    priors = {label: count / sum(labels.values()) for label, count in labels.items()}
    return bank, modeled, priors


def replay(case, name, env, bank):
    def cache_key(role,text):
        return (role if name=="local" else None,text)
    roles = {role: Role() for role in case["starts"]}
    cache = {}
    inflight = []
    history = []
    observed = []
    events = iter(case["events"])
    event = next(events, None)
    arrivals = [None] * len(case["checkpoints"])
    first = [None] * len(arrivals)
    last = [None] * len(arrivals)
    calls = 0
    env.reset_episode()
    wall = time.monotonic()

    def install(role, label, version, mode, *origin):
        state = roles[role]
        if now > state.event["deadline"] or state.matched == state.event["version"]:
            return
        if state.target != label:
            receipt = env.visit(role, label)
            if not receipt["queued"]:
                raise RuntimeError("OpenRA rejected a legal checkpoint visit")
            state.target = label
        state.matched = version
        history.append([tick, mode, role, version, label, *origin])

    while True:
        obs = env.observe()
        tick = obs["tick"]
        if observed and tick <= observed[-1][0]:
            continue
        now = tick / HZ
        if time.monotonic() - wall > case["duration"] * 2 + 12:
            raise RuntimeError("Engine clock failed to reach the fixed horizon")
        observed.append([tick, obs["positions"]])
        for i, goal in enumerate(case["checkpoints"]):
            if arrivals[i] is None and goal["release"]<=now<=goal["time"]:
                if list(obs["positions"][goal["role"]])==case["cells"][goal["role"]][goal["expected"]]:
                    if last[i] is None or tick-last[i]>10:
                        first[i]=tick
                    last[i]=tick
                    if tick-first[i]>=20:
                        arrivals[i]=tick
                else:
                    first[i]=last[i]=None
        while event is not None and event["time"] <= now:
            role = event["role"]
            state = roles[role]
            state.event = event
            state.retry_at = 0
            literal = lexical_target(event["request"], case["catalog"])
            if literal is not None:
                install(role, literal, event["version"], "literal")
            event = next(events, None)

        due = [job for job in inflight if job.delivery_tick <= tick]
        for job in due:
            inflight.remove(job)
            label = job.result["label"]
            if label is not None:
                for origin in sorted(job.subscribers):
                    cache.setdefault(cache_key(origin,job.text),
                                     (label,origin,job.result["source_call"],tick))
            for role, version in job.subscribers.items():
                state = roles[role]
                latest = state.event["version"]
                if latest != version:
                    state.retry_at = tick
                    history.append([tick, "reject", role, version, latest])
                elif label is not None:
                    install(role, label, version, "return" if latest == version else "stale-install")

        for role, state in roles.items():
            if state.event:
                record=cache.get(cache_key(role,state.event["request"]))
                if record:
                    label,origin,source_call,return_tick=record
                    install(role,label,state.event["version"],"memo",origin,source_call,return_tick)

        if now >= case["duration"]:
            break
        busy = {role for job in inflight for role in job.subscribers}
        candidates = defaultdict(list)
        for role, state in roles.items():
            active = state.event
            if (active is None or role in busy or active["version"] in (state.matched, state.attempted)
                    or now >= active["deadline"] or tick < state.retry_at):
                continue
            if (state.retry_at or now - active["time"] >= .7 or active["deadline"] - now <= 7):
                candidates[active["request"]].append(role)

        order=sorted(candidates,key=lambda text: (
            min(roles[role].event["deadline"] for role in candidates[text]),text))
        for text in order[:min(WORKERS-len(inflight),CALLS-calls)]:
            subscribers = {}
            for role in candidates[text]:
                state = roles[role]
                state.attempted = state.event["version"]
                subscribers[role] = state.attempted
            digest = hashlib.sha256(f"{case['seed']}|{text}".encode()).digest()
            result = bank[text][int.from_bytes(digest[:8], "little") % len(bank[text])]
            calls += 1
            inflight.append(Job(text, subscribers, result, tick + math.ceil(result["latency"] * HZ)))
            history.append([tick, "dispatch", subscribers, result["source_call"]])
    return {"seed":case["seed"], "variant":name, "calls":calls, "observations":observed,
            "trace":history, "arrivals":arrivals, "completed":sum(t is not None for t in arrivals),
            "clock_rate":tick/(time.monotonic()-wall)}


def score(test):
    outcomes={c["seed"]:{arm:read(DEST/f"{c['seed']}-{arm}.json") for arm in ARMS} for c in test}
    summary={}
    for group in ("all","transfer-opportunity","separate"):
        cases=[c for c in test if group=="all" or c["cache_family"]==group]
        data=[outcomes[c["seed"]] for c in cases]
        delta=[r["shared"]["completed"]-r["local"]["completed"] for r in data]
        rng=random.Random(782921)
        samples=sorted(statistics.mean(rng.choices(delta,k=len(delta))) for _ in range(10000))
        summary[group]={
            "n":len(data),"goals":4*len(data),
            "completed":{arm:sum(x[arm]["completed"] for x in data) for arm in ARMS},
            "calls":{arm:sum(x[arm]["calls"] for x in data) for arm in ARMS},
            "delta95_per_template":[samples[249],samples[9749]],
            "paired_win":sum(x>0 for x in delta),"paired_loss":sum(x<0 for x in delta),
            "cross_role_reuse":sum(e[1]=="memo" and e[2]!=e[5] for x in data for e in x["shared"]["trace"])}
    write(DEST/"summary.json",summary)
    print(json.dumps(summary,indent=2),flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("collect", "score"))
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    DEST.mkdir(exist_ok=True)
    train, test = registration()
    if args.action == "collect":
        from research.embodied_openra.adapter import PuzzleEnvironment
        from adapters.openra import stream_bridge
        import grpc

        original_bridge = stream_bridge.StreamBridge
        class ReadyBridge(original_bridge):
            def __init__(self, address, source_root):
                end = time.monotonic() + 35
                while True:
                    try:
                        with grpc.insecure_channel(address, options=[("grpc.enable_http_proxy", 0)]) as channel:
                            channel.unary_unary("/openra.rl.RLBridge/GetState")(b"", timeout=1)
                        break
                    except grpc.RpcError:
                        if time.monotonic() >= end:
                            raise
                        time.sleep(.3)
                super().__init__(address, source_root)
        stream_bridge.StreamBridge = ReadyBridge

        bank, delays, priors = recorded_service(train)
        assert all(lexical_target(e["request"], c["catalog"]) is not None or e["request"] in bank
                   for c in test for e in c["events"])

        def collect(worker):
            time.sleep(worker * .6)
            pending = test[worker::args.workers]
            engines = DEST / "engines" / f"{time.time_ns()}-worker-{worker}"
            with PuzzleEnvironment(engines, 42320 + worker, seed=125071 + worker, startup_timeout=65) as env:
                for case in pending:
                    order = list(ARMS)
                    random.Random(case["seed"] ^ 52114).shuffle(order)
                    for name in order:
                        path = DEST / f"{case['seed']}-{name}.json"
                        if path.exists():
                            continue
                        result = replay(case, name, env, bank)
                        write(path, result)
                        print(case["seed"], name, result["completed"], result["calls"], round(result["clock_rate"], 2), flush=True)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(collect, range(args.workers)))
    score(test)


if __name__ == "__main__":
    main()
