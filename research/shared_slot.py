"""Register two possible dispatches, measure each on native boards, and pair policies by seed."""
import argparse
import csv
import json
import math
import random
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "multi-model/model-extension"
DEST = BASE / "shared-slot"
BANK = BASE / "factor-confirmation/answer-bank"
POLICIES = ("Coverage", "Feasible EDF", "Fanout", "EDF", "Maximum slack")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    candidate = path.with_suffix(".tmp")
    candidate.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    candidate.replace(path)


def register():
    DEST.mkdir(exist_ok=True)
    registration = DEST / "registration.json"
    if registration.exists():
        return read(registration)
    cases = []
    bank_cases = read(BANK / "registration.json")["cases"]
    for index in range(48):
        seed = 893601 + index
        rng = random.Random(seed)
        prior = bank_cases[index % len(bank_cases)]
        shared_role = rng.choice("AB")
        groups = {}
        workload = "stratified" if index < 24 else "independent"
        for group, bank_role in [("shared", shared_role), ("single", "B" if shared_role == "A" else "A")]:
            record = read(BANK / f"{prior['seed']}-glm-5.3-flash-{bank_role}.json")
            check = next(c for c in prior["checkpoints"] if c["role"] == bank_role)
            event = next(e for e in prior["events"] if e["role"] == bank_role)
            n = 2 if group == "shared" else 1
            boards = ["A", "B"] if n == 2 else [rng.choice("AB")]
            rng.shuffle(boards)
            roles = []
            for j, board in enumerate(boards):
                if workload == "independent":
                    deadline, dwell = rng.randint(5, 18), rng.randint(0, 6)
                elif n == 1:
                    deadline, dwell = rng.randint(11, 13), 0
                else:
                    deadline = rng.randint(15, 18)
                    dwell = rng.randint(0, 3) if j < index % 3 else deadline-rng.randint(2, 4)
                roles.append(dict(board=board, deadline=deadline, dwell=dwell))
            groups[group] = dict(question=event["request"], roles=roles, provider_id=record["reply"]["id"],
                                 label=record["compiled_sign"], expected=check["expected"], bank_role=bank_role)
        order = ["shared","single"]
        rng.shuffle(order)
        cases.append(dict(seed=seed, workload=workload, bank_seed=prior["seed"], delay=rng.choice([3,5,7]),
                          order=order, groups=groups))
    reg = dict(registered_utc=datetime.now(timezone.utc).isoformat(), cases=cases,
               service_estimate=5.156, travel_estimate=3.0, hz=25,
               protocol="48 fixed scheduling instances. The first 24 balance 0/1/2 predicted feasible shared subscribers against a feasible earlier singleton. In the other 24 each role independently draws a deadline from 5..18 s and dwell from 0..6 s, uniformly. A single service delay (3,5,7 s) is drawn per instance. Each alternative is measured once from reset, in seeded order. Only subscribers to the selected question can move. Mutually exclusive branches use independent civilian boards with identical initial geometry. Recorded correct GLM answers are replayed. All methods share ties by earliest deadline then group name. A timely continuous hold requires consecutive native observations no more than ten ticks apart. Analyze all instances, retain legitimate misses, repeat only acquisition failures from reset.",
               primary="Difference in timely subscribers per instance, coverage minus feasible EDF. Single two-sided paired exact sign test on all 48, ties omitted. Other comparisons and two workload strata descriptive.")
    write(registration, reg)
    return reg


def actions(case, estimate=8.156):
    groups = case["groups"]
    earliest = {}
    feasible = {}
    slack = {}
    for g, info in groups.items():
        rr = info["roles"]
        earliest[g] = min(r["deadline"] for r in rr)
        feasible[g] = [r["deadline"] for r in rr if r["deadline"] - r["dwell"] >= estimate]
        slack[g] = max(r["deadline"] - r["dwell"] for r in rr)
    def choose(rank):
        return min(groups, key=lambda g: (rank(g), earliest[g], g))
    return dict(zip(POLICIES, [choose(lambda g: -len(feasible[g])),
                               choose(lambda g: min(feasible[g], default=math.inf)),
                               choose(lambda g: -len(groups[g]["roles"])), choose(lambda g: 0),
                               choose(lambda g: -slack[g])]))


def holds(case, group, observations, cells):
    reached = []
    for role in case["groups"][group]["roles"]:
        start = last = None
        target = cells[role["board"]][case["groups"][group]["expected"]]
        for tick, a, b in observations:
            if tick > 25 * role["deadline"]:
                break
            if (a if role["board"] == "A" else b) == target:
                if last is None or tick-last > 10:
                    start = tick
                last = tick
                if tick-start >= 25 * role["dwell"]:
                    reached.append(role["board"])
                    break
            else:
                start = last = None
    return reached


