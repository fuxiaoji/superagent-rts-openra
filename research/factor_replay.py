"""Native deadline interventions with archived, identified API outputs and an oracle upper bound."""
import csv
import itertools
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from statistics import mean
from math import comb

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'multi-model/deadlines'
OUT=ROOT/'multi-model/model-extension/deadline-factors'
ARMS=('EDF','Coverage')
DELAYS=(1,8)
PORT=38600
PARALLEL=5
MODELS=('deepseek-flash','glm-5.3-flash','minimax-m3.1-flash')
def read(p):return json.loads(p.read_text(encoding='utf8'))
def schedule():
    cases=read(BASE/'registration.json')['cases']
    jobs=[]
    for c in cases:
        combos=list(itertools.product((*MODELS,'oracle'),ARMS,DELAYS))
        random.Random(c['seed']+17).shuffle(combos)
        jobs.extend((c['seed'],m,a,d) for m,a,d in combos)
    return cases,jobs
def label(s,m,a,d):return f'{s}-{m}-{a}-{d}s'
class Controlled:
    def __init__(self,c,model,arm,delay):
        self.c=c;self.delay=delay;self.model=model;self.record=None
        if model!='oracle':self.record=read(BASE/(f"{c['seed']}-{model}-{arm}-call.json"))
    def complete(self,system,prompt,ctx):
        if self.record is None:
            answer=next(j['expected'] for j in self.c['checkpoints'] if j['role']==ctx['role'])
        else:
            assert self.record['context']['role']==ctx['role']
            answer=self.record.get('compiled_sign')
        time.sleep(self.delay)
        if not answer:return dict(call=1,error='archived output did not compile')
        return dict(call=1,content=json.dumps({'checkpoint':answer}),finish_reason='stop')
def run():
    from checkpoint_runner import PuzzleEnvironment,Schedule
    from deadline_study import controller
    cases,jobs=schedule();OUT.mkdir(exist_ok=True,parents=True)
    reg=dict(jobs=jobs,delays=DELAYS,policy=ARMS,source='54 earlier real endpoint requests from nine identical game starts. Each archived literal answer (including compile failures) is reused at both delays. Oracle supplies the correct label only in explicit oracle arms.', design='9 seeds x 2 role schedulers x 2 controlled seconds of service (1 or 8) x 4 answer sources. One call remains. Repeated measures, common seed is the independent unit. Six tight and three generous starts. Oracle repeated once per seed/policy/delay.',estimand='Average percentage-point gain in timely native arrival from faster service, choosing the role predicted to finish or replacing archived output with a correct answer. Average other factors with equal weight. Report each deadline family separately.',hypotheses='factor comparison is exploratory, tested on previously used boards; no new provider calls in these controlled runs.')
    if not (OUT/'registration.json').exists():(OUT/'registration.json').write_text(json.dumps(reg,indent=2))
    play=controller();lock=Lock()
    def block(i,c):
        env=PuzzleEnvironment(OUT/f"engine-{c['seed']}",PORT+i,seed=c['seed'],startup_timeout=70)
        with lock:env.start()
        try:
            for s,m,a,d in jobs:
                if s!=c['seed']:continue
                dest=OUT/label(s,m,a,d)
                if (dest/'result.json').exists():continue
                with ThreadPoolExecutor(1) as api:play(c,a,Controlled(c,m,a,d),api,dest,env,i,Schedule(call_cap=1,quiet=0))
        finally:env.close()
    with ThreadPoolExecutor(PARALLEL) as pool:
        fs=[pool.submit(block,i,c) for i,c in enumerate(cases)]
        for f in fs:f.result()
def score():
    from score_multimodel import save_csv
    cases,jobs=schedule()
    states={};rows=[]
    for s,m,a,d in jobs:
        r=read(OUT/label(s,m,a,d)/'result.json');c=next(v for v in cases if v['seed']==s)
        retry=OUT/'recovery'/label(s,m,a,d)/'result.json'
        corrected=bool(r['failure'] and retry.exists())
        if corrected:r=read(retry)
        reached=0
        for ck in c['checkpoints']:
            cell=c['checkpoints_by_role'][ck['role']][ck['expected']]
            hit=any(o['positions'][ck['role']]==cell and 25*ck['release']<=o['tick']<=25*ck['time'] for o in r['observations'])
            reached+=int(hit)
        assert not r['failure'] and r['calls']==1 and r['correct']==reached and reached in (0,1)
        states[s,m,a,d]=reached
        rows.append(dict(seed=s,model=m,arm=a,delay_s=d,reached=reached,tps=r['ticks_per_second'],technical_repeat=int(corrected)))
    save_csv(OUT/'trials.csv',rows)
    sums=[]
    for family in ['tight','generous','all']:
        seeds=[c['seed'] for c in cases if family=='all' or c['family']==family]
        for act in ['faster','selection','correct_answer']:
            vals=[]
            for s in seeds:
                def y(m,a,d,oracle):return states[s,'oracle' if oracle else m,a,d]
                if act=='faster':v=[y(m,a,1,o)-y(m,a,8,o) for m,a,o in itertools.product(MODELS,ARMS,[True,False])]
                elif act=='selection':v=[y(m,'Coverage',d,o)-y(m,'EDF',d,o) for m,d,o in itertools.product(MODELS,DELAYS,[True,False])]
                else:v=[y(m,a,d,True)-y(m,a,d,False) for m,a,d in itertools.product(MODELS,ARMS,DELAYS)]
                vals.append(mean(v))
            sums.append(dict(family=family,intervention=act,n_pairs=len(seeds),effect_pp=100*mean(vals),seed_effects_pp='/'.join(f'{100*v:.2f}' for v in vals)))
    save_csv(OUT/'effects.csv',sums)
    print(sums)
if __name__=='__main__':
    if 'score' in sys.argv:score()
    else:run();score()
