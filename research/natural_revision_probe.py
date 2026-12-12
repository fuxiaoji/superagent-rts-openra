"""Replay naturally crossed strategy messages to a blinded, hosted V9 logistics role."""
import argparse
import ast
import copy
import hashlib
import itertools
import json
import math
import os
import random
import statistics
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / 'multi-model' / 'model-extension'
OUT = EXT / 'natural-revision-probe'
GAMES = ROOT / 'multi-model' / 'wake-full'
INDEX = EXT / 'multiagent-audit' / 'recipient-views.json'
ARMS = ('periodic', 'event', 'program')
VERSIONS = ('old', 'new', 'repeat')
FLOORS = {'e1': 18, 'e3': 12, '1tnk': 2, '2tnk': 18, '3tnk': 18, 'arty': 5, 'v2rl': 5, 'ftrk': 2}
PROVIDERS = {
    'glm': ('https://opencode.ai/inference/go/openai/v1/chat/completions', 'glm-5.3-flash', 'OPENCODE_GO_API_KEY'),
    'minimax': ('https://api.minimax.cn/v1/chat/completions', 'MiniMax-M3.1-Flash', 'MINIMAX_CODING_API_KEY')}


def utc():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    tmp.replace(path)


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def digest(obj):
    return hashlib.sha256(obj.encode('utf8')).hexdigest()


def lines(path):
    with path.open(encoding='utf8') as f:
        yield from map(json.loads, f)


def eligible(game):
    # Selection sees archived receipt/acceptance and strategy fields, never the logistics answer.
    rows = game['rows']
    for r in sorted(rows, key=lambda x: (x['tick'], x['id'])):
        if r['role'] != 'logistics' or not all((r['accepted'], r['returned'], r['version'], r['current'], r['directive'])):
            continue
        updates = [s for s in rows if s['role'] == 'strategy' and s['accepted']
                   and r['tick'] < s['completed'] < r['completed']]
        if not updates:
            continue
        latest = max(updates, key=lambda s: s['completed'])
        new = latest['strategy_update'] or {}
        if latest['returned'] and new.get('objective') and new['objective'] != r['current'] and new.get('logistics_directive'):
            return r, latest
    return None


