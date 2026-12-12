"""Paired native commissioning branches with versioned strategy, budget and works roles."""
import csv
import gzip
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from math import comb
from pathlib import Path

from agent_service import CloudMenu
from shared_slot import BASE, read, write

PRIMARY = BASE / "strategy-revision"
RECOVERY = len(sys.argv) > 1 and sys.argv[1] == "recovery"
OUT = PRIMARY / "minimax-recovery" if RECOVERY else PRIMARY
ARMS = ("NewNew", "NewOld", "OldNew", "OldOld", "Direct")
VERSIONS = {"NewNew": ("new", "new"), "NewOld": ("new", "old"),
            "OldNew": ("old", "new"), "OldOld": ("old", "old")}
PRICE = {"powr": 300, "proc": 1400}
ITEM = {"grid": "powr", "income": "proc"}
CONTRACT = {"grid": "Provide another 100 units of electrical supply from an additional power station.",
            "income": "Open an ore collection site with an additional refinery."}
RELEASE, END = 500, 1750


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT / "registration.json").exists():
        return
    if RECOVERY:
        original = read(PRIMARY / "registration.json")
        write(OUT / "registration.json", dict(original, utc=datetime.now(timezone.utc).isoformat(),
              service="MiniMax-M3.1-Flash", temperature=1, parent_registration=original["utc"],
              amendment="All 48 GLM menu attempts returned HTTP 400, none returned a model answer; all original attempts and nulls remain archived. Before native scoring, repeat all seeds on the authorized existing direct MiniMax subscription using identical prompts, arms, horizon and scores. Keep both technical and physical outcomes. Compare only within backend, report failures."))
        return
    rng = random.Random(927213)
    goals = ["grid", "income"] * 4
    rng.shuffle(goals)
    cases = []
    for i, new in enumerate(goals):
        order = list(ARMS)
        rng.shuffle(order)
        cases.append(dict(seed=927201 + i, old=next(g for g in CONTRACT if g != new), new=new, order=order))
    write(OUT / "registration.json", dict(utc=datetime.now(timezone.utc).isoformat(), cases=cases,
          service="glm-5.3-flash", release=RELEASE, end=END, price=PRICE, arms=ARMS, contracts=CONTRACT,
          protocol="Eight fresh paired stock Crossfire seeds versus stock Rush; one yard and first power station built by a common scripted opening. A designed authority revises the choice between two civilian capital contracts, four in each direction. One GLM strategy role reads and returns an interpretation for the original bulletin and again for the replacement bulletin. For each version separately, two independent GLM roles read only the exact returned interpretation, plus their own fixed role information. Finance selects the smallest sufficient envelope in credits; works selects a building. No examples, tuning, retries or cross-seed answer reuse. All six completions per seed are obtained before the engine run. Every factorial arm replays the two selected receiver receipts at tick 500, with the same permissions and time budget. Null upstream interpretations are delivered as unavailable; missing receiver outputs imply no authorization or no order. The deterministic full-information Direct arm interprets the current contract and uses the same actuator without inference. One shared construction commitment: issue a single BUILD only if its published cost fits the signed ceiling and current public cash plus ore, the structure is buildable and no building work is pending. The engine pays actual construction costs. Common placement handles completed queues. At tick 1750 score whether the legal native stock of the NEW contract building exceeds its tick-500 stock. Score authorization, submission, queue entry, placement and inventory independently. Primary contrast NewNew minus OldOld, paired seed exact two-sided sign; both crossed receipt combinations and Direct are descriptive. Identical-branch successes do not establish emergent strategy or online latency. Capitals, release and targets are staged and the cheap compiler can solve this public finite contract. Compare per-seed pre-intervention state including economic balances, buildings/coordinates, queue, tick and legal properties. All cases enter ledger; archive attempted native and provider failures; permit a native setup restart only before a usable engine observation. Never substitute paid service."))


def ask(client, seed, version, role, system, user, options):
    try:
        _, choice = client.choose([dict(role="system", content=system), dict(role="user", content=user)],
                                  options, dict(seed=seed, version=version, role=role))
        return choice
    except RuntimeError:
        return None


