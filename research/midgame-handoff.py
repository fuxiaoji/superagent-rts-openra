"""Census of real strategy crossings, observed V9 unlock, next review, and role-attributed evidence."""
import argparse
import collections
import csv
import gzip
import hashlib
import json
import statistics
from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]/'multi-model'
OUT=ROOT/'model-extension/multiagent-audit'
DATA=OUT/'midgame-crossings.json.gz'
ARMS=('periodic','event','program')


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def digest(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def lines(path):
    with path.open(encoding='utf8') as f:
        yield from map(json.loads,f)


def save(path,obj):
    path.write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n',encoding='utf8')


def short_plan_diff(before,after):
    def flat(p):
        return {**{k:v for k,v in p.items() if k!='unit_targets'},
                **{'unit_targets.'+k:v for k,v in p['unit_targets'].items()}}
    a,b=flat(before),flat(after)
    return {k:[a.get(k),b.get(k)] for k in sorted(a.keys()|b.keys()) if a.get(k)!=b.get(k)}


def collect(directory,archived):
    calls={}
    for record in lines(directory/'model-calls.jsonl'):
        request=json.loads(record['request']['messages'][-1]['content'])
        state=request['state'];role=request['role'];rid=request['request_id']
        field='logistics_directive' if role=='logistics' else 'tactical_directive'
        unlocked=state['v9_campaign_unlock']['unlocked']
        assert unlocked != state['campaign_economy']['boundary']['locked']
        calls[rid]=dict(id=rid,role=role,tick=request['observation_tick'],time=request['created_wall_s'],
                version=request['based_on_strategy_version'],unlocked=unlocked,wake=request['wake_reason'],
                receipt=(record.get('reply') or {}).get('id'),objective=state['strategy']['objective'],
                directive_hash=digest(state['strategy'].get(field,'')),episode=request['episode_id'])
    results={};dispatches={};gates=[(0,0,False,'native_initial')]
    wall={};normal=collections.defaultdict(list);effective=None
    for e in lines(directory/'events.jsonl'):
        kind=e['kind'];tick=e.get('tick',e.get('completion_tick',e.get('observation_tick')))
        if tick is not None and 'wall_s' in e:
            wall.setdefault(tick,e['wall_s'])
        if kind=='model_request':
            rid=e['request_id'];q=calls[rid]
            assert (q['tick'],q['time'])==(e['observation_tick'],e['wall_s'])
            dispatches[rid]=e
            gates.append((q['tick'],2,q['unlocked'],rid))
        elif kind=='model_result':
            rid=e['request_id'];results[rid]=e
            campaign=e.get('campaign_economy')
            if campaign and e['role']=='logistics' and e['accepted']:
                assert campaign['origin']=='accepted_model_plan'
                unlocked='permission' not in campaign
                assert unlocked or campaign['permission']=='staged_until_fix_dome_and_launch_force'
                gates.append((e['completion_tick'],0,unlocked,rid))
        elif kind=='control_state':
            run=e['controller']['python_runtime']
            gates.append((tick,2,run['v9_campaign_unlock']['unlocked'],'control'))
            effective=run['campaign_economy']['effective']
        elif kind=='campaign_economy_normalized':
            if e['origin']=='campaign_unlock':
                gates.append((tick,1,True,'native_unlock'))
            if e['origin']=='accepted_model_plan':
                normal[tick].append(dict(tick=tick,prior=effective,effective=e['effective'],
                        requested=e['requested'],delta=short_plan_diff(effective,e['effective']) if effective else None))
            effective=e['effective']
    assert set(calls)==set(dispatches)
    sequence=sorted(gates,key=lambda x:(x[0],x[1],x[2]))
    off=max(x[:2] for x in sequence if not x[2])
    on=min((x[:2] for x in sequence if x[2]),default=None)
    assert on is None or off<on,(directory.name,off,on)
    def gate_bound(t):
        query=(t,0)
        if on is not None and query>=on:return 'unlocked'
        if query<=off:return 'locked'
        return 'unresolved'
    strategy=sorted((e for e in results.values() if e['accepted'] and e['role']=='strategy'),key=lambda e:e['completion_tick'])
    ordered=sorted(calls.values(),key=lambda x:(x['tick'],x['id']))
    rows=[]
    for q in ordered:
        rid=q['id'];role=q['role'];ans=results.get(rid)
        if role=='strategy' or not ans:continue
        t=ans['completion_tick'];updates=[(i+1,e) for i,e in enumerate(strategy) if q['tick']<e['completion_tick']<t]
        if not updates:continue
        v,last=updates[-1];u=last.get('applied_plan',{}).get('strategy') or {}
        key='logistics_directive' if role=='logistics' else 'tactical_directive'
        next_call=next((x for x in ordered if x['role']==role and x['id']!=rid and x['tick']>=t),None)
        review=None
        if next_call:
            follow=results.get(next_call['id'])
            assert next_call['version']>=v
            review=dict(id=next_call['id'],tick=next_call['tick'],time=next_call['time'],version=next_call['version'],
                        wake=next_call['wake'],receipt=next_call['receipt'],completion=follow.get('completion_tick') if follow else None,
                        completion_time=follow.get('wall_s') if follow else None,accepted=follow.get('accepted') if follow else None)
        row=dict(request=rid,role=role,receipt=q['receipt'],dispatch=q['tick'],dispatch_time=q['time'],old_version=q['version'],
                 dispatch_unlocked=q['unlocked'],returned=t,return_time=ans['wall_s'],return_gate=gate_bound(t),
                 accepted=ans['accepted'],rejection=ans['reason'] if not ans['accepted'] else None,
                 strategy_request=last['request_id'],strategy_receipt=calls[last['request_id']]['receipt'],strategy_tick=last['completion_tick'],
                 latest_version=v,old_objective=q['objective'],new_objective=u.get('objective'),
                 old_directive=q['directive_hash'],new_directive=digest(u[key]) if isinstance(u.get(key),str) else None,
                 next_review=review)
        assert row['receipt'] and (not q['unlocked'] or row['return_gate']=='unlocked')
        if ans['accepted']:
            audit=archived[rid];assert audit['accepted']==t and audit['received']==q['receipt']
            install=audit.get('install')
            if install:
                assert install['source']==install['final_source']
                row['install']=dict(sha=install['source'],tick=t,end=install['end_tick_exclusive'])
                sample=audit.get('sampled_evaluation')
                if sample and (install['end_tick_exclusive'] is None or sample['tick']<install['end_tick_exclusive']):
                    assert sample['request_id']==rid and sample['sha']==install['source'] and sample['calls']>sample['failures']
                    row['sampled_output']=dict(tick=sample['tick'],time=wall[sample['tick']],sha=sample['sha'],
                                               calls=sample['calls'],failures=sample['failures'])
                for kind,receipt in audit.get('first_receipts',{}).items():
                    assert receipt['sha']==install['source'] or (kind=='campaign_economy_normalized' and role=='logistics')
                    row.setdefault('program_events',{})[kind]=dict(**receipt,time=wall[receipt['tick']])
                match=audit.get('first_matched_order')
                if match:
                    command=match['submission']
                    assert match['sampled_sha']==install['source'] and match['program_in_sample']==rid
                    assert match['child_tick']==command['tick'] and match['child_actor_id']==command['actor_id']
                    assert match['child_target']==[command['target_x'],command['target_y']]
                    assert match['activation']['sha']==install['source'] and command['actor_id'] in match['activation']['units']
                    assert command['engine_acceptance']=='unknown'
                    follow=match['position_followup'];samples=follow['samples']
                    moved=bool(samples and samples[0][0]==command['tick'] and any(s[2:]!=samples[0][2:] for s in samples[1:]))
                    row['matched_order']=dict(tick=command['tick'],time=wall[command['tick']],task=match['task'],
                            activated=match['activation']['tick'],actor=command['actor_id'],target=match['child_target'],
                            action=command['action'],batch=command['batch'],engine_acceptance=command['engine_acceptance'],
                            activation_sha=match['activation']['sha'],sample_sha=match['sampled_sha'],moved=moved,followup=follow)
            if audit.get('unchanged_source'):row['unchanged_source']=audit['unchanged_source']
            if role=='logistics' and len(normal[t])==1:
                record=normal[t][0];campaign=ans.get('campaign_economy') or {}
                if record['effective']==campaign.get('effective') and record['requested']==campaign.get('requested'):
                    row['accepted_macro_normalization']=record
        rows.append(row)
    return dict(episode=ordered[0]['episode'],last_false=off,first_true=on,
            downstream_counts=dict(collections.Counter(('unlocked' if q['unlocked'] else 'locked')+'_'+q['role']
                  for q in calls.values() if q['role']!='strategy')),rows=rows)


def extract():
    historic=read(OUT/'natural-commands.json')
    by_game={(g['seed'],g['arm']):{r['request']:r for r in g['rows']} for g in historic}
    games=[]
    for seed in range(880301,880325):
        for arm in ARMS:
            g=collect(ROOT/'wake-full'/f'{seed}-{arm}',by_game[seed,arm])
            games.append(dict(seed=seed,arm=arm,**g))
    DATA.write_bytes(gzip.compress(json.dumps(games,separators=(',',':')).encode(),mtime=0))
    source_examples()


def source_examples():
    """Package exact strategy wording for every unlocked effective macro change."""
    examples=[]
    for game in json.loads(gzip.decompress(DATA.read_bytes())):
        directory=ROOT/'wake-full'/f"{game['seed']}-{game['arm']}"
        for row in game['rows']:
            if not row['dispatch_unlocked'] or not (row.get('accepted_macro_normalization') or {}).get('delta'):
                continue
            rid=row['request'];sid=row['strategy_request']
            request=read(directory/(rid+'-request.json'))['request']
            results={e['request_id']:e for e in lines(directory/'events.jsonl') if e['kind']=='model_result' and e['request_id'] in (rid,sid)}
            sender=results[sid]['applied_plan']['strategy'];receiver=results[rid]
            old=request['state']['strategy']['logistics_directive'];new=sender['logistics_directive']
            assert digest(old)==row['old_directive'] and digest(new)==row['new_directive']
            examples.append(dict(seed=game['seed'],arm=game['arm'],request=rid,sender_update=sid,old=old,new=new,
                    actual_receiver_reason=receiver['reason'],prior_effective=row['accepted_macro_normalization']['prior'],
                    accepted_effective=receiver['campaign_economy']['effective']))
    save(OUT/'midgame-source-examples.json',examples)


def stats(rows):
    def elapsed(get):
        values=[f for r in rows if (f:=get(r)) is not None]
        return dict(n=len(values),median=round(statistics.median(values),3) if values else None,
                    min=round(min(values),3) if values else None,max=round(max(values),3) if values else None)
    def elapsed_to(r,event):
        return r[event]['time']-r['return_time'] if r.get(event) else None
    def before(r,event):
        return bool(r.get(event) and r.get('next_review') and r[event]['tick']<r['next_review']['tick'])
    return dict(requests=len(rows),games=len({(r['seed'],r['arm']) for r in rows}),seeds=len({r['seed'] for r in rows}),
        accepted=sum(r['accepted'] for r in rows),objective_changes=sum(r['old_objective']!=r['new_objective'] for r in rows if r['new_objective']),
        comparable_objectives=sum(bool(r['new_objective']) for r in rows),
        directive_changes=sum(r['new_directive'] is not None and r['old_directive']!=r['new_directive'] for r in rows),
        reject_reasons=dict(collections.Counter(r['rejection'] for r in rows if not r['accepted'])),
        next_review_s=elapsed(lambda r:elapsed_to(r,'next_review')),
        next_receipted=sum(bool((r['next_review'] or {}).get('receipt')) for r in rows),
        next_accepted=sum((r['next_review'] or {}).get('accepted') is True for r in rows),
        next_accepted_return_s=elapsed(lambda r:(r['next_review']['completion_time']-r['return_time']) if r.get('next_review') and r['next_review']['accepted'] else None),
        new_installs=sum('install' in r for r in rows),unchanged_sources=sum('unchanged_source' in r for r in rows),
        sampled_program_output_s=elapsed(lambda r:elapsed_to(r,'sampled_output')),
        output_before_next_review=sum(before(r,'sampled_output') for r in rows),
        matched_submission_s=elapsed(lambda r:elapsed_to(r,'matched_order')),
        submission_before_next_review=sum(before(r,'matched_order') for r in rows),
        later_cell_change=sum((r.get('matched_order') or {}).get('moved',False) for r in rows),
        accepted_macro_effective_change=sum(bool((r.get('accepted_macro_normalization') or {}).get('delta')) for r in rows))


def score():
    games=json.loads(gzip.decompress(DATA.read_bytes()))
    records=[dict(seed=g['seed'],arm=g['arm'],**r) for g in games for r in g['rows']]
    with (OUT/'version-crossings.csv').open(encoding='utf8',newline='') as f:
        canonical={(int(r['seed']),r['wake'],r['id'],int(r['dispatch_tick']),int(r['return_tick']),r['accepted']=='True') for r in csv.DictReader(f)}
    assert len(records)==len(canonical) and canonical=={(r['seed'],r['arm'],r['request'],r['dispatch'],r['returned'],r['accepted']) for r in records}
    assert len(games)==72
    for r in records:
        assert r['dispatch']<r['strategy_tick']<r['returned'] and r['old_version']<r['latest_version']
        if r['next_review']:
            assert r['next_review']['tick']>=r['returned'] and r['next_review']['version']>=r['latest_version']
        if 'matched_order' in r:
            m=r['matched_order']
            assert r['install']['sha']==m['activation_sha']==m['sample_sha'] and r['returned']<m['activated']<=m['tick']
            assert m['engine_acceptance']=='unknown' and (r['install']['end'] is None or m['tick']<r['install']['end'])
        norm=r.get('accepted_macro_normalization')
        if norm and norm['prior'] is not None:assert norm['delta']==short_plan_diff(norm['prior'],norm['effective'])
    parts={}
    for stage,subset in [('all',records),('dispatch_locked',[r for r in records if not r['dispatch_unlocked']]),
                         ('dispatch_unlocked',[r for r in records if r['dispatch_unlocked']])]:
        parts[stage]=stats(subset)
        for tag in ('logistics','tactics','accepted','rejected',*ARMS):
            selected=[r for r in subset if (r['role']==tag or r['arm']==tag or
                (tag=='accepted' and r['accepted']) or (tag=='rejected' and not r['accepted']))]
            parts[stage+'/'+tag]=stats(selected)
    for label,low,high in [('opening',0,5000),('middle',5000,15000),('late',15000,float('inf'))]:
        subset=[r for r in records if low<=r['dispatch']<high]
        parts['tick_band/'+label]=stats(subset)
        parts['tick_band/'+label+'/unlocked']=stats([r for r in subset if r['dispatch_unlocked']])
    unlock=[r for r in records if r['dispatch_unlocked']]
    changed={(r['seed'],r['arm'],r['request']):r for r in unlock if r.get('accepted_macro_normalization',{}).get('delta')}
    texts=read(OUT/'midgame-source-examples.json')
    assert {(x['seed'],x['arm'],x['request']) for x in texts}==set(changed)
    for x in texts:
        r=changed[x['seed'],x['arm'],x['request']]
        assert digest(x['old'])==r['old_directive'] and digest(x['new'])==r['new_directive']
        assert short_plan_diff(x['prior_effective'],x['accepted_effective'])==r['accepted_macro_normalization']['delta']
    examples={}
    for name,pred in [('first_changed_macro',lambda r: r.get('accepted_macro_normalization',{}).get('delta')),
                      ('first_changed_objective_and_macro',lambda r:r['old_objective']!=r['new_objective'] and r.get('accepted_macro_normalization',{}).get('delta')),
                      ('first_matched_order_with_motion_before_review',lambda r:r.get('matched_order',{}).get('moved') and r.get('next_review') and r['matched_order']['tick']<r['next_review']['tick']),
                      ('first_rejection_with_next_accepted_review',lambda r:not r['accepted'] and r['next_review'] and r['next_review']['accepted'])]:
        examples[name]=next((r for r in unlock if pred(r)),None)
    def compact_group(rows):
        return dict(crossings=len(rows),unlocked=sum(r['dispatch_unlocked'] for r in rows),
                    accepted_unlocked=sum(r['accepted'] and r['dispatch_unlocked'] for r in rows),
                    review_unlocked=sum(r['dispatch_unlocked'] and r['next_review'] is not None for r in rows),
                    submitted_unlocked=sum(r['dispatch_unlocked'] and 'matched_order' in r for r in rows))
    evidence=dict(groups=parts,gate_transitions=dict(collections.Counter(('unlocked' if r['dispatch_unlocked'] else 'locked')+'→'+r['return_gate'] for r in records)),
                  exposed_downstream_requests=dict(sum((collections.Counter(g['downstream_counts']) for g in games),collections.Counter())),
                  by_seed={s:compact_group([r for r in records if r['seed']==s]) for s in range(880301,880325)},
                  by_game={f"{g['seed']}-{g['arm']}":compact_group(g['rows']) for g in games},
                  games_ever_observed_unlocked=sum(g['first_true'] is not None for g in games),examples=examples)
    save(OUT/'midgame-results.json',evidence)
    for key in ['dispatch_unlocked','dispatch_unlocked/accepted','dispatch_unlocked/rejected']:
        print(key,json.dumps(parts[key],ensure_ascii=False))
    print('transitions',evidence['gate_transitions'])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=('extract','score','source_examples'))
    globals()[p.parse_args().command]()
