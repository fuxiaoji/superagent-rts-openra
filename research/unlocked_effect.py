"""Independent, read-only trace from an accepted V9 economy target to production and inventory."""
import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import statistics
import tempfile
import time
from datetime import datetime,timezone
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]
EXT=ROOT/'multi-model/model-extension'
OUT=EXT/'unlocked-gate'
SOURCE=EXT/'multiagent-audit'
DEFAULT_RAW=OUT/'runs'
WINDOW=1500


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def packed(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    body=json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
    output=gzip.compress(body,mtime=0) if path.suffix=='.gz' else json.dumps(data,indent=2,ensure_ascii=False).encode()+b'\n'
    stream=tempfile.NamedTemporaryFile(dir=path.parent,prefix=path.name+'.',suffix='.tmp',delete=False)
    tmp=Path(stream.name)
    try:
        with stream:stream.write(output)
        for attempt in range(8):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                if attempt==7:raise
                time.sleep(.025)
    finally:tmp.unlink(missing_ok=True)


def file_for(directory,name):
    p=directory/name
    return p if p.exists() else directory/(name+'.gz')


def lines(path):
    opener=gzip.open if path.suffix=='.gz' else open
    with opener(path,'rt',encoding='utf8') as f:
        yield from map(json.loads,f)


def hashfile(path):
    checksum=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(262144),b''):checksum.update(block)
    return checksum.hexdigest()


def stocks(plan):
    return {'proc':plan['refinery_target'],'harv':plan['harvester_target'],**plan['unit_targets']}


def label_end(report,horizon,end_view,roster):
    status=report['status'];terminal=report.get('terminal') or {}
    assert roster=='Launch.Bots=Multi1:rl-agent,Multi0:rush'
    win=terminal.get('winner')
    named={'Multi1':'win','Multi0':'lose'}.get(win)
    resolved=terminal.get('result') if terminal.get('result') in ('win','lose','draw') else named
    if named and terminal.get('result') in ('win','lose','draw'):assert named==terminal['result']
    terminal_native=status in ('terminal_observation','terminal_state')
    if terminal_native:
        classification='terminal_'+(resolved or 'unresolved')
        observed=bool(end_view and end_view['done'] and end_view['tick']==terminal.get('tick') and end_view['result']==resolved)
        if end_view and end_view['done'] and resolved:assert end_view['result']==resolved
    elif status=='registered_horizon':
        classification='horizon'
        observed=bool(end_view and horizon is not None and end_view['tick']>=horizon and not end_view['done'])
    else:
        classification='other:'+status
        observed=False
    tick=end_view.get('tick') if end_view else None
    asset=report.get('military_outcome',{}).get('assets_value') if tick is not None and report.get('last_observed_tick')==tick else None
    endpoint=terminal.get('tick') if terminal_native else (horizon if status=='registered_horizon' else None)
    return dict(classification=classification,observed=observed,known_match_result=bool(terminal_native and resolved),
                complete_for_process=bool((terminal_native and resolved) or observed),report_status=status,terminal=terminal,
                player_roster=roster,final_legal_tick=tick,endpoint_tick=endpoint,
                endpoint_minus_last_observation=(endpoint-tick if endpoint is not None and tick is not None else None),
                last_visible_assets=asset,final_assets=asset if observed else None)


def stock_view(v,item):
    ids=sorted(a['actor_id'] for a in v['buildings' if item=='proc' else 'units'] if a['type']==item)
    pending=collections.Counter(q['item'] for q in v['production'])
    live=len(ids);numerator=live+pending[item]
    if item=='proc':numerator=live
    if item=='harv':numerator=v['economy']['harvester_count']+pending['harv']+pending['proc']
    return dict(tick=v['tick'],ids=ids,resident_stock=live,native_target_count=numerator,
                queue=[dict(item=q['item'],type=q['queue_type'],progress=q['progress']) for q in v['production']],
                available=item in v['available_production'],harvesters=v['economy']['harvester_count'])


