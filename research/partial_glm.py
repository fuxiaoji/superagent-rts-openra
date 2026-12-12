"""Score the original GLM assignments present at a declared archive cutoff."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
from pathlib import Path

import natural_unlock_cohort as natural
import unlocked_gate_score as mature


STUDIES = {'unlocked-gate':'compact', 'natural-unlock-gate':'cases'}
SNAPSHOT = 'snapshot-coverage.json'
OUTPUTS = ('partial-summary.json','partial-games.csv','partial-pairs.csv')


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture(folder, raw, cutoff=None):
    """Take a census of both native source directories and scored public records."""
    if not raw.is_dir():
        raise FileNotFoundError(raw)
    registration = mature.read(folder/'registration.json')
    bank = folder/STUDIES[folder.name]
    runs = {}
    for case in registration['cases']:
        for arm in case['order']:
            name = f"{case['seed']}-{arm}"
            record = bank/(name+'.json.gz')
            source = raw/name
            if record.exists():
                report = source/'report.json'
                if not report.is_file() or mature.read(report).get('status') in (None,'','running','starting','launching'):
                    raise ValueError('Compact GLM start lacks its final native report: '+name)
                runs[name] = dict(state='recorded',compact_sha256=checksum(record),report_sha256=checksum(report))
            elif source.exists():
                raise ValueError('GLM native start still requires evidence extraction: '+name)
            else:
                runs[name] = dict(state='not_started_at_cutoff')
    if {p.name for p in bank.glob('*.json.gz')} != {k+'.json.gz' for k,v in runs.items() if v['state']=='recorded'}:
        raise ValueError('GLM compact inputs fall outside the original assignment list')
    return dict(study=folder.name,utc=cutoff or datetime.now(timezone.utc).isoformat(),
                registration_sha256=checksum(folder/'registration.json'),runs=runs)


def priority(wait, refresh):
    ranks = {'loss':0,'horizon':1,'win':2}
    if wait is None or refresh is None or wait['outcome'] not in ranks or refresh['outcome'] not in ranks:
        return None
    a,b = ranks[wait['outcome']],ranks[refresh['outcome']]
    if a==b==1:
        a,b=wait['cap_assets'],refresh['cap_assets']
        if a is None or b is None:
            return None
    return int(b>a)-int(a>b)


def score(folder):
    registration = mature.read(folder/'registration.json')
    snapshot = mature.read(folder/SNAPSHOT)
    if snapshot['study']!=folder.name or snapshot['registration_sha256']!=checksum(folder/'registration.json'):
        raise ValueError('Partial cutoff does not match the frozen registration')
    bank = folder/STUDIES[folder.name]
    original = {f"{c['seed']}-{a}" for c in registration['cases'] for a in c['order']}
    if set(snapshot['runs'])!=original:
        raise ValueError('Partial cutoff has the wrong assignments')
    games,pairs,seen = [],[],set()
    for case in registration['cases']:
        arms={}
        for arm in case['order']:
            name=f"{case['seed']}-{arm}"
            meta=snapshot['runs'][name]
            path=bank/(name+'.json.gz')
            if meta['state']=='not_started_at_cutoff':
                if path.exists():
                    raise ValueError('An unstarted assignment has a case record: '+name)
                continue
            if meta['state']!='recorded' or checksum(path)!=meta['compact_sha256']:
                raise ValueError('Case record differs from the cutoff: '+name)
            data=mature.read(path)
            if (data['seed'],data['arm'])!=(case['seed'],arm):
                raise ValueError('Case identifier mismatch: '+name)
            if folder.name=='unlocked-gate':
                if data['hashes']['report.json']!=meta['report_sha256']:
                    raise ValueError('Native report digest mismatch: '+name)
                series,_=mature.summarize_game(data,registration)
                ids=[r['receipt'] for r in data['receipts'].values() if r['receipt']]
                game=dict(seed=case['seed'],arm=arm,status=data['status'],outcome=series['outcome'],
                          issued=series['issued'],receipts=series['receipts'],prompt_tokens=series['prompt_tokens'],
                          completion_tokens=series['completion_tokens'],cap_assets=series['cap_assets'])
            else:
                if data['source_sha256']['report.json']!=meta['report_sha256']:
                    raise ValueError('Native report digest mismatch: '+name)
                ids=[r['id'] for r in data['receipts'] if r['id']]
                game=dict(seed=case['seed'],arm=arm,status=data['status'],outcome=natural.outcome(data,registration),
                          issued=len(data['requests']),receipts=len(ids),
                          prompt_tokens=sum(r['input_tokens'] or 0 for r in data['receipts']),
                          completion_tokens=sum(r['output_tokens'] or 0 for r in data['receipts']))
            if len(ids)!=len(set(ids)) or seen.intersection(ids):
                raise ValueError('Duplicate provider receipt: '+name)
            seen.update(ids)
            arms[arm]=game
            games.append(game)
        wait,refresh=arms.get('StrictWait'),arms.get('StrictRefresh')
        win={a:(None if a not in arms or arms[a]['outcome'] not in ('win','loss','draw','horizon') else int(arms[a]['outcome']=='win'))
             for a in ('StrictWait','StrictRefresh')}
        w,r=win['StrictWait'],win['StrictRefresh']
        rank=priority(wait,refresh) if folder.name=='unlocked-gate' else (None if w is None or r is None else r-w)
        pairs.append(dict(seed=case['seed'],recorded_arms=len(arms),
                          wait=wait['outcome'] if wait else 'not_started_at_cutoff',
                          refresh=refresh['outcome'] if refresh else 'not_started_at_cutoff',rank=rank,
                          win_difference_lower=(0 if r is None else r)-(1 if w is None else w),
                          win_difference_upper=(1 if r is None else r)-(0 if w is None else w)))
    n=len(pairs)
    by_arm={}
    for arm in registration['arms']:
        group=[g for g in games if g['arm']==arm]
        by_arm[arm]=dict(assigned=n,recorded=len(group),not_started_at_cutoff=n-len(group),
                         native_outcomes=dict(Counter(g['outcome'] for g in group)),
                         **{k:sum(g[k] for g in group) for k in ('issued','receipts','prompt_tokens','completion_tokens')})
    summary=dict(study=folder.name,utc=snapshot['utc'],assigned_starts=2*n,recorded_starts=len(games),
                 not_started_at_cutoff=2*n-len(games),assigned_pairs=n,paired_starts=dict(Counter(p['recorded_arms'] for p in pairs)),
                 by_arm=by_arm,primary=mature.group_summary(pairs),distinct_receipts=len(seen),
                 assigned_win_difference_bounds=[sum(p[key] for p in pairs)/n for key in ('win_difference_lower','win_difference_upper')])
    mature.save(folder/OUTPUTS[0],summary)
    mature.csv_write(folder/OUTPUTS[1],games)
    mature.csv_write(folder/OUTPUTS[2],pairs)
    return [folder/n for n in OUTPUTS]


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study',choices=STUDIES)
    args=parser.parse_args()
    score(Path(__file__).resolve().parents[1]/'multi-model/model-extension'/args.study)