def bank_case(case):
    seed = case["seed"]
    path = OUT / f"{seed}-calls.jsonl"
    target = OUT / f"{seed}-decisions.json"
    if target.exists():
        return
    client = CloudMenu(path, "minimax" if RECOVERY else "glm")
    existing = {}
    if path.exists():
        for row in lines(path):
            existing[row["context"]["version"], row["context"]["role"]] = row.get("choice")
        client.count = len(existing)
    def query(v, role, system, prompt, opts):
        if (v, role) in existing:
            return existing[v, role]
        return ask(client, seed, v, role, system, prompt, opts)
    decisions = {}
    for v in ("old", "new"):
        notice = "Initial signed capital contract: " + CONTRACT[case["old"]]
        if v == "new":
            notice += " This contract is superseded. Replacement signed capital contract: " + CONTRACT[case["new"]]
        notice += " Available planning priorities are grid capacity and ore income."
        msg = query(v, "strategy", "You are the capital strategy officer. Interpret the currently binding contract and transmit one priority to the operating roles.", notice, tuple(CONTRACT))
        received = "Strategy transmission: " + (msg or "unavailable") + ". "
        finance = query(v, "finance", "You alone sign a maximum credit authorization for one capital project. Sign the smallest sufficient envelope under the received priority; with no priority sign zero.",
                        received + "The finance schedule prices electricity at 300 credits and ore intake at 1400 credits.", ("0", "300", "1400"))
        works = query(v, "works", "You alone select the proposed building. Choose the structure that fulfills the received priority; without a priority hold.",
                      received + "Site register: powr adds electrical capacity; proc opens an ore receiving facility. The site has a construction yard and a first power station.", ("hold", "powr", "proc"))
        decisions[v] = dict(strategy=msg, finance=finance, works=works)
    write(target, decisions)


def lines(path):
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt", encoding="utf-8") as stream:
        yield from (json.loads(line) for line in stream if line.strip())


def bank():
    with ThreadPoolExecutor(2 if RECOVERY else 3) as workers:
        list(workers.map(bank_case, read(OUT / "registration.json")["cases"]))


def register_hold():
    target = OUT / "hold-registration.json"
    if not RECOVERY or target.exists():
        return
    write(target,dict(utc=datetime.now(timezone.utc).isoformat(), seeds=read(OUT / "registration.json")["cases"],
        source_arm="OldOld", source_backend="original GLM HTTP 400 attempts",
        protocol="Supplementary strict equal-version gate analysis registered after all MiniMax replies and before all native branches finished or aggregate scoring. Preserve the five primary native branches unchanged. For each seed, use the independently executed original GLM OldOld fallback as the no-order Hold trajectory only after verifying identical full legal pre-intervention state, tick, economic stock, and empty queue; a null budget, no works proposal, no postrelease BUILD/PLACE and preserved horizon outcome are required. Unmatched or unavailable cases remain unestimated. No new model calls. For the two mixed-version configurations only, compare actual contingent allocation against blocking all such commitments. Count correct requested project completed, other requested project completed, neither completed, and physical revised-target completion under the matched Hold. These are consequences for this one engineered commissioning opportunity, not a general version-policy or safety guarantee."))