def play(case, group, env):
    info = case["groups"][group]
    snap = env.reset_episode()
    start_tick = snap["engine_tick"]
    log = [[0, snap["positions"]["A"], snap["positions"]["B"]]]
    receipts = []
    last_tick = 25 * max(r["deadline"] for r in info["roles"])
    while log[-1][0] <= last_tick:
        obs = env.observe()
        tick = obs["tick"]
        if tick <= log[-1][0]:
            continue
        log.append([tick, obs["positions"]["A"], obs["positions"]["B"]])
        if not receipts and info["label"] is not None and tick >= case["delay"]*25:
            receipts = [env.visit(r["board"], info["label"]) for r in info["roles"]]
    return dict(seed=case["seed"], group=group, episode=env.episode_id, engine_start_tick=start_tick,
                cells=env.checkpoints, observations=log, commands=receipts)


def collect(reg, engines, output=DEST, play_branch=play, port_base=41200):
    import grpc
    from adapters.openra import stream_bridge
    from research.embodied_openra.adapter import PuzzleEnvironment

    # Open the persistent observation channel only after a one-shot readiness probe.
    # Recreating the pre-start probe avoids carrying a refused connection into play.
    original_bridge = stream_bridge.StreamBridge
    class ReadyBridge(original_bridge):
        def __init__(self, address, source_root):
            import time
            deadline = time.monotonic() + 45
            while True:
                try:
                    with grpc.insecure_channel(address, options=[("grpc.enable_http_proxy", 0)]) as channel:
                        channel.unary_unary("/openra.rl.RLBridge/GetState")(b"", timeout=1)
                    break
                except grpc.RpcError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.3)
            super().__init__(address, source_root)
    stream_bridge.StreamBridge = ReadyBridge
    def worker(number):
        for case in reg["cases"][number::4]:
            missing = [g for g in case["order"] if not (output/f"{case['seed']}-{g}.json").exists()]
            if not missing:
                continue
            for attempt in range(3):
                path = engines / f"{case['seed']}-{datetime.now().strftime('%H%M%S%f')}"
                try:
                    with PuzzleEnvironment(path, port_base+number, seed=case["seed"], startup_timeout=65) as env:
                        for g in missing:
                            dest = output/f"{case['seed']}-{g}.json"
                            if not dest.exists():
                                branch_case=dict(case, delay=case["groups"][g].get("delay",case.get("delay")))
                                write(dest, play_branch(branch_case, g, env))
                    break
                except Exception as exc:
                    print("Acquisition interruption",case["seed"],type(exc).__name__,str(exc),flush=True)
                    if attempt == 2:
                        raise
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(worker, range(4)))


def score(reg):
    rows = []
    for case in reg["cases"]:
        outcomes = {}
        for group, info in case["groups"].items():
            data = read(DEST/f"{case['seed']}-{group}.json")
            assert data["seed"]==case["seed"] and data["group"]==group
            obs = data["observations"]
            assert all(o[0] < n[0] for o,n in zip(obs,obs[1:]))
            assert obs[-1][0] > 25*max(r["deadline"] for r in info["roles"])
            served_roles = info["roles"] if obs[-1][0] >= 25*case["delay"] else []
            assert sorted(r["role"] for r in data["commands"]) == sorted(r["board"] for r in served_roles)
            assert all(r["checkpoint"]==info["label"] and r["tick"]>=25*case["delay"] for r in data["commands"])
            archived=read(BANK/f"{case['bank_seed']}-glm-5.3-flash-{info['bank_role']}.json")
            assert archived["reply"]["id"]==info["provider_id"] and archived["compiled_sign"]==info["label"]
            outcomes[group] = len(holds(case,group,obs,data["cells"]))
        row = dict(seed=case["seed"],workload=case["workload"],single=outcomes["single"],shared=outcomes["shared"])
        for method, group in actions(case).items():
            row[method] = outcomes[group]
            row[method+" choice"] = group
        row["best measured"] = max(outcomes.values())
        rows.append(row)
    with (DEST/"decisions.csv").open("w", newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    stats={}
    for name in ["stratified","independent","all"]:
        rr=[r for r in rows if name=="all" or r["workload"]==name]
        diffs=[r["Coverage"]-r["Feasible EDF"] for r in rr]
        pos=sum(x>0 for x in diffs); neg=sum(x<0 for x in diffs); n=pos+neg
        rng=random.Random(8761)
        interval=sorted(statistics.mean(rng.choices(diffs,k=len(rr))) for _ in range(10000))
        stats[name]=dict(n=len(rr), totals={k:sum(r[k] for r in rr) for k in (*POLICIES,"best measured")},
                         disagree=sum(r["Coverage choice"]!=r["Feasible EDF choice"] for r in rr),
                         positive=pos,negative=neg,ties=len(rr)-n,mean=statistics.mean(diffs),
                         seed_interval=[interval[249],interval[9749]],
                         p=min(1,2*sum(math.comb(n,i) for i in range(min(pos,neg)+1))/2**n))
    write(DEST/"summary.json",stats)
    print(json.dumps(stats,indent=2),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["register","collect","score"])
    parser.add_argument("--engines",type=Path)
    args=parser.parse_args()
    if args.action=="register":
        register()
    elif args.action=="collect":
        collect(read(DEST/"registration.json"), args.engines)
    else:
        score(read(DEST/"registration.json"))
