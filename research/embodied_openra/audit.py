"""Read-only audit of actual recorded civilian visits and model-call provenance.

This checker never starts an engine or contacts a model.  It re-scores the
registered final tasks from native position observations, and checks the
visible prompt and memo lifetime against the recorded request/return trace.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .tasks import build_instance, lexical_target

HERE = Path(__file__).resolve().parent
SYSTEM = (
    "Interpret a complete natural-language request for a fictional "
    "civilian checkpoint puzzle. Use only the public checkpoint catalog. "
    "The latest request replaces earlier requests. Return exactly one JSON "
    "object with key checkpoint and one catalog identifier as its value. "
    "Do not output coordinates, movement plans, code, or other actions."
)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _target(result, catalog):
    if not result or "error" in result or result.get("finish_reason") != "stop":
        return None
    try:
        obj = json.loads(result["content"])
        if isinstance(obj, dict) and set(obj) == {"checkpoint"} and obj["checkpoint"] in catalog:
            return obj["checkpoint"]
    except (TypeError, ValueError, KeyError):
        pass
    return None


def run_audit(batch: Path) -> dict:
    reg = _read(batch / "registration.json")
    issues: list[str] = []
    warnings: list[str] = []
    counts: Counter = Counter()
    origins: Counter = Counter()
    clocks = []
    max_gap = 0
    max_request_lag = 0.0

    def check(condition, label):
        if not condition:
            issues.append(label)

    for name, digest in reg.get("source_hashes", {}).items():
        path = HERE.parent / name
        check(path.is_file() and _sha(path) == digest, f"source hash mismatch: {name}")

    settings = reg["settings"]
    provider = reg.get("provider",dict(thinking={"type":"disabled"},temperature=0,max_tokens=384,
        response_format={"type":"json_object"},input_cny_per_m=2,output_cny_per_m=8))
    provider_settings={k:v for k,v in provider.items() if k not in ("input_cny_per_m","output_cny_per_m")}
    arms = reg["arms"]
    cases = reg["cases"]
    # Older batches launch one engine per trial. In the reused-engine protocol
    # each worker owns a persistent native game clock; the registered reset
    # ledger establishes a new relative epoch without simulating observations.
    reused = "workers" in reg and "worker_seeds" in reg
    worker_resets = {}
    used_resets = set()
    worker_runs = {}
    if reused:
        n_workers = reg["workers"]
        seeds = reg["worker_seeds"]
        check(type(n_workers) is int and n_workers > 0 and len(seeds) == n_workers,
              "invalid persistent worker registration")
        check(len(set(seeds)) == len(seeds), "duplicate registered worker seeds")
        registered_starts = cases[0]["starts"]
        for worker in range(n_workers):
            folder = batch / "worker-engines" / str(worker)
            reset_path = folder / "adapter-resets.jsonl"
            entries = [json.loads(x) for x in reset_path.read_text(encoding="utf-8").splitlines()] if reset_path.exists() else []
            worker_resets[worker] = {}
            worker_runs[worker] = []
            runtime_path = folder / "adapter-runtime.json"
            if runtime_path.is_file():
                initial = _read(runtime_path)["initial_observation"]
                previous_tick = initial["engine_tick"]
                previous_recv = initial["received_monotonic"]
                check(initial["tick"] == 0 and initial["positions"] == registered_starts,
                      f"worker {worker}: initial native spawn differs")
            else:
                check(not entries, f"worker {worker}: resets recorded without native runtime")
                previous_tick, previous_recv = -1, -1.0
            for number, entry in enumerate(entries, start=1):
                idx = entry["reset_index"]
                before, after = entry["before"], entry["after"]
                settled = entry["settled_since_engine_tick"]
                check(idx == number, f"worker {worker}: noncontiguous reset index {idx}")
                check(type(before["engine_tick"]) is int and type(after["engine_tick"]) is int
                      and previous_tick <= before["engine_tick"] <= settled <= after["engine_tick"] - 20,
                      f"worker {worker} reset {idx}: invalid native settling interval")
                check(previous_recv <= before["received_monotonic"] < after["received_monotonic"],
                      f"worker {worker} reset {idx}: nonmonotonic native receipt clock")
                check(after["tick"] == 0 and after["positions"] == registered_starts,
                      f"worker {worker} reset {idx}: spawn not restored at relative epoch")
                check(before["engine_tick"] - before["tick"] == previous_tick,
                      f"worker {worker} reset {idx}: preceding relative epoch differs")
                check(idx not in worker_resets[worker], f"worker {worker}: duplicated reset index")
                worker_resets[worker][idx] = entry
                previous_tick, previous_recv = after["engine_tick"], after["received_monotonic"]
            counts["worker_resets"] += len(entries)
    keys = [(c["seed"], c["family"], a) for c in cases for a in arms]
    check(len(set(keys)) == len(keys), "duplicate registered trial identity")
    check(sorted(tuple(x) for x in reg["sequence"]) == sorted((s, a) for s, f, a in keys),
          "registered execution order is not an exact case-arm permutation")
    sequence_position = {tuple(x): i for i, x in enumerate(reg["sequence"])}

    # Reproduce every private answer and timestamp from the frozen generator.
    for case in cases:
        reproduced = build_instance(case["seed"], case["cells"], case["starts"], case["family"],
                                    phase_s=case["phase_s"], min_slack_s=case["min_slack_s"])
        for field in ("roles", "starts", "cells", "catalog", "duration", "events", "checkpoints", "initial"):
            check(case[field] == reproduced[field], f"seed {case['seed']} regenerated {field} differs")
        check(all(set(e) == {"time", "role", "version", "request", "deadline"} for e in case["events"]),
              f"seed {case['seed']} public event contains unexpected fields")

    # The provider ledger is a serialized record of reserved and settled calls.
    requests, responses, ctx_calls = {}, {}, {}
    provider_pending, spent, peak_reserved = {}, 0.0, 0.0
    ledger_path = batch / "ledger.jsonl"
    ledger = [json.loads(x) for x in ledger_path.read_text(encoding="utf-8").splitlines()] if ledger_path.exists() else []
    for rec in ledger:
        call = rec["call"]
        if rec["event"] == "dispatch":
            check(call not in requests and call not in provider_pending, f"duplicate dispatch call={call}")
            requests[call] = rec
            ctx = rec["context"]
            context_key = tuple(ctx.get(k) for k in ("seed", "family", "arm", "role", "version"))
            check(context_key not in ctx_calls, f"duplicate provider context {context_key}")
            ctx_calls[context_key] = call
            check(ctx.get("project") == "unarmed-checkpoint-puzzle", f"unknown provider context call={call}")
            body = rec["request"]
            check(rec.get("model") == reg["model"] and body.get("model") == reg["model"], f"model mismatch call={call}")
            check(body.get("messages", [{}])[0] == {"role": "system", "content": SYSTEM}, f"system prompt mismatch call={call}")
            check(all(body.get(k)==v for k,v in provider_settings.items()),
                  f"provider settings mismatch call={call}")
            provider_pending[call] = rec["reserved"]
            peak_reserved = max(peak_reserved, spent + sum(provider_pending.values()))
            check(spent + sum(provider_pending.values()) <= min(30.0, reg["budget"]) + 1e-8,
                  f"ledger reservation exceeded budget call={call}")
        elif rec["event"] == "result":
            check(call in requests and call not in responses, f"orphan/duplicate result call={call}")
            responses[call] = rec
            reserve = provider_pending.pop(call, None)
            usage = rec.get("usage")
            expected = ((usage["prompt_tokens"]*provider["input_cny_per_m"] + usage["completion_tokens"]*provider["output_cny_per_m"])/1e6) if usage else reserve
            check(expected is not None and abs(rec["cost_upper"] - expected) < 1e-8, f"cost recompute mismatch call={call}")
            spent += rec["cost_upper"]
        else:
            check(False, f"unexpected ledger record call={call}")
    check(set(requests) == set(responses), "unsettled actual requests")
    check(spent <= min(30.0, reg["budget"]) + 1e-8, "settled conservative cost exceeds budget")

    linked = set()
    for case in cases:
        for arm in arms:
            trial = batch / f"{case['seed']}-{case['family']}-{arm}"
            label = trial.name
            path = trial / "result.json"
            if not path.exists():
                check(False, f"{label}: result missing")
                counts["missing_sessions"] += 1
                continue
            row = _read(path)
            counts["sessions"] += 1
            counts["failure_sessions"] += bool(row.get("failure"))
            check((row["seed"], row["family"], row["arm"]) == (case["seed"], case["family"], arm), f"{label}: identity mismatch")
            observations = row["observations"]
            ticks = [o["tick"] for o in observations]
            walls = [o["wall_s"] for o in observations]
            counts["native_observations"] += len(observations)
            check(all(a < b for a, b in zip(ticks, ticks[1:])), f"{label}: duplicate or nonmonotonic game observation")
            check(all(a <= b for a, b in zip(walls, walls[1:])), f"{label}: nonmonotonic observation wall clock")
            offsets = {o["engine_tick"]-o["tick"] for o in observations if o.get("engine_tick") is not None}
            check(len(offsets) <= 1, f"{label}: inconsistent native-to-relative game tick")
            if len(ticks)>1:
                max_gap = max(max_gap, max(b-a for a,b in zip(ticks,ticks[1:])))
            for obs in observations:
                check(set(obs["positions"]) == set(case["roles"]), f"{label}: extra or missing observed actor role")
                check(all(isinstance(pos, list) and len(pos) == 2 and all(type(x) is int for x in pos)
                          for pos in obs["positions"].values()), f"{label}: invalid observed cell")
            if observations:
                check(row["end_tick"] == ticks[-1], f"{label}: terminal tick differs from last observed tick")
                check(abs(row["elapsed_wall"] - walls[-1]) < 1e-6, f"{label}: elapsed wall mismatch")
                if row["elapsed_wall"] > 0:
                    computed = row["end_tick"]/row["elapsed_wall"]
                    check(abs(row["ticks_per_second"]-computed) < 1e-6, f"{label}: TPS mismatch")
                    clocks.append(computed)
                    if not 23.75 <= computed <= 26.25:
                        warnings.append(f"{label}: game clock average {computed:.3f} TPS outside ±5% of 25")
            if not row.get("failure"):
                check(bool(ticks) and ticks[-1]/25 >= case["duration"], f"{label}: successful run did not reach registered horizon")

            # Independent outcome scorer: first observed exact cell in the
            # strict final-revision release/deadline interval, no interpolation.
            expected_checks = case["checkpoints"]
            result_checks = row["checkpoints"]
            check(len(result_checks) == len(expected_checks) == row["total"], f"{label}: incorrect scored denominator")
            score_sum = 0
            for registered, scored in zip(expected_checks, result_checks):
                check(all(scored.get(k) == v for k,v in registered.items()), f"{label}: scored task differs from registration")
                cell = case["cells"][registered["role"]][registered["expected"]]
                first = next((o["tick"] for o in observations
                              if registered["release"] <= o["tick"]/25 <= registered["time"]
                              and o["positions"].get(registered["role"]) == cell), None)
                check(scored["correct"] == (first is not None) and scored["first_arrival_tick"] == first,
                      f"{label}: actual arrival re-score differs for {registered['role']} version {registered['version']}")
                counts["scored_tasks"] += 1
                score_sum += first is not None
            check(row["correct"] == score_sum and row["all_correct"] == (score_sum == len(expected_checks)), f"{label}: aggregate score differs")

            if reused:
                worker = row.get("engine_worker")
                idx = row.get("reset_index")
                check(type(worker) is int and worker in worker_resets, f"{label}: unregistered engine worker")
                sequence_index = sequence_position[(case["seed"], arm)]
                check(worker == sequence_index % n_workers, f"{label}: unexpected strided worker assignment")
                engine_folder = batch/"worker-engines"/str(worker)
                worker_seed = seeds[worker] if type(worker) is int and 0 <= worker < len(seeds) else None
                if idx is None:
                    check(bool(row.get("failure")) and not observations,
                          f"{label}: trial without successful reset contains observations")
                elif worker in worker_resets:
                    entry = worker_resets[worker].get(idx)
                    check(type(idx) is int and entry is not None and (worker, idx) not in used_resets,
                          f"{label}: unregistered or reused reset identity")
                    used_resets.add((worker, idx))
                    if entry is not None:
                        start_observation = entry["after"]
                        initial_tick = start_observation["engine_tick"]
                        check(row.get("reset_observation") == start_observation
                              and row.get("initial_engine_tick") == initial_tick,
                              f"{label}: reset provenance differs from native worker ledger")
                        check(not offsets or offsets == {initial_tick},
                              f"{label}: observed native offset differs from registered reset epoch")
                        if observations:
                            check(observations[0]["positions"] == case["starts"],
                                  f"{label}: first trial observation does not start at restored spawn")
                            check(observations[0]["engine_tick"] >= initial_tick,
                                  f"{label}: first trial observation precedes native reset")
                        next_reset = worker_resets[worker].get(idx+1)
                        last_native_tick = observations[-1]["engine_tick"] if observations else initial_tick
                        if next_reset:
                            check(last_native_tick <= next_reset["before"]["engine_tick"],
                                  f"{label}: trial extends into subsequent reset interval")
                        worker_runs[worker].append((idx, initial_tick, last_native_tick, sequence_index))
            else:
                engine_folder = trial/"engine"
                worker_seed = case["seed"]
            map_meta = engine_folder/"puzzle-map.json"
            runtime = engine_folder/"adapter-runtime.json"
            if not row.get("failure"):
                check(map_meta.is_file() and runtime.is_file(), f"{label}: missing engine provenance")
            if map_meta.is_file():
                m = _read(map_meta)
                check({r: x["checkpoints"] for r,x in m["roles"].items()} == case["cells"], f"{label}: native map cells differ from registration")
                check({r: x["spawn"] for r,x in m["roles"].items()} == case["starts"], f"{label}: native map spawn differs from registration")
                check(set(m.get("only_actor_types", [])) == {"c2", "c3"}, f"{label}: native map is not the declared civilian scene")
                map_path = Path(m["map_path"])
                if not map_path.exists():
                    possible = list((engine_folder/"support"/"maps").rglob(m["map_name"]))
                    map_path = possible[0] if len(possible)==1 else map_path
                check(map_path.is_file() and _sha(map_path) == m["map_sha256"], f"{label}: map hash mismatch")
            if runtime.is_file():
                r = _read(runtime)
                check(r["seed"]==worker_seed and r.get("only_action") == "MOVE to declared checkpoint", f"{label}: runtime scope mismatch")
                actor_ids = r["role_actor_ids"]
                check(set(actor_ids)==set(case["roles"]) and len(set(actor_ids.values()))==2, f"{label}: civilian actor binding mismatch")

            events={(e["role"],e["version"]): e for e in case["events"]}
            states={r:dict(version=0,installed=0,history=[],request="",deadline=0.,release=0.) for r in case["roles"]}
            cache={}
            flights={}
            seen_events=set()
            attempted=set()
            calls=0
            installed_calls=set()
            seen_calls=set()
            hits=0
            cross=0
            trace = row["trace"]
            previous_game=0.0
            previous_wall=-1.0
            cached = arm in ("Shared","Local","Installed","Serial")
            workers = 1 if arm=="Serial" else 2
            returns = {e.get("call"):e for e in trace if e["kind"]=="return" and e.get("call") is not None}

            def memo_key(role, request):
                return (role if arm=="Local" else "all",request)

            for e in trace:
                kind=e["kind"]
                role=e.get("role")
                version=e.get("version")
                now=e["game_s"]
                wall=e["wall_s"]
                check(now >= previous_game-1e-6 and wall >= previous_wall-1e-6, f"{label}: nonmonotonic trace clock")
                previous_game, previous_wall=now,wall
                if role not in states:
                    check(False,f"{label}: unknown trace role in {kind}")
                    continue
                s=states[role]
                if kind=="request":
                    event=events.get((role,version))
                    check(event is not None and (role,version) not in seen_events, f"{label}: unknown or duplicate public release")
                    if event is None:
                        continue
                    seen_events.add((role,version))
                    check(event["time"] <= now+1e-6 and e["deadline"]==event["deadline"], f"{label}: premature or changed public request")
                    max_request_lag=max(max_request_lag,now-event["time"])
                    check(version == s["version"]+1, f"{label}: nonsequential public version")
                    s.update(version=version,request=event["request"],deadline=event["deadline"],release=event["time"])
                    s["history"].append(event["request"])
                    check(e["local"] == (lexical_target(event["request"],case["catalog"]) is not None),f"{label}: lexical indicator differs")
                elif kind=="dispatch":
                    calls += 1
                    ctx=(case["seed"],case["family"],arm,role,version)
                    call=ctx_calls.get(ctx)
                    check(arm!="H" and role not in flights and (role,version) not in attempted
                          and version==s["version"] and version!=s["installed"] and now<s["deadline"],f"{label}: illegal dispatch")
                    check(e["deadline"]==s["deadline"],f"{label}: dispatch deadline differs")
                    if arm not in ("E","P","H"):
                        check(now-s["release"]>=settings["quiet"]-1e-6 or s["deadline"]-now<=settings["allowance"]+1e-6,
                              f"{label}: quiet/deadline dispatch rule differs")
                    attempted.add((role,version))
                    flights[role]=(version,s["request"],call)
                    check(len(flights)<=workers and calls<=settings["call_cap"],f"{label}: worker or request cap exceeded")
                    if call is not None:
                        expected_prompt=json.dumps(dict(catalog=case["catalog"],request=s["request"],recent_requests=s["history"][-6:]),ensure_ascii=False)
                        messages=requests[call]["request"]["messages"]
                        check(len(messages)==2 and messages[1]=={"role":"user","content":expected_prompt},f"{label}: visible prompt differs call={call}")
                        seen_calls.add(call)
                        linked.add(call)
                elif kind in ("local_install","model_install","cache_hit"):
                    checkpoint=e["checkpoint"]
                    check(version==s["version"] and version!=s["installed"] and now<=s["deadline"]+1e-6,
                          f"{label}: install not current or timely")
                    check(checkpoint in case["catalog"],f"{label}: illegal checkpoint selection")
                    receipt=e.get("receipt",{})
                    check(receipt.get("queued")==True and receipt.get("role")==role and receipt.get("checkpoint")==checkpoint
                          and abs(receipt.get("tick",-1000)/25-now)<1e-5,f"{label}: native move receipt differs")
                    if kind=="local_install":
                        check(checkpoint==lexical_target(s["request"],case["catalog"]),f"{label}: lexical target differs")
                    elif kind=="model_install":
                        call=e.get("call")
                        expected=flights.get(role)
                        check(expected is not None and expected[0]==version and expected[2]==call
                              and checkpoint==_target(responses.get(call),case["catalog"]),f"{label}: model install origin mismatch")
                        installed_calls.add(call)
                    else:
                        hits += 1
                        cross += e["origin_role"] != role
                        entry=cache.get(memo_key(role,s["request"]))
                        check(cached and entry is not None and entry[:3]==(checkpoint,e["origin_role"],e["origin_call"]),f"{label}: memo hit lacks matching prior store")
                        if entry:
                            origins[entry[3]] += 1
                        check(arm!="Local" or e["origin_role"]==role,f"{label}: local memo shared across roles")
                    s["installed"]=version
                elif kind=="cache_store":
                    call=e.get("call")
                    origin=returns.get(call)
                    expected=flights.get(role)
                    check(cached and expected is not None and expected[2]==call and origin is not None
                          and origin.get("target")==e["checkpoint"] and origin.get("disposition")==e["origin"],f"{label}: memo store lacks matching returned compilation")
                    check(e["checkpoint"]==_target(responses.get(call),case["catalog"]),f"{label}: memo store is not an actual valid model output")
                    if origin:
                        check(origin["returned_wall_s"]<=wall+1e-5,f"{label}: cached reply before actual completion")
                    if expected:
                        key=memo_key(role,expected[1])
                        check(key not in cache,f"{label}: memo first-valid entry overwritten")
                        cache[key]=(e["checkpoint"],role,call,e["origin"])
                    check(arm!="Installed" or e["origin"]=="installed" and call in installed_calls,
                          f"{label}: installed-only memo retained unused output")
                elif kind in ("return","after_horizon"):
                    expected=flights.pop(role,None)
                    call=e.get("call")
                    check(expected is not None and expected[0]==version and expected[2]==call,f"{label}: orphan or mismatched model reply")
                    check(e.get("returned_wall_s",wall)<=wall+1e-5,f"{label}: reply observed before provider completion")
                    if call is None:
                        check(bool(e.get("error")),f"{label}: missing actual call without recorded denial")
                    if kind=="return":
                        target=_target(responses.get(call),case["catalog"])
                        check(e.get("target")==target,f"{label}: decoded response differs")
                        disposition=("invalid_or_failed" if target is None else "superseded" if s["version"]!=version else
                                     "late" if now>s["deadline"]+1e-6 else "installed" if call in installed_calls else
                                     "already_installed" if s["installed"]==version else "not_installed")
                        check(e["disposition"]==disposition,f"{label}: returned result disposition differs")
                else:
                    check(False,f"{label}: unknown trace event {kind}")
            check(not flights,f"{label}: trace retains unresolved in-flight jobs")
            if not row.get("failure"):
                check(seen_events == set(events),f"{label}: complete trial omitted public requests")
            check(calls==row["calls"] and hits==row["cache_hits"] and cross==row["cross_tab_hits"], f"{label}: call/cache count differs")
            counts["attempted_calls"] += calls
            counts["cache_hits"] += hits
            counts["cross_role_hits"] += cross

    if reused:
        reset_ids = {(worker, idx) for worker, entries in worker_resets.items() for idx in entries}
        check(used_resets == reset_ids, "unlinked or extra native worker reset in closed batch")
        counts["linked_worker_resets"] = len(used_resets)
        for worker, entries in worker_runs.items():
            entries.sort()
            check(all(a[2] < b[1] for a,b in zip(entries, entries[1:])),
                  f"worker {worker}: trial native-clock intervals overlap")
            check(all(a[3] < b[3] for a,b in zip(entries, entries[1:])),
                  f"worker {worker}: reset-linked trials differ from registered sequence")
    check(linked==set(requests), "unlinked provider calls in closed batch")
    summary_path=batch/"summary.json"
    if summary_path.exists():
        summary=_read(summary_path)
        check(summary["calls"]==len(requests) and abs(summary["cost_upper"]-spent)<1e-8, "closed summary differs from actual ledger")
        check(len(summary["rows"])==len(keys),"summary omits scheduled sessions")
    else:
        warnings.append("batch summary not available")
    result=dict(status="PASS" if not issues else "FAIL", error_count=len(issues), errors=issues,
                warnings=warnings, counts=dict(counts), actual_calls=len(requests), cost_upper=spent,
                peak_reserved=peak_reserved, cache_hit_origins=dict(origins),
                clock_tps_min=min(clocks) if clocks else None, clock_tps_max=max(clocks) if clocks else None,
                max_observation_gap_ticks=max_gap, max_public_release_lag_s=max_request_lag,
                scope="unarmed checkpoint puzzle; native position scoring and exact visible provider prompts")
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    args=parser.parse_args()
    result=run_audit(args.batch)
    (args.batch/"audit.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(result,indent=2,ensure_ascii=False))
    raise SystemExit(0 if result["status"]=="PASS" else 1)


if __name__=="__main__":
    main()

