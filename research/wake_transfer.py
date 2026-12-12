"""Matched trigger comparison on unmodified public revision schedules."""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from native_pilot import Replay, archive
from checkpoint_runner import PuzzleEnvironment, Schedule, run_case, puzzle_layout
from research.embodied_openra.tasks import build_instance, lexical_target


class FrozenService(Replay):
    def complete(self, system, prompt, context):
        if json.loads(prompt)["request"] not in self.bank:
            with self.lock:
                self.count += 1
                call = self.count
            time.sleep(1.0)
            return dict(call=call, error="no archived reply for this wording")
        return super().complete(system,prompt,context)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("upstream",type=Path)
    p.add_argument("out",type=Path)
    args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    bank=archive(args.upstream/"artifacts/embodied_openra/confirm-01/ledger.jsonl")
    g=puzzle_layout()
    cases=[build_instance(96401+i,g["checkpoints"],g["starts"],("burst","late")[i%2]) for i in range(8)]
    for c in cases:
        c["checkpoints_by_role"] = c["cells"]
    arms=["JoinP","JoinE","Join"]
    missing=sorted({e["request"] for c in cases for e in c["events"] if
                    lexical_target(e["request"],c["catalog"]) is None and e["request"] not in bank})
    reg=dict(arms=arms, scenarios=cases, call_cap=4, workers=2, period=2, quiet=.7, allowance=5,
             endpoint="actual checkpoint arrival by deadline, reported for every paired schedule",
             status="development transfer using original generator on eight fresh initial states",
             service="First matching archived Flash result and its latency; unavailable wording returns a service miss after 1 s.",
             missing_wordings=missing)
    (args.out/"registration.json").write_text(json.dumps(reg,indent=2),encoding="utf8")
    startup = Lock()
    def block(i):
        c=cases[i];seed=c["seed"]
        env=PuzzleEnvironment(args.out/f"engine-{seed}",32340+i,seed=seed,startup_timeout=30)
        with startup:
            env.start()
        try:
            for arm in arms[i%3:]+arms[:i%3]:
                with ThreadPoolExecutor(max_workers=2) as workers:
                    run_case(c,arm,FrozenService(bank),workers,args.out/f"{seed}-{arm}",env,i,Schedule(call_cap=4))
        finally:
            env.close()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(block,range(len(cases))))

if __name__=="__main__":
    main()
