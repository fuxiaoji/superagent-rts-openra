"""Exploratory audit of explicit strategic targets in returned, target-changing reconsultations."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import unlocked_effect as effects

ITEMS = {"harvester": "harvester_target", "refinery": "refinery_target"}
NOUN = {"harvester": "harvesters?", "refinery": "refiner(?:y|ies)"}
IMPERATIVE = re.compile(r"^\s*(?:maintain|hold|keep|preserve|target)\b", re.I)
QUALIFIER = re.compile(r"\b(?:at least|at most|up to|no more|minimum|maximum|between|roughly|"
                       r"around|approximately|if|unless|whenever|when|until|either|or)\b|\d\s*[-–/]\s*\d", re.I)


def targets(text, item):
    pattern = re.compile(r"(?<!\w)(\d{1,2})[\s-]+"+NOUN[item]+r"\b", re.I)
    matches = []
    for clause in re.split(r"[.;!?\n]", text):
        if not IMPERATIVE.search(clause) or QUALIFIER.search(clause):
            continue
        for match in pattern.finditer(clause):
            left = clause[:match.start()]
            right = clause[match.end():]
            if re.search(r"\b(?:floor|cap|ceiling|spare|additional|more|remaining|damaged|missing)\b.{0,24}$", left, re.I):
                continue
            if re.match(r"\s*(?:\+|minimum|maximum|or more|or fewer|at least|floor|cap|ceiling|per\b)", right, re.I):
                continue
            matches.append((int(match.group(1)), clause.strip()))
    if len({value for value, _ in matches}) != 1:
        return None
    return dict(target=matches[0][0], clause=matches[0][1])


def extract(suite, raw):
    mature = suite.name == "minimax-unlocked-gate"
    reg = effects.read(suite / "registration.json")
    frozen = []
    for case in reg["cases"]:
        for arm in case["order"]:
            name = f"{case['seed']}-{arm}"
            compact = suite / ("decision-effect-runs" if mature else "cases") / (name+".json.gz")
            if not compact.is_file():
                continue
            data = effects.packed(compact)
            if mature and "ledger" not in data:
                frozen.append(dict(game=name, arm=arm, source=effects.hashfile(compact), unavailable=True, returns=[]))
                continue
            followup = effects.recovery(data) if mature else data["logistics_followup"]
            changes = {a["id"]: a for a in data["anchors" if mature else "changed_plans"]}
            ledger = {r["id"]: r for r in data["ledger" if mature else "decision_ledger"]}
            wanted = {f["first_request"] for f in followup if f["first_reply_effective_change"]}
            records = []
            folder = raw / name
            for call in effects.lines(effects.file_for(folder, "model-calls.jsonl")) if wanted else ():
                rid = call["request_id"]
                if rid not in wanted:
                    continue
                prompt = call["request"]["messages"][-1]["content"]
                request = json.loads(prompt)
                admission = ledger[rid]
                assert request["role"] == "logistics" and admission["accepted"] and admission["stage"] == "active"
                assert request["based_on_strategy_version"] == admission["old_version"] == admission["current_version"]
                assert call["reply"]["id"] and request["request_id"] == rid
                anchor = changes[rid]
                records.append(dict(id=rid, receipt=call["reply"]["id"], inbox_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                    version=admission["current_version"], directive=request["state"]["strategy"]["logistics_directive"],
                    before={item:anchor["before"][key] for item,key in ITEMS.items()},
                    after={item:anchor["after"][key] for item,key in ITEMS.items()}))
            assert wanted == {r["id"] for r in records}
            frozen.append(dict(game=name, arm=arm, source=effects.hashfile(compact), rejected=len(followup),
                fresh_observed=len({f["first_request"] for f in followup if f["first_request"]}),
                accepted=len({f["first_request"] for f in followup if f["first_reply_accepted"]}),
                returns=sorted(records,key=lambda r:r["id"])))
    effects.save(suite/"directive-target-inputs.json.gz",frozen)


def score(suite):
    rows = effects.packed(suite/"directive-target-inputs.json.gz")
    by_arm, details = {}, []
    for row in rows:
        counts = by_arm.setdefault(row["arm"], Counter())
        counts["acquired_cases"] += 1
        if row.get("unavailable"):
            counts["missing_decision_trace"] += 1
            continue
        for key in ("rejected","fresh_observed","accepted"):
            counts[key] += row[key]
        for reply in row["returns"]:
            counts["changed_current_returns"] += 1
            tagged = {}
            for item in ITEMS:
                before, after = reply["before"][item], reply["after"][item]
                if before == after:
                    continue
                counts["changed_named_fields"] += 1
                explicit = targets(reply["directive"], item)
                status = "unclassified"
                if explicit is not None:
                    target = explicit["target"]
                    status = "toward_exact_target" if after == target else ("away_from_exact_target" if before == target else "neither_value_exact")
                counts[status] += 1
                tagged[item] = dict(before=before,after=after,explicit=explicit,status=status)
            details.append(dict(game=row["game"],id=reply["id"],receipt=reply["receipt"],fields=tagged,directive=reply["directive"]))
    effects.save(suite/"directive-target-results.json",dict(suite=suite.name,acquired_cases=len(rows),by_arm=by_arm,details=details))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=("extract","score"))
    parser.add_argument("--suite-dir",type=Path,required=True)
    parser.add_argument("--raw",type=Path)
    args = parser.parse_args()
    if args.command == "extract":
        if args.raw is None: parser.error("collecting evidence requires --raw")
        extract(args.suite_dir,args.raw)
    else:
        score(args.suite_dir)
