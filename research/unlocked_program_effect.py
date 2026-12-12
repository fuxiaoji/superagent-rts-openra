"""Exploratory source audit of native economy changes emitted by resident logistics programs."""
import argparse
import collections
import hashlib
import json
from pathlib import Path

import unlocked_effect as effect


REG=effect.OUT/'program-effect-registration.json'


def digest(source):
    return hashlib.sha256(source.encode('utf8')).hexdigest()


def received_program(record):
    reply=record.get('reply') or {}
    request=json.loads(record['request']['messages'][-1]['content'])
    choice=(reply.get('choices') or [{}])[0]
    final=(choice.get('message') or {}).get('content') or ''
    if '</think>' in final:final=final.rsplit('</think>',1)[-1]
    final=final.strip()
    if final.startswith('```') and final.endswith('```'):final=final.split('\n',1)[-1][:-3].strip()
    try:plan=json.loads(final)
    except ValueError:plan=None
    source=plan.get('python_program') if isinstance(plan,dict) else None
    return dict(reply=reply.get('id'),received_model=reply.get('model'),wire_model=record['request'].get('model'),
                dispatch=request['observation_tick'],task_version=request['task_version'],wake_reason=request.get('wake_reason'),
                based_on_strategy_version=request.get('based_on_strategy_version'),
                source=source if isinstance(source,str) else None,finish=choice.get('finish_reason'))


def inputs(directory):
    provider_file=effect.file_for(directory,'model-calls.jsonl')
    bank={r['request_id']:received_program(r) for r in (effect.lines(provider_file) if provider_file.exists() else ()) if r['role']=='logistics'}
    results={};installed=[];current=None;effective=None;previous=None;events=[];unlock=None;samples={};boundaries=[]
    for index,e in enumerate(effect.lines(effect.file_for(directory,'events.jsonl'))):
        k=e['kind'];tick=e.get('tick')
        if k=='campaign_economy_normalized' or (e.get('role')=='logistics' and
                (k in ('python_program_installed','python_program_disabled') or (k=='model_result' and e['accepted']))):
            boundaries.append((index,e['completion_tick'] if k=='model_result' else tick))
        if k=='unlocked_trial_start':
            assert unlock is None;unlock=tick
        elif k=='model_result' and e['role']=='logistics':
            results[e['request_id']]=e
        elif k=='python_program_installed' and e['role']=='logistics':
            if current is not None:current.update(end_tick=tick,end_index=index)
            source=e['source'];assert digest(source)==e['source_sha256']
            current=dict(id=e['request_id'],tick=tick,index=index,end_tick=None,end_index=None,origin=e['origin'],sha=e['source_sha256'],version=e['version'])
            installed.append(current)
        elif k=='python_program_disabled' and e['role']=='logistics':
            if current is not None:
                assert current['sha']==e['source_sha256']
                current.update(end_tick=tick,end_index=index);current=None
        elif k=='campaign_economy_normalized':
            if e['origin']=='model_python_output':
                events.append(dict(index=index,tick=tick,owner=current['id'] if current else None,
                                prior=effective,prior_evidence=previous,effective=e['effective'],requested=e['requested']))
            effective=e['effective'];previous=dict(tick=tick,index=index,kind=k,origin=e['origin'])
        elif k=='control_state':
            rt=e['controller'].get('python_runtime',{})
            if rt.get('campaign_economy'):
                effective=rt['campaign_economy']['effective'];previous=dict(tick=tick,index=index,kind=k,origin=rt['campaign_economy'].get('origin'))
            pr=(rt.get('programs') or {}).get('logistics')
            pr=pr or {}
            samples[tick]=dict(id=pr.get('request_id'),sha=pr.get('sha256'),enabled=bool(pr.get('enabled')),
                               plan=(pr.get('last_output') or {}).get('plan'),calls=pr.get('calls',0),failures=pr.get('failures',0))
    owners={p['id']:p for p in installed}
    assert len(owners)==len(installed)
    for p in installed:
        r=results.get(p['id']) or {};received=bank.get(p['id']) or {}
        compilation=(r.get('installed_python_programs') or {}).get('logistics') or {}
        source=received.get('source')
        gate=r.get('gate_audit') or {}
        p.update(reply=received.get('reply'),wire_model=received.get('wire_model'),received_model=received.get('received_model'),
                 dispatch=received.get('dispatch'),task_version=received.get('task_version'),wake_reason=received.get('wake_reason'),
                 based_on_strategy_version=received.get('based_on_strategy_version'),acceptance_version=gate.get('current'),
                 acceptance_crossed=gate.get('crossed'),acceptance_block=gate.get('block'),
                 finish=received.get('finish'),accepted=r.get('accepted'),compiled=compilation.get('sha256'),
                 received_sha=digest(source) if source else None,source=source)
        p['verified']=bool(p['origin']=='accepted_model_response' and p['accepted'] and p['reply']
            and p['received_sha']==p['sha']==p['compiled'] and r['completion_tick']==p['tick'])
    return installed,owners,events,samples,unlock,boundaries