def load_events(directory):
    norm=collections.defaultdict(list);orders=[];results=[];requests=[];refreshes=[];unlock=None
    for e in lines(file_for(directory,'events.jsonl')):
        k=e['kind']
        if k=='unlocked_trial_start':
            assert unlock is None
            unlock=e['tick']
        elif k=='campaign_economy_normalized':
            norm[e['tick']].append((e['origin'],e['effective']))
        elif k=='control_state':
            run=e['controller'].get('python_runtime',{})
            if run.get('campaign_economy'):norm[e['tick']].append(('controller_sample',run['campaign_economy']['effective']))
        elif k=='model_result' and e['role']=='logistics':
            results.append(e)
        elif k=='model_request' and e['role']=='logistics':
            requests.append(dict(id=e['request_id'],dispatch=e['observation_tick'],task_version=e.get('task_version')))
        elif k=='revision_refresh_dispatched' and e['role']=='logistics':
            refreshes.append({k:v for k,v in e.items() if k not in ('kind','wall_s')})
        elif k=='submission':
            for i,c in enumerate(e['commands']):
                if c['action'] in (6,7,11) and c['item_type']:
                    orders.append(dict(tick=e['tick'],batch=e['submission_id'],index=i,item=c['item_type'],
                            action=c['action'],actor=c['actor_id'],target=[c['target_x'],c['target_y']],acceptance=e['engine_acceptance']))
    assert len({(o['batch'],o['index']) for o in orders})==len(orders)
    metadata={}
    providers=file_for(directory,'model-calls.jsonl')
    for record in (lines(providers) if providers.exists() else ()):
        if record['role']!='logistics':continue
        q=json.loads(record['request']['messages'][-1]['content'])
        reply=record.get('reply') or {}
        error=record.get('error')
        if error and not (error.startswith('HTTP ') and error[5:].isdigit()):
            status=record.get('service_error_code',record.get('service_status_code'))
            if status not in (None,0,'0'):error='provider_status_'+str(status)
            elif 'incomplete generation' in error:error='incomplete_generation'
            elif 'subscription allowance below registered guard' in error:error='subscription_allowance_guard'
            else:
                name=error.split(':',1)[0]
                error=name if name.isidentifier() else 'unclassified_request_failure'
        metadata[q['request_id']]=dict(version=q['based_on_strategy_version'],wake=q['wake_reason'],task_version=q['task_version'],
                                       receipt=reply.get('id'),wire_model=record['request']['model'],returned_model=reply.get('model'),
                                       service_error=error,finish_reason=((reply.get('choices') or [{}])[0]).get('finish_reason'))
    for q in requests:
        detail=metadata.get(q['id'],{})
        if q['task_version'] is not None and 'task_version' in detail:assert q['task_version']==detail['task_version']
        q.update(detail)
    return norm,orders,results,requests,refreshes,unlock


def find_rows(results,requests,threshold,historical,unlock,grace):
    anchors=[];ledger=[]
    by_id={q['id']:q for q in requests}
    for r in results:
        rid=r['request_id'];t=r['completion_tick'];a=r.get('gate_audit') or {}
        if historical is not None:
            if rid not in historical:continue
            before=historical[rid]['prior'];after=r['campaign_economy']['effective']
            assert after==historical[rid]['effective']
            eligible=True;stage='historical'
        else:
            if grace is not None and (unlock is None or t<unlock):stage='before_unlock'
            elif grace is not None and by_id.get(rid,{}).get('task_version')==1:stage='ordinary_first'
            elif t<threshold:stage='ordinary_grace'
            else:stage='active'
            eligible=bool(a and a.get('unlocked') and r['accepted'])
            before=a.get('resident_core');after=(r.get('campaign_economy') or {}).get('effective')
            if eligible:assert before and after==r['applied_plan']['logistics'] and after==a['proposed_core']
        changed=bool(eligible and before!=after)
        ledger.append(dict(id=rid,dispatch=r['observation_tick'],returned=t,accepted=r['accepted'],eligible=eligible,stage=stage,
                           gate_unlocked=a.get('unlocked'),blocked=a.get('block'),crossed=a.get('crossed'),changed=changed,
                           current_version=a.get('current'),old_version=a.get('old'),
                           rejection=(r.get('reason') if not r['accepted'] else None)))
        if changed:
            anchors.append(dict(id=rid,tick=t,before=before,after=after,items=[],stage=stage))
    return anchors,ledger


