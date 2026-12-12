"""Reconstruct terminal cells, selected role and semantics without using dispatch's predictions."""
from pathlib import Path
from collections import Counter
from analyze_live import ROOT,read,lines,write_csv,sign
import json
def score():
    base=ROOT/'live-llm'/'deadlines';reg=read(base/'registration.json');rows=[]
    for c in reg['scenarios']:
        for arm in reg['arms']:
            s=c['seed'];key=f'{s}-{arm}'
            r=read(base/key/'result.json');calls=lines(base/(key+'-calls.jsonl'))
            assert r['failure'] is None and r['end_tick']>=25*c['duration'] and len(calls)==r['calls']==1
            call=calls[0]
            dispatch=next(e for e in r['trace'] if e['kind']=='dispatch')
            role=dispatch['role'];selected=next(e for e in c['checkpoints'] if e['role']==role)
            hits=0;first=None
            for k,report in zip(c['checkpoints'],r['checkpoints'],strict=True):
                goal=c['checkpoints_by_role'][k['role']][k['expected']]
                native=next((o['tick'] for o in r['observations'] if k['release']*25<=o['tick']<=k['time']*25
                    and o['positions'][k['role']]==goal),None)
                assert native==report['first_arrival_tick']
                if native is not None:hits+=1
                if k['role']==role:first=native
            rows.append(dict(seed=s,family=c['family'],arm=arm,native_arrivals=hits,opportunities=2,
                eligible_calls=1,selected_role=role,dispatch_s=dispatch['game_s'],selected_deadline=selected['time'],
                expected_finish_s=round(dispatch['game_s']+reg['calibration']['service_s']+reg['calibration']['travel_s'],3),
                first_arrival_tick='' if first is None else first,correct_choice=int(call.get('choice')==selected['expected']),
                service_s=round(call['finished']-call['started'],3),tps=round(r['ticks_per_second'],3),
                prompt_tokens=call.get('reply',{}).get('usage',{}).get('prompt_tokens',0),
                output_tokens=call.get('reply',{}).get('usage',{}).get('completion_tokens',0)))
    write_csv(ROOT/'data'/'live-deadlines.csv',rows)
    stats={}
    for fam in ('tight','generous'):
        sub=[r for r in rows if r['family']==fam]
        ds=[b['native_arrivals']-a['native_arrivals'] for a,b in zip(sub[::2],sub[1::2],strict=True)]
        stats[fam]=dict(seeds=len(ds),arm_totals={a:sum(r['native_arrivals'] for r in sub if r['arm']==a) for a in reg['arms']},
            deltas=ds,sign_p=sign(ds))
    (ROOT/'data'/'live-deadlines.json').write_text(json.dumps(stats,indent=2))
    return stats
if __name__=='__main__':print(json.dumps(score(),indent=2))