def collect(directory,seed,arm,suite):
    installations,owners,events,samples,unlock,boundaries=inputs(directory)
    grace=suite.get('grace',750);horizon=suite.get('end',suite.get('max_native_ticks_from_start'))
    anchors=[]
    sample_ticks=sorted(samples)
    for e in events:
        t=e['tick'];owner=owners.get(e['owner'])
        e['phase']='before_unlock' if unlock is None or t<unlock else 'grace' if t<unlock+grace else 'active'
        r=samples.get(t)
        if owner and owner['verified']:
            same=bool(r and r['enabled'] and r['calls']>r['failures'] and r['id']==owner['id'] and r['sha']==owner['sha'] and r['plan']==e['requested'])
            e['identity']='sample_and_install_interval' if same else 'verified_install_interval'
            if same:e['same_tick_sample']=r
            next_boundary=next((tick for index,tick in boundaries if index>e['index']),None)
            first_later=next((s for s in sample_ticks if s>t),None)
            if first_later is not None and (next_boundary is None or first_later<next_boundary):
                sample=samples[first_later]
                matched=bool(sample['enabled'] and sample['calls']>sample['failures'] and sample['id']==owner['id'] and sample['sha']==owner['sha'] and sample['plan']==e['requested'])
                e['first_later_sample']=dict(tick=first_later,matched=matched,**sample)
        else:e['identity']='unverified_install' if owner else 'no_live_install'
        e['changed']=e['prior']!=e['effective'] if e['prior'] is not None else None
        if not e['changed'] or not owner or not owner['verified']:continue
        anchors.append(dict(id=owner['id'],tick=t,stage=e['phase'],before=e['prior'],after=e['effective'],
                    items=[],runtime_event=True,event_index=e['index'],source_sha=owner['sha'],source_end_exclusive=owner['end_tick']))
    data=effect.link(directory,seed,arm,0,horizon,grace=grace,additional_anchors=anchors)
    delivery_check(directory,data['runtime_anchors'])
    regular_keys=[(x['witness']['batch'],x['witness']['index'])
        for a in data['anchors']+data['ordinary_anchors'] for x in a['items'] if 'witness' in x]
    return dict(schema='resident-economic-output-v7',seed=seed,arm=arm,endpoint=data['endpoint'],unlock_tick=unlock,installed=installations,receipts=events,
                anchors=data['runtime_anchors'],regular_order_keys=regular_keys,source_checksums=data['source_checksums'])


