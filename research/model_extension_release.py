"""Build and independently score the public extension archive."""
import argparse
import csv
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import partial_glm
from pathlib import Path, PurePosixPath
from zipfile import ZipFile,ZIP_DEFLATED
from score_multimodel import read, stream
from multimodel_release import final_only
from model_extension_score import ROOT,BASE,OUT,PAIRED,HIST,schedule


@contextmanager
def work_directory(directory):
    """Keep candidate ZIPs, extracted archives and scorer scratch on the selected volume."""
    if directory is None:
        yield None
        return
    root = Path(directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    previous = {k: os.environ.get(k) for k in ('TEMP','TMP','TMPDIR')}
    old_temp = tempfile.tempdir
    try:
        tempfile.tempdir = str(root)
        for key in previous:
            os.environ[key] = str(root)
        yield root
    finally:
        tempfile.tempdir = old_temp
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def file_sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def publish_checked(candidate, target):
    """Commit a verified candidate atomically even when work and output use different volumes."""
    if candidate.stat().st_dev == target.parent.stat().st_dev:
        candidate.replace(target)
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as local_stage:
        local = Path(local_stage)/target.name
        shutil.copyfile(candidate,local)
        if file_sha(candidate)!=file_sha(local):
            raise ValueError('Verified archive changed during cross-volume publication')
        local.replace(target)

TEAM_STUDIES = ('agent-handoff', 'agent-handoff-minimax', 'multiagent-audit',
                'game-team', 'turnaround-team', 'turnaround-team-qwen35', 'turnaround-interface', 'turnaround-february', 'strategy-revision', 'natural-revision-probe', 'capital-compatibility', 'online-revision-gate', 'online-gate-recovery', 'turnaround-march', 'unlocked-gate', 'natural-unlock-gate', 'minimax-unlocked-gate', 'natural-unlock-minimax')
NEW_REPLAYS = {
    'unlocked-gate': ('UNLOCKED_GATE_RAW', 'compact', 'hashes'),
    'natural-unlock-gate': ('NATURAL_UNLOCK_RAW', 'cases', 'source_sha256'),
    'minimax-unlocked-gate': ('MINIMAX_UNLOCKED_GATE_RAW', 'compact', 'hashes'),
    'natural-unlock-minimax': ('NATURAL_UNLOCK_MINIMAX_RAW', 'cases', 'source_sha256'),
}
MATURE_RESULTS=('summary.json','games.csv','pairs.csv','rejections.csv')
TEAM_GUIDE = """
## Multi-agent studies

Run `python -B research/model_extension_release.py --score-teams` from the unpacked archive.
The offline scorers read the two native handoff cohorts, the historical teammate-exposure
extract, the new full-controller openings, and both historical airline cohorts.
For each airline backend the coverage report distinguishes registered, attempted and
completed cases. Partial collections retain their service receipts and report the available
observations with their denominators. The registered full-cohort estimate requires all cases.
The historical training rows, held-out cases and calibration are included.
The February replication holds January calibration fixed and scores 28 new real model cases alongside all eligible February turns using deterministic benchmarks. Run python -B research/turnaround_february.py score. The separately registered post hoc interface check reuses twelve held-out cases.
Run `python -B research/turnaround_interface.py score` for its paired receiver outputs.
The new-old commissioning branches and the natural prompt revision probe have separate ledgers: run strategy_revision.py score, strategy_revision.py recovery score, natural_revision_probe.py score and natural_handoff.py score from research. The signed-project replay, frozen-program evaluator and prospective online version-gate comparison each have an offline scorer (capital_compatibility.py score, natural_program_probe.py score, online_revision_gate.py score). The midgame authority audit, two-map live refresh comparison and third-month forecast test use midgame-handoff.py score, online_gate_recovery.py score and turnaround_march.py score. The directive-ablation opening replays are under `multi-model/game-team-runs`. The handoff
episodes store both boards' native positions, received messages and movement commands.
The model ledgers preserve submitted messages, final model responses and token counts.
The unlocked-economy study uses `unlocked_gate_score.py score` for the paired game endpoints
and `unlocked_effect.py score` for the order and asset evidence. Recompute the five
historical target changes separately with `unlocked_effect.py history_score`.
The earlier 36 online openings are rescored by `unlocked_effect.py previous_score`.
The uninterrupted stock-opening cohort has a separate registration and endpoint
scorer, `natural_unlock_cohort.py score`.
The MiniMax mature and uninterrupted cohorts each have a separate seed ledger.
Their scorer arguments and raw-data directory variables are listed in REPRODUCE.md.
"""


def public_record(value):
    if isinstance(value, list):
        return [public_record(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        name = key.lower()
        if name in ('api_key', 'apikey', 'access_token', 'authorization_header',
                    'reasoning_content', 'reasoning_details', 'thinking_blocks',
                    'redacted_thinking') or (name in ('reasoning', 'thinking', 'analysis') and
                                              isinstance(item, (str, dict, list))):
            continue
        if name == 'model' and isinstance(item, str) and ('\\' in item or item.startswith(('/', './', '~/')) or re.match(r'^[A-Za-z]:/',item)):
            item = item.replace('\\', '/').rsplit('/', 1)[-1]
        elif name == 'content' and isinstance(item, str):
            if '</think>' in item:
                item = item.rsplit('</think>', 1)[-1].lstrip()
            if '<think>' in item:
                item = item.partition('<think>')[0]
        result[key] = public_record(item)
    return result


def team_files(put, cp, obj, snapshots, only_new=False):
    cp(ROOT / 'REPRODUCE.md')
    scripts=('unlocked_gate','unlocked_gate_score','unlocked_effect','unlocked_program_effect','unlocked_refresh_trace','unlocked_directive_targets','unlocked_trace_figure',
             'natural_unlock_cohort','minimax_unlocked_gate','partial_glm')
    if not only_new:
        scripts+=('agent_handoff','agent_handoff_score','agent_service','multiagent_audit','game_team',
                  'turnaround_team','turnaround_interface','turnaround_february','natural_handoff','strategy_revision',
                  'natural_revision_probe','natural_program_probe','midgame-handoff','capital_compatibility',
                  'online_revision_gate','online_gate_recovery','turnaround_march','team_figure')
        for script in sorted((ROOT/'research').glob('game_team_*.py')):
            cp(script)
    for script in scripts:
        cp(ROOT / 'research' / (script + '.py'))
    for study in (NEW_REPLAYS if only_new else TEAM_STUDIES):
        folder = OUT / study
        if not folder.is_dir():
            raise FileNotFoundError(folder)
        for path in sorted(folder.rglob('*')):
            if study in partial_glm.STUDIES and path.parent==folder and path.name in (*partial_glm.OUTPUTS,partial_glm.SNAPSHOT):
                continue
            if study in snapshots and path.parent==folder and path.name in MATURE_RESULTS:
                continue
            if study in NEW_REPLAYS and path.name == 'replay-index.json':
                continue
            if (study in NEW_REPLAYS or study in ('strategy-revision','capital-compatibility','online-revision-gate','online-gate-recovery')) and 'runs' in path.relative_to(folder).parts:
                continue
            if study == 'capital-compatibility' and path.suffix == '.orarep' and path.parent.name == 'replays':
                cp(path)
                continue
            if not path.is_file():
                continue
            evaluator = study == 'natural-revision-probe' and path.name in ('program-runtime.py', 'program-economy.py')
            if not evaluator and path.suffix not in ('.json', '.jsonl', '.gz', '.csv', '.md'):
                continue
            if path.suffix == '.jsonl':
                rows = [public_record(json.loads(line)) for line in path.read_bytes().splitlines() if line.strip()]
                put(path.relative_to(ROOT), b''.join(obj(row) + b'\n' for row in rows))
            elif path.suffix == '.json':
                data = read(path)
                cleaned = public_record(data)
                if cleaned != data:
                    put(path.relative_to(ROOT), obj(cleaned))
                else:
                    cp(path)
            else:
                cp(path)
        if study in snapshots:
            put((folder/partial_glm.SNAPSHOT).relative_to(ROOT),obj(snapshots[study]))
    historical = Path(os.environ.get('UNLOCKED_FIXTURE_SOURCE',OUT/'online-gate-recovery/runs'))
    for fixture in sorted((OUT/'unlocked-gate').glob('*.fixture.json')):
        run = read(fixture)['source']
        source = historical/run/'legal-observations.jsonl.gz'
        key = (OUT/'unlocked-gate/fixture-sources'/run/source.name).relative_to(ROOT)
        put(key,source.read_bytes())
    if only_new:
        return
    runs = BASE / 'game-team-runs'
    spec = read(OUT / 'game-team' / 'registration.json')
    for seed in spec['seeds']:
        for arm in spec['arms']:
            folder = runs / f'{seed}-{arm}'
            for name in ('report.json', 'manifest.json'):
                row = read(folder / name)
                for key in ('runtime_lock', 'runtime_check', 'engine_command', 'engine_pid', 'source_snapshot'):
                    row.pop(key, None)
                for item in [row.get('observation_trace') or {}, *(row.get('replays') or [])]:
                    if 'path' in item:
                        item['path'] = item['path'].replace('\\', '/').rsplit('/', 1)[-1]
                put((folder / name).relative_to(ROOT), obj(public_record(row)))
            for name in ('events.jsonl', 'model-calls.jsonl'):
                rows = (obj(public_record(row)) + b'\n' for row in stream(folder, name))
                put((folder / name).relative_to(ROOT), b''.join(rows))
            cp(folder / 'legal-observations.jsonl.gz')
            for path in sorted(folder.glob('research-*.json')):
                put(path.relative_to(ROOT), obj(public_record(read(path))))
            replays = sorted(folder.rglob('*.orarep'))
            if not replays:
                raise FileNotFoundError(f'No native replay in {folder.name}')
            for path in replays:
                cp(path)


def new_replay_records(study, get, snapshot=None):
    """Read the positional case and source-replay locks from distributed evidence."""
    _, bank, field = NEW_REPLAYS[study]
    registration = json.loads(get('registration.json'))
    case_rows = {}
    for case in registration['cases']:
        for arm in case['order']:
            name = f"{case['seed']}-{arm}"
            if snapshot is not None and snapshot['runs'][name]['state']=='not_started_at_cutoff':
                case_rows[name] = {'phase':'registered','status':'not_started_at_cutoff','report_sha256':None,'replays':{}}
                continue
            evidence = json.loads(gzip.decompress(get(f'{bank}/{name}.json.gz')))
            if (evidence['seed'],evidence['arm']) != (case['seed'],arm):
                raise ValueError('Wrong replay case: '+name)
            if study=='natural-unlock-minimax' and evidence.get('schema')!=3:
                raise ValueError('Continuous MiniMax native evidence requires schema 3: '+name)
            if 'minimax' in study and (not evidence[field].get('report.json') or
                    evidence['status'] in ('','no_report','running','starting','launching')):
                raise ValueError('MiniMax assignment has no finalized native report: '+name)
            locks = {p:h for p,h in evidence[field].items() if p.endswith('.orarep')}
            if evidence['status'] in ('registered_horizon','terminal_state','terminal_observation') and not locks:
                raise ValueError('Observed endpoint without a replay lock: '+name)
            case_rows[name] = {'phase':'registered','status':evidence['status'],
                               'report_sha256':evidence[field].get('report.json'),'replays':locks}
    if study == 'unlocked-gate':
        for pilot in json.loads(get('pilots.json')):
            case_rows[pilot['run']] = {'phase':'pilot','report_sha256':pilot['report_sha256']}
    return case_rows


def add_new_replays(put, obj, snapshots):
    for study, (variable, _, _) in NEW_REPLAYS.items():
        folder = OUT/study
        raw = Path(os.environ[variable]) if variable in os.environ else folder/'runs'
        if not raw.is_dir():
            raise FileNotFoundError(f'Set {variable} to the native run directory for {study}.')
        if study=='natural-unlock-minimax':
            note=read(folder/'compile-interruption.json')
            case=raw/f"{note['seed']}-{note['arm']}"
            response=case/(note['request_id']+'-response.json')
            report=read(case/'report.json')
            with (case/'model-calls.jsonl').open(encoding='utf8') as stream:
                matches=[r for r in map(json.loads,stream) if r['request_id']==note['request_id']]
            if (file_sha(response)!=note['normalized_response_sha256'] or
                    hashlib.sha256(read(response)['python_program'].encode('utf8')).hexdigest()!=note['returned_program_utf8_sha256'] or
                    report.get('error')!=note['reported_error'] or len(matches)!=1 or
                    matches[0]['http_status']!=note['http_status'] or matches[0]['role']!=note['role'] or
                    matches[0]['observation_tick']!=note['request_observation_tick'] or
                    hashlib.sha256(matches[0]['reply']['id'].encode()).hexdigest()!=note['receipt_id_sha256']):
                raise ValueError('Compile-interruption evidence differs from original response or game report')
        registered = new_replay_records(study,lambda name:(folder/name).read_bytes(),snapshots.get(study))
        # Search the whole native root to avoid dropping a pilot or an extra attempt.
        found = {}
        for replay in raw.rglob('*.orarep'):
            key = replay.relative_to(raw)
            found.setdefault(key.parts[0],{})[key.relative_to(key.parts[0]).as_posix()] = replay
        if set(found)-set(registered):
            raise ValueError('Native replay outside the registered case and pilot ledgers: '+str(sorted(set(found)-set(registered))))
        prefix = folder.relative_to(ROOT)
        for name,case in registered.items():
            matches = found.get(name,{})
            report = raw/name/'report.json'
            if case['report_sha256'] and file_sha(report)!=case['report_sha256']:
                raise ValueError('Native report differs from the compact evidence: '+name)
            actual = {p:file_sha(path) for p,path in sorted(matches.items())}
            reported = [entry['sha256'] for entry in read(report).get('replays',[])] if case['report_sha256'] else []
            if not set(reported) <= set(actual.values()):
                raise ValueError('Native report lists a replay absent from the source directory: '+name)
            if case['phase'] == 'pilot':
                # The frozen pilots.json locks the original report containing the replay digests.
                if not reported or sorted(actual.values())!=sorted(reported):
                    raise ValueError('Pilot replay does not match native report: '+name)
                case['replays'] = actual
            elif actual != case['replays']:
                raise ValueError('Native replay set differs from the compact evidence: '+name)
            for p, path in sorted(matches.items()):
                put(prefix/'replays'/name/p,path.read_bytes())
        put(prefix/'replay-index.json',obj(registered))


def verify_new_replays(archive):
    names = set(archive.namelist())
    full = any(n.startswith('multi-model/film-example/') for n in names)
    for study in NEW_REPLAYS:
        prefix = 'multi-model/model-extension/'+study+'/'
        if prefix+'registration.json' not in names:
            continue  # Allow verification of earlier releases.
        get = lambda name:archive.read(prefix+name)
        snapshot = json.loads(get(partial_glm.SNAPSHOT)) if prefix+partial_glm.SNAPSHOT in names else None
        if snapshot and study not in partial_glm.STUDIES:
            raise ValueError('The partial snapshot option is restricted to GLM.')
        expected = new_replay_records(study,get,snapshot)
        if study=='natural-unlock-minimax':
            note=json.loads(get('compile-interruption.json'))
            run=f"{note['seed']}-{note['arm']}"
            case=json.loads(gzip.decompress(get('cases/'+run+'.json.gz')))
            receipt=next(r for r in case['receipts'] if r['request']==note['request_id'])
            observed={r['id'] for r in case['replies']}
            missing=[r['request'] for r in case['receipts'] if r['request'] not in observed]
            if (note['native_game_complete'] or case['status']!='failed' or case['failure_type']!=note['error_type'] or
                    note['native_report_sha256']!=case['source_sha256']['report.json'] or case['last_native_tick']!=note['engine_last_observed_tick'] or
                    hashlib.sha256(receipt['id'].encode()).hexdigest()!=note['receipt_id_sha256'] or
                    len(case['receipts'])!=note['receipt_count'] or len(case['replies'])!=note['controller_result_count'] or
                    missing!=note['received_without_controller_result'] or
                    '<task-program-'+note['returned_program_utf8_sha256'][:12]+'>' not in note['reported_error']):
                raise ValueError('Compile-interruption source and native receipt trace disagree')
        index = json.loads(get('replay-index.json'))
        if set(index)!=set(expected):
            raise ValueError('Replay index does not cover registered runs: '+study)
        wanted = {}
        for run,row in expected.items():
            recorded = index[run]
            if any(recorded[k]!=v for k,v in row.items()):
                raise ValueError('Replay index disagrees with compact record: '+run)
            for name,h in recorded['replays'].items():
                path = PurePosixPath(name)
                if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name or not name.endswith('.orarep'):
                    raise ValueError('Invalid relative native replay name: '+name)
                wanted[prefix+'replays/'+run+'/'+name] = h
        present = {name for name in names if name.startswith(prefix+'replays/') and name.endswith('.orarep')}
        if not present <= wanted.keys() or (full and present!=wanted.keys()):
            raise ValueError('Packaged native replay set disagrees with index: '+study)
        for name in sorted(present):
            if hashlib.sha256(archive.read(name)).hexdigest()!=wanted[name]:
                raise ValueError('Packaged native replay differs from its source digest: '+name)


def check_registration_locks(root):
    studies = root/'multi-model/model-extension'
    base = studies/'unlocked-gate'
    natural = studies/'natural-unlock-gate'
    runner = root/'research/unlocked_gate.py'
    minimax = root/'research/minimax_unlocked_gate.py'
    checks = []
    if base.exists():
        spec = read(base/'registration.json')
        checks.append((runner,spec['program_sha256_at_registration']))
        checks.extend((base/(name+'.fixture.json'),digest) for name,digest in spec['fixtures'].items())
        for name in spec['fixtures']:
            fixture = read(base/(name+'.fixture.json'))
            observations = base/'fixture-sources'/fixture['source']/'legal-observations.jsonl.gz'
            if not observations.exists():
                observations = studies/'online-gate-recovery/runs'/fixture['source']/observations.name
            checks.append((observations,fixture['source_observations_sha256']))
            with gzip.open(observations,'rt',encoding='utf8') as stream:
                row = next((r for r in map(json.loads,stream) if r['tick']==fixture['tick']),None)
            if row is None:
                raise ValueError('Source tick absent from registered scenario: '+name)
            source_roster = Counter((group,a['type']) for group in ('units','buildings') for a in row['view'][group])
            initial_roster = Counter((a['group'],a['kind']) for a in fixture['roster'])
            if source_roster!=initial_roster:
                raise ValueError('Scenario roster differs from historical native observation: '+name)
    if natural.exists():
        note = read(natural/'pre-run-clarification.json')
        checks.extend(((runner,note['native_runner_sha256']),(natural/'registration.json',note['prior_sha256'])))
    if (studies/'minimax-unlocked-gate').exists():
        spec = read(studies/'minimax-unlocked-gate/registration.json')
        directive = read(studies/'minimax-unlocked-gate/directive-target-protocol.json')
        checks.extend(((runner,spec['base_runner_sha256']),(minimax,spec['runner_sha256']),
                       (base/'registration.json',spec['baseline_registration']),
                       (root/'research/unlocked_directive_targets.py',directive['scorer_sha256'])))
        checks.extend((base/(name+'.fixture.json'),digest) for name,digest in spec['fixtures'].items())
    if (studies/'natural-unlock-minimax').exists():
        spec = read(studies/'natural-unlock-minimax/registration.json')
        checks.extend(((runner,spec['native_parent_sha256']),(minimax,spec['runner_sha256']),
                       (natural/'registration.json',spec['previous_protocol_sha256'])))
    for source,digest in checks:
        if file_sha(source)!=digest.lower():
            raise ValueError('Source differs from preregistration: '+source.name)


def airline_outputs(root, backend):
    """Count all registered cases and all logged attempts, including unfinished prefixes."""
    folder = root / 'multi-model/model-extension' / (
        'turnaround-team' if backend == 'minimax' else 'turnaround-team-' + backend)
    cases = read(folder / 'cases.json')
    finished = []
    by_day = Counter()
    prefixes = 0
    calls = 0
    replies = 0
    usable_replies = 0
    expected = Counter(c['day'] for c in cases)
    for case in cases:
        stem = hashlib.sha256(case['id'].encode()).hexdigest()[:16]
        log = folder / (stem + '.jsonl')
        rows = [json.loads(line) for line in log.read_bytes().splitlines() if line.strip()] if log.exists() else []
        if any(r['context']['case'] != case['id'] for r in rows):
            raise ValueError(f'Unexpected case in {log.name}')
        calls += len(rows)
        replies += sum(bool(r.get('reply', {}).get('id')) for r in rows)
        usable_replies += sum(bool(r.get('reply', {}).get('id') and r.get('choice')) for r in rows)
        if (folder / (stem + '.json')).is_file():
            if not rows:
                raise ValueError(f'Missing receipts for {stem}')
            finished.append((case, stem))
            by_day[case['day']] += 1
        elif rows:
            prefixes += 1
    completed_days = sorted(day for day in expected if by_day[day] == expected[day])
    coverage = dict(registered=len(cases), completed=len(finished), completed_days=completed_days,
                    registered_days=len(expected), unfinished_with_receipts=prefixes,
                    unstarted=len(cases)-len(finished)-prefixes, attempts=calls, replies=replies,
                    missing_receipts=calls-replies, usable_replies=usable_replies,
                    returned_without_usable_choice=replies-usable_replies)
    script = root / 'research/turnaround_team.py'
    env = dict(os.environ, TURNAROUND_BACKEND=backend)
    if len(finished) == len(cases):
        subprocess.run([sys.executable, '-B', str(script), 'score'], cwd=root, env=env, check=True)
        outputs = ['summary.json', 'scores.csv', 'calibration.json']
    else:
        outputs = ['calibration.json']
        subprocess.run([sys.executable, '-B', str(script), 'fit'], cwd=root, env=env, check=True)
        # Run the same scorer on complete cases in a temporary directory. The full
        # registration and collected records are kept intact in the published folder.
        if finished:
            with tempfile.TemporaryDirectory() as tmp:
                subset = Path(tmp)
                (subset/'cases.json').write_text(json.dumps([c for c, _ in finished]), encoding='utf8')
                shutil.copyfile(folder/'training.csv.gz', subset/'training.csv.gz')
                for _, stem in finished:
                    for suffix in ('.json', '.jsonl'):
                        shutil.copyfile(folder/(stem+suffix), subset/(stem+suffix))
                entry = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                         "import turnaround_team as t; t.OUT=Path(sys.argv[2]); t.score()")
                subprocess.run([sys.executable, '-B', '-c', entry, str(script.parent), str(subset)],
                               cwd=root, env=env, check=True)
                for name in ('summary.json', 'scores.csv'):
                    target = 'partial-' + name
                    shutil.copyfile(subset/name, folder/target)
                    outputs.append(target)
    from shared_slot import write
    write(folder/'coverage.json', coverage)
    return [folder/name for name in [*outputs, 'coverage.json']]


def score_teams(root):
    folder = root / 'multi-model/model-extension'
    outputs = []
    for study in ('agent-handoff', 'agent-handoff-minimax'):
        subprocess.run([sys.executable, '-B', 'research/agent_handoff_score.py', study],
                       cwd=root, check=True)
        outputs.extend(folder/study/n for n in ('episodes.csv', 'handoffs.csv', 'summary.json', 'factor-difference.json'))
    for script, operation in [('multiagent_audit', 'score'), ('game_team', 'extract'), ('game_team', 'score')]:
        subprocess.run([sys.executable, '-B', 'research/'+script+'.py', operation], cwd=root, check=True)
    outputs.extend(folder/'multiagent-audit'/n for n in ('version-crossings.csv', 'summary.json'))
    outputs.extend(folder/'game-team'/n for n in ('episodes.csv', 'provider-audit.csv', 'build-orders.csv', 'summary.json'))
    subprocess.run([sys.executable, '-B', 'research/natural_handoff.py', 'score'], cwd=root, check=True)
    outputs.append(folder/'multiagent-audit'/'natural-commands-summary.json')
    if (folder/'turnaround-team').is_dir():
        for backend in ('minimax', 'qwen35'):
            outputs.extend(airline_outputs(root, backend))
        subprocess.run([sys.executable, '-B', 'research/turnaround_interface.py', 'score'], cwd=root, check=True)
        outputs.extend(folder/'turnaround-interface'/n for n in ('scores.csv','summary.json'))
        subprocess.run([sys.executable, '-B', 'research/turnaround_february.py', 'score'], cwd=root, check=True)
        outputs.extend(folder/'turnaround-february'/n for n in ('scores.csv','summary.json','population-summary.json'))
        subprocess.run([sys.executable, '-B', 'research/turnaround_march.py', 'score'], cwd=root, check=True)
        outputs.extend(folder/'turnaround-march'/n for n in ('scores.csv', 'summary.json'))
    for variant in ([], ['recovery']):
        subprocess.run([sys.executable, '-B', 'research/strategy_revision.py', *variant, 'score'], cwd=root, check=True)
        resultdir = folder/'strategy-revision'
        if variant:
            resultdir = resultdir/'minimax-recovery'
        outputs.extend(resultdir/n for n in ('branches.csv','receipts.csv','summary.json'))
    subprocess.run([sys.executable, '-B', 'research/strategy_revision.py', 'recovery','score_hold'], cwd=root, check=True)
    outputs.extend(folder/'strategy-revision'/'minimax-recovery'/n for n in ('version-gate.csv','version-gate.json'))
    subprocess.run([sys.executable, '-B', 'research/natural_revision_probe.py', 'score'], cwd=root, check=True)
    outputs.extend(folder/'natural-revision-probe'/n for n in ('paired-plans.json','results.json'))
    for script, study, names in (
            ('online_gate_recovery', 'online-gate-recovery', ('games.csv', 'receipts.csv', 'phases.csv', 'executions.csv', 'rejections.csv', 'paired-seeds.csv', 'terminal-ranking.csv', 'summary.json')),
            ('midgame-handoff', 'multiagent-audit', ('midgame-results.json',)),
            ('natural_program_probe', 'natural-revision-probe', ('program-points.json', 'program-results.json')),
            ('capital_compatibility', 'capital-compatibility', ('branches.csv', 'summary.json')),
            ('online_revision_gate', 'online-revision-gate', ('openings.csv', 'arrivals.csv', 'summary.json'))):
        subprocess.run([sys.executable, '-B', 'research/' + script + '.py', 'score'], cwd=root, check=True)
        outputs.extend(folder/study/n for n in names)
    unlocked = folder/'unlocked-gate'
    check_registration_locks(root)
    if unlocked.exists():
        if (unlocked/partial_glm.SNAPSHOT).is_file():
            subprocess.run([sys.executable,'-B','research/partial_glm.py',unlocked.name],cwd=root,check=True)
            outputs.extend(unlocked/n for n in partial_glm.OUTPUTS)
        else:
            subprocess.run([sys.executable, '-B', 'research/unlocked_gate_score.py', 'score'], cwd=root, check=True)
            outputs.extend(unlocked/n for n in MATURE_RESULTS)
        for operation, name in (('history_score', 'decision-effect-history-results.json'),
                                ('previous_score', 'decision-effect-previous-results.json'),
                                ('score', 'decision-effect-results.json')):
            subprocess.run([sys.executable, '-B', 'research/unlocked_effect.py', operation], cwd=root, check=True)
            outputs.append(unlocked/name)
    if (folder/'natural-unlock-gate'/partial_glm.SNAPSHOT).is_file():
        subprocess.run([sys.executable,'-B','research/partial_glm.py','natural-unlock-gate'],cwd=root,check=True)
        outputs.extend(folder/'natural-unlock-gate'/n for n in partial_glm.OUTPUTS)
    elif (folder/'natural-unlock-gate').exists():
        subprocess.run([sys.executable, '-B', 'research/natural_unlock_cohort.py', 'score'], cwd=root, check=True)
        outputs.append(folder/'natural-unlock-gate'/'summary.json')
    locked = folder/'minimax-unlocked-gate'
    if locked.exists():
        subprocess.run([sys.executable, '-B', 'research/unlocked_gate_score.py', 'score','--out',str(locked)],cwd=root,check=True)
        outputs.extend(locked/n for n in MATURE_RESULTS)
        subprocess.run([sys.executable, '-B', 'research/unlocked_effect.py', 'score','--suite-dir',str(locked)],cwd=root,check=True)
        outputs.append(locked/'decision-effect-results.json')
    if (folder/'natural-unlock-minimax').exists():
        subprocess.run([sys.executable, '-B', 'research/natural_unlock_cohort.py', 'score','--study','natural-unlock-minimax'],cwd=root,check=True)
        outputs.append(folder/'natural-unlock-minimax'/'summary.json')
    for study in NEW_REPLAYS:
        if (folder/study).exists():
            subprocess.run([sys.executable, '-B','research/unlocked_program_effect.py','score',
                            '--suite-dir',str(folder/study)],cwd=root,check=True)
            outputs.append(folder/study/'program-effect-results.json')
            if NEW_REPLAYS[study][1]=='compact':
                subprocess.run([sys.executable,'-B','research/unlocked_refresh_trace.py','score',
                                '--suite-dir',str(folder/study)],cwd=root,check=True)
                outputs.append(folder/study/'refresh-execution-results.json')
            if 'minimax' in study:
                subprocess.run([sys.executable,'-B','research/unlocked_directive_targets.py','score',
                                '--suite-dir',str(folder/study)],cwd=root,check=True)
                outputs.append(folder/study/'directive-target-results.json')
    return outputs


def legacy_member(key):
    return not any(key.startswith('multi-model/model-extension/'+s+'/') for s in NEW_REPLAYS)


def checked_base_entries(archive):
    hashes={}
    for line in archive.read('SHA256SUMS.txt').decode().splitlines():
        digest,name=line.split('  ',1)
        path=PurePosixPath(name)
        if name in hashes or path.is_absolute() or '..' in path.parts or ':' in name or '\\' in name:
            raise ValueError('Invalid base archive member: '+name)
        hashes[name]=digest
    if set(hashes)!=set(archive.namelist())-{'SHA256SUMS.txt'} or len(hashes)+1!=len(archive.namelist()):
        raise ValueError('Base archive manifest differs from the archived file set')
    for name,digest in hashes.items():
        data=archive.read(name)
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('Base archive checksum mismatch: '+name)
        yield name,data


def stage_team_files(put, obj, snapshots, baseline=None):
    with tempfile.TemporaryDirectory() as temp:
        stage = Path(temp)
        published = set()
        def stage_bytes(key, data):
            path = stage/key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            published.add(Path(key))
        def stage_copy(path):
            stage_bytes(path.relative_to(ROOT), path.read_bytes())
        if baseline:
            with ZipFile(baseline) as prior:
                for name,data in checked_base_entries(prior):
                    if legacy_member(name):
                        stage_bytes(name,data)
            published.clear()
        team_files(stage_bytes, stage_copy, obj, snapshots,only_new=bool(baseline))
        # Scorers run using the snapshot. Shared imports are already distributed
        # by make() and are only needed here to execute the isolated test.
        for source in (ROOT/'research').glob('*.py'):
            target = stage/'research'/source.name
            if not target.exists():
                shutil.copyfile(source, target)
        precomputed = {p: (stage/p).read_bytes() for p in published if p.suffix in ('.csv','.json')
                       and (p.parent.name in NEW_REPLAYS or p.name in ('summary.json', 'episodes.csv',
                            'provider-audit.csv','build-orders.csv','version-crossings.csv','handoffs.csv',
                            'scores.csv','calibration.json'))}
        for output in score_teams(stage):
            key = output.relative_to(stage)
            if key in precomputed and precomputed[key] != output.read_bytes():
                raise ValueError(f'Archived raw inputs disagree with scored output: {key}')
            if not baseline or not legacy_member(key.as_posix()):
                published.add(key)
        for key in sorted(published):
            put(key, (stage/key).read_bytes())

def make(dest, allow_pending_glm=False, main_pdf=None, baseline=None, supplement_pdf=None):
    snapshots = {}
    cutoff = datetime.now(timezone.utc).isoformat()
    for study,(variable,bank,_) in NEW_REPLAYS.items():
        folder = OUT/study
        registration = read(folder/'registration.json')
        missing = [f"{c['seed']}-{arm}" for c in registration['cases'] for arm in c['order']
                   if not (folder/bank/f"{c['seed']}-{arm}.json.gz").is_file()]
        if missing:
            if not allow_pending_glm or study not in partial_glm.STUDIES:
                raise ValueError(f'{study} still lacks {len(missing)} registered native records.')
            raw = Path(os.environ[variable]) if variable in os.environ else folder/'runs'
            snapshots[study] = partial_glm.capture(folder,raw,cutoff)
    sealed=[]
    def obj(x):return json.dumps(x,ensure_ascii=False,separators=(',',':')).encode()
    with ZipFile(dest,'w',ZIP_DEFLATED,compresslevel=4) as z:
        def put(k,v):
            key=str(k).replace('\\','/')
            z.writestr(key,v);sealed.append((key,hashlib.sha256(v).hexdigest()))
        def cp(p):put(p.relative_to(ROOT),p.read_bytes())
        txt="""# SuperAgent native resource and backend study
This extension contains the native match outcomes, role programs, provider receipts, per-request dispatch/return records, and native Red Alert replays for the expanded comparison. The same 24 historical GLM autonomous starts are included for paired scoring. The complete earlier three-wake ledger remains in the separate wake study archive. The complete filmed native match is stored under multi-model/film-example and excluded from formal comparisons. The three wake timelines in the film are earlier full-match request histories on the same map seed. A separate fixed-prompts extension adds 48 DeepSeek queries on the original 48 role inputs. Its answer comparison is scored independently of the 288 native interventions. Its cost and all funded DeepSeek technical repeats are included in the amended cumulative cash ceiling.

## Rescore offline
From this directory, run each command below.

```sh
python -B research/model_extension_score.py
python -B research/factor_replay.py score
python -B research/factor_confirmation.py score
python -B research/backend_prompts.py score
```
 They use the Python standard library. Use python -B research/model_extension_paper.py to rebuild the main new figure and result sections with matplotlib. Native game execution uses the upstream assets and pinned engine specified in the previous release. Running new online games requires the user's own provider accounts. The verified video is distributed as an MP4. Its final Chinese subtitles, edit decision list, camera frame-to-tick mapping, game recording scripts and raw native camera take are included here.

## Statistics and attribution
matches.csv gives all conditions and calls.csv lists individual requests. The primary endpoint is a win before 50 minutes. Reaching the time cap records an observed nonwin. An infrastructure interruption leaves the win outcome unknown and contributes zero wins to the registered first-attempt analysis. Model service includes the deployed provider and decoding settings. DeepSeek admission used the original 20-CNY global cap and its logged increases to 35 and 36.33 CNY and conservative 2-CNY game reservations. The fixed first ten and the budget-adaptive remainder appear in the registration. Costs reported as upper bounds are not invoices. The first distinct production tick compares the ordered item/action sequences of same-seed runs to resident (actions 6, 7, 11); it ignores timing jitter and censors a common prefix if either stream ends. Orders are submissions and their acceptance by the game is not acknowledged. Source linkage is offered both at identical ticks and for exactly one firing of the installed source between two consecutive dispatches of the same role. Wake registrations can survive the role cooldown. Last-call times and accepted plans are not measures of strategic correctness.

The controlled task table includes 144 native one-call courier episodes using 54 archived IDs (one for each original seed, scheduler and backend) and clearly marked correct-answer oracle controls. No new provider requests are attributed to replay or oracle arms. The scoring code rechecks role positions at each native game sample. Factor effects use equal weights for the two policies, two delays, and the as-produced versus corrected-answer conditions. The three services have equal weight within the as-produced group. A registered held-out confirmation runs 288 native episodes on 24 fresh seeds, adding 96 unique real API requests to build a two-model, role-indexed answer bank. The same captured answer is replayed at both delays whenever the selected role agrees. contrasts.json reports the two registered seed-level comparisons.
"""
        txt+="\n## Interrupted games and service coverage\nThe primary ledger retains each registered first attempt. Technical repeats address missing native endpoints. After the observed Go quota outage, a separate registered sensitivity analysis repeats an effective Go run with HTTP 429 and zero model replies. effective-matches.csv identifies the attempt used for every seed and condition. Each ledger counts model replies separately from wins. backend-completion.csv gives the selected source attempt, endpoint, calls and service route for all four controllers on each of the 24 seeds. host-restart-attempts.csv lists supplemental attempts interrupted by a host restart. The balance amendment and the original fixed ten DeepSeek starts are recorded under paired.\n"
        txt+="\n## Shared last-call experiments\nRun python -B research/shared_slot.py score and python -B research/independent_slot.py score for paired native goal holds. Run python -B research/dispatch_sensitivity.py for calibration, backend interactions and seed-paired opening intervals. python -B research/dispatch_paper.py then regenerates the shared-slot paper sections and abstract. The independent-slot directory contains every prespecified schedule and both measured alternatives whenever the compared rules disagreed.\n"
        txt+="\nThe resident-slot, resident-controls, field-slot and field-admission directories contain the moving courier branches, physical counterfactual controls, live economic dispatch and full-game admission audit. Run the matching Python script in research with the score argument (use underscores in script names). The expanded opening experiments retain 88 native opening replays (40 Crossfire admission and lookup runs, 32 map-transfer runs and 16 paired commitment-timing interventions). Run research/renewal_test.py score, research/commit_window.py score, research/field_slot.py local_score, research/field_transfer.py score and research/actuator_audit.py score for these follow-ups.\n"
        txt+='\nThe queue-window extension adds 72 native opening branches. Run python -B research/queue_window.py score, python -B research/queue_window.py field_score and python -B research/placement_window.py score to reproduce forecasts and decisions. Registration-initial preserves a pre-acquisition correction to the first uninitialized native queue counter.\n'
        txt+='\nThe live-window study adds 48 unmodified-map openings with two competing consultation types, real local model service and zero-call lookup. Run python -B research/live_window.py score.\n'
        snapshot_guide=''
        if snapshots:
            snapshot_guide='\n## GLM collection at the archive cutoff\n'
            for study,snapshot in snapshots.items():
                n=sum(v['state']=='recorded' for v in snapshot['runs'].values())
                snapshot_guide+=f"\n{study} contains {n} native records from {len(snapshot['runs'])} assigned starts at {snapshot['utc']}. Run `python -B research/partial_glm.py {study}` for coverage, seed-paired endpoints and full-assignment bounds.\n"
        put('README.md',(txt + TEAM_GUIDE + snapshot_guide).encode())
        manuscript = main_pdf or ROOT.parent/'SuperAgent-OpenRA-ICAPS.pdf'
        manuscript_bytes = manuscript.read_bytes()
        put('paper/SuperAgent-OpenRA-ICAPS.pdf',manuscript_bytes)
        put('paper/main.pdf',manuscript_bytes)
        supplement = supplement_pdf or ROOT/'paper/execution-supplement.pdf'
        put('paper/execution-supplement.pdf',supplement.read_bytes())
        stage_team_files(put, obj, snapshots, baseline)
        add_new_replays(put, obj, snapshots)
        if baseline:
            cp(ROOT/'research/model_extension_release.py')
            for p in sorted((ROOT/'paper').iterdir()):
                if p.suffix in ('.tex','.bib','.bbl','.bst','.sty','.pdf') and p.name not in ('supplement.pdf','main.pdf','execution-supplement.pdf','SuperAgent-OpenRA-ICAPS.pdf'):
                    cp(p)
            replacements={k for k,_ in sealed}
            with ZipFile(baseline) as prior:
                for name,data in checked_base_entries(prior):
                    if name not in replacements and legacy_member(name):
                        put(name,data)
            z.writestr('SHA256SUMS.txt',''.join(f'{digest}  {key}\n' for key,digest in sealed))
            return
        for k in ['backend_prompts','deadline_figure','match_admission','model_extension','model_extension_spend','model_extension_receipts','model_extension_recovery','close_interrupted','model_extension_score','model_extension_paper','model_extension_release','factor_replay','factor_confirmation','multimodel_deadlines','score_multimodel','multimodel_match','multimodel_long','multimodel_release','deadline_study','checkpoint_runner','native_pilot','live_qwen']:
            cp(ROOT/'research'/f'{k}.py')
        for p in sorted((ROOT/'paper').iterdir()):
            if p.suffix in ('.tex','.bib','.bbl','.bst','.sty','.pdf') and p.name not in ('supplement.pdf','main.pdf','execution-supplement.pdf','SuperAgent-OpenRA-ICAPS.pdf'):cp(p)
        for p in sorted(OUT.glob('*.csv')):cp(p)
        for script in ['shared_slot.py','independent_slot.py','dispatch_sensitivity.py','dispatch_paper.py','resident_slot.py','resident_controls.py','resident_figure.py','window_figure.py','renewal_test.py','field_admission.py','field_slot.py','field_transfer.py','commit_window.py','actuator_audit.py','queue_window.py','placement_window.py','live_window.py','live_match.py','live_economy.py','live_wake.py']:
            cp(ROOT/'research'/script)
        for study in ['shared-slot','independent-slot','resident-slot','resident-controls','renewal-test','field-slot','field-admission','commit-window','queue-window','live-window']:
            for item in sorted((OUT/study).glob('*')):
                if item.is_file() and item.suffix in ('.json','.csv','.jsonl','.gz'):
                    if study in ('resident-slot','field-slot','live-window') and item.suffix in ('.json','.jsonl'):
                        def clean_reply(value):
                            if isinstance(value,dict):
                                reply=value.get('reply')
                                if isinstance(reply,dict) and isinstance(reply.get('model'),str):
                                    reply['model']=reply['model'].replace('\\','/').split('/')[-1]
                                for child in value.values():
                                    clean_reply(child)
                            elif isinstance(value,list):
                                for child in value:
                                    clean_reply(child)
                            return value
                        if item.suffix=='.jsonl':
                            data=b''.join(obj(clean_reply(json.loads(line)))+b'\n' for line in item.read_text(encoding='utf8').splitlines())
                        else:
                            data=obj(clean_reply(read(item)))
                        put(item.relative_to(ROOT),data)
                    else:cp(item)
        for study in ('strategy-revision', 'online-revision-gate'):
            for p in sorted((OUT/study).rglob('*.orarep')):
                cp(p)
        # Open each registered game directory directly, including externally stored runs.
        recovery = OUT/'online-gate-recovery'
        registration = read(recovery/'registration.json')
        for case in registration['cases']:
            for arm in registration['arms']:
                stem = f"{case['seed']}-{arm}"
                replays = list((recovery/'runs'/stem).rglob('*.orarep'))
                if not replays and read(recovery/(stem+'.json'))['status'] == 'registered_horizon':
                    raise FileNotFoundError(f'Missing native recovery replay for {stem}')
                for replay in replays:
                    cp(replay)
        for p in sorted((ROOT/'live-llm/live-window').rglob('*.orarep')):
            cp(p)
        for p in sorted((ROOT/'live-llm/queue-window').rglob('*.orarep')):
            cp(p)
        for p in sorted((ROOT/'live-llm/field-slot').rglob('*.orarep')):
            cp(p)
        for p in sorted((ROOT/'live-llm/commit-window').rglob('*.orarep')):
            cp(p)
        for name in ['matched-window.csv','calls.csv','matches.csv']:
            cp(HIST/name)
        cp(OUT/'results.json')
        cp(ROOT/'research/service_recovery.py')
        cp(OUT/'service-recovery/registration.json')
        cp(OUT/'service-recovery/route-registration.json')
        cp(OUT/'endpoint-recovery/route-registration.json')
        cp(OUT/'host-restart/registration.json')
        cp(OUT/'direct-minimax-probe.json')
        quota=read(OUT/'admissions/go-quota.json')
        put('multi-model/model-extension/admissions/go-quota.json',obj({k:quota[k] for k in ('observed_local','rolling_percent','weekly_percent','monthly_percent','provider_rolling_reset','recent_usage','resume_epoch') if k in quota}))
        for p in sorted(PAIRED.glob('*registration.json')):cp(p)
        cp(OUT/'recovery/registration.json');cp(PAIRED/'receipt-release.json');cp(HIST/'registration.json');cp(HIST/'results.json');cp(BASE/'deadline-runs.csv')
        factors=OUT/'deadline-factors'
        for p in [factors/'registration.json',factors/'effects.csv',factors/'trials.csv',BASE/'deadlines/registration.json']:cp(p)
        for p in sorted((BASE/'deadlines').glob('*-call.json')):
            j=read(p);put(p.relative_to(ROOT),obj(final_only(j)))
        matched=OUT/'backend-prompts'
        cp(matched/'SuperAgent-OpenRA-144-Model-Replies.csv')
        for p in sorted(matched.glob('*.json')):
            if p.name in ('registration.json','results.json'):cp(p)
            else:put(p.relative_to(ROOT),obj(final_only(read(p))))
        confirm=OUT/'factor-confirmation'
        for p in [confirm/'registration.json',confirm/'effects.csv',confirm/'trials.csv',confirm/'contrasts.json',confirm/'answer-quality.json',confirm/'answer-bank/registration.json']:cp(p)
        for p in sorted((confirm/'answer-bank').glob('*.json')):
            if p.name!='registration.json':put(p.relative_to(ROOT),obj(final_only(read(p))))
        for p in sorted(factors.glob('*/result.json'))+sorted(confirm.glob('*/result.json'))+sorted((confirm/'recovery').glob('*/result.json')):
            j=read(p);put(p.relative_to(ROOT),obj({k:j[k] for k in ('seed','arm','calls','correct','end_tick','failure','observations','ticks_per_second','checkpoints') if k in j}))
        folders=[PAIRED/f'{s}-{m}' for s,m in schedule()]+[HIST/f'{s}-program' for s in range(880301,880325)]+[BASE/'film-example/880307-program']
        for batch in ['recovery','service-recovery']:
            folders.extend(OUT/batch/f'{s}-{k}' for s,k in read(OUT/batch/'registration.json')['games'])
        folders.extend(OUT/'endpoint-recovery'/f'{s}-{k}' for s,k in read(OUT/'endpoint-recovery/route-registration.json')['games'])
        folders.extend(OUT/'host-restart'/batch/f'{s}-{k}' for batch,s,k in read(OUT/'host-restart/registration.json')['games'])
        for folder in folders:
            prefix=folder.relative_to(ROOT).as_posix();j=read(folder/'report.json');movie='film-example' in prefix
            if (folder/'provider-route.json').exists():cp(folder/'provider-route.json')
            if (folder/'manifest.json').is_file():
                manifest=read(folder/'manifest.json')
                fields=('seed','mode','execution','study_model','architecture','wake','scripts','task_code',
                        'authority','map','opponent','max_seconds','request_budget','max_inflight',
                        'fast_advance_calls','role_intervals_s','role_min_cooldowns_s','registered_before_engine_start')
                put(prefix+'/manifest.json',obj({k:manifest[k] for k in fields if k in manifest}))
            keys=('status','summary_source','seed','terminal','last_observed_tick','clock','study_model','military_outcome','results','provider_usage','wake','request_budget')
            report={k:j[k] for k in keys if k in j}
            report['dispatch_file_ids']=sorted(p.name.removesuffix('-request.json') for p in folder.glob('research-*-request.json'))
            put(prefix+'/report.json',obj(report))
            events=[]
            for e in stream(folder,'events.jsonl'):
                if movie and e['kind']=='control_state':
                    e={k:e[k] for k in ('kind','wall_s','tick','units','buildings','economy','military_outcome','visible_enemy_count')}
                elif e['kind']=='submission':
                    e={k:e[k] for k in ('kind','tick','commands')}
                elif e['kind'] not in ('model_request','model_result','python_program_installed','python_program_wake'):continue
                events.append(obj(e)+b'\n')
            ev=b''.join(events)
            put(prefix+'/events.jsonl' if movie else prefix+'/events.jsonl.gz',ev if movie else gzip.compress(ev,compresslevel=4,mtime=0))
            ledger=b''.join(obj(final_only(j))+b'\n' for j in stream(folder,'model-calls.jsonl'))
            if ledger:put(prefix+'/model-calls.jsonl.gz',gzip.compress(ledger,compresslevel=4,mtime=0))
            for p in folder.rglob('debug.log'):
                audit=b''.join(x for x in p.read_bytes().splitlines(keepends=True) if b'RESEARCH_WORLD' in x)
                put(p.relative_to(ROOT),audit)
            for p in folder.rglob('*.orarep'):cp(p)
        for arm in ['periodic','event']:
            folder=HIST/('880307-'+arm)
            rows=[e for e in stream(folder,'events.jsonl') if e['kind']=='model_request']
            put((folder.relative_to(ROOT)/'events.jsonl.gz').as_posix(),gzip.compress(b''.join(obj(e)+b'\n' for e in rows),mtime=0))
        for p in (ROOT/'research-video').iterdir():
            if p.suffix in ('.py','.ps1') and p.name!='film_wake_examples.py':
                if p.name=='capture_replay.py':
                    code=re.sub(rb"os\.environ\.get\('OPENRA_RESEARCH_ROOT','[^']+'\)",b"os.environ['OPENRA_RESEARCH_ROOT']",p.read_bytes())
                    put(p.relative_to(ROOT),code)
                else:cp(p)
        for p in [ROOT/'research-video/work/edit.json',ROOT/'research-video/work/live-camera/frame-ticks.csv',ROOT/'research-video/work/live-camera/native-capture.mkv']:cp(p)
        put('SuperAgent-OpenRA-Demo-zh.srt',(ROOT.parent/'SuperAgent-OpenRA-Demo-zh.srt').read_bytes())
        for subtitle in ROOT.parent.glob('SuperAgent-OpenRA-*-Demo-zh.srt'):
            put(subtitle.name, subtitle.read_bytes())
        z.writestr('SHA256SUMS.txt',''.join(f'{h}  {k}\n' for k,h in sealed))
    print(len(sealed),'files',dest.stat().st_size,flush=True)
def verify(dest):
    with ZipFile(dest) as z,tempfile.TemporaryDirectory() as td:
        hashes=z.read('SHA256SUMS.txt').decode().splitlines()
        listed = [line.split('  ',1)[1] for line in hashes]
        names = z.namelist()
        if (len(names) != len(set(names)) or len(listed) != len(set(listed))
                or set(listed) != set(names)-{'SHA256SUMS.txt'}):
            raise ValueError('Archive and checksum manifest have different or duplicate entries')
        keys=[value.encode() for name,value in os.environ.items() if name.endswith('_API_KEY') and len(value)>=12]
        local_identifiers=[os.environ[k].encode().lower() for k in ('USERPROFILE','COMPUTERNAME') if os.environ.get(k)]
        for row in hashes:
            h,k=row.split('  ',1);data=z.read(k)
            if hashlib.sha256(data).hexdigest()!=h:
                raise ValueError('Checksum mismatch: '+k)
            raw=gzip.decompress(data) if k.endswith('.gz') else data
            if any(x in raw for x in keys):
                raise ValueError('Credential found in '+k)
            if any(x in raw.lower() for x in local_identifiers) or re.search(rb'(?i)[a-z]:[/\\]+(?:users|desktop|openraresearch|codexscratch)[/\\]+',raw):
                raise ValueError('Local identity in '+k)
            if k.endswith(('.json', '.jsonl', '.csv', '.json.gz', '.jsonl.gz', '.csv.gz')):
                if re.search(rb'(?i)(?:sk-[a-z0-9_-]{24,}|bearer\s+[a-z0-9_.=-]{24,}|</?think>|"(?:reasoning_content|thinking_blocks|reasoning_details)"\s*:)',raw):
                    raise ValueError('Credential or private response fragment in '+k)
            if k.endswith('model-calls.jsonl.gz'):
                assert not any(x in raw for x in keys),k
                for line in raw.splitlines():
                    o=json.loads(line)
                    for ch in o.get('reply',{}).get('choices',[]):assert not any(q in ch.get('message',{}) for q in ('reasoning','reasoning_content','reasoning_details','thinking_blocks'))
        verify_new_replays(z)
        z.extractall(td)
        root=Path(td);outputs=list((root/'multi-model/model-extension').glob('*.csv'))+[root/'multi-model/model-extension/results.json']+list((root/'multi-model/model-extension/deadline-factors').glob('*.csv'))
        outputs+=list((root/'multi-model/model-extension/factor-confirmation').glob('*.csv'))+[root/'multi-model/model-extension/factor-confirmation/contrasts.json',root/'multi-model/model-extension/factor-confirmation/answer-quality.json']
        outputs.extend((root/'multi-model/model-extension/backend-prompts'/k) for k in ['results.json','SuperAgent-OpenRA-144-Model-Replies.csv'])
        slot=root/'multi-model/model-extension/shared-slot'
        outputs.extend(slot/n for n in ['summary.json','decisions.csv','sensitivity.json'])
        outputs.extend(root/'multi-model/model-extension/independent-slot'/n for n in ['summary.json','decisions.csv'])
        studies={'resident_slot':['summary.json','decisions.csv'],'resident_controls':['summary.json','decisions.csv'],'renewal_test':['summary.json','decisions.csv'],'queue_window':['summary.json','decisions.csv','choices.csv'],'live_window':['summary.json','decisions.csv'],'commit_window':['summary.json','decisions.csv'],
                 'field_admission':['summary.json','opportunities.csv'],'field_slot':['summary.json','games.csv','offers.csv']}
        for study,names in studies.items():
            outputs.extend(root/'multi-model/model-extension'/study.replace('_','-')/n for n in names)
        outputs.extend(root/'multi-model/model-extension/field-slot'/n for n in ['common-exposure.json','common-exposure.csv','transfer.csv','transfer-summary.json','actuators.csv'])
        outputs.extend(root/'multi-model/model-extension/queue-window'/n for n in ['placement-summary.json','placement-scores.csv','placement-spells.json','field-summary.json'])
        before=[p.read_bytes() for p in outputs]
        for cmd in [['research/model_extension_score.py'],['research/factor_replay.py','score'],['research/factor_confirmation.py','score'],['research/backend_prompts.py','score'],['research/shared_slot.py','score'],['research/dispatch_sensitivity.py'],['research/independent_slot.py','score']]:
            subprocess.run([sys.executable,'-B',*cmd],cwd=root,stdout=subprocess.DEVNULL,check=True)
        for study in studies:
            subprocess.run([sys.executable,'-B','research/'+study+'.py','score'],cwd=root,stdout=subprocess.DEVNULL,check=True)
        for cmd in [['research/placement_window.py','export'],['research/placement_window.py','score'],['research/queue_window.py','field_score'],['research/field_slot.py','local_score'],['research/field_transfer.py','score'],['research/actuator_audit.py','score']]:
            subprocess.run([sys.executable,'-B',*cmd],cwd=root,stdout=subprocess.DEVNULL,check=True)
        for path,expected in zip(outputs,before):
            if path.read_bytes()!=expected:
                raise ValueError(f'Offline rescoring mismatch: {path.relative_to(root)}')
        # A new study's expected results must come entirely from the extracted
        # observations, even if a scorer normally reuses files when run twice.
        extension = root/'multi-model/model-extension'
        for study, filenames in {
                'unlocked-gate': (*MATURE_RESULTS,'decision-effect-history-results.json','decision-effect-previous-results.json','decision-effect-results.json'),
                'minimax-unlocked-gate': (*MATURE_RESULTS,'decision-effect-results.json'),
                'natural-unlock-gate': ('summary.json',),'natural-unlock-minimax': ('summary.json',)}.items():
            for name in (*filenames,'program-effect-results.json','refresh-execution-results.json','directive-target-results.json',*partial_glm.OUTPUTS):
                (extension/study/name).unlink(missing_ok=True)
        team_outputs=score_teams(root)
        for path in team_outputs:
            key=path.relative_to(root).as_posix()
            if path.read_bytes()!=z.read(key):
                raise ValueError('Team rescoring mismatch: '+key)
        outputs.extend(team_outputs)
        print(len(hashes),'checked files;',len(outputs),'regenerated outputs;',len(list(root.rglob('*.orarep'))),'native replays',flush=True)
if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path,nargs='?')
    parser.add_argument('--work-dir',type=Path,help='Volume/directory for all temporary builds and extractions')
    parser.add_argument('--allow-pending-glm',action='store_true',help='Capture still-unstarted GLM assignments; both MiniMax cohorts must be complete')
    parser.add_argument('--main-pdf',type=Path,help='Frozen main manuscript for the full research archive')
    parser.add_argument('--supplement-pdf',type=Path,help='Frozen supplement PDF for both research archives')
    parser.add_argument('--base-archive',type=Path,help='Use a checksum-verified earlier full archive for the historical studies')
    parser.add_argument('--verify',action='store_true')
    parser.add_argument('--score-teams',action='store_true')
    args=parser.parse_args()
    if not args.score_teams and args.archive is None:
        parser.error('Supply an archive path or --score-teams.')
    with work_directory(args.work_dir) as work:
        if args.score_teams:
            score_teams(ROOT)
        elif args.verify:
            verify(args.archive)
        else:
            target=args.archive.resolve()
            target.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=work or target.parent) as staging:
                candidate=Path(staging)/target.name
                make(candidate,args.allow_pending_glm,args.main_pdf,args.base_archive,args.supplement_pdf)
                verify(candidate)
                publish_checked(candidate,target)
