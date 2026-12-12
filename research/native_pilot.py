"""Same-clock, native OpenRA worker pilot with archived inference service."""
import argparse
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

from checkpoint_runner import PuzzleEnvironment, Schedule, puzzle_layout, run_case
from research.embodied_openra.tasks import CHECKPOINTS, _request_for, public_catalog


def archive(path):
    if not path.is_file():
        fixture = Path(__file__).resolve().parents[1]/"data/service-fixture.json"
        return json.loads(fixture.read_text(encoding="utf8"))
    rows = [json.loads(line) for line in path.open(encoding="utf8")]
    outputs = {r["call"]: r for r in rows if r["event"] == "result"}
    bank = {}
    for row in rows:
        if row["event"] == "dispatch":
            prompt = json.loads(row["request"]["messages"][-1]["content"])
            bank.setdefault(prompt["request"], outputs[row["call"]])
    return bank


class Replay:
    def __init__(self, bank):
        self.bank = bank
        self.lock = Lock()
        self.count = 0

    def complete(self, system, prompt, context):
        with self.lock:
            self.count += 1
            call = self.count
        sample = self.bank[json.loads(prompt)["request"]]
        time.sleep(sample["latency"])
        return dict(call=call, content=sample["content"], finish_reason=sample["finish_reason"])


def scenario(seed, family):
    rng = random.Random(seed)
    labels = list(CHECKPOINTS)
    rng.shuffle(labels)
    geometry = puzzle_layout()
    pairs = [(labels[0], labels[1]), (labels[2], labels[3]), (labels[4], labels[5])]
    if family == "overlap":
        pairs = [(labels[0], labels[0]), (labels[1], labels[2]), (labels[3], labels[3])]
    tasks, events = [], []
    for index, pair in enumerate(pairs, start=1):
        release = 1 + (index - 1) * 12
        for role, label in zip("AB", pair):
            question = _request_for(label, 3, rng)
            tasks.append(dict(role=role, version=index, release=release, time=release+11, expected=label))
            events.append(dict(role=role, version=index, time=release, deadline=release+11, request=question))
    return dict(seed=seed, family=family, checkpoints=tasks, events=events, duration=37,
                starts=geometry["starts"], checkpoints_by_role=geometry["checkpoints"], catalog=public_catalog())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    bank = archive(args.upstream / "artifacts/embodied_openra/confirm-01/ledger.jsonl")
    blocks = [(96301+i, ("overlap", "disjoint")[i%2]) for i in range(6)]
    arms = ["Shared", "Join", "Serial"]
    cases = [scenario(seed, family) for seed, family in blocks]
    for case in cases:
        for event in case["events"]:
            assert event["request"] in bank
    config = dict(blocks=blocks, arms=arms, call_cap=4, service="first archived Flash reply and measured delay per exact question",
                  same_observation_release=True, horizon_s=37, deadline_after_release_s=11,
                  endpoint="native observed arrival by deadline; compare by workload family",
                  status="designed development stress test", scenarios=cases)
    (args.out/"registration.json").write_text(json.dumps(config, indent=2),encoding="utf8")
    def block(index):
        case = cases[index]
        seed = case["seed"]
        order = arms[index%3:] + arms[:index%3]
        with PuzzleEnvironment(args.out/f"engine-{seed}", 32100+index, seed=seed) as env:
            for arm in order:
                with ThreadPoolExecutor(max_workers=2) as services:
                    run_case(case, arm, Replay(bank), services, args.out/f"{seed}-{arm}", env, index, Schedule(call_cap=4))
    with ThreadPoolExecutor(max_workers=3) as engines:
        list(engines.map(block, range(len(cases))))


if __name__ == "__main__":
    main()