def freeze():
    if (OUT / 'registration.json').exists():
        raise SystemExit('Registration already exists.')
    index = read(INDEX)
    cases = []
    eligible_seeds = {g['seed'] for g in index if eligible(g)}
    orders = list(itertools.permutations(VERSIONS)) * 2
    random.Random(501927).shuffle(orders)
    for seed in sorted(eligible_seeds)[:12]:
        candidates = [g for g in index if g['seed'] == seed and eligible(g)]
        game = min(candidates, key=lambda g: ARMS.index(g['arm']))
        r, s = eligible(game)
        directory = GAMES / f"{seed}-{game['arm']}"
        reqs = {x['request_id']: x for x in lines(directory / 'model-calls.jsonl')}
        raw = reqs[r['id']]
        payload = raw['request']
        messages = payload['messages']
        user = json.loads(messages[-1]['content'])
        assert user['role'] == 'logistics' and user['request_id'] == r['id']
        assert user['based_on_strategy_version'] == r['version'] and user['observation_tick'] == r['tick']
        assert raw['reply']['id'] == r['returned']
        events = [e for e in lines(directory / 'events.jsonl') if e['kind'] == 'model_result' and e['accepted']]
        assert any(e['request_id'] == r['id'] and e['completion_tick'] == r['completed'] for e in events)
        sends = [e for e in events if e['role'] == 'strategy']
        old = sends[r['version'] - 1]
        latest = next(e for e in sends if e['request_id'] == s['id'])
        assert old['completion_tick'] <= r['tick'] < latest['completion_tick'] < r['completed']
        version = sends.index(latest) + 1
        assert version > r['version']
        def fields(e):
            strategy = e['applied_plan']['strategy']
            return {k: strategy[k] for k in ('objective', 'logistics_directive')}
        assert all(user['state']['strategy'][k] == v for k, v in fields(old).items())
        assert fields(latest) == {k: s['strategy_update'][k] for k in fields(latest)}
        assert all(reqs[e['request_id']]['reply']['id'] for e in (old, latest))
        def sender(e, v):
            return dict(request_id=e['request_id'], receipt=reqs[e['request_id']]['reply']['id'],
                        version=v, accepted_tick=e['completion_tick'], **fields(e))
        old_sender, new_sender = sender(old, r['version']), sender(latest, version)
        revised = copy.deepcopy(messages)
        modified = copy.deepcopy(user)
        modified['based_on_strategy_version'] = version
        modified['state']['strategy'].update(fields(latest))
        canonical = compact(user)
        if canonical != messages[-1]['content']:
            raise ValueError('The original JSON serializer changed.')
        revised[-1]['content'] = compact(modified)
        snapshot = directory / 'source_snapshot/research/red_alert'
        hashes = {n: hashlib.sha256((snapshot / n).read_bytes()).hexdigest()
                  for n in ('programmable_command_v8.py', 'programmable_command_v9.py', 'economy_v2.py')}
        for n, value in (('old', messages), ('new', revised)):
            write(OUT / 'inputs' / f'{seed}-{n}.json', value)
        conditions = dict(old=digest(compact(messages)), new=digest(compact(revised)))
        cases.append(dict(seed=seed, arm=game['arm'], recipient_request_id=r['id'], original_receipt=r['returned'],
                          episode_id=user['episode_id'], dispatch_tick=r['tick'], accepted_tick=r['completed'],
                          old=old_sender, new=new_sender, messages_sha256=conditions, source_sha256=hashes,
                          original_payload_sha256=digest(compact(payload)), original_settings={k:v for k,v in payload.items() if k!='messages'},
                          order=orders[len(cases)]))
    write(OUT / 'registration.json', dict(registered_utc=utc(), source_index_sha256=hashlib.sha256(INDEX.read_bytes()).hexdigest(),
          eligible_seeds=len(eligible_seeds), cases=cases,
          sampling='First twelve eligible seeds ascending. Within seed use historical index arm order periodic,event,program and earliest dispatch within arm. An accepted, nonzero-version, receipted logistics call must cross an accepted strategy replacement with a changed objective and full directive. Use the last accepted replacement strictly between dispatch and return. The downstream answer, historical performance and fresh outputs are not selection inputs.',
          intervention='Exact original V9 system message, original sender text, frozen legal observation and JSON serialization. Change only based_on_strategy_version and state.strategy.objective/logistics_directive. Preserve tactical_directive, old game feedback/history, identity and all other fields. Repeat is a separate fresh request with the identical old payload. No analyst condition label or sibling answer is sent. The recipient sees the operational version number as in the game. Each of six within-game orderings occurs exactly twice. Queries are stateless.',
          service='Try first scheduled original V9 request on the historical GLM Go endpoint, with archived model/settings and ordinary authorization only. If denied or unavailable, retain the attempt and run the entire frozen schedule on the direct MiniMax subscription (temperature 1, low effort, 8192 tokens, JSON, same messages). No alternate client identity/session header, no DeepSeek, no response-based retry or substitution. Retain every final answer and failure. Up to two independent seeds concurrently, serial within each seed. Honor provider throttling.',
          endpoints='Primary per valid triplet: Hamming distance over 12 effective macro-plan coordinates (three integers, tech level and eight target stocks). Contrast d(old,new) minus d(old,repeat); positive/negative/tied seeds and exact two-sided sign test excluding ties. Also report proposal distances, fraction of pairs with any effective/proposal difference, per-field changes and signed numeric deltas. Missing proposed stock counts correspond to zero. Fixed legal V9 campaign normalization is applied at the original dispatch unlock state: V8 clamps/floors and V9 staging of four scalar targets. Unit-stocks above floors survive staging in the pinned implementation. Report counts of every failure and valid denominators. Plan and required source presence/identity are checked; returned Python is saved and never executed. No simulated game outcome, actual instruction use, or engine execution is inferred.'))
    print('frozen', len(cases), 'of', len(eligible_seeds), 'eligible seeds', flush=True)


