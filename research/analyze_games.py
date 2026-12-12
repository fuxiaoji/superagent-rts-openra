"""Reconcile paid attention, changed game settings and observed terminal results."""
from pathlib import Path
from collections import Counter
from statistics import median
import json, re
from analyze_live import ROOT,read,lines,write_csv

def get_calls(session, filename):
    return lines(session/filename) if (session/filename).exists() else []

def provider_metrics(calls):
    return dict(calls=len(calls),successful=sum('choice' in c for c in calls),
                prompt_tokens=sum(c.get('reply',{}).get('usage',{}).get('prompt_tokens',0) for c in calls),
                output_tokens=sum(c.get('reply',{}).get('usage',{}).get('completion_tokens',0) for c in calls))
def whole():
    base=ROOT/'live-llm'/'crossfire'
    rows=[]
    scored_events=[]
    for seed in (97201,97202):
        for arm in ('Shared','Join','Resident'):
            d=base/f'{seed}-{arm}'
            r=read(d/'report.json')
            calls=get_calls(d,'economic-calls.jsonl')
            metrics=provider_metrics(calls)
            assert metrics['calls']==r['online_economy']['calls']
            events=lines(d/'economic-events.jsonl')
            applied=[e for e in events if e['event']=='apply']
            novel=[e for e in events if e['event']=='dispatch']
            applied_choices={c['call']:c['choice'] for c in calls if 'choice' in c}
            for e in applied:assert applied_choices[e['call']]==e['choice']
            for e in applied:
                scored_events.append(dict(seed=seed,arm=arm,**e))
            t=r.get('terminal') or {}
            audit=[]
            for file in d.rglob('debug.log'):
                with file.open(encoding='utf8',errors='replace') as f:
                    for line in f:
                        hit=re.search(r'RESEARCH_WORLD tick=(\d+);seed=(-?\d+);.*game_over=True;winners=(Multi[01])\b',line)
                        if hit and int(hit[2])==seed: audit.append((int(hit[1]),hit[3]))
            winner=t.get('winner') or (audit[-1][1] if audit else None)
            if audit and t.get('winner'):assert t['winner']==audit[-1][1]
            raw_tick=t.get('tick') or (audit[-1][0] if audit else r['last_observed_tick'])
            rows.append(dict(seed=seed,arm=arm,endpoint='win' if winner=='Multi1' else 'loss' if winner=='Multi0'
                else 'time_cap' if 'timeout' in r['status'] else r['status'],
                end_tick=raw_tick,terminal_source=('observation' if t.get('winner') else 'engine_audit' if audit else 'cap_or_interruption'),
                bridge_status=r['status'],tps=round(r['clock']['observed_tps'],3),
                reviews=len(set(e['tick'] for e in novel)),applications=len(applied),
                first_300_calls=sum(c['context']['tick']<=7500 for c in calls),
                first_300_changed=sum(e['tick']<=7500 and e['before']!=e['after'] for e in applied),
                changed=sum(e['before']!=e['after'] for e in applied),
                across_ticks=sum(e['dispatch_tick']<e['tick'] for e in applied),
                **metrics,**r.get('military_outcome',{})))
    write_csv(ROOT/'data'/'crossfire-live.csv',rows)
    write_csv(ROOT/'data'/'crossfire-applications.csv',scored_events)
    return rows
def openings():
    base=ROOT/'live-llm'/'wake-openings'
    rows=[];milestones=[]
    for seed in (97301,97302):
        for arm in ('Fixed','Event','Authored'):
            d=base/f'{seed}-{arm}'
            r=read(d/'report.json')
            assert r['last_observed_tick']>=4500
            calls=get_calls(d,'wake-calls.jsonl')
            events=lines(d/'wake-events.jsonl')
            req=[e for e in events if e['event']=='request']
            ints=[e for e in events if e['event']=='install']
            ms=[e for e in events if e['event']=='milestone']
            reasons=Counter(e['reason'] for e in req)
            tally=0
            for m in ms:
                next_review=next((e['tick'] for e in req if e['tick']>=m['tick']),None)
                timely=next_review is not None and next_review-m['tick']<=250
                tally+=int(timely)
                milestones.append(dict(seed=seed,arm=arm,milestone=m['name'],tick=m['tick'],
                    next_review_tick=next_review if next_review is not None else '',timely=int(timely)))
            for q in req:
                if q['reason']=='model_guard':
                    latest=[s for s in ints if s['tick']<=q['tick']]
                    assert latest and latest[-1]['guard']==q['trigger_guard']
            rows.append(dict(seed=seed,arm=arm,opportunities=len(ms),timely=tally,
                guard_fires=reasons['model_guard'],event_fires=reasons['public_event'],heartbeats=reasons['heartbeat'],
                periodic=reasons['periodic'],installed=len(ints),**provider_metrics(calls)))
    write_csv(ROOT/'data'/'wake-openings.csv',rows)
    write_csv(ROOT/'data'/'wake-milestones.csv',milestones)
    return rows

if __name__=='__main__':
    import sys
    for fn in (sys.argv[1:] or ['whole','openings']):
        print(json.dumps({'whole':whole,'openings':openings}[fn](),indent=2))