def link(directory,seed,arm,threshold,horizon,historical=None,grace=None,additional_anchors=None):
    norm,orders,results,requests,refreshes,unlock=load_events(directory)
    if grace is not None:threshold=unlock+grace if unlock is not None else math.inf
    anchors,ledger=find_rows(results,requests,threshold,historical,unlock,grace)
    if additional_anchors:anchors.extend(additional_anchors)
    report=read(directory/'report.json')
    roster=next(v for v in read(directory/'manifest.json')['engine_command'] if v.startswith('Launch.Bots='))
    trace_path=file_for(directory,'legal-observations.jsonl.gz')
    order_ticks={o['tick'] for o in orders if any(a['tick']<=o['tick']<=a['tick']+WINDOW for a in anchors)}
    scopes=[(a['tick'],a['tick']+2*WINDOW) for a in anchors]
    views={};final=None;first=None
    for obs in lines(trace_path):
        v=obs['view'];t=v['tick']
        if first is None:first=dict(tick=t,episode_id=obs['episode_id'])
        final=dict(tick=t,done=v['done'],result=v['result'])
        if t in order_ticks or any(lo<=t<=hi for lo,hi in scopes):
            views[t]=v
    claimed={}
    for anchor in anchors:
        begin=anchor['tick'];old,new=stocks(anchor['before']),stocks(anchor['after'])
        if anchor.get('runtime_event') and begin in views:
            v=views[begin]
            anchor['legal_at_change']=dict(tick=begin,episode_id=v['episode_id'],economy=v['economy'],
                    own_units=dict(collections.Counter(x['type'] for x in v['units'])),
                    own_buildings=dict(collections.Counter(x['type'] for x in v['buildings'])))
        next_admission=next((r['completion_tick'] for r in results if r['completion_tick']>begin and r['accepted']),None)
        for item in sorted(k for k in new if new[k]>old.get(k,0)):
            lo,hi=old.get(item,0),new[item]
            action=6 if item=='proc' else 7
            limit=min(begin+WINDOW,final['tick'])
            cut=next((t for t in sorted(norm) if t>=begin and stocks(norm[t][-1][1]).get(item,0)!=hi),None)
            source_end=anchor.get('source_end_exclusive')
            end=min(limit+1,cut if cut is not None else float('inf'),next_admission if next_admission is not None else float('inf'),
                    source_end if source_end is not None else float('inf'))
            target=dict(item=item,old=lo,new=hi,active_from=begin,active_until_exclusive=int(end),window_end=limit,
                        superseding_target_tick=cut,next_accepted_logistics_tick=next_admission,
                        activation=stock_view(views[begin],item) if begin in views else None)
            anchor['items'].append(target)
            candidates=[o for o in orders if o['action']==action and o['item']==item and begin<=o['tick']<end]
            target['item_submissions']=len(candidates)
            if candidates:target['first_item_submission']=candidates[0]
            rejection_counts=collections.Counter()
            for o in candidates:
                if sum(z['tick']==o['tick'] and z['item']==item and z['action']==action for z in orders)!=1:
                    rejection_counts['multiple_starts_same_tick']+=1;continue
                if o['tick'] not in views:
                    rejection_counts['no_same_tick_view']+=1;continue
                v=views[o['tick']];state=stock_view(v,item)
                queue='Building' if item=='proc' else 'Infantry' if item in ('e1','e3') else 'Vehicle'
                occupied=any(q['type'].lower()==queue.lower() for q in state['queue'])
                if not (state['available'] and not occupied and lo<=state['native_target_count']<hi):
                    reason=('old_target_still_unmet' if state['native_target_count']<lo else
                            'new_target_already_met' if state['native_target_count']>=hi else
                            'item_not_available' if not state['available'] else 'queue_occupied')
                    rejection_counts[reason]+=1;continue
                order_key=(o['batch'],o['index'])
                if order_key in claimed:
                    target.setdefault('overlap_excluded',[]).append(dict(batch=o['batch'],index=o['index'],owner=claimed[order_key]))
                    rejection_counts['already_credited_order']+=1;continue
                claimed[order_key]='resident_program' if anchor.get('runtime_event') else 'admitted_plan'
                target.update(witness=o,pre_order=state)
                competing=next((z['tick'] for z in orders if z['item']==item and z['action']==action and
                         (z['tick']>o['tick'] or (z['batch']==o['batch'] and z['index']>o['index']))),None)
                follow_end=min(o['tick']+WINDOW,final['tick'],competing-1 if competing is not None else float('inf'))
                target.update(follow_end=int(follow_end),next_competing_submission=competing)
                for t in sorted(views):
                    if not o['tick']<t<=follow_end:continue
                    after=stock_view(views[t],item)
                    q=next((q for q in after['queue'] if q['item']==item),None)
                    if q and 'queue_entered' not in target:target['queue_entered']=dict(tick=t,**q)
                    added=sorted(set(after['ids'])-set(state['ids']))
                    if 'queue_entered' in target and added and 'new_actor' not in target:
                        target['new_actor']=dict(tick=t,ids=added,visible_ids=after['ids'],stock=after['resident_stock'],baseline=state['resident_stock'])
                    if 'queue_entered' in target and added and after['resident_stock']>state['resident_stock'] and 'net_growth' not in target:
                        target['net_growth']=dict(tick=t,ids=added,visible_ids=after['ids'],stock=after['resident_stock'],baseline=state['resident_stock'])
                if item=='proc':
                    placement=next((z for z in orders if z['action']==11 and z['item']==item and o['tick']<z['tick']<=follow_end),None)
                    if placement:target['placement_submission']=placement
                if item=='harv' and 'new_actor' in target:
                    incumbent={b['actor_id'] for b in v['buildings'] if b['type']=='proc'}
                    cutoff=target['new_actor']['tick']
                    new_refineries={b['actor_id'] for t,view in views.items() if o['tick']<t<=cutoff
                                    for b in view['buildings'] if b['type']=='proc'}-incumbent
                    target['harvester_origin_check']=dict(new_refinery_ids=sorted(new_refineries),
                        refinery_placement_submissions=[z['tick'] for z in orders
                        if z['action']==11 and z['item']=='proc' and o['tick']<=z['tick']<=cutoff])
                break
            if 'witness' not in target:
                target['no_witness']=dict(rejection_counts) or {
                    'target_overwritten_at_admission' if end<=begin else 'no_matching_start_in_active_window':1}
    def active(row):
        return row['stage'] in ('active','historical')
    runtime_anchors=[a for a in anchors if a.get('runtime_event')]
    anchors=[a for a in anchors if not a.get('runtime_event')]
    return dict(schema='native-economic-evidence-v2',seed=seed,arm=arm,first=first,unlock_tick=unlock,unlock_marker_expected=grace is not None,
                activation_tick=threshold if math.isfinite(threshold) else None,
                endpoint=label_end(report,horizon,final,roster),anchors=[a for a in anchors if active(a)],
                ordinary_anchors=[a for a in anchors if not active(a)],runtime_anchors=runtime_anchors,all_logistics_results=ledger,
                ledger=[r for r in ledger if active(r)],total_logistics_requests=len(requests),total_logistics_results=len(results),
                requests=requests,refresh_dispatches=refreshes,
                awaiting_result=[q for q in requests if q['id'] not in {r['request_id'] for r in results}],
                source_checksums={s:(hashfile(file_for(directory,s)) if file_for(directory,s).exists() else None)
                                  for s in ('events.jsonl','legal-observations.jsonl.gz','report.json','manifest.json','model-calls.jsonl')})


