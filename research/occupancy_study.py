"""Actual Red Alert beacon occupancy. A longer external deadline may carry a longer dwell."""
import argparse,hashlib,json
from pathlib import Path
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
import checkpoint_runner
from checkpoint_runner import PuzzleEnvironment,Schedule
from deadline_study import SERVICE,TRAVEL
from native_pilot import scenario
from live_qwen import LiveQwen,WEIGHT

def order(candidates,state,now,arm,dwell):
    if arm=='Latest':return sorted(candidates,key=lambda item:(-item[0],item[1]))
    if arm=='EDF':return sorted(candidates)
    def priority(item):
        deadline,role=item
        shortfall=now+SERVICE+TRAVEL+dwell[role]>deadline
        return (shortfall,deadline,role)
    return sorted(candidates,key=priority)
def controller():
    f=Path(checkpoint_runner.__file__);src=f.read_text()
    anchor='for _,role in sorted(candidates):'
    assert src.count(anchor)==1
    src=src.replace(anchor,"for _,role in order(candidates,state,now,arm,case['public_dwell']):")
    ns=dict(checkpoint_runner.__dict__,order=order)
    exec(compile(src,str(f),'exec'),ns)
    return ns['run_case']
def make(i):
    fam='long_dwell_earlier' if i%2==0 else 'long_dwell_later'
    c=scenario(97601+i,'disjoint');c['family']=fam
    c['events']=c['events'][:2];c['checkpoints']=c['checkpoints'][:2]
    early_role='AB'[(i//2)%2]
    residual=[3,4,5][(i//2)%3]
    early_window=14;late_window=18
    dwell={}
    for e,k in zip(c['events'],c['checkpoints']):
        early=e['role']==early_role
        window=early_window if early else late_window
        hold=window-residual if early==(fam=='long_dwell_earlier') else 1
        e['deadline']=k['time']=1+window
        dwell[e['role']]=hold
    c['duration']=20;c['public_dwell']=dwell
    return c
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('out',type=Path);a=p.parse_args()
    a.out.mkdir(exist_ok=False,parents=True)
    cases=[make(i) for i in range(12)];arms=['EDF','Latest','Coverage']
    (a.out/'registration.json').write_text(json.dumps(dict(scenarios=cases,arms=arms,
        weight=WEIGHT,one_call=True,service_s=SERVICE,travel_s=TRAVEL,
        endpoint='uninterrupted sequence of sampled native target-cell observations for public dwell '
        'duration, within release and public deadline. Missing interior samples reset dwell if over 10 ticks apart.',
        intent='secondary fresh duration test following zero-dwell trial. Both raw deadline orderings included.',
        analysis='paired seed sign tests (Coverage minus EDF, Coverage minus Latest), Holm adjust over two contrasts',
        orders='rotate within dwell family; one native engine per paired block',runner_sha256=hashlib.sha256(
            Path(checkpoint_runner.__file__).read_bytes()).hexdigest()),indent=2))
    play=controller();lock=Lock()
    def block(i):
        c=cases[i];seed=c['seed'];shift=(i//2)%3
        env=PuzzleEnvironment(a.out/f'engine-{seed}',34800+i,seed=seed,startup_timeout=45)
        with lock:env.start()
        try:
            for arm in arms[shift:]+arms[:shift]:
                dest=f'{seed}-{arm}';client=LiveQwen(a.out/(dest+'-calls.jsonl'))
                with ThreadPoolExecutor(1) as p:
                    play(c,arm,client,p,a.out/dest,env,i,Schedule(quiet=0,call_cap=1))
        finally:env.close()
    with ThreadPoolExecutor(3) as p:list(p.map(block,range(len(cases))))

