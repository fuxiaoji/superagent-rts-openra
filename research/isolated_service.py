"""Independent service, one game at a time. Rotate serial/parallel order within each family."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json, argparse
from checkpoint_runner import PuzzleEnvironment, Schedule, run_case
from native_pilot import scenario
from live_qwen import LiveQwen, WEIGHT

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    args=p.parse_args()
    args.out.mkdir(exist_ok=False,parents=True)
    arms=['Shared','Join','Serial']
    cases=[scenario(97401+i,'disjoint' if i%3==2 else 'overlap') for i in range(9)]
    (args.out/'registration.json').write_text(json.dumps(dict(scenarios=cases,arms=arms,
        weight=WEIGHT,call_cap=4,controls='one native session at a time, dedicated 2-slot CPU service, '
        'cache_prompt=false; concurrent native Crossfire games on same machine use a separate model process',
        objective='secondary replication after mixed-load study; report each seed and serial comparator',
        order='cyclic arm order within workload family',endpoint='six native arrivals by public deadlines'),indent=2))
    for i,case in enumerate(cases):
        famindex=sum(c['family']==case['family'] for c in cases[:i])
        shift=famindex%len(arms);order=arms[shift:]+arms[:shift]
        seed=case['seed']
        with PuzzleEnvironment(args.out/f'engine-{seed}',34600+i,seed=seed,startup_timeout=45) as env:
            for arm in order:
                key=f'{seed}-{arm}'
                client=LiveQwen(args.out/(key+'-calls.jsonl'),url='http://127.0.0.1:33198/v1/chat/completions',cache_prompt=False)
                with ThreadPoolExecutor(1 if arm=='Serial' else 2) as ex:
                    run_case(case,arm,client,ex,args.out/key,env,i,Schedule(call_cap=4))

