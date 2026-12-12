"""One remaining native inference slot: earliest deadline vs most predicted timely bindings."""
import argparse, hashlib, json, random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
import checkpoint_runner
from checkpoint_runner import PuzzleEnvironment, Schedule
from native_pilot import scenario
from live_qwen import LiveQwen,WEIGHT

SERVICE=5.156
TRAVEL=3.0
def by_coverage(candidates,state,now):
    groups={}
    for deadline,role in candidates:
        groups.setdefault(state[role]['request'],[]).append(deadline)
    def rank(item):
        deadline,role=item
        ds=groups[state[role]['request']]
        supported=sum(now+SERVICE+TRAVEL<=d for d in ds)
        return -supported,deadline,role
    return sorted(candidates,key=rank)

def controller():
    path=Path(checkpoint_runner.__file__)
    src=path.read_text()
    key='for _,role in sorted(candidates):'
    assert src.count(key)==1
    src=src.replace(key,"for _,role in (by_coverage(candidates,state,now) if arm=='Coverage' else sorted(candidates)):")
    ns=dict(checkpoint_runner.__dict__,by_coverage=by_coverage)
    exec(compile(src,str(path),'exec'),ns)
    return ns['run_case']

def instance(i,seed):
    family='generous' if i%3==2 else 'tight'
    c=scenario(seed,'disjoint')
    c['events']=c['events'][:2]
    c['checkpoints']=c['checkpoints'][:2]
    c['family']=family
    # Reverse the earlier role across successive instances of the same family.
    rank=i//3 if family=='generous' else 2*(i//3)+i%3
    early_role='AB'[rank%2]
    early=([12,14,16] if family=='generous' else [3,4.5,6])[rank%3]
    later=[18,20,22][rank%3]
    for e,k in zip(c['events'],c['checkpoints']):
        gap=early if e['role']==early_role else later
        e['deadline']=1+gap;k['time']=1+gap
    c['duration']=2+later
    return c

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('out',type=Path);args=p.parse_args()
    args.out.mkdir(exist_ok=False,parents=True)
    arms=['EDF','Coverage']
    cases=[instance(i,97501+i) for i in range(18)]
    reg=dict(arms=arms,scenarios=cases,call_cap=1,weight=WEIGHT,
        calibration=dict(source='separate 97101--97118 Qwen runs; median of 144 service returns and 90 timely role installations',
                         service_s=SERVICE,travel_s=TRAVEL),
        primary='native arrival count per seed, two-sided paired sign test across 12 tight cases; 6 generous controls',
        untouched='hidden sign and destination are unavailable to dispatch. All questions distinct; 1 call, 2 goals, same executor.',
        only_difference='candidate order on first release: earliest deadline vs count of feasible subscribers then deadline',
        load='two engines, shared economy/checkpoint service at 33197. No fixed response fixtures.',
        runner_sha256=hashlib.sha256(Path(checkpoint_runner.__file__).read_bytes()).hexdigest())
    (args.out/'registration.json').write_text(json.dumps(reg,indent=2))
    run_case=controller()
    lock=Lock()
    def block(i):
        c=cases[i];seed=c['seed'];key=c['family']
        rank=sum(s['family']==key for s in cases[:i])
        env=PuzzleEnvironment(args.out/f'engine-{seed}',34700+i,seed=seed,startup_timeout=45)
        with lock:env.start()
        try:
            for arm in (arms if rank%2==0 else arms[::-1]):
                prefix=f'{seed}-{arm}'
                client=LiveQwen(args.out/(prefix+'-calls.jsonl'))
                with ThreadPoolExecutor(1) as ex:
                    run_case(c,arm,client,ex,args.out/prefix,env,i,Schedule(call_cap=1,quiet=0))
        finally:env.close()
    with ThreadPoolExecutor(2) as engines:list(engines.map(block,range(len(cases))))