def historical_extract():
    source=packed(SOURCE/'midgame-crossings.json.gz');runs=[]
    population={'games':len(source),'seed_count':len({g['seed'] for g in source}),
                'strict_crossings':sum(len(g['rows']) for g in source),'unlocked_crossings':0,'accepted_unlocked_logistics':[]}
    for g in source:
        for r in g['rows']:
            if r['dispatch_unlocked']:
                population['unlocked_crossings']+=1
                if r['role']=='logistics' and r['accepted']:
                    population['accepted_unlocked_logistics'].append([g['seed'],g['arm'],r['request'],
                        bool((r.get('accepted_macro_normalization') or {}).get('delta'))])
        eligible={r['request']:r['accepted_macro_normalization'] for r in g['rows'] if r['dispatch_unlocked'] and
                  r['accepted'] and (r.get('accepted_macro_normalization') or {}).get('delta')}
        if eligible:
            path=ROOT/'multi-model/wake-full'/f"{g['seed']}-{g['arm']}"
            runs.append(link(path,g['seed'],g['arm'],0,None,eligible))
    assert sum(len(r['anchors']) for r in runs)==len(read(SOURCE/'midgame-source-examples.json'))
    population['original_census_sha256']=hashfile(SOURCE/'midgame-crossings.json.gz')
    save(OUT/'decision-effect-history.json.gz',dict(population=population,runs=runs))