def checked_messages(case, arm):
    key = 'new' if arm == 'new' else 'old'
    messages = read(OUT / 'inputs' / f"{case['seed']}-{key}.json")
    assert digest(compact(messages)) == case['messages_sha256'][key]
    return messages


def collect_one(case, arm, route):
    target = OUT / 'responses' / route / f"{case['seed']}-{arm}.json"
    if target.exists():
        return read(target)
    messages = checked_messages(case, arm)
    endpoint, model, key = PROVIDERS[route]
    settings = dict(case['original_settings'], model=model)
    if route == 'minimax':
        settings['temperature'] = 1
    payload = dict(settings, messages=messages)
    credential = os.environ[key]
    rec = dict(seed=case['seed'], arm=arm, route=route, endpoint=endpoint, settings=settings,
               recipient_request_id=case['recipient_request_id'], messages_sha256=digest(compact(messages)),
               request_sha256=digest(compact(payload)), started_utc=utc())
    request = urllib.request.Request(endpoint, data=compact(payload).encode('utf8'),
              headers={'Authorization': 'Bearer '+credential, 'Content-Type':'application/json', 'User-Agent':'SuperAgent-OpenRA/1.0'})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=110) as reply:
            result = json.load(reply)
        rec['reply'] = {k:result[k] for k in ('id','model','usage','system_fingerprint') if k in result}
        status = (result.get('base_resp') or {}).get('status_code', 0)
        if status:
            rec['error'] = 'provider status ' + str(status)
        for choice in (result.get('choices') or [])[:1]:
            content = choice.get('message', {}).get('content') or ''
            if '</think>' in content:
                content = content.rsplit('</think>', 1)[-1].lstrip()
            if content.lstrip().startswith('<think>'):
                content = ''
            rec['reply']['finish_reason'] = choice.get('finish_reason')
            rec['reply']['final_content'] = content
        if not rec.get('error') and not rec['reply'].get('id'):
            rec['error'] = 'missing provider receipt'
    except urllib.error.HTTPError as exc:
        rec['error'] = 'HTTP '+str(exc.code)
        if exc.headers.get('Retry-After'):
            rec['retry_after'] = exc.headers['Retry-After']
        try:
            err = json.loads(exc.read(8192)).get('error') or {}
            if isinstance(err, dict):
                for k in ('code','type','message'):
                    if isinstance(err.get(k),(int,str)):
                        rec['provider_error_'+k] = str(err[k]).replace(credential, '[redacted]')[:300]
        except (ValueError, OSError):
            pass
    except (ValueError, OSError) as exc:
        rec['error'] = type(exc).__name__
    rec.update(finished_utc=utc(), elapsed_s=round(time.monotonic()-start,3))
    write(target, rec)
    print(route, case['seed'], arm, rec.get('error') or rec.get('reply',{}).get('finish_reason'), flush=True)
    return rec


def collect():
    cases = read(OUT / 'registration.json')['cases']
    first = cases[0]
    first_result = collect_one(first, first['order'][0], 'glm')
    route = 'glm' if not first_result.get('error') else 'minimax'
    route_file = OUT / 'route.json'
    if not route_file.exists():
        write(route_file, dict(selected_utc=utc(), route=route, first_glm_error=first_result.get('error')))
    assert read(route_file)['route'] == route
    throttled = threading.Event()
    def one_game(case):
        for arm in case['order']:
            if throttled.is_set():
                return
            path = OUT / 'responses' / route / f"{case['seed']}-{arm}.json"
            if path.exists():
                continue
            result = collect_one(case, arm, route)
            if result.get('error') in ('HTTP 429', 'provider status 1002'):
                throttled.set()
                return
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(one_game, cases))
    if throttled.is_set():
        raise RuntimeError('Service throttled; retain this attempt and pause before resuming.')


