"""Rescore the matched model, resident and call-budget experiments from native and provider logs."""
from collections import Counter
from pathlib import Path
from statistics import median
from math import comb
import csv
import json
import sys
from score_multimodel import game, read, save_csv, stream
from model_extension_receipts import match_cost_bound

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'multi-model'
OUT = BASE/'model-extension'
PAIRED = OUT/'paired'
HIST = BASE/'wake-full'
NAMES = {'deepseek-flash':'DeepSeek','glm-5.3-flash':'GLM','minimax-m3.1-flash':'MiniMax','resident':'Resident',
         'minimax-periodic':'MiniFixed','minimax-event':'MiniEvent','glm-oneworker':'OneWorker','glm-cap30':'Cap30','glm-cap60':'Cap60','glm-cap120':'Cap120'}

def paired(rows, a, b, ids=None):
    by = {(r['seed'],r['condition']):r for r in rows}
    seeds=sorted({s for s,c in by if c==a and (s,b) in by and (ids is None or s in ids)})
    first=sum(by[s,a]['outcome']=='win' and by[s,b]['outcome']!='win' for s in seeds)
    second=sum(by[s,a]['outcome']!='win' and by[s,b]['outcome']=='win' for s in seeds)
    discord=first+second
    # A technical interruption leaves a possible win on that arm unresolved.
    # A measured time cap is a known nonwin for the before-cap endpoint.
    unknown_a=sum(by[s,a]['outcome']=='interrupted' for s in seeds)
    unknown_b=sum(by[s,b]['outcome']=='interrupted' for s in seeds)
    return dict(a=a,b=b,n=len(seeds),a_only=first,b_only=second,tied=len(seeds)-discord,
                unknown_a=unknown_a,unknown_b=unknown_b,
                lower_difference=(first-second-unknown_b)/len(seeds),
                upper_difference=(first-second+unknown_a)/len(seeds),
                difference=(first-second)/len(seeds),p=min(1,2*sum(comb(discord,i) for i in range(min(first,second)+1))/2**discord))

def schedule():
    formal=list(read(PAIRED/'registration.json')['games'])
    extra=read(PAIRED/'spend-registration.json')
    assert 'upper_charged_cny' in extra
    formal.extend((s,'deepseek-flash') for s in extra['started'])
    release=read(PAIRED/'receipt-release.json')
    assert 'receipt_upper_cny' in release
    formal.extend((s,'deepseek-flash') for s in release['started'])
    sweep=read(PAIRED/'budget-registration.json')['seeds']
    formal += [(s,k) for s in sweep for k in ['glm-cap30','glm-cap60','glm-cap120','glm-oneworker']]
    formal.extend(read(PAIRED/'minimax-wakes-registration.json')['games'])
    return formal