def audit(rows):
    anchors=[a for r in rows for a in r['anchors']]
    items=[x for a in anchors for x in a['items']]
    stages=('first_item_submission','witness','queue_entered','placement_submission','new_actor','net_growth')
    signatures=set()
    for r in rows:
        for a in r['anchors']:
            assert a['before']!=a['after']
            for x in a['items']:
                assert stocks(a['before']).get(x['item'],0)==x['old']<x['new']==stocks(a['after'])[x['item']]
                if 'witness' not in x:continue
                o=x['witness'];s=x['pre_order']
                assert x['active_from']<=s['tick']==o['tick']<x['active_until_exclusive']
                assert x['old']<=s['native_target_count']<x['new'] and s['available']
                item=x['item'];held=collections.Counter(q['item'] for q in s['queue'])
                expected_queue='building' if item=='proc' else 'infantry' if item in ('e1','e3') else 'vehicle'
                assert all(q['type'].lower()!=expected_queue for q in s['queue'])
                assert s['resident_stock']==len(set(s['ids']))
                expected=(len(s['ids']) if item=='proc' else s['harvesters']+held['proc']+held['harv'] if item=='harv' else len(s['ids'])+held[item])
                assert expected==s['native_target_count']
                assert o['item']==x['item'] and o['action']==(6 if x['item']=='proc' else 7)
                key=(r['seed'],r['arm'],o['batch'],o['index'])
                assert key not in signatures
                signatures.add(key)
                if 'queue_entered' in x:
                    assert o['tick']<x['queue_entered']['tick']<=x['follow_end']
                    assert x['queue_entered']['item']==item and x['queue_entered']['type'].lower()==expected_queue
                for k in ('new_actor','net_growth'):
                    if k in x:
                        n=x[k];assert n['tick']>=x['queue_entered']['tick'] and n['tick']<=x['follow_end']
                        assert n['ids'] and set(n['ids']).isdisjoint(s['ids'])
                        if 'visible_ids' in n:
                            assert len(set(n['visible_ids']))==n['stock'] and set(n['ids'])==set(n['visible_ids'])-set(s['ids'])
                        if k=='net_growth':assert n['stock']>s['resident_stock']
    requests=[q for r in rows for q in r['requests']]
    receipt_ids=[q['receipt'] for q in requests if q.get('receipt')]
    all_results=[x for r in rows for x in r['all_logistics_results']]
    ordinary=[x for r in rows for x in r['ordinary_anchors']]
    return dict(runs=len(rows),seeds=len({r['seed'] for r in rows}),end_states=dict(collections.Counter(r['endpoint']['classification'] for r in rows)),
                original_logistics_requests=len(requests),logistics_with_provider_id=len(receipt_ids),
                distinct_logistics_receipts=len(set(receipt_ids)),
                no_provider_attempt_record=sum('wire_model' not in q for q in requests),
                logistics_service_errors=dict(collections.Counter(q['service_error'] for q in requests if q.get('service_error'))),
                wire_model_counts=dict(collections.Counter(q['wire_model'] for q in requests if q.get('wire_model'))),
                returned_model_counts=dict(collections.Counter(q['returned_model'] for q in requests if q.get('returned_model'))),
                exact_physical_endpoints=sum(r['endpoint']['observed'] for r in rows),
                known_terminal_results=sum(r['endpoint']['known_match_result'] for r in rows),
                complete_for_process=sum(r['endpoint']['complete_for_process'] for r in rows),
                zero_request_runs=sum(r['total_logistics_requests']==0 for r in rows),
                no_recorded_unlock=sum(r['unlock_tick'] is None for r in rows if r['unlock_marker_expected']),
                runs_with_unlock_instrumentation=sum(r['unlock_marker_expected'] for r in rows),
                ordinary_changed_plans=sum(len(r['ordinary_anchors']) for r in rows),
                ordinary_plans_with_order=sum(any('witness' in x for x in a['items']) for a in ordinary),
                ordinary_plans_with_net_growth=sum(any('net_growth' in x for x in a['items']) for a in ordinary),
                stages=dict(collections.Counter(x['stage'] for x in all_results)),
                accepted_unlocked_by_stage=dict(collections.Counter(x['stage'] for x in all_results if x['eligible'])),
                retained_logistics_results=sum(len(r['ledger']) for r in rows),
                accepted_unlocked=sum(e['eligible'] for r in rows for e in r['ledger']),
                effective_changes=len(anchors),increased_item_targets=len(items),
                eligible_anchors_with_increase=sum(bool(a['items']) for a in anchors),
                item_counts={k:sum(k in x for x in items) for k in stages},
                anchor_counts={k:sum(any(k in x for x in a['items']) for a in anchors) for k in stages})


def history_score():
    data=packed(OUT/'decision-effect-history.json.gz');rows=data['runs'];p=data['population']
    listed={(s,a,i) for s,a,i,changed in p['accepted_unlocked_logistics'] if changed}
    assert listed=={(r['seed'],r['arm'],x['id']) for r in rows for x in r['anchors']}
    result=audit(rows)
    result['original_census']=dict(games=p['games'],seeds=p['seed_count'],strict_crossings=p['strict_crossings'],
            unlocked_crossings=p['unlocked_crossings'],accepted_unlocked_logistics=len(p['accepted_unlocked_logistics']),
            changed_with_before_after_receipt=len(listed))
    save(OUT/'decision-effect-history-results.json',result)
    print(json.dumps(result,indent=2))


def previous_extract():
    legacy=EXT/'online-gate-recovery'
    reg=read(legacy/'registration.json')
    rows=[]
    for c in reg['cases']:
        for arm in reg['arms']:
            data=link(legacy/'runs'/f"{c['seed']}-{arm}",c['seed'],arm,reg['start'],reg['end'])
            rows.append(data)
    save(OUT/'decision-effect-previous.json.gz',rows)


