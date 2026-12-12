"""Score closed native checkpoint runs from positions and reconcile each service call."""
import csv, json
from collections import Counter
from pathlib import Path
from statistics import median
from math import comb

ROOT=Path(__file__).resolve().parents[1]
def read(p): return json.loads(p.read_text(encoding='utf8'))
def lines(p): return [json.loads(x) for x in p.read_text(encoding='utf8').splitlines() if x.strip()]
def write_csv(path,rows):
    with path.open('w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def sign(deltas):
    pos=sum(d>0 for d in deltas)
    neg=sum(d<0 for d in deltas)
    n=pos+neg
    return min(1,2*sum(comb(n,k) for k in range(min(pos,neg)+1))/(2**n))
def checkpoint(study='confirmation'):
    base=ROOT/'live-llm'/study
    reg=read(base/'registration.json')
    rows=[]
    calls=[]
    for case in reg['scenarios']:
        for arm in reg['arms']:
            key=f"{case['seed']}-{arm}"
            r=read(base/key/'result.json')
            assert not r['failure'] and r['end_tick']>=25*case['duration']
            obs=r['observations']
            assert all(a['tick']<b['tick'] for a,b in zip(obs,obs[1:]))
            hits=[]
            for c,reported in zip(case['checkpoints'],r['checkpoints'],strict=True):
                cell=case['checkpoints_by_role'][c['role']][c['expected']]
                arrival=next((o['tick'] for o in obs if 25*c['release']<=o['tick']<=25*c['time'] and o['positions'][c['role']]==cell),None)
                assert arrival==reported['first_arrival_tick']
                hits.append(int(arrival is not None))
            ledger=lines(base/(key+'-calls.jsonl'))
            assert len(ledger)==r['calls']
            for request in ledger:
                c=request['context']
                expected=next(k['expected'] for k in case['checkpoints'] if k['role']==c['role'] and k['version']==c['version'])
                rep=request.get('reply',{})
                usage=rep.get('usage',{})
                calls.append(dict(seed=c['seed'],family=case['family'],arm=arm,role=c['role'],version=c['version'],call=request['call'],
                    reply_id=rep.get('id',''),choice=request.get('choice',''),expected=expected,correct=int(request.get('choice')==expected),
                    latency_s=round(request['finished']-request['started'],4),prompt_tokens=usage.get('prompt_tokens',0),
                    completion_tokens=usage.get('completion_tokens',0),error=request.get('error','')))
            rows.append(dict(seed=case['seed'],family=case['family'],arm=arm,arrivals=sum(hits),checks=len(hits),calls=len(ledger),
                tps=round(r['ticks_per_second'],3),wave1=sum(hits[:2]),wave2=sum(hits[2:4]),wave3=sum(hits[4:])))
    assert len({c['reply_id'] for c in calls if c['reply_id']})==sum(bool(c['reply_id']) for c in calls)
    out=ROOT/'data'
    prefix = 'live' if study=='confirmation' else study
    write_csv(out/f'{prefix}-arrivals.csv',rows);write_csv(out/f'{prefix}-calls.csv',calls)
    result={}
    for family in ['overlap','disjoint']:
        rs=[r for r in rows if r['family']==family]
        paired={(r['seed'],r['arm']):r['arrivals'] for r in rs}
        deltas=[paired[(s,'Join')]-paired[(s,'Shared')] for s in sorted({r['seed'] for r in rs})]
        result[family]=dict(rows=len(deltas),arm_totals={arm:sum(r['arrivals'] for r in rs if r['arm']==arm) for arm in reg['arms']},
            deltas=deltas,exact_sign_two_sided=sign(deltas))
    result.update(calls=len(calls),completed=sum(bool(c['choice']) for c in calls),correct=sum(c['correct'] for c in calls),
                  latency_median_s=median(c['latency_s'] for c in calls),tps_range=[min(r['tps'] for r in rows),max(r['tps'] for r in rows)],
                  prompt_tokens=sum(c['prompt_tokens'] for c in calls),completion_tokens=sum(c['completion_tokens'] for c in calls))
    (out/f'{prefix}-confirmation.json').write_text(json.dumps(result,indent=2))
    return result
if __name__=='__main__':
    import sys
    print(json.dumps(checkpoint(*sys.argv[1:]),indent=2))


