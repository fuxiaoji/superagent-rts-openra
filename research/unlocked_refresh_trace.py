"""Offline, descriptive audit of native production after an explicitly linked logistics re-request."""
import argparse
import collections
import hashlib
import json
from pathlib import Path

import unlocked_effect as base


EVIDENCE='refresh-execution-observations.json.gz'
RESULT='refresh-execution-results.json'


def digest(value):
    body=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    return hashlib.sha256(body).hexdigest()


def selection(suite):
    reg=base.read(suite/'registration.json')
    games={};targets={};counts=collections.Counter()
    for c in reg['cases']:
        for arm in reg['arms']:
            seed=c['seed'];p=suite/'decision-effect-runs'/f'{seed}-{arm}.json.gz'
            counts['assigned_games']+=1
            if not p.exists():continue
            g=base.packed(p)
            if 'technical_report' in g:continue
            games[seed,arm]=g;counts['trace_games']+=1
            results={e['id']:e for e in g['all_logistics_results']}
            anchors={a['id']:a for a in g['anchors']}
            seen=set()
            for refresh in g['refresh_dispatches']:
                old=results.get(refresh['origin'])
                if not (old and old['stage']=='active' and old['crossed'] and old['blocked'] and not old['accepted']):continue
                rid=refresh['request_id']
                assert rid not in seen
                seen.add(rid);counts['explicit_re_requests_after_active_block']+=1
                fresh=results.get(rid)
                if not fresh:continue
                counts['returned_re_requests']+=1
                if not fresh['eligible']:continue
                counts['accepted_unlocked_re_requests']+=1
                if rid not in anchors:continue
                a=anchors[rid];counts['changed_regular_plans']+=1
                if any('witness' in x for x in a['items']):counts['changed_plans_with_old_cap_satisfied_order']+=1
                for x in a['items']:
                    if 'witness' in x:
                        targets[seed,arm,rid,x['item']]=(old,refresh,a,x)
                        counts['qualifying_native_orders']+=1
    for k in ('assigned_games','trace_games','explicit_re_requests_after_active_block','returned_re_requests','accepted_unlocked_re_requests',
              'changed_regular_plans','changed_plans_with_old_cap_satisfied_order','qualifying_native_orders'):counts.setdefault(k,0)
    return games,targets,dict(counts)


def fields(d,names):
    return {name:d[name] for name in names if name in d}


def projected_receipt(row):
    q=json.loads(row['request']['messages'][-1]['content'])
    reply=row['reply'];choice=reply['choices'][0];final=choice['message']['content']
    if '</think>' in final:final=final.rsplit('</think>',1)[-1]
    final=final.strip()
    if final.startswith('```') and final.endswith('```'):final=final.split('\n',1)[-1][:-3].strip()
    answer=json.loads(final)
    return dict(request=fields(q,('request_id','role','observation_tick','task_version','based_on_strategy_version','wake_reason')),
                strategy=fields(q['state']['strategy'],('objective','logistics_directive')),
                economy=q['state']['economy'],provider_id=reply['id'],wire_model=row['request']['model'],
                returned_model=reply.get('model'),finish=choice.get('finish_reason'),answer_plan=answer['plan'])


