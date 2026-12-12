"""Trace accepted old-snapshot replies through the 72 recorded OpenRA matches, offline."""
import hashlib
import gzip
import json
import sys
from collections import Counter, defaultdict
from shared_slot import BASE, read, write

OUT = BASE / 'multiagent-audit'
GAMES = BASE.parent / 'wake-full'


def digest(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def lines(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            yield json.loads(line)


def collect_game(directory):
    seed, arm = directory.name.split('-')
    replies = {}
    for row in lines(directory / 'model-calls.jsonl'):
        if row['role'] == 'strategy':
            continue
        request = json.loads(row['request']['messages'][-1]['content'])
        strategy = request['state']['strategy']
        message = row.get('reply', {}).get('choices', [{}])[0].get('message', {}).get('content') or ''
        message = message.strip()
        if message.startswith('```') and message.endswith('```'):
            message = message.split('\n', 1)[-1][:-3].strip()
        try:
            final = json.loads(message)
        except ValueError:
            final = {}
        code = final.get('python_program') if isinstance(final, dict) else None
        field = 'logistics_directive' if row['role'] == 'logistics' else 'tactical_directive'
        replies[row['request_id']] = dict(provider_id=row.get('reply', {}).get('id'), role=row['role'],
            dispatch=row['observation_tick'], old_objective=strategy.get('objective'),
            old_directive=strategy.get(field), field=field,
            final_source=digest(code) if isinstance(code, str) else None)

    results, strategies, installations, boundaries = {}, [], {}, defaultdict(list)
    evaluations, sent = {}, {}
    task_history, commands = defaultdict(list), defaultdict(list)
    actor_ticks = defaultdict(list)
    effects = defaultdict(list)
    for index, event in enumerate(lines(directory / 'events.jsonl')):
        kind, role, tick = event['kind'], event.get('role'), event.get('tick')
        if kind == 'model_result':
            if role == 'strategy' and event['accepted']:
                strategies.append((event['completion_tick'], event['request_id'],
                                   (event.get('applied_plan') or {}).get('strategy', {})))
            elif event['accepted'] and role in ('tactics', 'logistics'):
                results[event['request_id']] = (event['completion_tick'], event['observation_tick'],
                    event.get('installed_python_programs', {}).get(role, {}))
        elif kind == 'python_program_installed':
            sha = event['source_sha256']
            assert digest(event['source']) == sha
            installations[event['request_id']] = dict(tick=tick, role=role, sha=sha,
                version=event['version'], index=index, origin=event['origin'])
            boundaries[role].append((index, tick))
        elif kind == 'python_program_disabled':
            boundaries[role].append((index, tick))
        elif kind == 'python_program_wake':
            effects[role].append((tick, kind, event['source_sha256']))
        elif kind == 'campaign_economy_normalized' and event.get('origin') == 'model_python_output':
            effects[role].append((tick, kind, None))
        elif kind == 'python_task_activated':
            t = event['task']
            task_history[t['task_id']].append(dict(tick=tick, units=t['unit_ids'], skill=t.get('skill'),
                mode=t['mode'], sha=event['source_sha256'], generation=event['generation']))
            effects[role].append((tick, kind, event['source_sha256']))
        elif kind == 'python_task_deactivated':
            task_history[event['task_id']].append(dict(tick=tick, units=[]))
        elif kind == 'submission':
            for command in event['commands']:
                if command['actor_id']:
                    actor_ticks[command['actor_id']].append(tick)
                if command['actor_id'] and command['action'] in (1, 2):
                    commands[(tick, command['actor_id'])].append(dict(tick=tick, batch=event['submission_id'],
                        engine_acceptance=event['engine_acceptance'], **command))
        elif kind == 'control_state':
            runtime = event['controller'].get('python_runtime', {})
            for owner, program in runtime.get('programs', {}).items():
                rid = program.get('request_id')
                if rid and rid not in evaluations and program.get('last_output') and program['calls'] > program['failures']:
                    evaluations[rid] = dict(tick=tick, role=owner, sha=program['sha256'], request_id=rid,
                        calls=program['calls'], failures=program['failures'], output_keys=sorted(program['last_output']))
            tactics = runtime.get('programs', {}).get('tactics', {})
            if not tactics.get('enabled') or not tactics.get('request_id'):
                continue
            for task, child in runtime.get('task_skills', {}).items():
                for order in child.get('sent', []):
                    if order.get('reported') != 'sent_unconfirmed':
                        continue
                    key = (tactics['request_id'], order['tick'], task, order['unit_id'],
                           tuple(order['target']), order.get('authority'))
                    sent.setdefault(key, (tick, tactics['sha256']))

    rows = []
    for rid, (returned, dispatched, compiled) in results.items():
        q = replies[rid]
        assert q['dispatch'] == dispatched
        updates = [s for s in strategies if dispatched < s[0] < returned]
        if not updates:
            continue
        update_tick, strategy_id, latest = max(updates, key=lambda s: s[0])
        role = q['role']
        old = [q['old_objective'], q['old_directive']]
        new = [latest.get('objective'), latest.get(q['field'])]
        row = dict(request=rid, role=role, received=q['provider_id'], dispatch=dispatched, accepted=returned,
            strategy_update=strategy_id, strategy_tick=update_tick,
            snapshot_fields=[digest(v) if isinstance(v, str) else None for v in old],
            updated_fields=[digest(v) if isinstance(v, str) else None for v in new])
        rows.append(row)
        if not compiled:
            continue
        if compiled.get('unchanged'):
            assert rid not in installations and q['final_source']==compiled['sha256']
            row['unchanged_source'] = compiled['sha256']
            continue
        install = installations[rid]
        assert (install['sha'], install['version'], install['role'], install['tick'], install['origin']) == (
            compiled['sha256'], compiled['version'], role, returned, 'accepted_model_response')
        assert q['final_source'] == compiled['sha256'], (directory.name, rid)
        end = next((t for i, t in boundaries[role] if i > install['index']), None)
        row['install'] = dict(tick=returned, source=compiled['sha256'], final_source=q['final_source'],
                               version=compiled['version'], end_tick_exclusive=end)
        def alive(t):
            return returned < t and (end is None or t < end)
        sampled = evaluations.get(rid)
        if sampled and sampled['sha'] == install['sha'] and sampled['tick'] >= returned:
            row['sampled_evaluation'] = sampled
        for tick, kind, sha in effects[role]:
            if alive(tick) and (sha is None or sha == install['sha']):
                row.setdefault('first_receipts', {}).setdefault(kind, dict(tick=tick, sha=sha))
        if role != 'tactics':
            continue
        for (owner, tick, name, uid, target, authority), (sample, sha) in sorted(sent.items()):
            if owner != rid or not alive(tick) or sha != install['sha'] or not authority:
                continue
            history = [h for h in task_history[name] if h['tick'] <= tick]
            active = history[-1] if history else {}
            if uid not in active.get('units', []) or active.get('sha') != sha or active['tick'] <= returned:
                continue
            # _order in the pinned V5 child emits MOVE for retreat and ATTACK_MOVE
            # for the other recorded authorities. The bridge retains the enum.
            expected = 1 if authority == 'retreat' else 2
            matches = [c for c in commands.get((tick, uid), []) if c['action'] == expected
                       and [c['target_x'], c['target_y']] == list(target)
                       and not c['target_actor_id'] and not c['queued'] and not c['item_type']]
            if len(matches) == 1:
                row['first_matched_order'] = dict(task=name, activation=active, child_sample_tick=sample,
                    program_in_sample=owner, sampled_sha=sha, child_tick=tick, child_actor_id=uid,
                    child_target=list(target), child_authority=authority, submission=matches[0])
                break
    add_positions(directory, rows, actor_ticks)
    return dict(seed=int(seed), arm=arm, rows=rows)


def add_positions(directory, rows, actor_ticks):
    # Descriptive follow-up through 75 ticks, censored before the next order of
    # any kind to this actor. Position changes cannot establish order acceptance.
    windows = []
    for row in rows:
        order = row.get('first_matched_order')
        if not order:
            continue
        tick, uid = order['child_tick'], order['child_actor_id']
        ticks = actor_ticks[uid]
        competing = next((t for t in ticks if t > tick), None)
        follow = dict(same_tick_actor_orders=ticks.count(tick), next_actor_order=competing, samples=[])
        order['position_followup'] = follow
        if follow['same_tick_actor_orders'] == 1:
            end = min(tick + 75, competing-1 if competing is not None else tick+75)
            windows.append((tick, end, uid, follow['samples']))
    if not windows:
        return
    last = max(stop for _, stop, _, _ in windows)
    with gzip.open(directory/'legal-observations.jsonl.gz', 'rt', encoding='utf8') as trace:
        for line in trace:
            view = json.loads(line)
            tick = view['tick']
            if tick > last:
                break
            for start, stop, uid, samples in windows:
                if start <= tick <= stop:
                    unit = next((u for u in view['view']['units'] if u['actor_id']==uid), None)
                    if unit:
                        samples.append([tick,unit['type'],unit['cell_x'],unit['cell_y']])


def extract():
    games = [collect_game(GAMES/f'{seed}-{arm}') for seed in range(880301, 880325)
             for arm in ('periodic', 'event', 'program')]
    write(OUT/'natural-commands.json', games)


def score():
    games = read(OUT/'natural-commands.json')
    assert {(g['seed'],g['arm']) for g in games} == {(s,a) for s in range(880301,880325)
            for a in ('periodic','event','program')} and len(games) == 72
    categories = defaultdict(Counter)
    accepted_ids = set()
    example = None
    for game in games:
        for r in game['rows']:
            assert r['dispatch'] < r['strategy_tick'] < r['accepted'] and r['received']
            accepted_ids.add((game['seed'], game['arm'], r['request']))
            changed = ('unknown' if None in r['updated_fields']+r['snapshot_fields'] else
                       'changed' if r['updated_fields']!=r['snapshot_fields'] else 'unchanged')
            flags = ['accepted']
            if r.get('unchanged_source'):
                flags.append('existing_source_retained')
            install = r.get('install')
            if install:
                assert install['source']==install['final_source'] and install['tick']==r['accepted']
                flags.append('installed')
                witnessed = []
                if 'sampled_evaluation' in r:
                    s = r['sampled_evaluation']
                    assert s['request_id']==r['request'] and s['sha']==install['source'] and s['output_keys']
                    assert s['calls']>s['failures'] and s['tick']>=install['tick']
                    witnessed.append(s['tick'])
                    flags.append('sampled_valid_output')
                for kind, e in r.get('first_receipts', {}).items():
                    assert e['tick']>install['tick'] and (install['end_tick_exclusive'] is None or e['tick']<install['end_tick_exclusive'])
                    if e['sha'] is None:
                        assert kind=='campaign_economy_normalized' and r['role']=='logistics'
                    else:
                        assert e['sha']==install['source']
                    witnessed.append(e['tick'])
                    flags.append(kind)
                if witnessed:
                    flags.append('witnessed_execution')
            order = r.get('first_matched_order')
            if order:
                src, sub = order['activation'], order['submission']
                assert src['sha']==order['sampled_sha']==install['source'] and order['program_in_sample']==r['request']
                assert install['tick']<src['tick']<=order['child_tick']==sub['tick']<=order['child_sample_tick']
                assert install['tick']<order['child_tick'] and (install['end_tick_exclusive'] is None or order['child_tick']<install['end_tick_exclusive'])
                assert order['child_actor_id']==sub['actor_id'] and sub['actor_id'] in src['units']
                assert order['child_target']==[sub['target_x'],sub['target_y']]
                assert sub['action']==(1 if order['child_authority']=='retreat' else 2)
                assert sub['engine_acceptance']=='unknown' and sub['batch']
                flags.append('child_receipt_matched_native_submission')
                follow = order['position_followup']
                samples = follow['samples']
                if samples:
                    assert follow['same_tick_actor_orders']==1
                    assert all(sub['tick']<=x[0]<=sub['tick']+75 for x in samples)
                    assert all(follow['next_actor_order'] is None or x[0]<follow['next_actor_order'] for x in samples)
                    assert all(a[0]<b[0] for a,b in zip(samples,samples[1:]))
                    if samples[0][0]==sub['tick'] and len(samples)>=2:
                        flags.append('position_followup_with_baseline')
                        if any(x[2:]!=samples[0][2:] for x in samples[1:]):
                            flags.append('subsequent_observed_cell_change')
                if example is None:
                    example = dict(seed=game['seed'], arm=game['arm'], **r)
            for group in ('all',r['role'],changed,game['arm']):
                categories[group].update(flags)
    import csv
    with (OUT/'version-crossings.csv').open(newline='',encoding='utf8') as f:
        registered_crossings = {(int(r['seed']),r['wake'],r['id']) for r in csv.DictReader(f)
                                if r['accepted']=='True'}
    assert len(accepted_ids)==categories['all']['accepted'] and accepted_ids==registered_crossings
    result = dict(games=len(games), groups={k:dict(v) for k,v in categories.items()},
                  first_in_seed_arm_request_order=example,
                  scope='A match links a source-identified child order to an identical native submitted order. '
                        'Submissions omit originating request/digest; engine acceptance and use of strategy text are unobserved. '
                        'Position changes before the next actor order are descriptive. Child logs are bounded; '
                        'unmatched cases may still have issued orders.')
    write(OUT/'natural-commands-summary.json', result)
    print(json.dumps(result['groups'], indent=2))


if __name__ == '__main__':
    {'extract':extract, 'score':score}[sys.argv[1]]()