def main():
    jobs=[(s,k,PAIRED/f'{s}-{k}') for s,k in schedule()]
    jobs.extend((s,'glm-5.3-flash',HIST/f'{s}-program') for s in range(880301,880325))
    rows=[]; calls=[]; sequences={}
    for s,k,folder in jobs:
        key='glm-5.3-flash' if k.startswith('glm-') else 'minimax-m3.1-flash' if k in ('minimax-event','minimax-periodic') else k
        row,cc = game(folder,key,s)
        row.update(condition=NAMES[k],last_call_tick=max((c['tick'] for c in cc),default=0))
        row['rate_limited_calls']=sum(c['error']=='HTTP 429' for c in cc)
        native_report=read(folder/'report.json')
        usage=native_report.get('provider_usage') or {}
        row['admission_closed']=usage.get('disabled') if not native_report.get('summary_source') else None
        economy=native_report.get('military_outcome') or {}
        for field in ('units_killed','kills_cost','deaths_cost','assets_value'):
            row[field]=economy.get(field,'')
        snap=native_report.get('last_observed_tick')
        row['terminal_stats_available']=int(row['outcome'] in ('win','loss','time_cap') and isinstance(snap,int) and
                isinstance(row['tick'],int) and abs(row['tick']-snap)<=125 and
                all(isinstance(row[f],(int,float)) for f in ('kills_cost','deaths_cost','assets_value')))
        pending={}
        ordered={}
        installed={}
        production=[]
        dispatched=set(native_report.get('dispatch_file_ids',[]))
        dispatched.update(p.name.removesuffix('-request.json') for p in folder.glob('research-*-request.json'))
        for event in stream(folder,'events.jsonl'):
            role=event.get('role')
            if event['kind']=='submission':
                production.extend((event['tick'],c['action'],c['item_type']) for c in event['commands'] if c.get('item_type') and c['action'] in (6,7,11))
            if event['kind']=='python_program_installed':
                installed[role]=event.get('source_sha256')
            elif event['kind']=='python_program_wake':
                signature=event.get('source_sha256')
                if signature and installed.get(role)==signature:
                    pending.setdefault(role,[]).append((event['tick'],signature))
            elif event['kind']=='model_request':
                dispatched.add(event['request_id'])
                hits=pending.pop(role,[])
                if len(hits)==1 and hits[0][0]<=event['observation_tick']:
                    ordered[event['request_id']]=hits[0]
        sequences[s,NAMES[k]]=production
        for c in cc:
            hit=ordered.get(c['request_id']) if c['reason']=='model_written_script' else None
            c['previous_unique_wake_tick']=hit[0] if hit else ''
            c['previous_unique_source']=hit[1] if hit else ''
        row['ordered_program_requests']=sum(bool(c['previous_unique_source']) for c in cc)
        recorded_ids={c['request_id'] for c in cc}
        row['known_dispatches']=len(dispatched|recorded_ids)
        row['without_provider_record']=len(dispatched-recorded_ids)
        row['receipt_upper_cny']=0.;row['upper_cny']=0.;row['go_extra_usd']=0.;row['go_allowance_usd']=0.;row['cache_hit']=0
        records=list(stream(folder,'model-calls.jsonl'))
        if key=='deepseek-flash':
            row['receipt_upper_cny']=match_cost_bound(folder,native_report,records)
        for j in records:
            payload=j['request']
            assert payload['max_tokens']==8192 and payload['model']==key
            assert (payload.get('thinking')=={'type':'disabled'} if key=='deepseek-flash' else payload.get('reasoning_effort')=='low')
            u=j.get('reply',{}).get('usage',{})
            if key=='deepseek-flash':
                h=u.get('prompt_cache_hit_tokens',0)
                row['upper_cny']+=(0.04*h+2*(u['prompt_tokens']-h)+8*u['completion_tokens'])/1e6 if u.get('prompt_tokens') is not None else j.get('conservative_cost_cny',0)
                row['cache_hit']+=h
            else:
                row['go_extra_usd']+=u.get('cost',0) or 0
                row['go_allowance_usd']+=(u.get('opencode') or {}).get('allowance',0) or 0
        row['upper_cny']=round(row['upper_cny'],6)
        for c in cc:c.update(condition=NAMES[k])
        rows.append(row);calls.extend(cc)
    assert len(jobs)==len({(r['seed'],r['condition']) for r in rows})
    for r in rows:
        ref=sequences[r['seed'],'Resident']
        seq=sequences[r['seed'],r['condition']]
        delta=next(((j,k) for j,k in zip(seq,ref) if j[1:]!=k[1:]),None)
        r['first_distinct_production_tick']=delta[0][0] if delta else ''
        r['resident_first_distinct_production_tick']=delta[1][0] if delta else ''
    ids=[c['id'] for c in calls if c['id']]
    assert len(set(ids))==len(ids)
    save_csv(OUT/'matches.csv',rows);save_csv(OUT/'calls.csv',calls)
    labels={'DeepSeek':'DeepSeek Flash · 自主','GLM':'GLM · 自主（原 24 局）','MiniMax':'MiniMax · 自主','Resident':'仅常驻控制器','Cap30':'GLM · 上限30','Cap60':'GLM · 上限60','Cap120':'GLM · 上限120','OneWorker':'GLM · 单工作槽','MiniFixed':'MiniMax · 定时','MiniEvent':'MiniMax · 事件'}
    filenames=OUT/'SuperAgent-OpenRA-Match-Ledger.csv'
    with filenames.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['种子','配置','采集批次','终局','游戏分钟','每秒游戏刻','调用上限','有记录的控制器派单','缺提供方记录的派单','提供方调用记录','有回执','计划接纳','产生程序安装的调用','程序唤醒次数','严格同刻匹配','唯一前序信号匹配','最后派单分钟','DeepSeek费用保守估计上界（元）','Go订阅额度用量（美元）','Go额外计费回执（美元）','歼灭价值','损失价值','剩余资产','可比较终局快照'])
        for r in rows:
            k=r['condition'];cap={'Resident':0,'Cap30':30,'Cap120':120}.get(k,60)
            writer.writerow([r['seed'],labels[k],'历史配对' if k=='GLM' else '本轮新局',{'win':'胜','loss':'负','time_cap':'到时限','interrupted':'中断'}[r['outcome']],round(r['tick']/1500,2) if r['tick'] else '',r['tps'],cap,r['known_dispatches'],r['without_provider_record'],r['calls'],r['replies'],r['accepted'],r['installed'],r['program_wakes'],r['source_linked_wakes'],r['ordered_program_requests'],round(r['last_call_tick']/1500,2) if r['calls'] else '',round(r['receipt_upper_cny'],5) if k=='DeepSeek' else '',round(r['go_allowance_usd'],5) if k not in ('DeepSeek','Resident') else '',r['go_extra_usd'] if k not in ('DeepSeek','Resident') else '',r['kills_cost'],r['deaths_cost'],r['assets_value'],r['terminal_stats_available']])
    def agg(name,subset=None):
        games=[r for r in rows if r['condition']==name and (subset is None or r['seed'] in subset)]
        joined=[c for c in calls if c['condition']==name and (subset is None or c['seed'] in subset)]
        ok=[c['elapsed_s'] for c in joined if c['id']]
        lat=[median([c['elapsed_s'] for c in joined if c['seed']==r['seed'] and c['id']]) for r in games if r['replies']]
        return dict(n=len(games),wins=sum(r['outcome']=='win' for r in games),outcomes=dict(Counter(r['outcome'] for r in games)),
                    over_30=sum(r['calls']>30 for r in games),over_60=sum(r['calls']>60 for r in games),
                    calls=len(joined),replies=len(ok),accepted=sum(r['accepted'] for r in games),truncated=sum(r['truncated'] for r in games),
                    no_reply_starts=sum(r['replies']==0 for r in games),
                    http429_calls=sum(c['error']=='HTTP 429' for c in joined),
                    http429_starts=len({c['seed'] for c in joined if c['error']=='HTTP 429'}),
                    after_initial=sum(c['reason']!='initial' for c in joined),
                    overlapping_after_initial=sum(c['overlaps_other_role'] for c in joined if c['reason']!='initial'),
                    games_with_later_overlap=sum(r['postopening_overlaps']>0 for r in games),
                    installed=sum(r['installed'] for r in games),qualified_wakes=sum(r['accepted_linked_wakes'] for r in games),
                    mean_calls=len(joined)/len(games),median_latency=median(lat) if lat else None,
                    median_last_min=median(r['last_call_tick']/1500 for r in games if r['calls']) if joined else None,
                    at_call_cap=sum(r['calls']=={'Cap30':30,'Cap120':120}.get(name,60) for r in games),
                    closures=sum(r['admission_closed'] is True for r in games),upper_cny=sum(r['upper_cny'] for r in games),receipt_upper_cny=sum(r['receipt_upper_cny'] for r in games),go_allowance=sum(r['go_allowance_usd'] for r in games),extra_usd=sum(r['go_extra_usd'] for r in games))
    common={r['seed'] for r in rows if r['condition']=='DeepSeek'}
    all_conditions={k:agg(k) for k in NAMES.values()}
    shared={k:agg(k,common) for k in ['DeepSeek','GLM','MiniMax','Resident']}
    contrasts=[paired(rows,a,b) for a,b in [('MiniMax','GLM'),('MiniMax','Resident'),('GLM','Resident'),('DeepSeek','Resident'),('DeepSeek','GLM'),('DeepSeek','MiniMax'),('Cap60','OneWorker'),('Cap60','Cap30'),('Cap120','Cap60'),('Cap120','Cap30'),('MiniMax','MiniFixed'),('MiniMax','MiniEvent')]]
    rank=sorted(contrasts,key=lambda x:x['p'])
    prior=0
    for i,r in enumerate(rank):
        prior=max(prior,min(1,r['p']*(len(rank)-i)));r['holm']=prior
    crossday=paired(rows,'Cap60','GLM')
    fixed=set(read(PAIRED/'spend-registration.json')['first'])
    fixed_shared={k:agg(k,fixed) for k in ['DeepSeek','GLM','MiniMax','Resident']}
    mini_subset={r['seed'] for r in rows if r['condition']=='MiniFixed'}
    mini_wakes={k:agg(k,mini_subset) for k in ['MiniFixed','MiniEvent','MiniMax']}
    data=dict(all=all_conditions,minimax_wakes=mini_wakes,common=shared,primary_deepseek=fixed_shared,crossday_repeat=crossday,common_seeds=sorted(common),contrasts=contrasts,
              new_matches=len(rows)-24,new_ids=sum(bool(c['id']) for c in calls if c['condition']!='GLM'),
              tps_range=[min(r['tps'] for r in rows if r['tps']),max(r['tps'] for r in rows if r['tps'])])
    core=['DeepSeek','GLM','MiniMax','Resident']
    indexed={(r['seed'],r['condition']):r for r in rows}
    comparable=[s for s in sorted(common) if all(indexed[s,k]['terminal_stats_available'] for k in core)]
    combat=[]
    for k in core:
        rr=[indexed[s,k] for s in comparable]
        kills=sum(v['kills_cost'] for v in rr);lost=sum(v['deaths_cost'] for v in rr)
        combat.append(dict(condition=k,n=len(rr),wins=sum(v['outcome']=='win' for v in rr),
                           destroyed_cost=kills,lost_cost=lost,cost_ratio=kills/lost if lost else None,
                           median_assets=median(v['assets_value'] for v in rr) if rr else None,seeds=','.join(map(str,comparable))))
    data['terminal_economy']=combat
    save_csv(OUT/'terminal-economy.csv',combat)
    reg=read(OUT/'recovery/registration.json')
    assert reg['closed']
    recovery=[];recovery_calls=[]
    for seed,condition in reg['games']:
        k='glm-5.3-flash' if condition.startswith('glm-') else 'minimax-m3.1-flash' if condition in ('minimax-event','minimax-periodic') else condition
        folder=OUT/'recovery'/f'{seed}-{condition}'
        row,cc=game(folder,k,seed)
        row['rate_limited_calls']=sum(c['error']=='HTTP 429' for c in cc)
        row['receipt_upper_cny']=match_cost_bound(folder,read(folder/'report.json'),list(stream(folder,'model-calls.jsonl'))) if k=='deepseek-flash' else 0.
        row['condition']=NAMES[condition];recovery.append(row)
        for c in cc:c['condition']=NAMES[condition]
        recovery_calls.extend(cc)
    if recovery:save_csv(OUT/'technical-retries.csv',recovery)
    if recovery_calls:save_csv(OUT/'technical-retry-calls.csv',recovery_calls)
    recovered={(r['seed'],r['condition']):r for r in recovery}
    budget=read(PAIRED/'receipt-release.json')
    prompt_cost=read(OUT/'backend-prompts/results.json')['deepseek_upper_cny']
    primary_cost=all_conditions['DeepSeek']['receipt_upper_cny']
    repeat_cost=sum(r['receipt_upper_cny'] for r in recovery)
    total_cost=primary_cost+repeat_cost+prompt_cost
    assert abs(total_cost-budget['receipt_upper_cny'])<1e-5
    assert total_cost<=budget['cap_cny']+1e-5
    data['deepseek_cash_bound']=dict(primary=primary_cost,retries=repeat_cost,prompts=prompt_cost,
                                    total=total_cost,cap=budget['cap_cny'])
    resolved=[recovered.get((r['seed'],r['condition']),r) for r in rows]
    assert not (set(ids)&{c['id'] for c in recovery_calls if c['id']})
    data['recovery']=dict(attempts=len(recovery),native_endpoints=sum(r['outcome'] in ('win','loss') for r in recovery),
                          real_replies=sum(bool(c['id']) for c in recovery_calls),closed=dict(Counter(r['outcome'] for r in recovery)),
                          primary_interruptions=sum(r['outcome']=='interrupted' for r in rows),
                          group_wins={k:sum(r['outcome']=='win' for r in resolved if r['condition']==k) for k in NAMES.values()},
                          budget_comparison=[paired(resolved,a,b) for a,b in [('Cap60','Cap30'),('Cap120','Cap60'),('Cap60','OneWorker')]])
    sr=OUT/'service-recovery'
    srreg=read(sr/'registration.json')
    direct=set(read(sr/'route-registration.json')['minimax_direct'])
    assert srreg['closed']
    expected={(r['seed'],r['condition']) for r in resolved if r['condition'] not in ('Resident','DeepSeek','GLM')
              and r['replies']==0 and r['rate_limited_calls']>0}
    assert expected=={(s,NAMES[k]) for s,k in srreg['games']}
    service_rows=[];service_calls=[]
    for seed,condition in srreg['games']:
        k='glm-5.3-flash' if condition.startswith('glm-') else 'minimax-m3.1-flash'
        replacement,cc=game(sr/f'{seed}-{condition}',k,seed)
        replacement['rate_limited_calls']=sum(c['error']=='HTTP 429' for c in cc)
        replacement['condition']=NAMES[condition]
        folder=sr/f'{seed}-{condition}'
        official=(folder/'provider-route.json').exists()
        replacement['provider_route']='minimax-official' if official else 'opencode-go'
        assert official==(folder.name in direct) or not cc
        for record in stream(folder,'model-calls.jsonl'):
            wire_model='MiniMax-M3.1-Flash' if official else k
            assert record['request']['model']==wire_model and record['request']['max_tokens']==8192
            assert record['request']['reasoning_effort']=='low'
            assert (record.get('provider_route')=='minimax-official')==official
        service_rows.append(replacement)
        for c in cc:
            c['condition']=NAMES[condition]
            c['provider_route']=replacement['provider_route']
        service_calls.extend(cc)
    if service_rows:save_csv(OUT/'service-retries.csv',service_rows)
    if service_calls:save_csv(OUT/'service-retry-calls.csv',service_calls)
    every_id=[c['id'] for c in calls+recovery_calls+service_calls if c['id']]
    assert len(set(every_id))==len(every_id)
    replacements={(r['seed'],r['condition']):r for r in service_rows}
    fields=('seed','condition','outcome','tick','calls','replies','accepted','installed','rate_limited_calls')
    effective=[]
    for r in resolved:
        sk=r['seed'],r['condition']
        v=replacements.get(sk,r)
        row={f:v[f] for f in fields}
        row['provider_route']=v.get('provider_route',{'Resident':'none','DeepSeek':'deepseek-official'}.get(sk[1],'opencode-go'))
        row['attempt']='service_repeat' if sk in replacements else 'technical_repeat' if sk in recovered else 'primary'
        effective.append(row)
    save_csv(OUT/'effective-matches.csv',effective)
    observed={(r['seed'],r['condition']):r for r in effective}
    def comparable_results(conditions,seeds):
        eligible=[s for s in sorted(seeds) if all(observed[s,k]['outcome'] in ('win','loss','time_cap')
                  and (k=='Resident' or observed[s,k]['replies']>0) for k in conditions)]
        return dict(n=len(eligible),seeds=eligible,wins={k:sum(observed[s,k]['outcome']=='win' for s in eligible) for k in conditions})
    official=[r for r in service_rows if r['provider_route']=='minimax-official']
    data['service_recovery']=dict(attempts=len(service_rows),with_reply=sum(r['replies']>0 for r in service_rows),
        direct_minimax=dict(starts=len(official),with_reply=sum(r['replies']>0 for r in official),replies=sum(r['replies'] for r in official)),
        replies=sum(r['replies'] for r in service_rows),common_backends=comparable_results(core,common),
        common_resources=comparable_results(['Cap30','Cap60','Cap120','OneWorker'],read(PAIRED/'budget-registration.json')['seeds']),
        with_any_reply={k:sum(r['replies']>0 for r in effective if r['condition']==k) for k in NAMES.values()},
        group_wins={k:sum(r['outcome']=='win' for r in effective if r['condition']==k) for k in NAMES.values()})
    ep=OUT/'endpoint-recovery'
    epreg=read(ep/'route-registration.json')
    endpoint_calls=[]
    for seed,condition in epreg['games']:
        folder=ep/f'{seed}-{condition}'
        assert observed[seed,'MiniMax']['outcome']=='interrupted'
        winner,cc=game(folder,'minimax-m3.1-flash',seed)
        assert read(folder/'provider-route.json')['route']=='minimax-official'
        winner.update(condition='MiniMax',rate_limited_calls=sum(c['error']=='HTTP 429' for c in cc))
        rr={f:winner[f] for f in fields}
        rr.update(provider_route='minimax-official',attempt='endpoint_completion')
        observed[seed,'MiniMax']=rr
        for c in cc:c.update(condition='MiniMax',provider_route='minimax-official')
        endpoint_calls.extend(cc)
    if endpoint_calls:save_csv(OUT/'endpoint-completion-calls.csv',endpoint_calls)
    final_ids=every_id+[c['id'] for c in endpoint_calls if c['id']]
    archived=OUT/'host-restart'
    reboot_rows=[];reboot_calls=[]
    for batch,seed,condition in read(archived/'registration.json')['games']:
        k='glm-5.3-flash' if condition.startswith('glm-') else 'minimax-m3.1-flash'
        folder=archived/batch/f'{seed}-{condition}'
        stopped,cc=game(folder,k,seed)
        assert stopped['outcome']=='interrupted'
        route='minimax-official' if (folder/'provider-route.json').exists() else 'opencode-go'
        stopped.update(condition=NAMES[condition],batch=batch,provider_route=route)
        reboot_rows.append(stopped)
        for c in cc:c.update(condition=NAMES[condition],batch=batch,provider_route=route)
        reboot_calls.extend(cc)
    save_csv(OUT/'host-restart-attempts.csv',reboot_rows)
    if reboot_calls:save_csv(OUT/'host-restart-calls.csv',reboot_calls)
    final_ids.extend(c['id'] for c in reboot_calls if c['id'])
    assert len(final_ids)==len(set(final_ids))
    data['host_restart']=dict(attempts=len(reboot_rows),replies=sum(bool(c['id']) for c in reboot_calls))
    save_csv(OUT/'backend-completion.csv',[observed[s,k] for s in sorted(common) for k in core])
    data['endpoint_completion']=dict(attempts=len(epreg['games']),seeds=[s for s,k in epreg['games']],
        replies=sum(bool(c['id']) for c in endpoint_calls),paired=comparable_results(core,common))
    (OUT/'results.json').write_text(json.dumps(data,indent=2),encoding='utf8')
    print(json.dumps(data['all'],indent=2))
if __name__=='__main__':main()
