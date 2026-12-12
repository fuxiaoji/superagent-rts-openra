"""Reproduce full-match wake contrasts and per-match inference accounting from receipts."""
import csv
import json
import math
from collections import Counter
from pathlib import Path
import statistics
from score_multimodel import game, read, save_csv, sign, stream
from wake_full_study import ARMS, MODEL, OUT, ROOT

def billing(case):
    jobs=list(stream(case,'model-calls.jsonl'))
    receipts=[j['reply']['usage'] for j in jobs if j.get('reply',{}).get('usage')]
    go=[u for u in receipts if u.get('opencode')]
    ds=[u for u in receipts if 'prompt_cache_hit_tokens' in u and 'prompt_cache_miss_tokens' in u]
    return dict(requests=len(jobs),usage_receipts=len(receipts),no_usage_receipt=len(jobs)-len(receipts),
                input_tokens=sum(u['prompt_tokens'] for u in receipts),output_tokens=sum(u['completion_tokens'] for u in receipts),
                cached_input=sum(u.get('prompt_tokens_details',{}).get('cached_tokens',0) for u in receipts),
                deepseek_offpeak_cny=round(sum(.02*u['prompt_cache_hit_tokens']+u['prompt_cache_miss_tokens']+4*u['completion_tokens'] for u in ds)/1e6,6) if ds else '',
                upper_accounted_cny=round(sum((j.get('conservative_cost_cny') or 0) for j in jobs),4) if ds else '',
                go_billed_usd=round(sum(u['cost'] for u in go),7) if go else '',
                go_allowance=round(sum(u['opencode']['allowance'] for u in go if u['opencode'].get('allowance') is not None),7) if go else '',
                go_receipts=len(go),go_covered=sum(u['opencode'].get('billing_source')=='go' for u in go))

def previous():
    root=ROOT/'multi-model';rows=[]
    for series in ('paired','high-budget/paired'):
        reg=read(root/series/'registration.json')
        for seed in reg['seeds']:
            for model in reg['arms']:
                case=root/series/f'{seed}-{model}'
                rows.append(dict(series=series,seed=seed,model=model,calls_cap=0 if model=='resident' else 60,
                                 deepseek_hard_cap_cny=3.8 if model=='deepseek-flash' else '',**billing(case)))
    save_csv(OUT/'previous-budget.csv',rows)

def wilson(k,n):
    z=1.95996398454;p=k/n
    centre=(p+z*z/(2*n))/(1+z*z/n)
    radius=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/(1+z*z/n)
    return [max(0,centre-radius),min(1,centre+radius)]

def trigger_windows(case, arm, seed, jobs):
    by_id={j['request_id']:j for j in jobs}
    latest={}
    pending={r:[] for r in ('strategy','logistics','tactics')}
    public={'new_contact','new_production','harvester_loss','base_damage'}
    for e in stream(case,'events.jsonl'):
        role=e.get('role')
        if role not in pending:continue
        if e['kind']=='monitor_event' and e['event'] in public:
            pending[role].append(e['event'])
        if e['kind']!='model_request':continue
        job=by_id.get(e['request_id'])
        if job:
            yield dict(seed=seed,arm=arm,role=role,id=job['request_id'],reason=job['reason'],tick=e['observation_tick'],
                       since_previous_wall_s=round(e['wall_s']-latest[role],3) if role in latest else '',
                       public_events_since_previous='|'.join(sorted(set(pending[role]))),
                       matches_installed_wake_source=int(bool(job['source_link'])))
        pending[role].clear();latest[role]=e['wall_s']

