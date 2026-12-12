"""Score matched full games and re-read native courier cell traces. No model calls."""
import argparse,csv,gzip,json,re,statistics
from pathlib import Path
from collections import Counter
from math import comb

MODELS=('deepseek-flash','glm-5.3-flash','minimax-m3.1-flash')
def read(path):return json.loads(path.read_text(encoding='utf8'))
def stream(folder,name):
    path=folder/name
    if not path.exists():path=path.with_suffix(path.suffix+'.gz')
    if not path.exists():return
    opener=gzip.open if path.suffix=='.gz' else open
    with opener(path,'rt',encoding='utf8') as f:
        for line in f:
            if line.strip():yield json.loads(line)
def save_csv(path,rows):
    with path.open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def sign(ds):
    p=sum(v>0 for v in ds);n=sum(v<0 for v in ds)
    return min(1,2*sum(comb(p+n,i) for i in range(min(p,n)+1))/(2**(p+n)))
def game(folder,model,seed):
    rep=read(folder/'report.json');t=rep.get('terminal') or {};audit=[]
    for f in folder.rglob('debug.log'):
        with f.open(encoding='utf8',errors='replace') as lines:
            for l in lines:
                m=re.search(r'RESEARCH_WORLD tick=(\d+);seed=(-?\d+);.*game_over=True;winners=(Multi[01])\b',l)
                if m and int(m[2])==seed:audit.append((int(m[1]),m[3]))
    if t.get('winner') and audit:assert t['winner']==audit[-1][1]
    winner=t.get('winner') or (audit[-1][1] if audit else '')
    endpoint={'Multi1':'win','Multi0':'loss'}.get(winner,'time_cap' if 'timeout' in rep['status'] else 'interrupted')
    ev=list(e for e in stream(folder,'events.jsonl') if e['kind'] in ('model_result','model_request','python_program_wake','python_program_installed'))
    results={e['request_id']:e for e in ev if e['kind']=='model_result'}
    jobs=list(stream(folder,'model-calls.jsonl'))
    installed_sources={}
    firings={}
    for e in ev:
        if e['kind']=='python_program_installed' and e.get('source_sha256'):
            installed_sources[(e['role'],e['source_sha256'])]=e['tick']
        elif e['kind']=='python_program_wake':
            source=e.get('source_sha256','')
            if installed_sources.get((e['role'],source),float('inf'))<=e['tick']:
                firings[e['role'],e['tick']]=source
    times=[];calls=[]
    for j in jobs:
        reply=j.get('reply',{});k=j['request_id'];r=results.get(k,{})
        if not r:r=next((x for x in rep.get('results',[]) if x.get('request_id')==k),{})
        payload=json.loads(j['request']['messages'][-1]['content'])
        assert payload['request_id']==k
        if reply:assert reply.get('model') and reply.get('id')
        elapsed=j['finished']-j['started'];times.extend([(j['started'],1),(j['finished'],-1)])
        u=reply.get('usage',{})
        calls.append(dict(seed=seed,model=model,role=j['role'],request_id=k,id=reply.get('id',''),
            actual_model=reply.get('model',''),reason=payload['wake_reason'],tick=payload['observation_tick'],
            source_link= (firings.get((j['role'],payload['observation_tick']),'') if payload['wake_reason']=='model_written_script' else ''),
            completion_tick=r.get('completion_tick',''),elapsed_s=round(elapsed,3),accepted=int(r.get('accepted') is True),
            installed=int(bool(r.get('installed_python_programs'))),finish_reason=(reply.get('choices') or [{}])[0].get('finish_reason',''),
            input_tokens=u.get('prompt_tokens',0),output_tokens=u.get('completion_tokens',0),
            reported_reasoning_tokens=(u.get('completion_tokens_details') or {}).get('reasoning_tokens',''),error=j.get('error','')))
    for j,c in zip(jobs,calls,strict=True):
        c['overlaps_other_role']=int(any(j['role']!=other['role'] and
            max(j['started'],other['started'])<min(j['finished'],other['finished']) for other in jobs))
    active=peak=0
    for _,delta in sorted(times):active+=delta;peak=max(active,peak)
    m=rep.get('military_outcome') or {};lat=[j['elapsed_s'] for j in calls if j['id']]
    row=dict(seed=seed,model=model,outcome=endpoint,terminal_source='bridge' if t.get('winner') else 'world_audit' if audit else rep['status'],
        tick=t.get('tick') or (audit[-1][0] if audit else rep.get('last_observed_tick','')),tps=round(rep.get('clock',{}).get('observed_tps',0),3),
        calls=len(calls),replies=sum(bool(c['id']) for c in calls),accepted=sum(c['accepted'] for c in calls),
        installed=sum(c['installed'] for c in calls),program_wakes=sum(c['reason']=='model_written_script' for c in calls),
        source_linked_wakes=sum(bool(c['source_link']) for c in calls),
        accepted_linked_wakes=sum(bool(c['source_link']) and c['accepted'] for c in calls),
        authored_firings=sum(e['kind']=='python_program_wake' for e in ev),peak_workers=peak,
        postopening_overlaps=sum(c['overlaps_other_role'] for c in calls if c['reason']!='initial'),
        truncated=sum(c['finish_reason']=='length' for c in calls),first_300_calls=sum(c['tick']<=7500 for c in calls),
        first_300_accepted=sum(c['accepted'] for c in calls if isinstance(c['completion_tick'],int) and c['completion_tick']<=7500),
        responding_roles=len({c['role'] for c in calls if c['accepted']}),median_service_s=round(statistics.median(lat),3) if lat else '',
        units_lost=m.get('units_lost',''),buildings_lost=m.get('buildings_lost',''),buildings_killed=m.get('buildings_killed',''),
        input_tokens=sum(c['input_tokens'] for c in calls),output_tokens=sum(c['output_tokens'] for c in calls),
        api_cost_upper_cny=round(sum((j.get('conservative_cost_cny') or 0) for j in jobs),4) if model=='deepseek-flash' else '')
    return row,calls