def previous_score():
    rows=packed(OUT/'decision-effect-previous.json.gz')
    result=dict(groups={},chains={})
    for arm in sorted({r['arm'] for r in rows}):
        subset=[r for r in rows if r['arm']==arm]
        group=audit(subset);events=[q for r in subset for q in recovery(r)]
        group['unlocked_logistics_denials']=len(events)
        group['denials_followed_by_first_request_accepted_with_witness']=sum(q['first_reply_witness'] for q in events)
        result['groups'][arm]=group
    for r in rows:
        result['chains'][f"{r['seed']}-{r['arm']}"]=recovery(r)
    save(OUT/'decision-effect-previous-results.json',result)
    print(json.dumps(result['groups'],indent=2))


def register(suite_dir=OUT):
    target=suite_dir/'decision-effect-registration.json'
    if target.exists():return
    if suite_dir.resolve()!=OUT.resolve():
        original=OUT/'decision-effect-registration.json'
        base=read(original)
        save(target,dict(base,utc=datetime.now(timezone.utc).isoformat(),parent_protocol_sha256=hashfile(original),
                        scope='Independent MiniMax mature-start cohort. All registered measurements copied from the earlier GLM protocol. Never pool provider arms or seeds. Frozen before examining MiniMax outcomes. Preserve errors, incomplete/unsent jobs and changing availability.'))
        return
    save(target,dict(utc=datetime.now(timezone.utc).isoformat(),scope='Secondary descriptive mechanism audit frozen after the 5 historical checks and before scoring the fresh paired stock-asset starts.',
        selection='All assigned seed-arm combinations from the production registration, including terminal losses, endpoint time limits and unavailable/technical runs as distinct outcomes. From activation tick onward take each real logistics result with an audit at the native admission boundary. On accepted unlocked returns compare recorded resident versus actual normalized applied plan. Retain remaining results and gate failures with reason; no resampling, fresh calls or rejection substitution.',
        endpoint='Record all changes to effective plans. For field-level production attribution use only increases in refinery, harvester or named unit targets; reserve and decreased stocks have no positive order witness by this definition. Count each response once for the run-level primary descriptive mechanism count, regardless of number of targets, repeated orders or subsequent queue frames. A witness is the first matching native BUILD(6) or TRAIN(7) in an empty proper queue, available and old ceiling already met but new ceiling still outstanding in the same-tick legal observation. Count actual refineries for proc, native miners plus pending harv and proc for harv, and active units plus pending matching units otherwise. Require a unique start of the same item at its tick. A repeated submission alone, a target increase while both goals remain above stock, or a new pending response cannot count as a witness.',
        windows='Per admitted target, include the return tick and the next 1500 ticks, stopping before the first different final recorded effective item target, next accepted logistics decision, or after the last legal observation. Same-tick program overrides cancel that field. Independently follow the first qualifying order up to 1500 ticks, censored before the next competing start of that item or at last observation; this second window can outlast the plan. Record first matching queue, first placement submission for proc, first fresh actor ID following the queue, and first fresh ID with net stock above the pre-order level. A queue is observed state, IDs and stock are physical observations, and neither carries an originating request ID. An actor can have other causes, including a refinery-granted worker. Actual engine per-order acceptance remains unknown.',
        review='For each post-activation blocked unlocked logistics return, find the first later admitted same-role request whose inbox is at least the rejection-time version, allowing same tick. Indicate acceptance, changed effective targets and witnessed production for that exact reply; also record first accepted fresh reply and latency. Raw recovery totals are opportunity counts and may share the later accepted return. Never count one order twice in the distinct plan/paired policy counts.',
        comparison='Independent paired unit is the assigned seed. Report run and complete-pair denominators, signed Refresh-minus-Wait counts of accepted target-changing decisions and of distinct target-changing decisions with witnessed eligible production, plus exact two-sided sign summaries. These are secondary treatment-policy comparisons. Gate failures, censored trajectories and unresolved physical endpoints remain explicit. Report terminal win/loss/draw versus registered horizon and observed final assets separately, with no missing=zero rule. The five historical prevalidation cases are the complete earlier reported subset with verified nonempty effective deltas from 56 accepted unlocked crossed logistics returns; keep historical and prospective denominators separate.'))


