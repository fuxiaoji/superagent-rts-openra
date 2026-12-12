"""Post hoc exact-contract comparator for the registered mixed-version commissioning branches."""
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import strategy_revision as sr
from shared_slot import BASE, read, write

OUT = BASE / 'capital-compatibility'
ORIGINAL = BASE / 'strategy-revision'
RECOVERY = ORIGINAL / 'minimax-recovery'
MIXED = ('NewOld', 'OldNew')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def register():
    OUT.mkdir(exist_ok=True)
    target = OUT/'registration.json'
    if target.exists():
        return
    parent = read(RECOVERY/'registration.json')
    jobs = []
    for case in parent['cases']:
        seed = case['seed']
        calls = {(row['context']['version'], row['context']['role']): row
                 for row in sr.lines(RECOVERY/f'{seed}-calls.jsonl')}
        for arm in [a for a in case['order'] if a in MIXED]:
            f, w = sr.VERSIONS[arm]
            finance, works = calls[f,'finance'], calls[w,'works']
            native = read(RECOVERY/f'{seed}-{arm}-native.json')
            assert native['gate']['envelope']==int(finance['choice']) and native['gate']['works']==works['choice']
            jobs.append(dict(seed=seed, arm=arm, target=sr.ITEM[case['new']], signed_contract=sr.CONTRACT[case['new']],
                envelope=int(finance['choice']), proposal=works['choice'], finance_id=finance['reply']['id'],
                works_id=works['reply']['id'], parent_start_sha256=sr.digest(native['start'])))
    registration = dict(utc=datetime.now(timezone.utc).isoformat(), status='post hoc',
        known_before_registration=read(RECOVERY/'version-gate.json'), parent_registration_sha256=sha(RECOVERY/'registration.json'),
        cases=parent['cases'], jobs=jobs, release=sr.RELEASE, end=sr.END, new_provider_requests=0,
        protocol='After inspecting all original 16 mixed-version outcomes, freeze these 16 new native branch replays. '
        'Preserve seed, receipt pair, finance envelope, proposed item, native boot, public affordability, empty queue, production legality, placement and tick-1750 inventory. '
        'At tick 500 an additional validator is given the binding signed target type. Suppress an otherwise legal BUILD if its type differs. '
        'Each result is paired with the same-seed original MiniMax mixed branch and the previously measured strict-version no-order trajectory. '
        'Audit complete canonical tick-500 legal states, order/queue/placement/stock, wrong-project completion and no order. '
        'Strict-version comparator reuses the seed-matched GLM OldOld Hold (8 distinct native trajectories for 16 comparisons). '
        'This validator has authoritative information about the current target. Ordinary open play has no such input. '
        'No new provider requests or fitted parameters; no interpretation as online latency, autonomous contract discovery or general full-game superiority.')
    with target.open('x', encoding='utf8') as stream:
        json.dump(registration, stream, separators=(',',':'))


class ContractValidator(sr.CapitalWorks):
    def __init__(self, run_path):
        seed, self.arm = run_path.name.split('-')
        job = next(j for j in read(OUT/'registration.json')['jobs'] if j['seed']==int(seed) and j['arm']==self.arm)
        self.job = job
        self.item, self.envelope = job['proposal'], job['envelope']
        self.released, self.run_path = False, run_path

    def commands(self, obs, pb):
        first_release = not self.released and obs.tick >= sr.RELEASE
        commands = super().commands(obs, pb)
        if first_release:
            gate = read(self.run_path/'capital-gate.json')
            matches = self.item==self.job['target']
            gate.update(originally_eligible=gate['issue'], signed_target=self.job['target'],
                        type_matches=matches, finance_receipt=self.job['finance_id'], works_receipt=self.job['works_id'])
            gate['issue'] = gate['originally_eligible'] and matches
            write(self.run_path/'capital-gate.json', gate)
            if not matches:
                commands = [c for c in commands if c.action != pb.BUILD]
        return commands


def child():
    sr.OUT, sr.CapitalWorks = OUT, ContractValidator
    return sr.child()