class CapitalWorks:
    def __init__(self, run_path):
        seed, self.arm = run_path.name.split("-")
        self.case = next(c for c in read(OUT / "registration.json")["cases"] if c["seed"] == int(seed))
        self.released = False
        self.run_path = run_path
        if self.arm == "Direct":
            goal = CONTRACT[self.case["new"]]
            self.item = "powr" if "electrical" in goal else "proc"
            self.envelope = PRICE[self.item]
        else:
            decisions = read(OUT / f"{seed}-decisions.json")
            finance, works = VERSIONS[self.arm]
            self.item = decisions[works]["works"]
            self.envelope = int(decisions[finance]["finance"] or 0)

    def commands(self, obs, pb):
        from research.red_alert.framework_economy import _command
        t = int(obs.tick)
        queues = [q for q in obs.production if q.queue_type.lower() == "building"]
        # A fixed boot sequence deploys the yard and buys the prerequisite power station.
        if t == 50:
            mcv = next((u for u in obs.units if u.type == "mcv"), None)
            return [_command(pb, "DEPLOY", actor_id=mcv.actor_id)] if mcv else []
        if t == 100 and "powr" in obs.available_production:
            return [_command(pb, "BUILD", item_type="powr")]
        if t >= RELEASE and not self.released:
            self.released = True
            balance = obs.economy.cash + obs.economy.ore
            legal = (t == RELEASE and self.item in PRICE and self.item in obs.available_production
                     and not queues and PRICE[self.item] <= min(balance, self.envelope))
            write(self.run_path / "capital-gate.json", dict(tick=t, arm=self.arm, works=self.item,
                  envelope=self.envelope, balance=balance, empty_queue=not queues, issue=legal))
            if legal:
                return [_command(pb, "BUILD", item_type=self.item)]
        if t % 10 == 0:
            return [_command(pb, "PLACE_BUILDING", item_type=q.item, target_x=0, target_y=0)
                    for q in queues if q.progress >= .999]
        return []


def child():
    root = Path(os.environ["OPENRA_RESEARCH_ROOT"]).resolve()
    script = root / "scripts/red_alert/run_research_game.py"
    source = script.read_text(encoding="utf-8")
    substitutions = {
        "ROOT = Path(__file__).resolve().parents[2]": "ROOT = engine_root",
        "allowed = (ROOT / 'artifacts/red_alert').resolve()": "allowed = run_root",
        "    handles = []": "    commissioning = CapitalWorks(out)\n    handles = []",
        "                    commands = coordinator.tick(obs, bridge.pb, elapsed)":
            "                    commands = commissioning.commands(obs, bridge.pb)",
        "                if obs.done:": "                if obs.tick >= endpoint:\n"
            "                    report['status'] = 'registered_horizon'\n                    break\n                if obs.done:",
    }
    for old, new in substitutions.items():
        if source.count(old) != 1:
            raise RuntimeError(f"Native runner entry changed: {old}")
        source = source.replace(old, new)
    scope = dict(__name__="capital_native", __file__=str(script), engine_root=root,
                 run_root=OUT / "runs", CapitalWorks=CapitalWorks, endpoint=END)
    exec(compile(source, str(script), "exec"), scope)
    sys.argv.pop(1)
    return scope["main"]()


def run():
    dest = OUT / "runs"
    dest.mkdir(exist_ok=True)
    cases = read(OUT / "registration.json")["cases"]
    jobs = [(c, arm) for c in cases for arm in c["order"]]
    def one(index_case_arm):
        index, (case, arm) = index_case_arm
        path = dest / f"{case['seed']}-{arm}"
        if (path / "report.json").exists():
            return
        if path.exists():
            raise RuntimeError(f"Existing incomplete native attempt {path}; keep for audit")
        while not (OUT / f"{case['seed']}-decisions.json").exists():
            time.sleep(1)
        command = [sys.executable, "-B", str(Path(__file__).resolve())]
        if RECOVERY:
            command.append("recovery")
        command.extend(["child", "--mode", "scripted", "--architecture", "scripted", "--execution", "v2",
                        "--scripts", "off", "--seed", str(case["seed"]), "--opponent", "rush", "--map",
                        "crossfire.oramap", "--port", str((43210 if RECOVERY else 43120) + index),
                        "--max-seconds", "83", "--out", str(path)])
        with (dest / (path.name + ".log")).open("a", encoding="utf-8") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        if not (path / "report.json").exists():
            raise RuntimeError(f"{path.name}: runner ended {result.returncode}, consult preserved log")
    with ThreadPoolExecutor(int(os.environ.get("CAPITAL_NATIVE_WORKERS", "6"))) as workers:
        list(workers.map(one, enumerate(jobs)))


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def canonical_state(view):
    # Preserve all economic and observable physical properties, apart from the per-process episode ID.
    state = {k: v for k, v in view.items() if k != "episode_id"}
    for key, value in state.items():
        if isinstance(value, list):
            state[key] = sorted(value, key=lambda obj: json.dumps(obj, sort_keys=True))
    return state