def study_extract(raw_root,suite_dir):
    suite=read(suite_dir/'registration.json')
    assert (suite_dir/'decision-effect-registration.json').exists()
    grace=suite.get('grace')
    end=suite.get('end',suite.get('horizon'))
    if type(grace) is not int or type(end) is not int:raise ValueError('Expected registered grace and horizon ticks.')
    status={}
    for case in suite['cases']:
        for arm in suite['arms']:
            name=f"{case['seed']}-{arm}"
            dest=suite_dir/'decision-effect-runs'/(name+'.json.gz')
            if dest.exists():
                existing=packed(dest)
                full_ids=all('visible_ids' in x['new_actor'] for a in existing.get('anchors',[])+existing.get('ordinary_anchors',[])
                             for x in a['items'] if 'new_actor' in x)
                errors_named=all(q.get('service_error')!='provider_error_code_unreported' for q in existing.get('requests',[]))
                if (existing.get('schema')=='native-economic-evidence-v2' and full_ids and errors_named) or 'technical_report' in existing:
                    status[name]='compact_record_ready';continue
            directory=raw_root/name
            if not directory.is_dir():directory=raw_root/'runs'/name
            if not directory.is_dir():status[name]='not_started';continue
            if not (directory/'report.json').exists():status[name]='started_no_final_report';continue
            report=read(directory/'report.json')
            if report['status'] in ('running','starting','launching'):status[name]='started_no_final_report';continue
            if not all(file_for(directory,f).exists() for f in ('events.jsonl','legal-observations.jsonl.gz','manifest.json')):
                if report['status'] in ('failed','infrastructure_interruption','technical_failure'):
                    save(dest,dict(seed=case['seed'],arm=arm,technical_report=report['status'],
                        source_checksums={'report.json':hashfile(directory/'report.json')},
                        missing_files=[f for f in ('events.jsonl','legal-observations.jsonl.gz','manifest.json') if not file_for(directory,f).exists()]))
                    status[name]='compact_record_ready'
                else:status[name]='report_but_required_trace_missing'
                continue
            data=link(directory,case['seed'],arm,0,end,grace=grace)
            expected=suite.get('wire_model') or suite.get('model')
            normalize=lambda x:''.join(c for c in x.lower() if c.isalnum())
            if expected:
                for q in data['requests']:
                    if q.get('wire_model'):assert normalize(q['wire_model'])==normalize(expected),(name,expected,q['wire_model'])
            save(dest,data)
            status[name]='compact_record_ready'
            print(name,len(data['anchors']),data['endpoint']['classification'],flush=True)
    status_file=suite_dir/'decision-effect-status.json'
    if not status_file.exists() or read(status_file)!=status:save(status_file,status)


def recovery(r):
    denials=[e for e in r['ledger'] if e['blocked'] and e['gate_unlocked']]
    responses={e['id']:e for e in r['ledger']}
    changes={a['id']:a for a in r['anchors']}
    output=[]
    for e in denials:
        candidates=[q for q in r['requests'] if q['dispatch']>=e['returned'] and q.get('version',-1)>=e['current_version'] and q['id']!=e['id']]
        q=candidates[0] if candidates else None
        first_accepted=next((responses[q['id']] for q in candidates if responses.get(q['id'],{}).get('accepted')),None)
        response=responses.get(q['id']) if q else None
        change=changes.get(q['id']) if q else None
        output.append(dict(denial=e['id'],tick=e['returned'],first_request=q['id'] if q else None,
               first_dispatch_lag=q['dispatch']-e['returned'] if q else None,
               first_reply_accepted=response['accepted'] if response else None,
               first_reply_effective_change=bool(change),first_reply_witness=bool(change and any('witness' in x for x in change['items'])),
               first_accepted=first_accepted['id'] if first_accepted else None,
               first_accepted_lag=first_accepted['returned']-e['returned'] if first_accepted else None))
    return output


def signs(ds):
    pos=sum(d>0 for d in ds);neg=sum(d<0 for d in ds);n=pos+neg
    return dict(n=len(ds),positive=pos,negative=neg,tie=len(ds)-n,mean=statistics.mean(ds) if ds else None,
                exact_two_sided_p=min(1,2*sum(math.comb(n,k) for k in range(min(pos,neg)+1))/2**n) if ds else None)


def decision_funnel(rows):
    totals=collections.Counter()
    stages={k:collections.Counter() for k in ('before_unlock','ordinary_first','ordinary_grace','active')}
    for game in rows:
        requests={q['id']:q for q in game['requests']}
        outcomes={e['id']:e for e in game['all_logistics_results']}
        assert len(requests)==game['total_logistics_requests'] and len(outcomes)==game['total_logistics_results']
        assert set(outcomes)<=set(requests)
        assert set(requests)-set(outcomes)=={q['id'] for q in game['awaiting_result']}
        totals['dispatched']+=len(requests)
        totals['native_results']+=len(outcomes)
        totals['still_awaiting_at_end']+=len(requests)-len(outcomes)
        for q in requests.values():
            category=('no_provider_attempt_record' if 'wire_model' not in q else
                      'provider_error' if q.get('service_error') else
                      'provider_receipt' if q.get('receipt') else 'attempt_without_id_or_error')
            totals[category]+=1
        for e in outcomes.values():
            counts=stages[e['stage']]
            counts['returned']+=1
            counts['accepted' if e['accepted'] else 'rejected']+=1
            counts['accepted_with_unlocked_economy']+=int(e['eligible'])
            counts['effective_plan_changed']+=int(e['changed'])
    for k in ('dispatched','native_results','still_awaiting_at_end','no_provider_attempt_record','provider_error',
              'provider_receipt','attempt_without_id_or_error'):totals.setdefault(k,0)
    assert totals['dispatched']==totals['native_results']+totals['still_awaiting_at_end']
    assert totals['dispatched']==sum(totals[k] for k in ('no_provider_attempt_record','provider_error','provider_receipt','attempt_without_id_or_error'))
    for counts in stages.values():
        for k in ('returned','accepted','rejected','accepted_with_unlocked_economy','effective_plan_changed'):counts.setdefault(k,0)
        assert counts['accepted']+counts['rejected']==counts['returned']
        assert counts['effective_plan_changed']<=counts['accepted_with_unlocked_economy']<=counts['accepted']
    assert totals['native_results']==sum(v['returned'] for v in stages.values())
    return dict(requests=dict(totals),native_decisions={stage:dict(counts) for stage,counts in stages.items()})


