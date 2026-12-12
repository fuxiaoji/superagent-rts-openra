"""Score sequences of native occupancy samples at each role's actual destination and dwell."""
from analyze_live import ROOT,read,lines,sign,write_csv
import json
def finish(obs,role,cell,release,deadline,dwell):
    first=last=None
    for o in obs:
        t=o['tick']
        if t<release*25 or t>deadline*25:continue
        if o['positions'][role]!=cell:
            first=last=None
            continue
        if last is None or t-last>10:first=t
        last=t
        if t-first>=25*dwell:return t
    return None
def score():
    b=ROOT/'live-llm'/'occupancy';reg=read(b/'registration.json');rows=[]
    for c in reg['scenarios']:
        for arm in reg['arms']:
            key=f"{c['seed']}-{arm}"
            r=read(b/key/'result.json');call,=lines(b/(key+'-calls.jsonl'))
            assert not r['failure'] and r['end_tick']>=25*c['duration'] and r['calls']==1
            assert all(o['tick']<p['tick'] for o,p in zip(r['observations'],r['observations'][1:]))
            dispatch=next(e for e in r['trace'] if e['kind']=='dispatch')
            chosen=dispatch['role']
            outcomes={}
            for task in c['checkpoints']:
                role=task['role']
                cell=c['checkpoints_by_role'][role][task['expected']]
                outcomes[role]=finish(r['observations'],role,cell,task['release'],task['time'],c['public_dwell'][role])
            task=next(t for t in c['checkpoints'] if t['role']==chosen)
            rows.append(dict(seed=c['seed'],family=c['family'],arm=arm,selected_role=chosen,
                chosen_deadline=task['time'],chosen_dwell_s=c['public_dwell'][chosen],
                arrived=r['correct'],completed=sum(v is not None for v in outcomes.values()),
                chosen_completion_tick=outcomes[chosen] or '',correct_reply=int(call.get('choice')==task['expected']),
                tps=round(r['ticks_per_second'],3),prompt_tokens=call['reply']['usage']['prompt_tokens'],
                output_tokens=call['reply']['usage']['completion_tokens']))
    write_csv(ROOT/'data'/'live-occupancy.csv',rows)
    by={(r['seed'],r['arm']):r['completed'] for r in rows}
    ds={a:[by[s,'Coverage']-by[s,a] for s in sorted({r['seed'] for r in rows})] for a in ['EDF','Latest']}
    raw={a:sign(v) for a,v in ds.items()};p1,p2=sorted(raw,key=raw.get)
    corrected={p1:min(1,2*raw[p1]),p2:max(min(1,2*raw[p1]),raw[p2])}
    result=dict(successes={a:sum(r['completed'] for r in rows if r['arm']==a) for a in reg['arms']},
        by_family={f:{a:sum(r['completed'] for r in rows if r['arm']==a and r['family']==f) for a in reg['arms']}
                   for f in ('long_dwell_earlier','long_dwell_later')},
        calls=len(rows),correct_replies=sum(r['correct_reply'] for r in rows),deltas=ds,raw_p=raw,holm_p=corrected)
    (ROOT/'data'/'live-occupancy.json').write_text(json.dumps(result,indent=2))
    return result
if __name__=='__main__':print(json.dumps(score(),indent=2))

