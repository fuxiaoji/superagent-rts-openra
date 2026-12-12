"""Held-out registered confirmation using two fresh Go answers for each role and native arrivals."""
import itertools
import json
import math
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import factor_replay as fr

DEST=fr.ROOT/'multi-model/model-extension/factor-confirmation'
BANK=DEST/'answer-bank'
BACKENDS=('glm-5.3-flash','minimax-m3.1-flash')
def setup():
    fr.OUT=DEST;fr.BASE=BANK;fr.MODELS=BACKENDS;fr.PORT=39100;fr.PARALLEL=7
    fr.Controlled=Fresh
class Fresh:
    def __init__(self,c,m,a,d):self.c=c;self.m=m;self.d=d
    def complete(self,system,prompt,ctx):
        role=ctx['role']
        if self.m=='oracle':
            answer=next(v['expected'] for v in self.c['checkpoints'] if v['role']==role)
        else:
            j=fr.read(BANK/f"{self.c['seed']}-{self.m}-{role}.json")
            assert j['context']['role']==role
            answer=j.get('compiled_sign')
        time.sleep(self.d)
        if answer is None:return dict(call=1,error='fresh source did not compile')
        return dict(call=1,content=json.dumps(dict(checkpoint=answer)),finish_reason='stop')
def register():
    from deadline_study import instance
    BANK.mkdir(parents=True,exist_ok=True)
    cases=[instance(i,892101+i) for i in range(24)]
    reg=BANK/'registration.json'
    if not reg.exists():reg.write_text(json.dumps(dict(cases=cases),indent=2))
    _,jobs=fr.schedule()
    path=DEST/'registration.json'
    if not path.exists():path.write_text(json.dumps(dict(jobs=jobs,seeds=[v['seed'] for v in cases],models=BACKENDS,call_bank='One fresh real API answer for each of two roles, two Go providers and 24 fresh seeds. Agent sees only clue and catalog. Reuse the same exact answer at both delays and for both dispatch policies when they select the same role. Oracle is scored separately. Benchmark clue grammar and deadline families are retained.',endpoint='Native within-window physical arrival with one available role dispatch. 288 complete native episodes, no fresh model call counted during controlled delivery.',primary='On 16 tight starts, a seed-paired comparison tests whether the marginal improvement from deadline-aware choice exceeds the improvement from reducing service from 8 seconds to 1. Two-sided exact sign test omits ties. Also compare selection with answer repair and correct the two contrasts using Holm. Eight generous starts are a control.',estimand='Mean over seeds, all other factors weighted equally, recorded versus oracle each 1/2 and each backend has 1/2 within recorded. Fixed registered count, no outcome-based stopping.',native_hz=25),indent=2))
    return cases
def acquire(cases):
    from multimodel_deadlines import Compiler
    def job(arg):
        c,m,role=arg;file=BANK/f"{c['seed']}-{m}-{role}.json"
        if file.exists():return
        clue=next(e['request'] for e in c['events'] if e['role']==role)
        ctx=dict(role=role,seed=c['seed'],study='held-out native deadline bank')
        Compiler(m,file).complete('',json.dumps(dict(catalog=c['catalog'],request=clue)),ctx)
    with ThreadPoolExecutor(6) as pool:list(pool.map(job,itertools.product(cases,BACKENDS,'AB')))
