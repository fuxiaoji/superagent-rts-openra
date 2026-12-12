"""Run a continuous-clock RTS task framework to a natural terminal state."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from adapters.openra.runtime_lock import resolve_runtime
from adapters.openra.stream_bridge import StreamBridge
from research.red_alert.deepseek_provider import DeepSeekProvider
from research.red_alert.research_coordinator import ResearchCoordinator, messages_for, INTERVAL, COOLDOWN
from research.red_alert.g0_clock import analyze_clock_samples
from research.red_alert.inference_pool import InferencePool
from research.red_alert.scripted_profiles import CautiousProfile
from research.red_alert.observation_trace import GzipObservationTrace
from adapters.openra.policy_view import sanitize_observation
from scripts.red_alert.probe_stream import sha, wait_for_engine, write_json


class FakePlanner:
    """Delayed deterministic interface fixture, never ability evidence."""
    def __call__(self, messages):
        request = json.loads(messages[-1]['content'])
        time.sleep(6)
        if 'tasks' in request:
            return dict(request_id=request['request_id'], plans=[dict(task_id=t['id'],
                mode=t['kind'],target=t['target'],rules=[]) for t in request['tasks']],
                reason='Synthetic mission interface fixture.')
        envelope = {k: request[k] for k in ('request_id', 'episode_id', 'observation_tick', 'role', 'task_version')}
        plans = dict(strategy=dict(objective='balanced', logistics_directive='Expand and build a mixed army.',
                                   tactical_directive='Guard, scout, attack.'),
                     logistics=dict(harvester_target=3, refinery_target=2, reserve=200,
                                    unit_targets={'e1': 12, 'e3': 4, '3tnk': 6, 'v2rl': 2, 'ftrk': 2}, tech_level='advanced'),
                     tactics=dict(mode='auto', target_x=None, target_y=None, unit_ids=[], squad_size=16))
        result = dict(**envelope, plan=plans if request['role']=='commander' else plans[request['role']], valid_for_seconds=120, reason='Synthetic interface fixture.')
        if request.get('scripts_enabled'):
            programs={r:dict(name=r,rules=[dict(id='fixture',when=dict(metric='balance',op='gt',value=0),
                cooldown_seconds=30,action=dict(type='wake',role=r))]) for r in plans}
            result.update({'programs':programs} if request['role']=='commander' else {'program':programs[request['role']]})
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--mode', choices=('scripted', 'fake', 'deepseek'), required=True)
    parser.add_argument('--architecture', choices=('scripted', 'single', 'multi'), default='multi')
    parser.add_argument('--wake', choices=('periodic', 'event', 'program'), default='periodic')
    parser.add_argument('--scripts', choices=('on','off'), default='on')
    parser.add_argument('--authority', choices=('macro','advisory'), default='macro')
    parser.add_argument('--workers', type=int, choices=(1,2,3), default=3)
    parser.add_argument('--max-requests', type=int, default=96)
    parser.add_argument('--scripted-profile',choices=('basic','cautious'),default='basic')
    parser.add_argument('--execution', choices=('v2','v3','v5','v51','v52','v6','v7','v8','v9'), default='v2')
    parser.add_argument('--decision-slice', action='store_true')
    parser.add_argument('--slice-variant', choices=('defend-and-raid','two-sites-and-raid','cross-pressure','raid-and-reinforce','emergency-reinforcement'), default='defend-and-raid')
    parser.add_argument('--slice-warning-cells', type=int, choices=(10,14,18), default=18)
    parser.add_argument('--mission-profile', choices=('fixed','support'), default='fixed')
    parser.add_argument('--task-code', action='store_true')
    parser.add_argument('--execute-programs', choices=('on','off'),default='on')
    parser.add_argument('--frozen-task-programs', type=Path)
    parser.add_argument('--task-handoffs', choices=('on','off'),default='on')
    parser.add_argument('--micro-profile', choices=('full','no-focus','no-kite','no-preserve'),default='full')
    parser.add_argument('--provider-config', type=Path, default=ROOT / 'configs/red_alert/framework-research-v2.provider.json')
    parser.add_argument('--runtime-lock', type=Path, default=ROOT / 'configs/red_alert/engine.g0.lock.json')
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--port', type=int, default=20201)
    parser.add_argument('--map', default='crossfire.oramap')
    parser.add_argument('--opponent', choices=('rush', 'normal', 'medium', 'beginner'), default='rush')
    parser.add_argument('--max-seconds', type=float, default=1800)
    args = parser.parse_args()
    if (args.mode=='scripted') != (args.architecture=='scripted') or not 1<=args.max_requests<=1000000:
        parser.error('scripted mode/architecture must agree; positive operational request ceiling required')
    if args.scripted_profile!='basic' and args.mode!='scripted':
        parser.error('fixed cautious profile is a program-only baseline')
    if args.mission_profile!='fixed' and args.mode!='scripted':
        parser.error('mission support profile is a program-only baseline')
    if not -2**31 <= args.seed < 2**31 or not 1 <= args.port <= 65535 or not 0 < args.max_seconds <= 7200:
        parser.error('invalid seed/port/duration')
    out = args.out.resolve()
    allowed = (ROOT / 'artifacts/red_alert').resolve()
    if out == allowed or not out.is_relative_to(allowed):
        parser.error('new output below artifacts/red_alert required')
    out.mkdir(parents=True, exist_ok=False)
    report = dict(status='started', schema='realtime-research-v3.6', mode=args.mode, seed=args.seed,
                  architecture=args.architecture,wake=args.wake,scripts=args.scripts,authority=args.authority,
                  scripted_profile=args.scripted_profile,
                  execution=args.execution,
                  decision_slice=args.decision_slice,
                  slice_warning_cells=args.slice_warning_cells,
                  micro_profile=args.micro_profile,
                  mission_profile=args.mission_profile,
                  task_code=args.task_code,execute_programs=args.execute_programs,
                  frozen_task_programs=str(args.frozen_task_programs) if args.frozen_task_programs else None,
                  task_handoffs=args.task_handoffs,
                  map=args.map, opponent=args.opponent, max_seconds=args.max_seconds,
                  authorization='unbounded_framework_research_development', request_budget=args.max_requests, cost_budget_cny=None,
                  goal='exploratory shared-skill contribution analysis, all outcomes retained',
                  ability_experiment=False, fast_advance_calls=0, engine_acceptance='unknown',
                  role_intervals_s=INTERVAL, role_min_cooldowns_s=COOLDOWN,
                  max_inflight=1 if args.architecture=='single' else args.workers, operational_pool_guard=args.max_requests,
                  plan_lifetime_policy=dict(response_max_age_s=120,tactics_auto_fallback_s=120,
                                            scripts_expiry_s=180,economy='persistent stock targets until replaced'),
                  limitations=['development case, not win-rate or SOTA evidence',
                               'macro plans run through persistent hand-written executors',
                               'no engine acknowledgement of submitted commands',
                               'independent STRATA-style prototype, not author reproduction'])
    process = bridge = pool = provider = None
    trace = None
    coordinator = ResearchCoordinator(args.architecture,args.wake,args.scripts=='on',args.authority)
    planner_messages_for = messages_for
    micro = None
    if args.execution in {'v3', 'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
        from research.red_alert.economy_v3 import EconomyCommanderV3
        from research.red_alert.combat_skills_v3 import CombatMicroV3
        coordinator.economy = EconomyCommanderV3()
        micro_class = CombatMicroV3
        if args.execution in {'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
            from research.red_alert.rush_skills_v5 import EconomyCommanderV5, TacticalCommanderV5
            coordinator.economy = EconomyCommanderV5()
            coordinator.tactics = TacticalCommanderV5()
            if not args.decision_slice:
                from research.red_alert.programmable_command_v5 import ProgrammableCoordinatorV5, messages_for as v5_messages_for
                planner_messages_for = v5_messages_for
                if args.task_code:
                    coordinator = ProgrammableCoordinatorV5(args.architecture,args.wake,args.scripts=='on',args.authority)
                if args.execution in {'v6', 'v52', 'v7', 'v8', 'v9'}:
                    from research.red_alert.programmable_command_v6 import ProgrammableCoordinatorV6, messages_for as v6_messages_for
                    planner_messages_for = v6_messages_for
                    if args.execution == 'v7':
                        from research.red_alert.programmable_command_v7 import ProgrammableCoordinatorV7, messages_for as v7_messages_for
                        planner_messages_for = v7_messages_for
                    if args.execution in {'v8', 'v9'}:
                        from research.red_alert.programmable_command_v8 import ProgrammableCoordinatorV8, messages_for as v8_messages_for
                        planner_messages_for = v8_messages_for
                    if args.execution == 'v9':
                        from research.red_alert.programmable_command_v9 import ProgrammableCoordinatorV9, messages_for as v9_messages_for
                        planner_messages_for = v9_messages_for
                    if args.task_code:
                        from research.red_alert.cleanup_skills_v5 import TacticalCommanderV51
                        if args.execution in {'v52', 'v7', 'v8', 'v9'}:
                            from research.red_alert.cleanup_skills_v52 import TacticalCommanderV52
                            ProgrammableCoordinatorV6.SKILL_COMMANDER = TacticalCommanderV52
                        else:
                            ProgrammableCoordinatorV6.SKILL_COMMANDER = TacticalCommanderV51
                        if args.execution == 'v9':
                            ProgrammableCoordinatorV9.SKILL_COMMANDER = TacticalCommanderV52
                            coordinator = ProgrammableCoordinatorV9(args.architecture,args.wake,args.scripts=='on',args.authority)
                        elif args.execution == 'v8':
                            ProgrammableCoordinatorV8.SKILL_COMMANDER = ProgrammableCoordinatorV6.SKILL_COMMANDER
                            coordinator = ProgrammableCoordinatorV8(args.architecture,args.wake,args.scripts=='on',args.authority)
                        elif args.execution == 'v7':
                            ProgrammableCoordinatorV7.SKILL_COMMANDER = ProgrammableCoordinatorV6.SKILL_COMMANDER
                            coordinator = ProgrammableCoordinatorV7(args.architecture,args.wake,args.scripts=='on',args.authority)
                        else:
                            coordinator = ProgrammableCoordinatorV6(args.architecture,args.wake,args.scripts=='on',args.authority)
            if args.execution in {'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
                from research.red_alert.cleanup_skills_v5 import TacticalCommanderV51, CombatMicroV51
                coordinator.tactics = TacticalCommanderV51()
                micro_class = CombatMicroV51
                if args.execution in {'v52', 'v7', 'v8', 'v9'}:
                    from research.red_alert.cleanup_skills_v52 import TacticalCommanderV52
                    coordinator.tactics = TacticalCommanderV52()
        micro = micro_class(focus_fire=args.micro_profile!='no-focus',
                             kite=args.micro_profile!='no-kite',preserve=args.micro_profile!='no-preserve')
    if args.execution in {'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'} and args.task_code and not args.decision_slice:
        report['limitations'][1] = 'recorded model-written Python tasks and macro plans use persistent execution skills'
        report['plan_lifetime_policy']['python'] = 'until replaced, cleared, or disabled on error'
    profile = CautiousProfile() if args.scripted_profile=='cautious' else None
    handles = []
    clocks = []
    started = time.monotonic()
    requests = {}
    result_rows = []
    max_pending = 0
    total_batches = total_commands = 0
    errors_in_row = 0
    last_obs = None
    try:
        source = ROOT / 'artifacts/red_alert/g0/20261111-native/source'
        engine = source / 'OpenRA'
        selected_runtime_lock = args.runtime_lock.resolve()
        report['runtime_lock'] = str(selected_runtime_lock)
        engine_bin, report['runtime_check'] = resolve_runtime(engine, lock_path=selected_runtime_lock)
        report['protocol_sha256'] = sha(source / 'openra_env/generated/rl_bridge_pb2.py')
        if args.mode == 'deepseek':
            config = json.loads(args.provider_config.read_text(encoding='utf-8'))
            if config.get('authorization') != report['authorization'] or config.get('max_requests') is not None or config.get('max_cost_cny') is not None:
                raise ValueError('explicit framework research unbounded authorization required')
            provider = DeepSeekProvider(config, out / 'provider-ledger.json')
            write_json(out / 'provider-config.json', config)
        tracked = ['scripts/red_alert/run_research_game.py', 'research/red_alert/research_coordinator.py',
                   'research/red_alert/economy_v2.py','research/red_alert/tactics_v2.py','research/red_alert/script_runtime.py',
                   'research/red_alert/scripted_profiles.py',
                   'research/red_alert/observation_trace.py',
                   'research/red_alert/framework_coordinator.py',
                   'research/red_alert/framework_economy.py', 'research/red_alert/framework_tactics.py',
                   'research/red_alert/inference_pool.py', 'research/red_alert/deepseek_provider.py',
                   'research/red_alert/g0_clock.py', 'adapters/openra/stream_bridge.py',
                   'adapters/openra/policy_view.py', 'adapters/openra/runtime_lock.py',
                   'configs/red_alert/engine.g0.lock.json', 'configs/red_alert/framework-research-v2.provider.json',
                   'configs/red_alert/framework-research-v2.development.json',
                   'resources/catalog/red-alert-public-tech-20261111.json']
        if args.execution in {'v3', 'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
            tracked += ['research/red_alert/economy_v3.py','research/red_alert/combat_skills_v3.py']
        if args.execution in {'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
            tracked += ['research/red_alert/rush_skills_v5.py']
            if not args.decision_slice:
                tracked += ['research/red_alert/programmable_command_v5.py','research/red_alert/task_program_v3.py']
        if args.execution in {'v51', 'v52', 'v6', 'v7', 'v8', 'v9'}:
            tracked += ['research/red_alert/cleanup_skills_v5.py']
        if args.execution in {'v52', 'v7', 'v8', 'v9'}:
            tracked += ['research/red_alert/cleanup_skills_v52.py']
        if args.execution in {'v6', 'v52', 'v7', 'v8', 'v9'} and not args.decision_slice:
            tracked += ['research/red_alert/programmable_command_v6.py']
        if args.execution in {'v7', 'v8', 'v9'} and not args.decision_slice:
            tracked += ['research/red_alert/programmable_command_v7.py']
        if args.execution in {'v8', 'v9'} and not args.decision_slice:
            tracked += ['research/red_alert/programmable_command_v8.py','research/red_alert/bundle_kernel_v8.py']
        if args.execution == 'v9' and not args.decision_slice:
            tracked += ['research/red_alert/programmable_command_v9.py']
        runtime_lock_relative = selected_runtime_lock.relative_to(ROOT).as_posix() if selected_runtime_lock.is_relative_to(ROOT) else None
        if runtime_lock_relative and runtime_lock_relative not in tracked:
            tracked.append(runtime_lock_relative)
        if args.decision_slice:
            tracked += ['research/red_alert/mission_tasks_v3.py','scripts/red_alert/prepare_decision_slices.py']
            if args.mission_profile=='support':
                tracked += ['research/red_alert/mission_profiles_v3.py']
            if args.task_code or args.frozen_task_programs:
                tracked += ['research/red_alert/task_program_v3.py']
        report['source_snapshot'] = []
        for relative in tracked:
            dst = out / 'source_snapshot' / relative
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, dst)
            report['source_snapshot'].append(dict(source=relative, sha256=sha(dst)))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', args.port))
        support = out / 'support'
        support.mkdir()
        if args.decision_slice:
            from scripts.red_alert.prepare_decision_slices import prepare
            from research.red_alert.mission_tasks_v3 import MissionCoordinatorV3
            scenario = prepare(support, args.seed, variant=args.slice_variant,warning_cells=args.slice_warning_cells)
            report['decision_scenario'] = scenario
            coordinator = MissionCoordinatorV3(scenario['public_briefing'],args.architecture,
                                               args.wake,args.scripts=='on',args.task_code,args.execute_programs=='on',
                                               args.task_handoffs=='on')
            if args.frozen_task_programs:
                from research.red_alert.task_program_v3 import TaskProgram
                frozen=json.loads(args.frozen_task_programs.read_text(encoding='utf-8'))
                for plan in frozen['plans']:
                    if plan['task_id'] not in coordinator.tasks:
                        raise ValueError('frozen program task does not exist in this mission')
                    coordinator.plans[plan['task_id']]=plan
                    coordinator.compiled[plan['task_id']]=TaskProgram(plan['python_program'])
                shutil.copyfile(args.frozen_task_programs,out/'frozen-programs.json')
                report['frozen_program_provenance']=dict(source=str(args.frozen_task_programs.resolve()),
                    sha256=sha(args.frozen_task_programs),generation=frozen['provenance'],
                    evaluation='precompiled deployment; generation API and cold-start experiments separately retained')
            if args.mission_profile=='support':
                from research.red_alert.mission_profiles_v3 import CrisisSupportProfile
                mission_profile = CrisisSupportProfile()
            profile = None
            args.map = Path(scenario['derived_map']).name
        command = ['dotnet', str(engine_bin / 'OpenRA.dll'), f'Engine.EngineDir={engine}',
                   f'Engine.SupportDir={support}', 'Game.Mod=ra', 'Game.Platform=Null',
                   f'Launch.Map={args.map}', f'Launch.Bots=Multi1:rl-agent,Multi0:{args.opponent}',
                   'Server.RecordReplays=True']
        if args.decision_slice:
            command = [c if not c.startswith('Launch.Bots=') else 'Launch.Bots=Multi1:rl-agent' for c in command]
        env = {k: v for k, v in os.environ.items() if not (
            k.upper().endswith(('_API_KEY', '_TOKEN')) or k.upper() in ('API_KEY', 'HF_TOKEN'))}
        env.update(RL_GRPC_PORT=str(args.port), DOTNET_ROLL_FORWARD='LatestMajor',
                   DOTNET_CLI_TELEMETRY_OPTOUT='1', OPENRA_RESEARCH_SEED=str(args.seed),
                   OPENRA_RESEARCH_AUDIT='1', OPENRA_RESEARCH_TIMER_RESOLUTION_MS='1')
        write_json(out / 'manifest.json', dict(**report, engine_command=command, registered_before_engine_start=True))
        handles = [(out / name).open('wb') for name in ('engine.stdout.log', 'engine.stderr.log')]
        process = subprocess.Popen(command, cwd=engine, env=env, stdout=handles[0], stderr=handles[1],
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        report['engine_pid'] = process.pid
        bridge = StreamBridge(f'127.0.0.1:{args.port}', source)
        wait_for_engine(bridge, process, 45)
        bridge.start()
        pool = None if args.mode=='scripted' else InferencePool(provider or FakePlanner(), max_inflight=report['max_inflight'], max_calls=args.max_requests)
        game_start = time.monotonic()
        trace = GzipObservationTrace(out / 'legal-observations.jsonl.gz')
        sequence, last_tick, last_clock, last_summary = 0, -5, -1, -5
        report['status'] = 'incomplete_timeout'
        with (out / 'events.jsonl').open('w', encoding='utf-8') as log:
            def emit(value):
                log.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n')
                log.flush()

            def consume(item, obs, elapsed, apply=True):
                nonlocal errors_in_row
                request = requests.pop(item['request_id'])
                if item['exception'] is not None:
                    coordinator.fail(request)
                    errors_in_row += 1
                    result = dict(accepted=False, reason='provider_failure', error_type=type(item['exception']).__name__)
                else:
                    errors_in_row = 0
                    write_json(out / (request['request_id'] + '-response.json'), item['response'])
                    result = coordinator.apply_response(request, item['response'], obs, elapsed) if apply else dict(accepted=False, reason='game_already_terminal')
                row = dict(kind='model_result' if args.mode == 'deepseek' else 'fake_result',
                           request_id=request['request_id'], role=request['role'], wall_s=elapsed,
                           observation_tick=request['observation_tick'], completion_tick=obs.tick,
                           thinking_tick_delta=obs.tick-request['observation_tick'],
                           worker_started_wall_s=item['started_monotonic']-game_start,
                           worker_finished_wall_s=item['finished_monotonic']-game_start,
                           latency_s=item['finished_monotonic']-item['started_monotonic'], **result)
                result_rows.append(row)
                emit(row)

            while time.monotonic() - game_start < args.max_seconds:
                try:
                    sequence, obs, received = bridge.wait_for_observation(sequence, timeout=1)
                except (TimeoutError, EOFError):
                    state = bridge.get_state(timeout=2)
                    if state.phase == 'game_over':
                        report.update(status='terminal_state', terminal=dict(tick=state.tick, winner=state.winner))
                        break
                    if bridge.error:
                        raise bridge.error
                    continue
                last_obs = obs
                elapsed = received - game_start
                report.update(last_observed_tick=obs.tick, last_observed_wall_s=elapsed)
                report['military_outcome'] = {k: getattr(obs.military,k) for k in (
                    'units_killed','units_lost','buildings_killed','buildings_lost',
                    'kills_cost','deaths_cost','army_value','assets_value')}
                trace.record(sanitize_observation(obs),elapsed,sequence)
                if obs.done:
                    state = bridge.get_state(timeout=2)
                    report.update(status='terminal_observation', terminal=dict(tick=obs.tick, result=obs.result, winner=state.winner))
                    break
                coordinator.observe(obs, elapsed)
                if args.decision_slice and args.mission_profile=='support':
                    for plan in mission_profile.apply(coordinator,elapsed):
                        coordinator.plans[plan['task_id']] = plan
                if profile:
                    transition = profile.apply(coordinator,elapsed)
                    if transition: emit(transition)
                for receipt in coordinator.take_receipts():
                    emit(receipt)
                if elapsed-last_clock >= 1:
                    sample = dict(monotonic_s=received, tick=obs.tick, episode_id=obs.episode_id, phase='playing')
                    clocks.append(sample)
                    emit(dict(kind='clock', wall_s=elapsed, **sample))
                    last_clock = elapsed
                for item in pool.poll() if pool else []:
                    consume(item, obs, elapsed)
                if provider:
                    usage = provider.usage_snapshot()
                    if usage.get('access_failure_http_status') or any(r.get('http_status')==400 for r in usage.get('records',[])) or errors_in_row >= 6:
                        raise RuntimeError('provider service unavailable; stopping dispatch and preserving run')
                if obs.tick-last_tick >= 5:
                    commands = coordinator.tick(obs, bridge.pb, elapsed)
                    if micro:
                        if args.decision_slice:
                            commands = micro.apply(obs,bridge.pb,elapsed,commands,
                                                   controlled_ids=coordinator.micro_ids())
                        elif args.execution in {'v5', 'v51', 'v52', 'v6', 'v7', 'v8', 'v9'} and args.task_code:
                            commands = micro.apply(obs,bridge.pb,elapsed,commands,**coordinator.micro_context())
                        else:
                            commands = micro.apply(obs,bridge.pb,elapsed,commands,
                                cohort_ids=coordinator.tactics.committed,
                                engage=coordinator.tactics.plan['mode'] not in {'retreat','hold'})
                    last_tick = obs.tick
                    if commands:
                        # Validate against the receiver's latest actor set before send;
                        # deaths between observations should not crash the match.
                        latest = bridge.last_observation
                        own = {a.actor_id for a in (*latest.units, *latest.buildings)}
                        commands = [c for c in commands if not c.actor_id or c.actor_id in own]
                        if commands:
                            try:
                                bridge.send(commands)
                            except ValueError:
                                emit(dict(kind='submission_rejected_locally',tick=obs.tick,wall_s=elapsed,
                                          reason='actor_changed_between_validation_and_send',commands=len(commands)))
                                continue
                            total_batches += 1
                            total_commands += len(commands)
                            emit(dict(kind='submission', tick=obs.tick, wall_s=elapsed,
                                      submission_id=f'framework-{total_batches}', engine_acceptance='unknown',
                                      commands=[{k: getattr(c, k) for k in ('action', 'actor_id', 'target_actor_id',
                                                'target_x', 'target_y', 'item_type', 'queued')} for c in commands]))
                for role in coordinator.due_roles(elapsed):
                    request = coordinator.build_request(role, elapsed)
                    if args.decision_slice:
                        from research.red_alert.mission_tasks_v3 import mission_messages
                        messages = mission_messages(request)
                    else:
                        messages = planner_messages_for(request)
                    if pool and pool.submit(request['request_id'], role, request['task_version'], messages):
                        coordinator.mark_dispatched(request, elapsed)
                        requests[request['request_id']] = request
                        write_json(out / (request['request_id'] + '-request.json'), dict(request=request, messages=messages))
                        emit(dict(kind='model_request' if args.mode == 'deepseek' else 'fake_request',
                                  wall_s=elapsed, role=role, request_id=request['request_id'], observation_tick=obs.tick,
                                  task_version=request['task_version'], pending_count=len(requests)))
                        max_pending = max(max_pending, len(requests))
                if elapsed-last_summary >= 5:
                    summary = dict(kind='control_state', wall_s=elapsed, tick=obs.tick,
                                   units=dict(Counter(u.type for u in obs.units)), buildings=dict(Counter(b.type for b in obs.buildings)),
                                   economy=coordinator.view['economy'], production=coordinator.view['production'],
                                   visible_enemy_count=len(obs.visible_enemies), controller=coordinator.snapshot())
                    summary['military_outcome'] = report.get('military_outcome')
                    if micro:
                        summary['combat_micro'] = micro.snapshot()
                    emit(summary)
                    write_json(out / 'live.json', summary)
                    last_summary = elapsed
            if pool:
                pool.close(wait=True)
            for item in pool.poll() if pool else []:
                if last_obs:
                    consume(item, last_obs, time.monotonic()-game_start, apply=False)
            coordinator.finish()
            report['final_controller'] = coordinator.snapshot()
            report['results'] = result_rows
    except Exception as exc:
        # Known providers surface safe errors; do not serialize arbitrary HTTP objects.
        report.update(status='failed', error_type=type(exc).__name__, error=str(exc)[:300])
    finally:
        if bridge:
            try:
                bridge.close()
            except Exception as exc:
                report['cleanup_error_type'] = type(exc).__name__
        if process:
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                    report['engine_shutdown'] = 'natural_after_stream_close'
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    report['engine_shutdown'] = 'terminated_after_stream_close'
            report['engine_exit_code'] = process.returncode
        if pool:
            pool.close(wait=True)
            # A service error can leave the normal logging block before other
            # workers finish. Retain every late outcome without applying it.
            for item in pool.poll():
                request = requests.pop(item['request_id'], None)
                if request is None: continue
                if item['exception'] is None:
                    write_json(out / (request['request_id'] + '-response.json'), item['response'])
                else:
                    coordinator.fail(request)
                result_rows.append(dict(kind='model_result' if args.mode=='deepseek' else 'fake_result',
                    request_id=request['request_id'],role=request['role'],accepted=False,
                    reason='run_ended_before_response_applied',
                    error_type=type(item['exception']).__name__ if item['exception'] is not None else None,
                    observation_tick=request['observation_tick'],
                    completion_tick=last_obs.tick if last_obs is not None else None,
                    worker_started_wall_s=item['started_monotonic']-game_start,
                    worker_finished_wall_s=item['finished_monotonic']-game_start,
                    latency_s=item['finished_monotonic']-item['started_monotonic']))
        if provider:
            provider.close()
            report['provider_usage'] = provider.usage_snapshot()
        coordinator.finish()
        report['final_controller'] = coordinator.snapshot()
        report['results'] = result_rows
        report['uncollected_request_ids'] = sorted(requests)
        if trace:
            trace.close()
            report['observation_trace'] = dict(**trace.summary(),sha256=sha(trace.path),size=trace.path.stat().st_size)
        for handle in handles:
            handle.close()
        report.update(elapsed_wall_s=time.monotonic()-started, command_batches=total_batches,
                      commands_submitted=total_commands, max_simultaneous_pending=max_pending)
        boundaries = sorted((row[key], delta) for row in result_rows for key, delta in (
            ('worker_started_wall_s', 1), ('worker_finished_wall_s', -1)))
        active = peak = 0
        for _, delta in boundaries:
            active += delta
            peak = max(peak, active)
        report['peak_overlapping_model_workers'] = peak
        if len(clocks) >= 2:
            report['clock'] = analyze_clock_samples(clocks, expected_tps=25, tolerance=.05)
        report['replays'] = [dict(path=str(p), sha256=sha(p), size=p.stat().st_size) for p in out.rglob('*.orarep')]
        if args.decision_slice:
            mission_rows=[]
            for path in out.rglob('lua.log'):
                for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
                    if 'RESEARCH_MISSION ' in line:
                        mission_rows.append(json.loads(line.split('RESEARCH_MISSION ',1)[1]))
            report['mission_evaluation'] = mission_rows
        report['all_active_roles_updated_online'] = all(coordinator.roles[r]['accepted']>=1 for r in coordinator.active_roles)
        report['frozen_initialization_covers_tasks'] = bool(args.decision_slice and args.frozen_task_programs
                and set(coordinator.tasks)<=set(coordinator.plans))
        report['research_match_completed'] = (report['status'].startswith('terminal_')
                and report.get('engine_exit_code') == 0
                and (args.mode=='scripted' or report['all_active_roles_updated_online']
                     or report['frozen_initialization_covers_tasks']))
        write_json(out / 'report.json', report)
    print(json.dumps({k: report.get(k) for k in ('status', 'research_match_completed', 'terminal', 'error')}))
    return 0 if report['research_match_completed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
