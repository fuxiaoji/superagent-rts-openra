"""Run and score the continuously played stock-map comparison registered in natural-unlock-gate."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import time

import unlocked_effect as effects
import unlocked_gate as native
from unlocked_gate_score import state


OUT = native.BASE / "natural-unlock-gate"
WAIT, REFRESH = "StrictWait", "StrictRefresh"
SCHEMA = 3


def registration():
    return effects.read(OUT / "registration.json")


def raw_directory(reg):
    if reg.get("provider") == "minimax-official-coding":
        return Path(os.environ["OPENRA_MINIMAX_UNLOCKED_RUNS"]).resolve()
    return native.raw()


def play(workers, first, last):
    reg = registration()
    run_game = native.run_one
    if reg.get("provider") == "minimax-official-coding":
        from minimax_unlocked_gate import run_one
        run_game = run_one
    jobs = [(case["seed"], arm) for case in reg["cases"] for arm in case["order"]]
    futures = []
    with ThreadPoolExecutor(workers) as pool:
        for index, (seed, arm) in enumerate(jobs):
            if not first <= index // 2 + 1 <= last:
                continue
            name = f"{seed}-{arm}"
            folder = raw_directory(reg) / name
            if (folder / "report.json").exists():
                continue
            if folder.exists():
                raise RuntimeError(f"Existing unfinished attempt requires inspection: {name}")
            future = pool.submit(run_game, seed, arm, reg["map"], reg.get("base_port", 48610) + index,
                                 cold=True, horizon=reg["max_native_ticks_from_start"],
                                 cap=reg["model_config"]["shared_call_ceiling_after_unlock"])
            futures.append((name, future))
            time.sleep(0.5)
        for name, future in futures:
            print(name, future.result(), flush=True)


def read_events(folder, name):
    path = effects.file_for(folder, name)
    return effects.lines(path) if path.exists() else iter(())


def extract_case(folder, seed, arm, reg):
    report = effects.read(folder / "report.json")
    assert (report["seed"], report["map"], report["request_budget"]) == (
        seed, reg["map"], reg["model_config"]["shared_call_ceiling_after_unlock"])
    starts, requests, replies = [], [], []
    for row in read_events(folder, "events.jsonl"):
        if row["kind"] == "unlocked_trial_start":
            starts.append(row["tick"])
        elif row["kind"] == "model_request":
            requests.append({k: row[k] for k in ("role", "request_id", "observation_tick")})
        elif row["kind"] == "model_result":
            gate = row.get("gate_audit") or {}
            replies.append(dict(id=row["request_id"], role=row["role"], tick=row["completion_tick"],
                                accepted=row["accepted"], blocked=gate.get("block", False)))
    assert len(starts) <= 1
    assert not requests or (starts and min(q["observation_tick"] for q in requests) >= starts[0] + 125)
    assert len(requests) <= reg["model_config"]["shared_call_ceiling_after_unlock"]
    receipts = []
    for row in read_events(folder, "model-calls.jsonl"):
        reply = row.get("reply") or {}
        usage = reply.get("usage") or {}
        account = usage.get("opencode") or {}
        assert row["request"]["model"] == reg.get("wire_model", reg["model"])
        receipts.append(dict(request=row["request_id"], id=reply.get("id"), model=reply.get("model"),
                             input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                             billed_usd=usage.get("cost"), allowance=account.get("allowance"),
                             billing_source=account.get("billing_source")))
    assert len({r["id"] for r in receipts if r["id"]}) == sum(bool(r["id"]) for r in receipts)
    first = unlock = last = None
    for record in read_events(folder, "legal-observations.jsonl.gz"):
        view = record["view"]
        if first is None:
            first = state(view)
        if starts and view["tick"] == starts[0]:
            unlock = state(view)
        last = dict(tick=view["tick"], done=view.get("done"), result=view.get("result"))
    trace = {}
    for filename in ("report.json", "manifest.json", "events.jsonl", "legal-observations.jsonl.gz", "model-calls.jsonl"):
        path = effects.file_for(folder, filename)
        if path.exists():
            trace[filename] = effects.hashfile(path)
    replay_hashes = []
    for path in sorted(folder.rglob("*.orarep")):
        replay_hash = effects.hashfile(path)
        replay_hashes.append(replay_hash)
        trace[path.relative_to(folder).as_posix()] = replay_hash
    if report.get("replays"):
        assert sorted(replay_hashes) == sorted(r["sha256"] for r in report["replays"])
    manifest = effects.read(folder / "manifest.json")
    assert "Launch.Bots=Multi1:rl-agent,Multi0:rush" in manifest["engine_command"]
    evidence = dict(schema=SCHEMA, seed=seed, arm=arm, status=report["status"], terminal=report.get("terminal"),
                    failure_type=report.get("error_type"),
                    last_native_tick=report.get("last_observed_tick"), last_legal=last, start_view=first,
                    unlock_tick=starts[0] if starts else None, unlock_view=unlock,
                    requests=requests, replies=replies, receipts=receipts, source_sha256=trace)
    if effects.file_for(folder, "events.jsonl").exists() and last:
        decisions = effects.link(folder, seed, arm, 0, reg["max_native_ticks_from_start"], grace=750)
        evidence["endpoint"] = decisions["endpoint"]
        evidence["decision_ledger"] = decisions["ledger"]
        evidence["changed_plans"] = decisions["anchors"]
        evidence["ordinary_changes"] = decisions["ordinary_anchors"]
        evidence["logistics_followup"] = effects.recovery(decisions)
    else:
        evidence["decision_ledger"] = []
        evidence["changed_plans"] = []
        evidence["ordinary_changes"] = []
        evidence["logistics_followup"] = []
    return evidence


def extract():
    reg = registration()
    for case in reg["cases"]:
        for arm in case["order"]:
            name = f"{case['seed']}-{arm}"
            folder = raw_directory(reg) / name
            dest = OUT / "cases" / (name + ".json.gz")
            if dest.exists() and effects.packed(dest).get("schema") == SCHEMA:
                continue
            if not (folder / "report.json").exists():
                continue
            report = effects.read(folder / "report.json")
            if report["status"] in {"running", "starting", "launching"}:
                continue
            effects.save(dest, extract_case(folder, case["seed"], arm, reg))
            print("Extracted", name, flush=True)


def outcome(case, reg):
    terminal = case.get("terminal") or {}
    if case["status"] in {"terminal_observation", "terminal_state"}:
        winners = {"Multi1": "win", "Multi0": "loss"}
        result = {"win": "win", "lose": "loss", "draw": "draw"}.get(terminal.get("result"))
        by_player = winners.get(terminal.get("winner"))
        assert not (result and by_player and result != by_player)
        return by_player or result or "technical_missing"
    if case["status"] == "registered_horizon" and (case.get("last_native_tick") or 0) >= reg["max_native_ticks_from_start"]:
        return "horizon"
    return "technical_missing"


def score():
    reg = registration()
    paired, arms = [], {arm: [] for arm in (WAIT, REFRESH)}
    seen = set()
    for case in reg["cases"]:
        pair = {}
        for arm in case["order"]:
            p = OUT / "cases" / f"{case['seed']}-{arm}.json.gz"
            if not p.exists():
                raise ValueError(f"Assigned case missing: {p.name}")
            r = effects.packed(p)
            assert (r["arm"], r["seed"]) == (arm, case["seed"])
            ids = [q["id"] for q in r["receipts"] if q["id"]]
            assert not seen.intersection(ids)
            seen.update(ids)
            full_followup = [q for q in r["logistics_followup"] if r["last_native_tick"] is not None
                             and q["tick"] + 750 <= r["last_native_tick"]]
            first_fresh_changes = {q["first_request"] for q in r["logistics_followup"] if q["first_reply_effective_change"]}
            first_fresh_orders = {q["first_request"] for q in r["logistics_followup"] if q["first_reply_witness"]}
            summary = dict(outcome=outcome(r, reg), failure_type=r.get("failure_type"),
                           unlock_tick=r["unlock_tick"], calls=len(r["requests"]),
                           start_hash=(r.get("start_view") or {}).get("hash"), unlock_hash=(r.get("unlock_view") or {}).get("hash"),
                           receipts=len(ids), input_tokens=sum(q["input_tokens"] or 0 for q in r["receipts"]),
                           output_tokens=sum(q["output_tokens"] or 0 for q in r["receipts"]),
                           reported_allowance=sum_known(q["allowance"] for q in r["receipts"]),
                           billed_usd=sum_known(q["billed_usd"] for q in r["receipts"]),
                           billing_known=sum(q["billed_usd"] is not None for q in r["receipts"]),
                           rejections=sum(q["blocked"] for q in r["replies"]),
                           logistics_rejections=len(r["logistics_followup"]), logistics_full_windows=len(full_followup),
                           logistics_accepted_in_30s=sum(q["first_accepted_lag"] is not None and q["first_accepted_lag"] <= 750 for q in full_followup),
                           first_fresh_plans_changed=len(first_fresh_changes), first_fresh_plans_with_order=len(first_fresh_orders),
                           unlocked_logistics_accepted=sum(bool(q["eligible"]) for q in r["decision_ledger"]),
                           ordinary_changes=len(r["ordinary_changes"]), changed=len(r["changed_plans"]),
                           witnesses=sum(any("witness" in i for i in a["items"]) for a in r["changed_plans"]),
                           endpoint=r.get("endpoint"))
            pair[arm] = summary
            arms[arm].append(summary)
        paired.append(dict(seed=case["seed"], arms=pair))
    numeric = ("calls", "receipts", "input_tokens", "output_tokens", "reported_allowance", "billed_usd", "billing_known",
               "rejections", "logistics_rejections", "logistics_full_windows", "logistics_accepted_in_30s",
               "first_fresh_plans_changed", "first_fresh_plans_with_order", "unlocked_logistics_accepted",
               "ordinary_changes", "changed", "witnesses")
    by_arm = {arm: dict(ends=dict(Counter(c["outcome"] for c in rows)), unlocked=sum(c["unlock_tick"] is not None for c in rows),
                        **{key: sum_known(c[key] for c in rows) for key in numeric}) for arm, rows in arms.items()}
    complete = [pair["arms"] for pair in paired if all(c["outcome"] != "technical_missing" for c in pair["arms"].values())]
    contrasts = {key: effects.signs([a[REFRESH][key]-a[WAIT][key] for a in complete]) for key in ("changed", "witnesses")}
    contrasts["win"] = effects.signs([int(a[REFRESH]["outcome"]=="win")-int(a[WAIT]["outcome"]=="win") for a in complete])
    wins = contrasts["win"]
    wins["discordant_direction_95pct"] = discordant_interval(wins["positive"], wins["negative"])
    def win_bound(arm, upper):
        return sum(c["outcome"] == "win" or (upper and c["outcome"] == "technical_missing") for c in arms[arm])
    n = len(paired)
    bounds = [(win_bound(REFRESH, False)-win_bound(WAIT, True))/n,
              (win_bound(REFRESH, True)-win_bound(WAIT, False))/n]
    matches = {}
    for key in ("start_hash", "unlock_hash"):
        comparable = [p["arms"] for p in paired if all(a[key] is not None for a in p["arms"].values())]
        matches[key] = dict(both_observed=len(comparable), equal=sum(a[WAIT][key] == a[REFRESH][key] for a in comparable))
    effects.save(OUT / "summary.json", dict(assigned_pairs=n, by_arm=by_arm, pairs=paired,
                visibility_matches=matches, observed_complete_pairs=len(complete), paired=contrasts, assigned_win_difference_bounds=bounds))


def sum_known(values):
    known = [v for v in values if v is not None]
    return round(sum(known), 9) if known else None


def discordant_interval(positive, negative):
    """Exact binomial limits for a refresh advantage conditional on differing binary outcomes."""
    total = positive + negative
    if not total:
        return [0.0, 1.0]
    def lower(count):
        if count == 0:
            return 0.0
        low, high = 0.0, 1.0
        for _ in range(55):
            p = (low + high) / 2
            upper_tail = sum(math.comb(total, k)*p**k*(1-p)**(total-k) for k in range(count, total+1))
            if upper_tail < .025:
                low = p
            else:
                high = p
        return (low + high) / 2
    return [lower(positive), 1-lower(negative)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "extract", "score"))
    parser.add_argument("--study", choices=("natural-unlock-gate", "natural-unlock-minimax"), default=OUT.name)
    parser.add_argument("--workers", type=int, default=10, choices=range(1, 13))
    parser.add_argument("--first-pair", type=int, default=1, choices=range(1, 13))
    parser.add_argument("--last-pair", type=int, default=12, choices=range(1, 13))
    args = parser.parse_args()
    OUT = native.BASE / args.study
    if args.command == "run":
        if args.first_pair > args.last_pair:
            parser.error("The first pair must precede or equal the last pair")
        play(args.workers, args.first_pair, args.last_pair)
    elif args.command == "extract":
        extract()
    else:
        score()