def contrast():
    import csv
    rows=list(csv.DictReader((DEST/'trials.csv').open(encoding='utf8')))
    by={(int(r['seed']),r['model'],r['arm'],int(r['delay_s'])):int(r['reached']) for r in rows}
    tight=[c['seed'] for c in fr.read(BANK/'registration.json')['cases'] if c['family']=='tight']
    def mean(seq):return sum(seq)/len(seq)
    comps=[]
    for other in ['faster','correct_answer']:
        diffs=[]
        for s in tight:
            def y(m,a,d,o):return by[s,'oracle' if o else m,a,d]
            # Use eight equally weighted cells for each marginal contrast, so ties are exact.
            select=sum(y(m,'Coverage',d,o)-y(m,'EDF',d,o) for m,d,o in itertools.product(BACKENDS,fr.DELAYS,(False,True)))
            if other=='faster':
                diff=sum(y(m,a,1,o)-y(m,a,8,o) for m,a,o in itertools.product(BACKENDS,fr.ARMS,(False,True)))
            else:
                diff=sum(y(m,a,d,True)-y(m,a,d,False) for m,a,d in itertools.product(BACKENDS,fr.ARMS,fr.DELAYS))
            diffs.append(select-diff)
        pos=sum(d>0 for d in diffs);neg=sum(d<0 for d in diffs);n=pos+neg
        rng=random.Random(891412)
        bootstrap=sorted(100*sum(rng.choices(diffs,k=len(diffs)))/(8*len(diffs)) for _ in range(10000))
        comps.append(dict(ci95_seed_bootstrap=[bootstrap[249],bootstrap[9749]],comparison='selection minus '+other,positive=pos,negative=neg,ties=len(diffs)-n,effect_pp=100*mean(diffs)/8,
                          p=min(1,2*sum(math.comb(n,i) for i in range(min(pos,neg)+1))/2**n)))
    last=0
    for i,c in enumerate(sorted(comps,key=lambda c:c['p'])):
        last=max(last,min(1,(2-i)*c['p']));c['holm']=last
    from statistics import median
    score={};lat={m:[] for m in BACKENDS};ids=[]
    cases=fr.read(BANK/'registration.json')['cases']
    for case in cases:
        s=case['seed']
        for role in 'AB':
            target=next(t['expected'] for t in case['checkpoints'] if t['role']==role)
            for m in BACKENDS:
                j=fr.read(BANK/f'{s}-{m}-{role}.json')
                score[s,role,m]=int(j.get('compiled_sign')==target)
                if j.get('reply',{}).get('id'):
                    ids.append(j['reply']['id'])
                    lat[m].append(j['finished']-j['started'])
    agg={m:dict(correct=sum(v for (s,r,mm),v in score.items() if mm==m),replies=len(lat[m]),median_seconds=median(lat[m])) for m in BACKENDS}
    diff=[sum(score[c['seed'],r,BACKENDS[0]]-score[c['seed'],r,BACKENDS[1]] for r in 'AB') for c in cases]
    pos=sum(d>0 for d in diff);neg=sum(d<0 for d in diff);n=pos+neg
    assert len(set(ids))==len(ids)
    evidence=dict(models=agg,correct_sign_by_seed=dict(first=pos,second=neg,ties=len(cases)-n,p=min(1,2*sum(math.comb(n,i) for i in range(min(pos,neg)+1))/2**n)),unique_provider_ids=len(ids),out_cap=512)
    (DEST/'answer-quality.json').write_text(json.dumps(evidence,indent=2))
    (DEST/'contrasts.json').write_text(json.dumps(comps,indent=2))
def repeat_missing():
    from checkpoint_runner import PuzzleEnvironment,Schedule
    from deadline_study import controller
    cases,jobs=fr.schedule();play=controller()
    for i,(s,m,a,d) in enumerate(jobs):
        case=next(c for c in cases if c['seed']==s)
        label=fr.label(s,m,a,d);original=fr.read(DEST/label/'result.json')
        if not original['failure']:continue
        dest=DEST/'recovery'/label
        if (dest/'result.json').exists():continue
        env=PuzzleEnvironment(DEST/'recovery'/('engine-'+label),39700+i,seed=s,startup_timeout=65)
        env.start()
        try:
            with ThreadPoolExecutor(1) as api:play(case,a,Fresh(case,m,a,d),api,dest,env,i,Schedule(call_cap=1,quiet=0))
        finally:env.close()
if __name__=='__main__':
    setup()
    if 'repeat-missing' in sys.argv:repeat_missing()
    elif 'score' not in sys.argv:
        cases=register();acquire(cases);fr.run()
    fr.score();contrast()