def delivery_check(directory,anchors):
    targets=[x for a in anchors for x in a['items'] if 'queue_entered' in x]
    if not targets:return
    windows=[(x['witness']['tick'],x['follow_end']) for x in targets]
    placements=[]
    for e in effect.lines(effect.file_for(directory,'events.jsonl')):
        if e['kind']=='submission':
            placements.extend(e['tick'] for c in e['commands'] if c['action']==11 and c['item_type']=='proc')
    snapshots=[]
    for obs in effect.lines(effect.file_for(directory,'legal-observations.jsonl.gz')):
        t=obs['tick']
        if any(a<=t<=b for a,b in windows):snapshots.append(obs['view'])
        if t>max(b for _,b in windows):break
    for x in targets:
        item=x['item'];seen=set();previous=None;exit_tick=None;last_queued=None;excluded=[]
        proof={};x['delivery_check']=proof
        for v in snapshots:
            t=v['tick']
            if not x['witness']['tick']<=t<=x['follow_end']:continue
            state=effect.stock_view(v,item)
            facilities={b['actor_id'] for b in v['buildings'] if b['type']=='proc'}
            current=set(state['ids']);added=sorted(current-seen)
            job=next((q for q in state['queue'] if q['item']==item),None)
            if x.get('new_actor',{}).get('tick')==t:proof['queue_at_first_new_actor']=job
            if exit_tick is None and t>=x['queue_entered']['tick']:
                if job:
                    last_queued=dict(tick=t,queue=job,ids=sorted(current),refineries=sorted(facilities))
                elif last_queued:
                    exit_tick=t;proof.update(first_queue_absence=t,last_queued=last_queued)
            if exit_tick is not None and t>exit_tick+25:break
            if exit_tick is not None and added:
                new_facilities=sorted(facilities-set(last_queued['refineries']))
                competing_place=[k for k in placements if last_queued['tick']<=k<=t]
                place=x.get('placement_submission',{}).get('tick')
                valid=(item!='harv' or not (new_facilities or competing_place)) and (item!='proc' or
                        place is not None and x['queue_entered']['tick']<=place<=t)
                candidate=dict(tick=t,previous_tick=previous,ids=added,visible_ids=sorted(current),seen_before=sorted(seen),
                               new_refineries=new_facilities,refinery_placements=competing_place)
                if valid:
                    proof['queue_exit_new_actor']=candidate;break
                excluded.append(candidate)
            seen.update(current);previous=t
        if excluded:proof['excluded_candidates']=excluded


def extract(suite_dir,raw):
    suite=effect.read(suite_dir/'registration.json')
    for c in suite['cases']:
        for arm in suite['arms']:
            name=f"{c['seed']}-{arm}";dest=suite_dir/'program-effect-runs'/(name+'.json.gz')
            if dest.exists() and effect.packed(dest).get('schema')=='resident-economic-output-v7':continue
            directory=raw/name
            if not (directory/'report.json').exists():continue
            report=effect.read(directory/'report.json')
            if report['status'] in ('running','starting','launching'):continue
            if not all(effect.file_for(directory,f).exists() for f in ('events.jsonl','legal-observations.jsonl.gz','manifest.json')):continue
            d=collect(directory,c['seed'],arm,suite)
            effect.save(dest,d)
            if d['receipts']:print(name,len(d['receipts']),'resident normalization receipts',flush=True)