def run():
    dest = OUT/'runs'
    dest.mkdir(exist_ok=True)
    reg = read(OUT/'registration.json')
    def play(index_job):
        index, job = index_job
        path = dest/f"{job['seed']}-{job['arm']}"
        if (path/'report.json').exists():
            return
        if path.exists():
            raise RuntimeError(f'Inspect existing incomplete native run {path.name}')
        launch = [sys.executable, '-B', str(Path(__file__).resolve()), 'child', '--mode', 'scripted',
                  '--architecture','scripted','--execution','v2','--scripts','off','--seed',str(job['seed']),
                  '--opponent','rush','--map','crossfire.oramap','--port',str(43640+index),
                  '--max-seconds','83','--out',str(path)]
        with (dest/(path.name+'.log')).open('a',encoding='utf8') as log:
            completed = subprocess.run(launch, stdout=log, stderr=subprocess.STDOUT)
        if not (path/'report.json').is_file():
            raise RuntimeError(f'{path.name} ended {completed.returncode} without a report')
        print(path.name,read(path/'report.json')['status'], flush=True)
    with ThreadPoolExecutor(int(os.environ.get('CAPITAL_COMPAT_WORKERS','4'))) as workers:
        list(workers.map(play, enumerate(reg['jobs'])))


def extract():
    sr.OUT, sr.ARMS = OUT, MIXED
    sr.extract()
    replays = OUT/'replays'
    replays.mkdir(exist_ok=True)
    for job in read(OUT/'registration.json')['jobs']:
        stem = f"{job['seed']}-{job['arm']}"
        directory = OUT/'runs'/stem
        raw = list(directory.rglob('*.orarep'))
        if len(raw)!=1:
            raise ValueError(f'{stem} has {len(raw)} replays')
        shutil.copyfile(raw[0], replays/(stem+'.orarep'))
        native = read(OUT/(stem+'-native.json'))
        report = read(directory/'report.json')
        ledger = directory/'model-calls.jsonl'
        native['service_check'] = dict(mode=report['mode'], request_events=sum(
            e['kind']=='model_request' for e in sr.lines(directory/'events.jsonl')),
            provider_rows=sum(1 for _ in sr.lines(ledger)) if ledger.exists() else 0)
        write(OUT/(stem+'-native.json'),native)


def outcome(native, target):
    pre, post = native['start'], native['end']
    assert native['status']=='registered_horizon' and pre['tick']==sr.RELEASE and post['tick']==sr.END
    before = Counter(b['type'] for b in pre['buildings'])
    after = Counter(b['type'] for b in post['buildings'])
    changes = [item for item in sr.PRICE if after[item]>before[item]]
    assert len(changes)<=1
    commands = [c for c in native['commands'] if sr.RELEASE<=c['tick']<=sr.END]
    orders = [c for c in commands if c['action']==6]
    assert len(orders)<=1 and bool(orders)==native['gate']['issue']
    assert all(c['tick']==sr.RELEASE and c['item']==native['gate']['works'] for c in orders)
    trace = native['trace']
    assert trace[0]['tick']==sr.RELEASE and trace[-1]['tick']==sr.END
    assert all(a['tick']<b['tick'] for a,b in zip(trace,trace[1:]))
    for item, field in [('proc','refineries'),('powr','power')]:
        assert trace[0][field]==before[item] and trace[-1][field]==after[item]
    queued = next((t['tick'] for t in trace if orders and any(q['item']==orders[0]['item'] for q in t['queue'])), None)
    placed = next((c['tick'] for c in commands if c['action']==11 and orders and c['item']==orders[0]['item']), None)
    if changes:
        assert orders and orders[0]['item']==changes[0] and queued is not None and placed is not None
    return dict(ordered=orders[0]['item'] if orders else None, queue_tick=queued, place_tick=placed,
                correct=int(changes==[target]), wrong=int(bool(changes) and changes!=[target]),
                no_order=int(not orders), wrong_order=int(bool(orders) and orders[0]['item']!=target),
                uncompleted_order=int(bool(orders) and not changes), clock_passed=native['clock'].get('passed'))


