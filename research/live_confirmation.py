"""Registered paired native-engine test of in-flight reuse under actual local inference."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from checkpoint_runner import PuzzleEnvironment, Schedule, run_case
from native_pilot import scenario
from live_qwen import LiveQwen, WEIGHT

def main():
    p=argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    args=p.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    arms=["Shared","Join"]
    cases=[scenario(97101+i,"disjoint" if i%3==2 else "overlap") for i in range(18)]
    reg=dict(arms=arms,scenarios=cases,weight=WEIGHT,call_cap=4,workers=2,temperature=0,
             endpoint="native arrival by public deadline; independent unit paired scenario seed",
             primary="Join minus Shared on 12 overlap seeds; exact two-sided paired sign test",
             control="6 distinct-question seeds", order="alternate within each family",
             runtime="live local Qwen, grammar over six legal signs; no artificial delay or response fixture",
             runner_sha=hashlib.sha256(Path(__file__).with_name("checkpoint_runner.py").read_bytes()).hexdigest())
    (args.out/"registration.json").write_text(json.dumps(reg,indent=2),encoding="utf8")
    lock=Lock()
    def block(i):
        case=cases[i];seed=case["seed"]
        env=PuzzleEnvironment(args.out/f"engine-{seed}",33400+i,seed=seed,startup_timeout=40)
        with lock: env.start()
        try:
            rank=sum(c["family"]==case["family"] for c in cases[:i])
            order=arms if rank%2==0 else arms[::-1]
            for arm in order:
                dest=args.out/f"{seed}-{arm}"
                client=LiveQwen(args.out/f"{seed}-{arm}-calls.jsonl")
                with ThreadPoolExecutor(max_workers=2) as workers:
                    run_case(case,arm,client,workers,dest,env,i,Schedule(call_cap=4))
        finally: env.close()
    with ThreadPoolExecutor(max_workers=3) as engines:
        list(engines.map(block,range(len(cases))))
if __name__=="__main__":main()