def project(raw,key,selected,game):
    seed,arm,rid,item=key;old,reissue,anchor,x=selected
    order=x['witness'];until=x['follow_end'];ids={old['id'],rid}
    game_dir=raw/f'{seed}-{arm}'
    for name,expected in game['source_checksums'].items():
        assert expected and base.hashfile(base.file_for(game_dir,name))==expected
    receipts={r['request_id']:projected_receipt(r) for r in base.lines(base.file_for(game_dir,'model-calls.jsonl')) if r['request_id'] in ids}
    events=[];senders=[];commands=[]
    for i,e in enumerate(base.lines(base.file_for(game_dir,'events.jsonl'))):
        kind=e['kind'];tick=e.get('completion_tick',e.get('tick',e.get('observation_tick')))
        if kind=='model_result' and old['dispatch']<=tick<=reissue['tick'] and e['role']=='strategy' and e['accepted']:
            senders.append(dict(index=i,request=e['request_id'],tick=tick,**fields(e['applied_plan']['strategy'],('objective','logistics_directive'))))
        if kind in ('model_request','model_result','revision_refresh_dispatched','python_program_installed') and e.get('request_id') in ids:
            data=fields(e,('kind','role','request_id','observation_tick','task_version','completion_tick','tick','accepted','reason','origin',
                           'version','source_sha256','gate_audit','campaign_economy'))
            if e.get('applied_plan',{}).get('logistics'):data['applied_logistics']=e['applied_plan']['logistics']
            events.append(dict(index=i,**data))
        elif kind=='campaign_economy_normalized' and tick==anchor['tick']:
            events.append(dict(index=i,**fields(e,('kind','role','tick','origin','requested','effective'))))
        elif kind=='submission' and order['tick']<=tick<=until:
            for j,c in enumerate(e['commands']):
                if c['item_type'] not in (item,'proc') or c['action'] not in (6,7,11):continue
                commands.append(dict(event_index=i,tick=tick,batch=e['submission_id'],command_index=j,action=c['action'],
                                     item=c['item_type'],actor=c['actor_id'],target_actor=c['target_actor_id'],
                                     target=[c['target_x'],c['target_y']],queued=c['queued'],engine_acceptance=e['engine_acceptance']))
    views=[];queued=False;exit_tick=None
    for record in base.lines(base.file_for(game_dir,'legal-observations.jsonl.gz')):
        t=record['tick']
        if t<order['tick']:continue
        if t>until or (exit_tick is not None and t>exit_tick+25):break
        v=record['view'];s=base.stock_view(v,item)
        views.append(dict(tick=t,ids=s['ids'],harvesters=s['harvesters'],available=s['available'],queue=s['queue'],
                          refinery_ids=sorted(b['actor_id'] for b in v['buildings'] if b['type']=='proc')))
        has_item=any(q['item']==item for q in s['queue'])
        if queued and not has_item and exit_tick is None:exit_tick=t
        queued=queued or has_item
    return dict(seed=seed,arm=arm,request=rid,item=item,old_request=old['id'],native_source_sha256=game['source_checksums'],
                receipts=receipts,accepted_strategy_events=senders,events=events,commands=commands,observations=views)


def checked_trace(record,selected,game,opponent_arm):
    old,reissue,a,x=selected
    rid=a['id'];item=x['item'];receipts=record['receipts'];ev=record['events']
    assert record['native_source_sha256']==game['source_checksums']
    gate={e['request_id']:e for e in ev if e['kind']=='model_result'}
    prev=gate[old['id']];fresh=gate[rid];og=prev['gate_audit'];ng=fresh['gate_audit']
    assert og['crossed'] and og['block'] and not prev['accepted'] and fresh['accepted'] and ng['unlocked']
    dispatch=next(e for e in ev if e['kind']=='revision_refresh_dispatched' and e['request_id']==rid)
    assert dispatch['origin']==old['id'] and dispatch['version']==receipts[rid]['request']['based_on_strategy_version']
    assert dispatch['tick']==receipts[rid]['request']['observation_tick'] and dispatch['tick']>=prev['completion_tick']
    for request,version,directive,objective in ((old['id'],og['old'],og['directive_before'],og['objective_before']),
                                               (rid,dispatch['version'],ng['directive_before'],ng['objective_before'])):
        r=receipts[request]
        assert r['provider_id'] and r['request']['based_on_strategy_version']==version
        assert digest(r['strategy']['logistics_directive'])==directive and r['strategy']['objective']==objective
    assert receipts[rid]['request']['wake_reason']=='rejected_version_refresh'
    assert fresh['campaign_economy']['requested']==receipts[rid]['answer_plan']
    assert fresh['campaign_economy']['origin']=='accepted_model_plan' and ng['resident_core']==a['before']
    assert fresh['applied_logistics']==fresh['campaign_economy']['effective']==a['after']
    lo=base.stocks(a['before'])[item];hi=base.stocks(a['after'])[item];assert lo<hi
    witness=x['witness'];matches=[c for c in record['commands'] if (c['batch'],c['command_index'])==(witness['batch'],witness['index'])]
    assert len(matches)==1
    command=matches[0]
    assert command['tick']==witness['tick'] and command['item']==item and command['action']==(6 if item=='proc' else 7)
    assert (fresh['completion_tick'],fresh['index'])<=(command['tick'],command['event_index'])
    views=record['observations'];first=views[0];assert first['tick']==command['tick'] and first['available']
    queue_type='Building' if item=='proc' else 'Infantry' if item in ('e1','e3') else 'Vehicle'
    assert not any(q['type'].lower()==queue_type.lower() for q in first['queue'])
    held=collections.Counter(q['item'] for q in first['queue'])
    at_order=first['harvesters']+held['harv']+held['proc'] if item=='harv' else len(first['ids'])+(0 if item=='proc' else held[item])
    assert lo<=at_order<hi and at_order==x['pre_order']['native_target_count']
    seen=set(first['ids']);entered=last=exit_tick=delivery=None;tail=[]
    for v in views[1:]:
        t=v['tick'];job=next((q for q in v['queue'] if q['item']==item and q['type'].lower()==queue_type.lower()),None)
        if job and exit_tick is None:
            entered=t if entered is None else entered
            last=v;tail=(tail+[dict(tick=t,progress=job['progress'])])[-3:]
        elif entered is not None and exit_tick is None and not job:exit_tick=t
        new_ids=sorted(set(v['ids'])-seen)
        if exit_tick is not None and t<=exit_tick+25 and delivery is None and new_ids:
            refinery_added=set(v['refinery_ids'])-set(last['refinery_ids'])
            placed=any(c['action']==11 and c['item']=='proc' and last['tick']<=c['tick']<=t for c in record['commands'])
            installed=any(c['action']==11 and c['item']=='proc' and entered<=c['tick']<=t for c in record['commands'])
            if (item!='harv' or not (refinery_added or placed)) and (item!='proc' or installed):
                delivery=dict(tick=t,ids=new_ids)
        seen.update(v['ids'])
    assert entered==x.get('queue_entered',{}).get('tick')
    endpoint=lambda g: None if g is None else dict(outcome=g['endpoint']['classification'],tick=g['endpoint']['endpoint_tick'],
                        terminal=g['endpoint']['terminal'],roster=g['endpoint']['player_roster'],source_sha256=g['source_checksums'])
    return dict(seed=record['seed'],arm=record['arm'],blocked_request=old['id'],revised_request=rid,version_before=og['old'],
                version_at_block=og['current'],prior_objective=og['objective_before'],new_objective=og['objective_now'],
                rejection_tick=prev['completion_tick'],redispatch_tick=dispatch['tick'],accepted_tick=fresh['completion_tick'],
                old_effective=lo,new_effective=hi,item=item,stock_at_order=at_order,order_tick=command['tick'],
                queue_entered=entered,last_queue_observations=tail,queue_disappeared=exit_tick,queue_exit_new_actor=delivery,
                refinery_ids_constant_over_observations=all(v['refinery_ids']==first['refinery_ids'] for v in views),refinery_ids=first['refinery_ids'],
                own_endpoint=endpoint(game),paired_endpoint=endpoint(opponent_arm))


