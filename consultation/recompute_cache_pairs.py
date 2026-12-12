"""Compute template-level paired inference from frozen, scored native runs."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from math import comb
from pathlib import Path
import random
import statistics


def summarize(rows):
    xs = [r["delta"] for r in rows]
    wins = sum(x > 0 for x in xs)
    losses = sum(x < 0 for x in xs)
    nonzero = wins + losses
    exact = min(1., 2 * sum(comb(nonzero, i)
                            for i in range(min(wins, losses) + 1)) / 2 ** nonzero)
    rng = random.Random(782921)
    samples = sorted(statistics.mean(rng.choices(xs, k=len(xs))) for _ in range(10000))
    return {
        "templates": len(rows), "wins": wins, "losses": losses, "ties": len(xs) - nonzero,
        "mean_delta": statistics.mean(xs), "delta_distribution": dict(sorted(Counter(xs).items())),
        "paired_bootstrap_95": [samples[249], samples[9749]], "two_sided_exact_sign_p": exact,
        "team_holds": sum(r["shared"] for r in rows), "local_holds": sum(r["local"] for r in rows),
        "team_calls": sum(r["shared_calls"] for r in rows), "local_calls": sum(r["local_calls"] for r in rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="Directory containing design.json and the frozen paired runs")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    design = json.loads((args.raw / "design.json").read_bytes())
    rows = []
    for case in design["cases"]:
        seed = case["seed"]
        row = {"seed": seed, "family": case["cache_family"], "goals_per_arm": len(case["checkpoints"])}
        for arm in ("local", "shared"):
            data = (args.raw / f"{seed}-{arm}.json").read_bytes()
            run = json.loads(data)
            holds = sum(t is not None for t in run["arrivals"])
            assert seed == run["seed"] and holds == run["completed"]
            assert len(run["arrivals"]) == row["goals_per_arm"]
            assert run["calls"] == sum(e[1] == "dispatch" for e in run["trace"]) <= design["call_cap"]
            row.update({arm: holds, f"{arm}_calls": run["calls"], f"{arm}_sha256": sha256(data).hexdigest()})
        row["delta"] = row["shared"] - row["local"]
        rows.append(row)
    assert len(rows) == len({row["seed"] for row in rows}) == 32
    assert set(r["goals_per_arm"] for r in rows) == {4}
    stats = {"all": summarize(rows)}
    for family in ("transfer-opportunity", "separate"):
        selected = [row for row in rows if row["family"] == family]
        assert len(selected) == 16
        stats[family] = summarize(selected)
    assert (stats["all"]["team_holds"], stats["all"]["local_holds"]) == (111, 105)
    assert (stats["all"]["team_calls"], stats["all"]["local_calls"]) == (62, 62)
    with (args.output / "paired-differences.csv").open("w", newline="", encoding="utf8") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    rendered = json.dumps(stats, indent=2) + "\n"
    (args.output / "paired-inference.json").write_text(rendered, encoding="utf8")
    print(rendered, end="")


if __name__ == "__main__":
    main()
