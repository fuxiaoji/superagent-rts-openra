"""Rescore one-call policies on the 48 fully measured native starts."""

import csv
import json
from collections import Counter

from shared_slot import BASE, actions, read


def main():
    source = BASE / "shared-slot"
    registration = read(source / "registration.json")
    with (source / "decisions.csv").open(newline="", encoding="utf-8") as stream:
        outcomes = {int(row["seed"]): row for row in csv.DictReader(stream)}
    estimate = registration["service_estimate"] + registration["travel_estimate"]
    totals = {"stratified": Counter(), "independent": Counter()}
    rows = []
    for case in registration["cases"]:
        groups = case["groups"]
        deadlines = {
            group: min(role["deadline"] for role in info["roles"])
            for group, info in groups.items()
        }
        windows = {
            group: [role["deadline"] - role["dwell"] for role in info["roles"]]
            for group, info in groups.items()
        }
        choices = actions(case, estimate)
        choices["Feasible least slack"] = min(groups, key=lambda group: (
            min((window - estimate for window in windows[group] if window >= estimate),
                default=float("inf")),
            deadlines[group],
            group,
        ))
        # Only the registered service distribution is visible to this policy.
        choices["Expected timely count"] = min(groups, key=lambda group: (
            -sum(delay + registration["travel_estimate"] <= window
                 for window in windows[group] for delay in (3, 5, 7)),
            deadlines[group],
            group,
        ))
        measured = outcomes[case["seed"]]
        counts = {policy: int(measured[group]) for policy, group in choices.items()}
        totals[case["workload"]].update(counts)
        rows.append({"seed": case["seed"], "workload": case["workload"],
                     "choices": choices, "timely_holds": counts})
    summary = {"stratified": totals["stratified"], "independent": totals["independent"],
               "total": totals["stratified"] + totals["independent"]}
    destination = BASE / "consultation-baselines"
    destination.mkdir(exist_ok=True)
    for name, data in (("summary", summary), ("decisions", rows)):
        (destination / f"{name}.json").write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