def score(suite_dir):
    suite=read(suite_dir/'registration.json')
    assert (suite_dir/'decision-effect-registration.json').exists()
    rows=[];missing=[];technical={};keys={};chains={}
    for case in suite['cases']:
        for arm in suite['arms']:
            name=f"{case['seed']}-{arm}"
            path=suite_dir/'decision-effect-runs'/(name+'.json.gz')
            if not path.exists():missing.append(name);continue
            r=packed(path);assert (r['seed'],r['arm'])==(case['seed'],arm)
            if 'technical_report' in r:
                technical[name]=r['technical_report'];continue
            rows.append(r);keys[r['seed'],arm]=r;chains[name]=recovery(r)
    def complete(r):
        return bool(r and r['endpoint']['complete_for_process'])
    arms=suite['arms']
    wait=next(a for a in arms if 'wait' in a.lower())
    refresh=next(a for a in arms if 'refresh' in a.lower())
    def decisions(r):
        return (len(r['anchors']),sum(any('witness' in x for x in a['items']) for a in r['anchors']))
    ds=[[],[]]
    for case in suite['cases']:
        a,b=(keys.get((case['seed'],k)) for k in (refresh,wait))
        if complete(a) and complete(b):
            for i,(va,vb) in enumerate(zip(decisions(a),decisions(b))):ds[i].append(va-vb)
    examples={}
    for r in rows:
        for a in r['anchors']:
            for x in a['items']:
                if 'witness' not in x:continue
                outcome=r['endpoint']['classification']
                stage='net_growth' if 'net_growth' in x else 'queued_only' if 'queue_entered' in x else 'submitted_only'
                examples.setdefault(outcome+'/'+stage,dict(seed=r['seed'],arm=r['arm'],id=a['id'],tick=a['tick'],trace=x))
    state_file=suite_dir/'decision-effect-status.json'
    state=read(state_file) if state_file.exists() else {}
    result=dict(model=suite.get('wire_model') or suite.get('model'),suite=suite_dir.name,
                study_registration_sha256=hashfile(suite_dir/'registration.json'),
                effect_registration_sha256=hashfile(suite_dir/'decision-effect-registration.json'),
                assigned=len(suite['cases'])*len(arms),available=len(rows),missing=missing,technical_without_trace=technical,
                missing_status=dict(collections.Counter(state.get(name,'unverified') for name in missing)),
                request_denominators_by_arm={a:decision_funnel([r for r in rows if r['arm']==a]) for a in arms},
                groups={a:audit([r for r in rows if r['arm']==a]) for a in arms},
                by_endpoint={a:audit([r for r in rows if r['endpoint']['classification']==a]) for a in sorted({r['endpoint']['classification'] for r in rows})},
                examples=examples,
                paired_refresh_minus_wait=dict(changed_plans=signs(ds[0]),plans_with_witness=signs(ds[1])),
                recovery=chains)
    save(suite_dir/'decision-effect-results.json',result)
    print(json.dumps({k:v for k,v in result.items() if k in ('assigned','available','paired_refresh_minus_wait')},indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=('register','historical_extract','history_score','previous_extract','previous_score','study_extract','score'))
    p.add_argument('--raw',type=Path,default=Path(os.environ.get('UNLOCKED_GATE_RAW',str(DEFAULT_RAW))))
    p.add_argument('--suite-dir',type=Path,default=OUT)
    args=p.parse_args()
    if args.command=='register':register(args.suite_dir)
    elif args.command=='study_extract':study_extract(args.raw,args.suite_dir)
    elif args.command=='score':score(args.suite_dir)
    else:globals()[args.command]()