def plan_from(case, rec, msg):
    if rec.get('error'):
        return None, rec['error']
    rep = rec.get('reply') or {}
    if not rep.get('id') or rep.get('finish_reason') != 'stop':
        return None, 'no receipt or incomplete reply'
    text = rep.get('final_content','').strip()
    if text.startswith('```') and text.endswith('```'):
        text = text.split('\n',1)[1][:-3].strip()
    try:
        result = json.loads(text)
        identity = ('request_id','role','episode_id','task_version','observation_tick')
        assert all(type(result[k]) is type(msg[k]) and result[k] == msg[k] for k in identity)
        assert result['valid_for_seconds'] == 120 and isinstance(result['reason'],str) and len(result['reason']) <= 800
        assert isinstance(result['python_program'],str) and result['python_program'].strip()
        p = result['plan']
        assert isinstance(p,dict) and set(p) == {'harvester_target','refinery_target','reserve','unit_targets','tech_level'}
        for k, low, high in [('harvester_target',1,8),('refinery_target',1,4),('reserve',0,3000)]:
            assert type(p[k]) is int and low <= p[k] <= high
        assert p['tech_level'] in ('basic','armor','advanced') and isinstance(p['unit_targets'],dict)
        assert all(k in FLOORS and type(v) is int and 0<=v<=40 for k,v in p['unit_targets'].items())
    except (ValueError, KeyError, TypeError, AssertionError, IndexError):
        return None, 'invalid V9 envelope/plan or missing source'
    return p, None


def effective(p, unlocked):
    q = copy.deepcopy(p)
    q['unit_targets'] = {k:max(floor,p['unit_targets'].get(k,0)) for k,floor in FLOORS.items()}
    q['tech_level'] = 'advanced'
    for k,low,high,locked in [('harvester_target',6,8,6),('refinery_target',3,4,3),('reserve',0,100,100)]:
        q[k] = max(low,min(high,p[k])) if unlocked else locked
    return q


def diff(a,b):
    def flatten(p):
        return {**{k:v for k,v in p.items() if k!='unit_targets'}, **{'unit_targets.'+k:p['unit_targets'].get(k,0) for k in FLOORS}}
    a,b = flatten(a),flatten(b)
    return {k:dict(before=v,after=b[k],delta=b[k]-v if isinstance(v,int) else None) for k,v in a.items() if v!=b[k]}


