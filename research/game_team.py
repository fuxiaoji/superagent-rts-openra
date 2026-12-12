"""Matched real V9 code-writing game openings with centralized and distributed controllers."""
import csv
import gzip
import json
import os
from collections import Counter
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from shared_slot import BASE,read,write

OUT=BASE/"game-team"
RUN=BASE.parents[0]/"game-team-runs"
ARMS=("Team","TextMasked","Center")
HORIZON = 6000
DIRECTIVES = ("logistics_directive", "tactical_directive")
MASK = "[team directive unavailable]"


def register():
    OUT.mkdir(exist_ok=True)
    if (OUT/"registration.json").exists():return
    write(OUT/"registration.json",dict(time=datetime.now(timezone.utc).isoformat(),seeds=list(range(926101,926107)),arms=ARMS,model="glm-5.3-flash",
      protocol="Six fresh matched stock Crossfire seeds x three original V9 controllers. A full-information single commander, the original distinct strategy/logistics/tactics team, and the same three roles with only the strategy role's two written directives replaced in downstream requests at the provider boundary. Global physical observations, objective name, versions, programs and native action permissions still available; this is a narrow written-directive ablation. The commander can author both operational programs within a single response. All controllers have the same shared nine-call ceiling, 8192 output tokens per call, GLM service and model-programmed wake. Measure 240 native seconds per opening (6000 ticks) including legally observed operating refineries, harvesters, buildings, submitted build orders, installed role programs, actual provider inputs, dispatches, returned and accepted plans. Prefixes are not whole-game win trials. Plan to report physical endpoints regardless of successful registration of programs, include timeouts and service failures. No substitution for failed transport. Broader 24-seed whole-game outcomes treated separately."))


def child():
    import multimodel_match as mm
    src=Path(mm.__file__).read_text(encoding="utf8")
    src=src.replace("LIMIT=2048","LIMIT=8192").replace("urlopen(req,timeout=70)","urlopen(req,timeout=110)")
    src=src.replace("        payload=dict(model=self.wire_model",'''        if os.environ.get("GAME_TEAM_ARM")=="TextMasked" and role in ("logistics","tactics"):
            physical=identity["state"]["strategy"]
            for key in ("logistics_directive","tactical_directive"):
                if key in physical:physical[key]="[team directive unavailable]"
            msgs=[*msgs[:-1],dict(msgs[-1],content=json.dumps(identity,ensure_ascii=False))]
        payload=dict(model=self.wire_model''')
    src=src.replace("        body=json.dumps(payload","        payload['reasoning_effort']='low'\n        body=json.dumps(payload")
    ns=dict(__name__="real_team_provider",__file__=str(Path(mm.__file__)))
    exec(compile(src,mm.__file__,"exec"),ns)
    return ns["main"]()


def run():
    reg=read(OUT/"registration.json");RUN.mkdir(exist_ok=True)
    jobs=[(s,ARMS[(i+j)%3]) for i,s in enumerate(reg["seeds"]) for j in range(3)]
    def play(i,s,a):
        dest=RUN/f"{s}-{a}"
        if (dest/"report.json").exists():return
        env=dict(os.environ,RA_STUDY_MODEL=reg["model"],GAME_TEAM_ARM=a)
        cmd=[sys.executable,"-B",str(Path(__file__)),"child","--mode","deepseek","--architecture","single" if a=="Center" else "multi",
             "--execution","v9","--task-code","--scripts","on","--wake","program","--authority","macro","--workers","3",
             "--max-requests","9","--opponent","rush","--map","crossfire.oramap","--seed",str(s),"--port",str(42710+i),"--max-seconds","255","--out",str(dest)]
        with (RUN/(dest.name+".log")).open("a") as f:subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT)
        assert (dest/"report.json").exists(),dest
    with ThreadPoolExecutor(9) as pool:
        fs=[]
        for i,(s,a) in enumerate(jobs):
            fs.append(pool.submit(play,i,s,a));time.sleep(2.4)
        for f in fs:f.result()