def summarize(rows,phase=None):
    result=collections.Counter();affected=set();seeds=set();unlinked=collections.Counter();outcome_events=collections.Counter()
    for d in rows:
        owners={p['id']:p for p in d['installed']}
        if phase is None:
            result['installations']+=len(owners)
            result['verified_installations']+=sum(x['verified'] for x in owners.values())
        for src in owners.values():
            if src['verified']:assert src['reply'] and src['accepted'] and digest(src['source'])==src['sha']==src['compiled']==src['received_sha']
        receipts={e['index']:e for e in d['receipts']}
        seen=set(tuple(x) for x in d['regular_order_keys'])
        for e in receipts.values():
            if phase and e['phase']!=phase:continue
            result['normalization_receipts']+=1;result[e['identity']]+=1
            assert e['changed']==(None if e['prior'] is None else e['prior']!=e['effective'])
            if e['prior'] is not None:assert e['prior_evidence']['index']<e['index'] and e['prior_evidence']['tick']<=e['tick']
            result['effective_changed' if e['changed'] else 'prior_unobserved' if e['changed'] is None else 'effective_unchanged']+=1
            if e['identity'] not in ('verified_install_interval','sample_and_install_interval'):
                unlinked['changed' if e['changed'] else 'unknown_or_unchanged']+=1
            else:
                owner=owners[e['owner']]
                assert owner['verified'] and owner['index']<e['index'] and (owner['end_index'] is None or e['index']<owner['end_index'])
                assert owner['tick']<=e['tick'] and (owner['end_tick'] is None or e['tick']<=owner['end_tick'])
            if e['identity']=='sample_and_install_interval':
                sample=e['same_tick_sample'];owner=owners[e['owner']]
                assert sample['id']==owner['id'] and sample['sha']==owner['sha'] and sample['plan']==e['requested']
            if 'first_later_sample' in e:
                sample=e['first_later_sample'];owner=owners[e['owner']]
                assert sample['tick']>e['tick'] and sample['matched']==bool(sample['enabled'] and sample['calls']>sample['failures'] and sample['id']==owner['id'] and sample['sha']==owner['sha'] and sample['plan']==e['requested'])
                result['first_later_sample_available']+=1
                if sample['matched']:result['first_later_sample_matches']+=1
        for a in d['anchors']:
            if phase and a['stage']!=phase:continue
            e=receipts[a['event_index']];owner=owners[a['id']]
            assert e['owner']==a['id'] and e['changed'] and owner['verified'] and owner['sha']==a['source_sha']
            assert e['prior']==a['before'] and e['effective']==a['after']
            affected.add((d['seed'],d['arm']));seeds.add(d['seed'])
            outcome_events[d['endpoint']['classification']]+=1
            result['source_verified_effective_changes']+=1
            origin=('ordinary_first' if owner['task_version']==1 else 'explicit_refresh' if owner['wake_reason']=='rejected_version_refresh' else 'ordinary_later')
            result['effective_changes_from_'+origin]+=1
            if e['identity']=='sample_and_install_interval':result['source_verified_changes_with_same_tick_sample']+=1
            if a['items']:result['events_increasing_stock_targets']+=1
            for x in a['items']:
                result['increased_item_targets']+=1
                result['excluded_order_overlaps']+=len(x.get('overlap_excluded',[]))
                if 'witness' not in x:continue
                o=x['witness'];s=x['pre_order'];key=(o['batch'],o['index'])
                assert key not in seen;seen.add(key)
                assert a['tick']<=o['tick']<x['active_until_exclusive'] and (owner['end_tick'] is None or o['tick']<owner['end_tick'])
                assert x['old']<=s['native_target_count']<x['new'] and s['available'] and o['item']==x['item']
                result['unique_witness_orders']+=1
                result['witness_orders_from_'+origin]+=1
                for k in ('queue_entered','placement_submission','new_actor','net_growth'):
                    if k in x:result[k]+=1
                if 'new_actor' in x:
                    q=x['queue_entered'];n=x['new_actor']
                    assert o['tick']<q['tick']<=n['tick']<=x['follow_end'] and set(n['ids'])==set(n['visible_ids'])-set(s['ids'])
                alt=x.get('harvester_origin_check') or {}
                if alt.get('new_refinery_ids') or alt.get('refinery_placement_submissions'):
                    result['harvester_first_id_with_concurrent_refinery']+=1
                delivery=x.get('delivery_check',{})
                if delivery.get('queue_at_first_new_actor'):result['first_id_appeared_while_item_still_queued']+=1
                if 'first_queue_absence' in delivery:result['witness_orders_with_queue_exit_observed']+=1
                candidate=delivery.get('queue_exit_new_actor')
                if candidate:
                    assert delivery['last_queued']['tick']<delivery['first_queue_absence']<=candidate['tick']<=min(delivery['first_queue_absence']+25,x['follow_end'])
                    assert set(candidate['ids'])==set(candidate['visible_ids'])-set(candidate['seen_before'])
                    if x['item']=='harv':assert not candidate['new_refineries'] and not candidate['refinery_placements']
                    if x['item']=='proc':assert x['queue_entered']['tick']<=x['placement_submission']['tick']<=candidate['tick']
                    result['queue_exit_new_actor']+=1
        result['games']+=1
    for k in ('normalization_receipts','source_verified_effective_changes','effective_changed','effective_unchanged',
              'increased_item_targets','unique_witness_orders','queue_entered','placement_submission','new_actor','net_growth',
              'excluded_order_overlaps','source_verified_changes_with_same_tick_sample','prior_unobserved',
              'queue_exit_new_actor','harvester_first_id_with_concurrent_refinery','first_id_appeared_while_item_still_queued'):result.setdefault(k,0)
    return dict(**result,games_with_verified_changes=len(affected),seeds_with_verified_changes=len(seeds),unmatched=dict(unlinked),
            game_end_states=dict(collections.Counter(d['endpoint']['classification'] for d in rows)),
            source_verified_changes_by_end_state=dict(outcome_events))