def extract():
    for case in read(OUT / "registration.json")["cases"]:
        seed = case["seed"]
        for arm in ARMS:
            path = OUT / "runs" / f"{seed}-{arm}"
            report = read(path / "report.json")
            if report["status"] == "started":
                raise RuntimeError(f"{path.name} still running")
            gates = path / "capital-gate.json"
            gate = read(gates) if gates.exists() else {}
            build = []
            trace = []
            start = end = episode = None
            if (path / "events.jsonl").exists():
                for e in lines(path / "events.jsonl"):
                    if e["kind"] == "submission" and e["tick"] <= END:
                        build.extend(dict(tick=e["tick"], action=c["action"], item=c["item_type"])
                                     for c in e["commands"] if c["action"] in (6, 11))
            if (path / "legal-observations.jsonl.gz").exists():
                for obs in lines(path / "legal-observations.jsonl.gz"):
                    t, v = obs["tick"], obs["view"]
                    if episode is None:
                        episode = obs["episode_id"]
                    assert episode == obs["episode_id"]
                    if t == RELEASE:
                        start = canonical_state(v)
                    if t == END:
                        end = canonical_state(v)
                    if RELEASE <= t <= END:
                        counts = Counter(b["type"] for b in v["buildings"])
                        tr = dict(tick=t, power=counts["powr"], refineries=counts["proc"],
                                  harvesters=v["economy"]["harvester_count"], cash=v["economy"]["cash"],
                                  ore=v["economy"]["ore"], supply=v["economy"]["power_provided"],
                                  queue=[{k:q[k] for k in ("item","remaining_ticks","remaining_cost")}
                                         for q in v["production"] if q["queue_type"].lower()=="building"])
                        trace.append(tr)
            files = [path / "events.jsonl", path / "legal-observations.jsonl.gz",
                     path / "report.json", *path.rglob("*.orarep")]
            hashes = {p.relative_to(path).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in files if p.exists()}
            write(OUT / (path.name + "-native.json"), dict(seed=seed, arm=arm, episode_id=episode,
                  raw_sha256=hashes, start=start, end=end,
                  gate=gate, trace=trace, commands=build, status=report["status"],
                  clock=report.get("clock",{}), engine=(report.get("runtime_check") or {}).get("engine_commit")))