def score():
    reg=read(OUT/'registration.json')
    matches=[];details=[];budget=[];windows=[];ids=set()
    for seed,arm in reg['games']:
        case=OUT/f'{seed}-{arm}'
        rep=read(case/'report.json')
        if rep['wake']!=arm or rep['request_budget']!=reg['budget']['calls']:
            raise ValueError(case.name)
        row,jobs=game(case,MODEL,seed)
        reasons=Counter(j['reason'] for j in jobs)
        for j in jobs:
            if j['id']:
                assert j['id'] not in ids and j['actual_model']==MODEL
                ids.add(j['id'])
        details.extend(dict(arm=arm,**j) for j in jobs)
        windows.extend(trigger_windows(case,arm,seed,jobs))
        bill=billing(case)
        budget.append(dict(seed=seed,arm=arm,**bill))
        matches.append(dict(arm=arm,**row,initial=reasons['initial'],periodic=reasons['periodic'],
               objective_event=reasons['objective_event'],heartbeat=reasons['heartbeat'],
               admission_other=len(jobs)-sum(reasons[k] for k in ('initial','periodic','objective_event','heartbeat','model_written_script')),
               last_dispatch_min=round(max((j['tick'] for j in jobs),default=0)/1500,2),
               go_allowance=bill['go_allowance'],go_billed_usd=bill['go_billed_usd']))
    save_csv(OUT/'matches.csv',matches);save_csv(OUT/'calls.csv',details);save_csv(OUT/'budget.csv',budget)
    with (OUT/'OpenRA-72-match-budgets.csv').open('w',newline='',encoding='utf-8-sig') as handle:
        w=csv.writer(handle)
        w.writerow(['种子','唤醒策略','模型','对手','原生结果','结束时游戏分钟','调用上限','实际调用','收到回复','接纳计划','程序安装次数','输入Token','输出Token','订阅额度折算USD','回包记载额外扣款USD'])
        arm_names={'periodic':'固定周期','event':'公开事件','program':'模型自主'}
        outcome_names={'win':'胜','loss':'负','time_cap':'达到时限','interrupted':'中断'}
        for r in matches:
            w.writerow([r['seed'],arm_names[r['arm']],MODEL,'Rush',outcome_names[r['outcome']],round(int(r['tick'])/1500,2),
                        60,r['calls'],r['replies'],r['accepted'],r['installed'],r['input_tokens'],r['output_tokens'],r['go_allowance'],r['go_billed_usd']])
    save_csv(OUT/'trigger-windows.csv',windows)
    results={}
    for arm in ARMS:
        group=[r for r in matches if r['arm']==arm];c=Counter(r['outcome'] for r in group)
        results[arm]=dict(wins=c['win'],losses=c['loss'],caps=c['time_cap'],interrupted=c['interrupted'],n=len(group),
             win_wilson95=wilson(c['win'],len(group)),total_calls=sum(r['calls'] for r in group),
             mean_calls=statistics.mean(r['calls'] for r in group),n_cap60=sum(r['calls']==60 for r in group),
             total_accepted=sum(r['accepted'] for r in group),installed=sum(r['installed'] for r in group),
             matched_sources=sum(r['source_linked_wakes'] for r in group),median_last_min=statistics.median(r['last_dispatch_min'] for r in group),
             reasons={k:sum(r[k] for r in group) for k in ('initial','periodic','objective_event','program_wakes','heartbeat','admission_other')},
             allowance=sum(float(r['go_allowance'] or 0) for r in group))
    # At equal exposure a shorter match cannot mechanically save calls relative to its partners.
    common=[]
    for seed in reg['seeds']:
        endpoint=min([15000]+[int(r['tick']) for r in matches if r['seed']==seed])
        for arm in ARMS:
            selected=[j for j in details if j['seed']==seed and j['arm']==arm and j['tick']<=endpoint]
            common.append(dict(seed=seed,arm=arm,common_end_tick=endpoint,calls=len(selected)))
    save_csv(OUT/'matched-window.csv',common)
    early={(r['seed'],r['arm']):r['calls'] for r in common}
    for arm in ARMS:results[arm]['matched_window_calls']=sum(early[s,arm] for s in reg['seeds'])
    by={(r['seed'],r['arm']):int(r['outcome']=='win') for r in matches}
    comps=[]
    for a,b in [('program','periodic'),('program','event'),('event','periodic')]:
        ds=[by[s,a]-by[s,b] for s in reg['seeds']]
        usage=[early[s,b]-early[s,a] for s in reg['seeds']]
        comps.append(dict(arm=a,baseline=b,lower_window_calls=sum(v>0 for v in usage),higher_window_calls=sum(v<0 for v in usage),
                          equal_window_calls=usage.count(0),favorable=ds.count(1),unfavorable=ds.count(-1),ties=ds.count(0),
                          risk_difference=sum(ds)/len(ds),p_exact=sign(ds)))
    low,high=sorted(comps[:2],key=lambda r:r['p_exact'])
    low['p_holm']=min(1,2*low['p_exact']);high['p_holm']=max(low['p_holm'],high['p_exact'])
    obj=dict(arms=results,contrasts=comps,unique_replies=len(ids),min_tps=min(r['tps'] for r in matches),max_tps=max(r['tps'] for r in matches))
    for arm in ARMS:
        selected=[w for w in windows if w['arm']==arm]
        results[arm]['interval_median_wall_s']={role:statistics.median(values) for role in ('strategy','logistics','tactics')
            if (values:=[w['since_previous_wall_s'] for w in selected if w['role']==role and w['reason']=='periodic' and w['since_previous_wall_s']!=''])}
        results[arm]['objective_with_public_event']=sum(bool(w['public_events_since_previous']) for w in selected if w['reason']=='objective_event')
    (OUT/'results.json').write_text(json.dumps(obj,indent=2))
    return obj

if __name__=='__main__':
    import sys
    previous()
    if '--previous' not in sys.argv:print(json.dumps(score(),indent=2))