def score(suite_dir):
    suite=effect.read(suite_dir/'registration.json');rows=[];missing=[]
    for case in suite['cases']:
        for arm in suite['arms']:
            name=f"{case['seed']}-{arm}";p=suite_dir/'program-effect-runs'/(name+'.json.gz')
            if p.exists():
                d=effect.packed(p);assert d['seed']==case['seed'] and d['arm']==arm
                rows.append(d)
            else:missing.append(name)
    model=suite.get('wire_model') or suite.get('model')
    normalize=lambda s:''.join(c for c in s.lower() if c.isalnum())
    for d in rows:
        for s in d['installed']:
            if s['verified']:assert normalize(s['wire_model'])==normalize(model)
    result=dict(suite=suite_dir.name,model=model,protocol_sha256=effect.hashfile(REG),
                corroboration_protocol_sha256=effect.hashfile(REG.with_name('program-effect-corroboration.json')),
                delivery_protocol_sha256=effect.hashfile(REG.with_name('program-effect-delivery.json')),
                assigned=len(rows)+len(missing),analyzed=len(rows),missing=missing,
                all=summarize(rows),before_unlock=summarize(rows,'before_unlock'),grace=summarize(rows,'grace'),
                active=summarize(rows,'active'),by_arm={arm:summarize([r for r in rows if r['arm']==arm]) for arm in suite['arms']})
    examples={}
    increases=[]
    for d in rows:
        sources={source['id']:source for source in d['installed']}
        receipts={receipt['index']:receipt for receipt in d['receipts']}
        for a in d['anchors']:
            source=sources[a['id']]
            receipt=receipts[a['event_index']]
            for x in a['items']:
                witness=x.get('witness',{})
                delivery=x.get('delivery_check',{}).get('queue_exit_new_actor',{})
                increases.append(dict(seed=d['seed'],arm=d['arm'],phase=a['stage'],event_index=a['event_index'],
                    request=a['id'],source_sha=a['source_sha'],task_version=source['task_version'],wake_reason=source['wake_reason'],
                    source_identity=receipt['identity'],revision_tick=a['tick'],item=x['item'],old=x['old'],new=x['new'],
                    first_same_item_submission_tick=x.get('first_item_submission',{}).get('tick'),
                    old_cap_satisfied_order_tick=witness.get('tick'),order_batch=witness.get('batch'),order_index=witness.get('index'),
                    native_stock_at_order=x.get('pre_order',{}).get('native_target_count'),
                    queue_entry_tick=x.get('queue_entered',{}).get('tick'),placement_tick=x.get('placement_submission',{}).get('tick'),
                    first_id_tick=x.get('new_actor',{}).get('tick'),first_ids=x.get('new_actor',{}).get('ids',[]),
                    queue_exit_actor_tick=delivery.get('tick'),queue_exit_actor_ids=delivery.get('ids',[]),
                    exclusive_order_cutoff=x['active_until_exclusive'],end_state=d['endpoint']['classification'],
                    case_file=f"program-effect-runs/{d['seed']}-{d['arm']}.json.gz"))
                if 'witness' not in x:continue
                tag='net_stock_growth' if 'net_growth' in x else 'queue_only' if 'queue_entered' in x else 'submission_only'
                examples.setdefault(tag,dict(seed=d['seed'],arm=d['arm'],phase=a['stage'],owner=a['id'],sha=a['source_sha'],
                            event_tick=a['tick'],legal_at_change=a.get('legal_at_change'),trace=x,endpoint=d['endpoint'],source_evidence=next(e for e in d['receipts'] if e['index']==a['event_index'])))
    result['first_examples_in_registered_order']=examples
    assert len(increases)==result['all']['increased_item_targets']
    assert sum(row['old_cap_satisfied_order_tick'] is not None for row in increases)==result['all']['unique_witness_orders']
    result['stock_target_increases_in_registered_order']=increases
    effect.save(suite_dir/'program-effect-results.json',result)
    print(suite_dir.name,len(rows),'games',result['all']['normalization_receipts'],'receipts',
          result['all']['source_verified_effective_changes'],'verified effective changes',result['all']['unique_witness_orders'],'witnesses')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('extract','score'))
    p.add_argument('--suite-dir',type=Path,default=effect.OUT)
    p.add_argument('--raw',type=Path)
    a=p.parse_args()
    if a.action=='extract':
        if a.raw is None:p.error('Offline extraction needs --raw pointing to the original native logs.')
        extract(a.suite_dir,a.raw)
    else:score(a.suite_dir)