def csv_out(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as stream:
        wr = csv.DictWriter(stream, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)


def audit_bank(case):
    seed = case["seed"]
    calls = list(lines(OUT / f"{seed}-calls.jsonl"))
    assert len(calls) == 6
    keyed = {(q["context"]["version"],q["context"]["role"]):q for q in calls}
    assert len(keyed) == 6 and all(q["context"]["seed"] == seed for q in calls)
    decisions = read(OUT / f"{seed}-decisions.json")
    for ver in ("old","new"):
        for role in ("strategy","finance","works"):
            row = keyed[ver, role]
            value = decisions[ver][role]
            assert row.get("choice") == value
            reply = row.get("reply",{})
            if value is not None:
                assert reply["id"] and json.loads(reply["choices"][0]["message"]["content"])["choice"] == value
            message = row["request"]["messages"][-1]["content"]
            if role == "strategy":
                assert CONTRACT[case["old"]] in message
                assert (CONTRACT[case["new"]] in message) == (ver == "new")
            else:
                prefix = "Strategy transmission: "+(decisions[ver]["strategy"] or "unavailable")+". "
                assert message.startswith(prefix)
        if ver == "new":
            for role in ("finance","works"):
                def strip_transmission(q):
                    msgs = list(q["request"]["messages"])
                    return [*msgs[:-1],dict(msgs[-1],content=msgs[-1]["content"].split(". ",1)[1])]
                assert strip_transmission(keyed[ver,role]) == strip_transmission(keyed["old",role])
    return keyed


def score():
    reg = read(OUT / "registration.json")
    rows, credits, contrasts = [], [], {}
    states = {}
    for case in reg["cases"]:
        seed = case["seed"]
        calls = audit_bank(case)
        decisions = read(OUT / f"{seed}-decisions.json")
        for (version,role),q in calls.items():
            reply = q.get("reply",{})
            usage = reply.get("usage",{})
            expected = {"strategy": case[version], "finance": str(PRICE[ITEM[case[version]]]),
                        "works": ITEM[case[version]]}[role]
            sender = calls[version,"strategy"]
            credits.append(dict(seed=seed, version=version,role=role, candidate=q.get("choice"),
                contracted_choice=expected, semantically_correct=int(q.get("choice")==expected),
                upstream_receipt_id=sender.get("reply",{}).get("id") if role!="strategy" else None,
                received_priority=sender.get("choice") if role!="strategy" else None,
                model=reply.get("model"), receipt_id=reply.get("id"), failure=q.get("error"),
                prompt_tokens=usage.get("prompt_tokens",0),completion_tokens=usage.get("completion_tokens",0)))
        hashes = {}
        for arm in ARMS:
            native = read(OUT / f"{seed}-{arm}-native.json")
            assert native["seed"] == seed and native["arm"] == arm
            pre, post = native["start"], native["end"]
            versions = VERSIONS.get(arm)
            funding = int(decisions[versions[0]]["finance"] or 0) if versions else PRICE[ITEM[case["new"]]]
            proposal = decisions[versions[1]]["works"] if versions else ITEM[case["new"]]
            ids = [calls[versions[i],role].get("reply",{}).get("id") if versions else None
                   for i, role in enumerate(("finance","works"))]
            target = ITEM[case["new"]]
            gate = native["gate"]
            orders = [c for c in native["commands"] if c["tick"] >= RELEASE and c["action"] == 6]
            assert len(orders) <= 1
            if gate:
                assert gate["envelope"] == funding and gate["works"] == proposal
                if pre:
                    assert gate["tick"] == RELEASE
                    money = pre["economy"]["cash"] + pre["economy"]["ore"]
                    busy = any(q["queue_type"].lower()=="building" for q in pre["production"])
                    should = (proposal in PRICE and proposal in pre["available_production"] and not busy
                              and PRICE[proposal] <= min(money,funding))
                    assert gate["balance"] == money and gate["issue"] == should
            if orders:
                assert gate["issue"] and orders == [dict(tick=RELEASE,action=6,item=proposal)]
            before = Counter(b["type"] for b in pre["buildings"]) if pre else None
            after = Counter(b["type"] for b in post["buildings"]) if post else None
            # Null endpoints remain visible and are never imputed from a command.
            delta = after[target]-before[target] if before is not None and after is not None else None
            qtick = next((r["tick"] for r in native["trace"] if any(q["item"]==proposal for q in r["queue"])),None)
            placed = next((c["tick"] for c in native["commands"]
                           if c["tick"] >= RELEASE and c["action"]==11 and c["item"]==proposal),None)
            stock = next((r["tick"] for r in native["trace"] if before is not None and proposal in PRICE
                and r["power" if proposal=="powr" else "refineries"] > before[proposal]),None)
            hashes[arm] = digest(pre) if pre else None
            rows.append(dict(seed=seed, arm=arm, new_priority=case["new"], goal=target,
                finance_version=versions[0] if versions else None, works_version=versions[1] if versions else None,
                finance_receipt=ids[0], works_receipt=ids[1], allocation=funding, proposal=proposal,
                issued_tick=orders[0]["tick"] if orders else None, queue_tick=qtick, place_tick=placed,
                stock_tick=stock, initial_state=hashes[arm], initial_cash=pre["economy"]["cash"] if pre else None,
                initial_ore=pre["economy"]["ore"] if pre else None, delta_new_target=delta,
                delivered=int(delta>0) if delta is not None else None,
                end_cash=post["economy"]["cash"] if post else None, end_ore=post["economy"]["ore"] if post else None,
                end_supply=post["economy"]["power_provided"] if post else None,
                end_harvesters=post["economy"]["harvester_count"] if post else None,
                native_status=native["status"], clock_passed=native["clock"].get("passed")))
        states[seed] = dict(equal=all(hashes.values()) and len(set(hashes.values()))==1, hashes=hashes)
    actual_ids=[r["receipt_id"] for r in credits if r["receipt_id"]]
    assert len(set(actual_ids))==len(actual_ids)
    csv_out("branches.csv",rows)
    csv_out("receipts.csv",credits)
    groups = {a: [r for r in rows if r["arm"]==a] for a in ARMS}
    for a in ARMS[1:]:
        ds=[x["delivered"]-y["delivered"] for x,y in zip(groups["NewNew"],groups[a])
            if x["delivered"] is not None and y["delivered"] is not None]
        n=sum(d!=0 for d in ds); tail=min(ds.count(1),ds.count(-1))
        contrasts[a] = dict(differences=ds, exact_sign_p=min(1,2*sum(comb(n,j) for j in range(tail+1))/2**n))
    totals={a:dict(assigned=len(rr),measured=sum(r["delivered"] is not None for r in rr),
        submitted=sum(r["issued_tick"] is not None for r in rr), queued=sum(r["queue_tick"] is not None for r in rr),
        completed_proposal=sum(r["stock_tick"] is not None for r in rr),
        revised_delivered=sum(r["delivered"] or 0 for r in rr)) for a,rr in groups.items()}
    summary=dict(receipts=len(actual_ids),attempts=len(credits),full_state_matches=sum(r["equal"] for r in states.values()),
        pairs=len(states), groups=totals, contrasts_from_newnew=contrasts, pre_state=states,
        semantic_correct={role:sum(r["semantically_correct"] for r in credits if r["role"]==role)
                          for role in ("strategy","finance","works")},
        tokens={k:sum(r[k] for r in credits) for k in ("prompt_tokens","completion_tokens")})
    write(OUT / "summary.json",summary)
    print(json.dumps({k:v for k,v in summary.items() if k!="pre_state"},indent=2))


def score_hold():
    plan = read(OUT / "hold-registration.json")
    with (OUT / "branches.csv").open(encoding="utf-8",newline="") as stream:
        mixed = {(int(r["seed"]),r["arm"]):r for r in csv.DictReader(stream)}
    rows = []
    for case in plan["seeds"]:
        seed = case["seed"]
        hold = read(PRIMARY / f"{seed}-{plan['source_arm']}-native.json")
        blocked = hold["gate"]
        assert not blocked["issue"] and not blocked["envelope"] and not blocked["works"]
        assert not [c for c in hold["commands"] if c["tick"]>=RELEASE]
        assert not hold["start"]["production"] and hold["start"]["tick"] == RELEASE
        assert hold["end"]["tick"] == END
        held_delivery = Counter(b["type"] for b in hold["end"]["buildings"])[ITEM[case["new"]]] > Counter(
            b["type"] for b in hold["start"]["buildings"])[ITEM[case["new"]]]
        for arm in ("NewOld","OldNew"):
            observed = mixed[seed,arm]
            same = digest(hold["start"]) == observed["initial_state"]
            actual = ("correct" if observed["delivered"]=="1" else
                      "other" if observed["stock_tick"] else "none") if observed["delivered"] else "unknown"
            rows.append(dict(seed=seed,arm=arm,start_match=int(same),hold_episode=hold["episode_id"],
                mixed_order=observed["proposal"] if observed["issued_tick"] else None,
                mixed_completed=actual, hold_revised_delivered=int(held_delivery) if same else None))
    csv_out("version-gate.csv",rows)
    total={a:dict(Counter(r["mixed_completed"] for r in rows if r["start_match"] and r["arm"]==a))
           for a in ("NewOld","OldNew")}
    result=dict(per_mixed_arm=total,matched=sum(r["start_match"] for r in rows),
        lost_correct=sum(bool(r["start_match"]) and r["mixed_completed"]=="correct" and
                         not r["hold_revised_delivered"] for r in rows),
        prevented_wrong=sum(bool(r["start_match"]) and r["mixed_completed"]=="other" for r in rows))
    write(OUT / "version-gate.json",result)
    print(result)


if __name__ == "__main__":
    if RECOVERY:
        sys.argv.pop(1)
    sys.exit(globals()[sys.argv[1]]())