def score():
    reg = read(OUT / 'registration.json')
    route = read(OUT / 'route.json')['route']
    ids, rows = set(), []
    errors = Counter()
    for case in reg['cases']:
        old = checked_messages(case,'old')
        new = checked_messages(case,'new')
        orig = json.loads(old[-1]['content'])
        mod = json.loads(new[-1]['content'])
        assert old[:-1] == new[:-1]
        back = copy.deepcopy(mod)
        for k in ('objective','logistics_directive'):
            assert orig['state']['strategy'][k] == case['old'][k] and mod['state']['strategy'][k] == case['new'][k]
            back['state']['strategy'][k] = case['old'][k]
        assert mod['based_on_strategy_version'] == case['new']['version']
        back['based_on_strategy_version'] = case['old']['version']
        assert orig == back
        unlocked = orig['state']['v9_campaign_unlock']['unlocked']
        campaign = orig['state']['campaign_economy']
        assert effective(campaign['requested'],unlocked) == campaign['effective']
        row = dict(seed=case['seed'], arm=case['arm'], unlocked=unlocked, outcomes={}, differences={})
        for arm in case['order']:
            path = OUT / 'responses' / route / f"{case['seed']}-{arm}.json"
            rec = read(path)
            messages = checked_messages(case,arm)
            refsettings = dict(case['original_settings'],model=PROVIDERS[route][1])
            if route == 'minimax': refsettings['temperature'] = 1
            assert rec['settings'] == refsettings and rec['messages_sha256'] == digest(compact(messages))
            assert rec['request_sha256'] == digest(compact(dict(refsettings,messages=messages)))
            answer, error = plan_from(case,rec,orig)
            receipt = (rec.get('reply') or {}).get('id')
            if receipt:
                assert receipt not in ids
                ids.add(receipt)
            if error:
                errors[error] += 1
            row['outcomes'][arm] = dict(receipt=receipt,error=error,proposal=answer,
                    effective=effective(answer,unlocked) if answer else None)
        for kind in ('proposal','effective'):
            row['differences'][kind] = {}
            for arm in ('new','repeat'):
                a,b = (row['outcomes'][v][kind] for v in ('old',arm))
                row['differences'][kind][arm] = diff(a,b) if a and b else None
        rows.append(row)
    result = dict(route=route, unique_receipts=len(ids), scheduled=len(reg['cases'])*3, errors=dict(errors),
                  route_attempts={r:len(list((OUT/'responses'/r).glob('*.json'))) for r in PROVIDERS}, valid_triplets=sum(all(not o['error'] for o in r['outcomes'].values()) for r in rows))
    for kind in ('effective','proposal'):
        d = [r['differences'][kind] for r in rows]
        summary = {}
        for arm in ('new','repeat'):
            valid = [v[arm] for v in d if v[arm] is not None]
            summary[arm] = dict(valid=len(valid),changed=sum(bool(v) for v in valid),total_changed_coordinates=sum(map(len,valid)),
                    changed_by_field=dict(Counter(k for v in valid for k in v)))
        differences = [len(p['new'])-len(p['repeat']) for p in d if None not in (p['new'],p['repeat'])]
        pos,neg = sum(v>0 for v in differences),sum(v<0 for v in differences)
        n=pos+neg
        summary['paired_excess'] = dict(positive=pos,negative=neg,ties=len(differences)-n,mean=statistics.mean(differences) if differences else None,
               sign_p=min(1, 2*sum(math.comb(n,k) for k in range(min(pos,neg)+1))/2**n) if n else 1)
        result[kind] = summary
    write(OUT / 'paired-plans.json',rows)
    write(OUT / 'results.json',result)
    print(json.dumps(result,indent=2))


def verify_native():
    """Compare effective targets to the exact two original pure functions, without loading any returned program."""
    rows = {r['seed']:r for r in read(OUT/'paired-plans.json')}
    checks = 0
    for case in read(OUT/'registration.json')['cases']:
        source = GAMES / f"{case['seed']}-{case['arm']}" / 'source_snapshot/research/red_alert'
        native = {'deepcopy':copy.deepcopy}
        for module, names in [('programmable_command_v8.py',{'CAMPAIGN_STOCKS','normalize_campaign_economy'}),
                              ('programmable_command_v9.py',{'_staged'})]:
            file = source/module
            assert hashlib.sha256(file.read_bytes()).hexdigest() == case['source_sha256'][module]
            tree = ast.parse(file.read_text(encoding='utf8'))
            tree.body = [n for n in tree.body if (isinstance(n,ast.FunctionDef) and n.name in names) or
                         (isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in names)]
            exec(compile(tree,module,'exec'),native)
        assert native['CAMPAIGN_STOCKS'] == FLOORS
        record = rows[case['seed']]
        for answer in record['outcomes'].values():
            if answer['proposal']:
                function = 'normalize_campaign_economy' if record['unlocked'] else '_staged'
                expected,_ = native[function](answer['proposal'])
                assert expected == answer['effective']
                checks += 1
    print(f'{checks} valid proposals agree exactly with the archived native V9 campaign functions.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('freeze','collect','score','verify-native'))
    globals()[parser.parse_args().command.replace('-','_')]()