def run(suite,raw=None):
    games,targets,counts=selection(suite);path=suite/EVIDENCE
    if raw is not None:
        records=[project(raw,key,row,games[key[:2]]) for key,row in targets.items()]
        pair_reports=[]
        for seed,arm in sorted(games):
            if not any(key[0]==seed for key in targets):continue
            directory=raw/f'{seed}-{arm}';g=games[seed,arm]
            assert base.hashfile(directory/'report.json')==g['source_checksums']['report.json']
            assert base.hashfile(directory/'manifest.json')==g['source_checksums']['manifest.json']
            roster=next(s for s in base.read(directory/'manifest.json')['engine_command'] if s.startswith('Launch.Bots='))
            pair_reports.append(dict(seed=seed,arm=arm,roster=roster,**fields(base.read(directory/'report.json'),
                                     ('status','terminal','last_observed_tick')),source_sha256=g['source_checksums']))
        base.save(path,dict(schema='native-logistics-refresh-order-v1',records=records,paired_raw_terminal_reports=pair_reports))
    evidence=base.packed(path);records=evidence['records']
    actual_ends=set()
    for raw_end in evidence['paired_raw_terminal_reports']:
        key=(raw_end['seed'],raw_end['arm']);g=games[key];actual_ends.add(key)
        assert raw_end.get('terminal',{})==g['endpoint']['terminal']
        assert raw_end['status']==g['endpoint']['report_status'] and raw_end['roster']==g['endpoint']['player_roster']
        assert raw_end['source_sha256']==g['source_checksums']
    assert actual_ends=={k for k in games if any(target[0]==k[0] for target in targets)}
    index={(r['seed'],r['arm'],r['request'],r['item']):r for r in records}
    assert len(index)==len(records) and set(index)==set(targets)
    arms=base.read(suite/'registration.json')['arms'];rows=[]
    for key,selected in targets.items():
        seed,arm,rid,item=key;other=next(v for v in arms if v!=arm)
        rows.append(checked_trace(index[key],selected,games[seed,arm],games.get((seed,other))))
    counts['orders_with_queue_entry']=sum(row['queue_entered'] is not None for row in rows)
    counts['orders_with_queue_exit_new_actor']=sum(row['queue_exit_new_actor'] is not None for row in rows)
    base.save(suite/RESULT,dict(suite=suite.name,evidence_sha256=base.hashfile(path),counts=counts,traces=rows))
    print(suite.name,counts)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['extract','score']);p.add_argument('--suite-dir',type=Path,required=True);p.add_argument('--raw',type=Path)
    args=p.parse_args()
    if args.action=='extract' and not args.raw:p.error('Raw extraction requires --raw.')
    run(args.suite_dir,args.raw if args.action=='extract' else None)