def score():
    reg = read(OUT/'registration.json')
    assert reg['new_provider_requests']==0 and sha(RECOVERY/'registration.json')==reg['parent_registration_sha256']
    assert len(reg['jobs'])==16 and len({(j['seed'],j['arm']) for j in reg['jobs']})==16
    sr.OUT = RECOVERY
    cases = {c['seed']:c for c in reg['cases']}
    assert cases=={c['seed']:c for c in read(RECOVERY/'registration.json')['cases']}
    banks = {seed:sr.audit_bank(case) for seed,case in cases.items()}
    rows, totals, replay_hashes = [], {}, set()
    for job in reg['jobs']:
        seed, arm, target = job['seed'], job['arm'], job['target']
        stem = f'{seed}-{arm}'
        assert target==sr.ITEM[cases[seed]['new']] and job['signed_contract']==sr.CONTRACT[cases[seed]['new']]
        bank = banks[seed]
        for idx,(role,key,value) in enumerate([('finance','finance_id',str(job['envelope'])),
                                                ('works','works_id',job['proposal'])]):
            receipt = bank[sr.VERSIONS[arm][idx],role]
            assert receipt['reply']['id']==job[key] and receipt['choice']==value
        trajectories = dict(original=read(RECOVERY/(stem+'-native.json')),
                            strict_version_hold=read(ORIGINAL/f'{seed}-OldOld-native.json'),
                            current_contract=read(OUT/(stem+'-native.json')))
        raw = trajectories['current_contract']
        assert raw['arm']==arm and all(n['seed']==seed for n in trajectories.values())
        assert raw['service_check']==dict(mode='scripted',request_events=0,provider_rows=0)
        assert all(n['start']==raw['start'] for n in trajectories.values())
        state_hash = sr.digest(raw['start'])
        assert state_hash==job['parent_start_sha256']
        assert len(set(n['episode_id'] for n in trajectories.values()))==3
        replay = OUT/'replays'/(stem+'.orarep')
        native_replays = [h for path,h in raw['raw_sha256'].items() if path.endswith('.orarep')]
        assert len(native_replays)==1 and sha(replay)==native_replays[0]
        replay_hashes.add(native_replays[0])
        original_gate, hold_gate, new_gate = [n['gate'] for n in trajectories.values()]
        for key in ['tick','arm','works','envelope','balance','empty_queue']:
            assert new_gate[key]==original_gate[key]
        assert not hold_gate['works'] and not hold_gate['envelope'] and not hold_gate['issue']
        assert new_gate['finance_receipt']==job['finance_id'] and new_gate['works_receipt']==job['works_id']
        pre = raw['start']
        balance = pre['economy']['cash']+pre['economy']['ore']
        proposal = job['proposal']
        eligible = (proposal in sr.PRICE and proposal in pre['available_production'] and
                    not any(q['queue_type'].lower()=='building' for q in pre['production']) and
                    sr.PRICE[proposal]<=min(balance,job['envelope']))
        assert new_gate['tick']==sr.RELEASE and (new_gate['balance'],new_gate['envelope'])==(balance,job['envelope'])
        assert original_gate['issue']==new_gate['originally_eligible']==eligible
        assert new_gate['works']==proposal and new_gate['signed_target']==target
        assert new_gate['type_matches']==(proposal==target) and new_gate['issue']==(eligible and proposal==target)
        row = dict(seed=seed,arm=arm,target=target,proposal=proposal,envelope=job['envelope'],
                   finance_receipt=job['finance_id'],works_receipt=job['works_id'],start_sha256=state_hash,
                   replay_sha256=native_replays[0],same_start=1,
                   same_end_as_original=int(raw['end']==trajectories['original']['end']),
                   same_end_as_hold=int(raw['end']==trajectories['strict_version_hold']['end']))
        for policy,native in trajectories.items():
            observed = outcome(native,target)
            fam = totals.setdefault(policy,Counter())
            fam['comparisons']+=1
            for key in ['correct','wrong','wrong_order','no_order','uncompleted_order','clock_passed']:
                fam[key]+=int(observed[key])
            row.update({policy+'_'+k:v for k,v in observed.items()})
        rows.append(row)
    assert len(replay_hashes)==16
    with (OUT/'branches.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    summary=dict(registered=16,independent_seeds=len(cases),native_new_branches=len(rows),
        distinct_strict_hold_trajectories=len(cases),full_state_matches=sum(r['same_start'] for r in rows),
        new_provider_requests=0,distinct_new_replays=len(replay_hashes),per_policy=totals,
        same_final_state_as_original=sum(r['same_end_as_original'] for r in rows),
        same_final_state_as_hold=sum(r['same_end_as_hold'] for r in rows),
        no_order_end_equal_to_hold=sum(r['current_contract_no_order'] and r['same_end_as_hold'] for r in rows),
        issued_end_equal_to_original=sum(bool(r['current_contract_ordered']) and r['same_end_as_original'] for r in rows),
        previous_wrong_orders_vetoed=sum(r['original_wrong_order'] and r['current_contract_no_order'] for r in rows),
        previous_correct_deliveries_preserved=sum(r['original_correct'] and r['current_contract_correct'] for r in rows),
        scope='After-outcome design using the signed current project in an engineered two-project game. '
              'The original and version-only policies did not receive that authoritative target at their acceptance boundary.')
    write(OUT/'summary.json',summary)
    print(json.dumps(summary,indent=2))


if __name__=='__main__':
    sys.exit(globals()[sys.argv[1]]())