def json_lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def csv_file(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def physical_endpoint(directory):
    with gzip.open(directory / "legal-observations.jsonl.gz", "rt", encoding="utf-8") as stream:
        for sample in map(json.loads, stream):
            if sample["tick"] < HORIZON:
                continue
            if sample["tick"] > HORIZON:
                break
            view = sample["view"]
            assert view["tick"] == HORIZON
            harvesters = sum(unit["type"] == "harv" for unit in view["units"])
            assert harvesters == view["economy"]["harvester_count"]
            return dict(refineries=sum(b["type"] == "proc" for b in view["buildings"]),
                        harvesters=harvesters, buildings=len(view["buildings"]))
    return dict(refineries=None, harvesters=None, buildings=None)


def audit_call(directory, arm, call, issued, result, installs, strategy_results, model):
    rid = call["request_id"]
    role = call["role"]
    source = read(directory / (rid + "-request.json"))
    wire = call["request"]
    original = json.loads(source["messages"][-1]["content"])
    observed = json.loads(wire["messages"][-1]["content"])
    assert original == source["request"]
    assert len(wire["messages"]) == len(source["messages"])
    assert wire["messages"][:-1] == source["messages"][:-1]
    assert wire["messages"][-1]["role"] == source["messages"][-1]["role"]
    assert issued["observation_tick"] == call["observation_tick"] == original["observation_tick"]
    assert original["request_id"] == rid and role == issued["role"] == original["role"]
    assert role in (("commander",) if arm == "Center" else ("strategy", "logistics", "tactics"))
    assert wire["model"] == call["requested_model"] == model
    assert wire["max_tokens"] == 8192 and wire["reasoning_effort"] == "low"
    downstream = role in ("logistics", "tactics")
    masked = downstream and arm == "TextMasked"
    strategy = original["state"]["strategy"]
    authored = downstream and any(
        item["completion_tick"] <= call["observation_tick"]
        and all(item["applied_plan"]["strategy"].get(k) == strategy[k] for k in DIRECTIVES)
        for item in strategy_results
    )
    if masked:
        assert all(strategy[k] and strategy[k] != MASK for k in DIRECTIVES)
        for key in DIRECTIVES:
            strategy[key] = MASK
    assert original == observed, f"Unexpected provider-boundary change in {directory.name}/{rid}"
    reply = call.get("reply", {})
    if reply:
        assert reply["model"] == model and reply["id"]
    usage = reply.get("usage", {})
    return dict(request_id=rid, role=role, tick=call["observation_tick"],
                returned_tick=result.get("completion_tick"), downstream=int(downstream),
                masked=int(masked), authored_directives_at_source=int(authored),
                source_matches_wire_except_mask=1, reply_id=reply.get("id"), model=reply.get("model"),
                finish_reason=(reply.get("choices") or [{}])[0].get("finish_reason"),
                error=call.get("error"), accepted=int(bool(result.get("accepted"))),
                programs_installed_by_horizon=installs[rid], prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"))


def extract():
    reg = read(OUT / "registration.json")
    episodes, receipts, order_rows = [], [], []
    for seed in reg["seeds"]:
        for arm in reg["arms"]:
            directory = RUN / f"{seed}-{arm}"
            identity = dict(seed=seed, arm=arm)
            report = read(directory / "report.json")
            assert report["seed"] == seed and report["study_model"] == reg["model"]
            assert report["architecture"] == ("single" if arm == "Center" else "multi")
            assert report["request_budget"] == 9 and report["wake"] == "program"
            events = json_lines(directory / "events.jsonl")
            requests = {e["request_id"]: e for e in events if e["kind"] == "model_request"}
            results = {e["request_id"]: e for e in events if e["kind"] == "model_result"}
            strategy_results = [r for r in results.values() if r["role"] == "strategy"
                                and r["accepted"] and "strategy" in r.get("applied_plan", {})]
            installs = Counter(e["request_id"] for e in events if e["kind"] == "python_program_installed"
                               and e["tick"] <= HORIZON and e["enabled"])
            orders = [(e["tick"], c["item_type"]) for e in events if e["kind"] == "submission"
                      and e["tick"] <= HORIZON for c in e["commands"] if c["action"] == 6]
            order_rows.extend(dict(**identity, tick=tick, building=item) for tick, item in orders)
            calls = json_lines(directory / "model-calls.jsonl")
            assert len(requests) <= report["request_budget"]
            assert len(set(c["request_id"] for c in calls)) == len(calls)
            for c in calls:
                rid = c["request_id"]
                audit = audit_call(directory, arm, c, requests[rid], results.get(rid, {}),
                                   installs, strategy_results, reg["model"])
                receipts.append(dict(**identity, **audit))
            episodes.append(dict(**identity, **physical_endpoint(directory), build_orders=len(orders),
                                 calls_issued=sum(e["observation_tick"] <= HORIZON for e in requests.values()),
                                 accepted_by_horizon=sum(e["accepted"] and e["completion_tick"] <= HORIZON
                                                         for e in results.values()),
                                 installs=sum(installs.values()), report_status=report["status"],
                                 last_tick=report["last_observed_tick"], clock_passed=report["clock"]["passed"],
                                 full_run_dispatches=len(requests), full_run_provider_records=len(calls)))
    ids = [r["reply_id"] for r in receipts if r["reply_id"]]
    assert len(set(ids)) == len(ids)
    csv_file(OUT / "episodes.csv", episodes)
    csv_file(OUT / "provider-audit.csv", receipts)
    csv_file(OUT / "build-orders.csv", order_rows)


def score():
    def rows(name):
        with (OUT / name).open(newline="", encoding="utf-8") as stream:
            return list(csv.DictReader(stream))

    episodes = rows("episodes.csv")
    receipts = rows("provider-audit.csv")
    reg = read(OUT / "registration.json")
    assert [(int(r["seed"]), r["arm"]) for r in episodes] == [
        (seed, arm) for seed in reg["seeds"] for arm in reg["arms"]]
    groups = {}
    for arm in reg["arms"]:
        runs = [r for r in episodes if r["arm"] == arm]
        complete = [r for r in runs if r["refineries"] != ""]
        calls = [r for r in receipts if r["arm"] == arm and int(r["tick"]) <= HORIZON]
        totals = {k: sum(int(r[k]) for r in complete) for k in ("refineries", "harvesters", "buildings")}
        totals.update({k: sum(int(r[k]) for r in runs)
                       for k in ("build_orders", "calls_issued", "accepted_by_horizon", "installs")})
        totals.update({k: sum(int(r[k] or 0) for r in calls) for k in
                       ("downstream", "masked", "authored_directives_at_source", "prompt_tokens", "completion_tokens")})
        totals.update(registered=len(runs), measured=len(complete), replies=sum(bool(r["reply_id"]) for r in calls),
                      provider_errors=sum(bool(r["error"]) for r in calls))
        groups[arm] = totals
    write(OUT / "summary.json", dict(horizon_tick=HORIZON, seeds=reg["seeds"], groups=groups,
          resource_window="Provider receipts and tokens attributed to dispatch tick <= 6000. "
                          "Acceptances and installations counted by completion or installation tick <= 6000."))
    print(json.dumps(groups, indent=2))


if __name__=="__main__":
    if sys.argv[1]=="child":sys.argv.pop(1);sys.exit(child())
    globals()[sys.argv[1]]()