def whole(root):
    reg=read(root/'paired'/'registration.json');rows=[];calls=[]
    for s in reg['seeds']:
        for m in reg['arms']:
            row,cc=game(root/'paired'/f'{s}-{m}',m,s)
            rows.append(row);calls.extend(cc)
    ids=[c['id'] for c in calls if c['id']];assert len(ids)==len(set(ids))
    save_csv(root/'full-matches.csv',rows);save_csv(root/'full-calls.csv',calls)
    return rows

def tasks(root):
    reg=read(root/'deadlines'/'registration.json');rows=[];refs=set()
    for c in reg['cases']:
        for m in MODELS:
            for a in ('EDF','Coverage'):
                k=f"{c['seed']}-{m}-{a}";b=root/'deadlines'
                r=read(b/k/'result.json');j=read(b/(k+'-call.json'))
                assert not r['failure'] and r['end_tick']>=c['duration']*25 and r['calls']==1
                role=j['context']['role'];outcomes=[]
                for task,logged in zip(c['checkpoints'],r['checkpoints'],strict=True):
                    cell=c['checkpoints_by_role'][task['role']][task['expected']]
                    at=next((o['tick'] for o in r['observations'] if 25*task['release']<=o['tick']<=25*task['time']
                             and o['positions'][task['role']]==cell),None)
                    assert at==logged['first_arrival_tick'];outcomes.append(int(at is not None))
                expected=next(t['expected'] for t in c['checkpoints'] if t['role']==role)
                rep=j.get('reply',{});rid=rep.get('id','')
                if rid:assert rid not in refs;refs.add(rid)
                rows.append(dict(seed=c['seed'],family=c['family'],model=m,arm=a,selected_role=role,reached=sum(outcomes),
                    received=int(bool(rid)),correct=int(j.get('compiled_sign')==expected),service_s=round(j['finished']-j['started'],3),
                    reply_id=rid,input_tokens=rep.get('usage',{}).get('prompt_tokens',0),output_tokens=rep.get('usage',{}).get('completion_tokens',0)))
    save_csv(root/'deadline-runs.csv',rows)
    by={(r['seed'],r['model'],r['arm']):r['reached'] for r in rows}
    stats={}
    for family in ('tight','generous'):
        seeds=[c['seed'] for c in reg['cases'] if c['family']==family]
        diff=[sum(by[s,m,'Coverage']-by[s,m,'EDF'] for m in MODELS) for s in seeds]
        stats[family]=dict(seeds=seeds,per_seed_difference=diff,sign_p=sign(diff),
            totals={m:{a:sum(by[s,m,a] for s in seeds) for a in ('EDF','Coverage')} for m in MODELS})
    (root/'deadline-results.json').write_text(json.dumps(stats,indent=2))
    return stats
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('root',type=Path);p.add_argument('study',choices=['whole','tasks','both'],default='both',nargs='?');a=p.parse_args()
    if a.study in ('tasks','both'):print(json.dumps(tasks(a.root),indent=2))
    if a.study in ('whole','both'):
        print([(r['seed'],r['model'],r['outcome'],r['accepted']) for r in whole(a.root)])


