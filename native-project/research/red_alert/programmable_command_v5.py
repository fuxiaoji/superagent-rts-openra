"""Persistent, model-written Python heads for the full-game v5 commanders.

Only a recorded response can install code.  Programs receive the same sanitized
legal view as the handwritten skills, plus their own prior task assignments.
The small TaskProgram interpreter is shared with the task-slice experiments.
"""
from __future__ import annotations

from copy import deepcopy
import json

from .research_coordinator import ResearchCoordinator, ECONOMY_KEYS, COOLDOWN
from .rush_skills_v5 import EconomyCommanderV5, TacticalCommanderV5
from .task_program_v3 import TaskProgram


PYTHON_ROLES = ('logistics', 'tactics')
TASK_KEYS = {'task_id', 'unit_ids', 'mode', 'target'}
TASK_MODES = {'attack', 'defend', 'hold', 'retreat'}
PYTHON_PERIOD_S = .2


class ProgrammableCoordinatorV5(ResearchCoordinator):
    """Same planner contract, with optional persistent logistics/tactics code.

    Ordinary plans and the existing conditional DSL remain supported. Bad
    optional Python does not reject an otherwise valid macro plan. A runtime
    failure disables that source until replaced and returns control to v5.
    """

    def __init__(self, architecture='multi', wake='periodic', scripts=True, authority='macro'):
        super().__init__(architecture, wake, scripts, authority)
        self.economy, self.tactics = EconomyCommanderV5(), TacticalCommanderV5()
        self.strategy.update(
            logistics_directive='Grow to 6 harvesters and 3 refineries with cover; maintain power, mixed armor and artillery.',
            tactical_directive='Scout cheaply, mass a mixed army, guard income, siege static defenses and reinforce the living main force.')
        self._economy_baseline = deepcopy(self.economy.snapshot()['plan'])
        self._python = {}
        self._python_meta = {}
        self._python_versions = dict.fromkeys(PYTHON_ROLES, 0)
        self._python_last_eval = dict.fromkeys(PYTHON_ROLES, -1000.)
        self._python_last_wake = dict.fromkeys(PYTHON_ROLES, -1000.)
        self._tasks = []
        self._task_orders = {}
        self._previous_assigned = set()
        self._task_generation = 0

    def _program_summaries(self, include_source=False):
        result = {}
        for role, program in self._python.items():
            row = program.summary()
            if not include_source:
                row.pop('source', None)
            result[role] = dict(row, **deepcopy(self._python_meta[role]))
        return result

    def program_state(self, role, now):
        """Build JSON-only policy state; never expose the raw observation."""
        if self.view is None:
            raise ValueError('python_program_requires_observation')
        view = deepcopy(self.view)
        view.update(
            role=role, now=now, strategy=deepcopy(self.strategy),
            strategy_version=self.strategy_version,
            economy_plan=deepcopy(self.economy.snapshot()['plan']),
            tactics_plan=deepcopy(self.tactics.snapshot().get('plan')),
            tactical_execution={k: v for k, v in self.tactics.snapshot().items()
                                if k in ('phase', 'force_survival', 'progress', 'reassess_reason')},
            metrics=deepcopy(self.metrics), risk_is_probability=False,
            current_tasks=deepcopy(self._tasks),
            last_seen_enemy_buildings=list(deepcopy(self.memory).values()),
            intelligence_semantics='visible_enemy* are current legal sightings; last_seen_enemy_buildings is historical, existence_uncertain when unseen',
            programs=self._program_summaries())
        view['economy']['spendable_balance'] = view['economy'].get('cash', 0) + view['economy'].get('ore', 0)
        return view

    def build_request(self, role, now):
        request = super().build_request(role, now)
        owners = PYTHON_ROLES if role == 'commander' else (role,) if role in PYTHON_ROLES else ()
        summaries = self._program_summaries()
        for owner in owners:
            if owner in self._python:
                summaries[owner]['source'] = self._python[owner].source
        request['state'].update(
            python_programs=summaries, current_program_tasks=deepcopy(self._tasks),
            execution_version='rush-programmable-v5')
        request['python_program_contract'] = dict(
            enabled=self.scripts, owners=list(owners), cadence_hz=5,
            source_field='python_programs' if role == 'commander' else 'python_program',
            source_limit_utf8_bytes=6144, lifetime='until replaced, explicitly cleared, or disabled on runtime failure',
            state_fields=['tick', 'episode_id', 'done', 'result', 'now', 'role', 'map_info', 'economy',
                          'units', 'buildings', 'production', 'available_production', 'visible_enemies',
                          'visible_enemy_buildings', 'last_seen_enemy_buildings', 'strategy',
                          'economy_plan', 'tactics_plan', 'tactical_execution', 'metrics', 'current_tasks', 'programs'],
            logistics_result='{"plan": exact five-key economy plan, "wake": bool}',
            tactics_result='{"tasks": [{"task_id": str, "unit_ids": [own combat IDs], "mode": attack|defend|hold|retreat, "target": [int x,int y]}], "wake": bool}',
            empty_tasks='handwritten v5 controls the whole army',
            ownership='exclusive current own combat units; unassigned units retain handwritten v5 control',
            advisory=self.authority == 'advisory')
        return request

    def _python_receipt(self, kind, role, now, **fields):
        self._record(dict(kind=kind, role=role, wall_s=now,
                          tick=self.view['tick'] if self.view else None, **fields))

    def _set_tasks(self, tasks, now, reason='program_output'):
        before = {t['task_id']: t for t in self._tasks}
        after = {t['task_id']: t for t in tasks}
        # Targets can track a moving contact at 5Hz. Record activations and
        # transfers, while the runner's command log records emitted coordinates.
        signature = lambda t: (t['mode'], tuple(t['unit_ids']))
        for task_id, old in before.items():
            if task_id not in after:
                self._python_receipt('python_task_deactivated', 'tactics', now,
                                     task_id=task_id, unit_ids=old['unit_ids'], reason=reason)
        for task_id, task in after.items():
            if task_id not in before or signature(task) != signature(before[task_id]):
                self._task_generation += 1
                self._python_receipt('python_task_activated', 'tactics', now,
                                     generation=self._task_generation, task=deepcopy(task),
                                     source_sha256=self._python['tactics'].sha256)
        self._tasks = deepcopy(tasks)

    def _disable(self, role, now, reason, *, remove=False):
        if role not in self._python:
            return
        self._python_meta[role]['enabled'] = False
        self._python_meta[role]['disabled_reason'] = reason
        if role == 'tactics':
            self._set_tasks([], now, reason)
        elif self.authority == 'macro':
            self.economy.set_plan(deepcopy(self._economy_baseline))
        self._python_receipt('python_program_disabled', role, now,
                             source_sha256=self._python[role].sha256, reason=reason,
                             fallback='handwritten_rush_v5')
        if remove:
            del self._python[role]
            del self._python_meta[role]

    def apply_response(self, request, response, obs, now):
        candidates, optional_errors = {}, []
        # Compile optional code before parent application. Compilation has no
        # authority over plans, and invalid optional code cannot partially install.
        if self.scripts and isinstance(response, dict):
            if request['role'] == 'commander':
                raw = response.get('python_programs', {})
                if not isinstance(raw, dict):
                    optional_errors.append(dict(role='commander', reason='python_programs_not_object'))
                    raw = {}
            else:
                raw = {request['role']: response['python_program']} if 'python_program' in response else {}
            for role, source in raw.items():
                if role not in PYTHON_ROLES or (request['role'] != 'commander' and role != request['role']):
                    optional_errors.append(dict(role=role, reason='python_program_owner'))
                    continue
                try:
                    candidates[role] = None if source is None else TaskProgram(source)
                except (ValueError, TypeError, RecursionError) as exc:
                    optional_errors.append(dict(role=role, reason=str(exc)[:200]))
        result = super().apply_response(request, response, obs, now)
        if not result['accepted']:
            return result
        if self.authority == 'macro' and 'logistics' in result['applied_plan']:
            self._economy_baseline = deepcopy(result['applied_plan']['logistics'])
        installed = {}
        for role, candidate in candidates.items():
            if candidate is None:
                self._disable(role, now, 'explicit_model_clear', remove=True)
                installed[role] = None
                continue
            old = self._python.get(role)
            if old and old.sha256 == candidate.sha256 and self._python_meta[role]['enabled']:
                installed[role] = dict(sha256=old.sha256, version=self._python_versions[role], unchanged=True)
                continue
            if role == 'tactics':
                self._set_tasks([], now, 'program_replaced')
            self._python_versions[role] += 1
            self._python[role] = candidate
            self._python_meta[role] = dict(
                enabled=True, version=self._python_versions[role], installed_wall_s=now,
                request_id=request['request_id'], observation_tick=request['observation_tick'],
                task_version=request['task_version'], origin='accepted_model_response')
            self._python_last_eval[role] = -1000.
            installed[role] = dict(sha256=candidate.sha256, version=self._python_versions[role])
            self._python_receipt('python_program_installed', role, now,
                                 **deepcopy(self._python_meta[role]), source=candidate.source,
                                 source_sha256=candidate.sha256)
        for error in optional_errors:
            self._python_receipt('python_program_rejected', error['role'], now,
                                 request_id=request['request_id'], reason=error['reason'],
                                 macro_plan_accepted=True, existing_program_preserved=True)
        result.update(installed_python_programs=installed, optional_python_errors=optional_errors)
        return result

    def _validate_tasks(self, tasks):
        if not isinstance(tasks, list) or len(tasks) > 16:
            raise ValueError('python_tasks_requires_list_max16')
        legal = set(self.tactics._combat(self.view))
        width, height = self.view['map_info'].get('width', 0), self.view['map_info'].get('height', 0)
        normalized, assigned, task_ids = [], set(), set()
        for task in tasks:
            if not isinstance(task, dict) or set(task) != TASK_KEYS:
                raise ValueError('python_task_exact_keys')
            task_id, ids, target = task['task_id'], task['unit_ids'], task['target']
            if not isinstance(task_id, str) or not 1 <= len(task_id) <= 64 or task_id in task_ids:
                raise ValueError('python_task_unique_id')
            if task['mode'] not in TASK_MODES:
                raise ValueError('python_task_mode')
            if not isinstance(ids, list) or any(type(i) is not int or i not in legal for i in ids):
                raise ValueError('python_task_not_current_own_combat')
            if len(set(ids)) != len(ids) or set(ids) & assigned:
                raise ValueError('python_task_actor_ownership_conflict')
            if (not isinstance(target, list) or len(target) != 2
                    or any(type(c) is not int for c in target)
                    or not 0 <= target[0] < width or not 0 <= target[1] < height):
                raise ValueError('python_task_target_outside_map')
            task_ids.add(task_id)
            assigned.update(ids)
            if ids:
                normalized.append(dict(task_id=task_id, unit_ids=sorted(ids), mode=task['mode'], target=list(target)))
        return normalized

    def _evaluate(self, role, now):
        if (not self.scripts or role not in self._python or not self._python_meta[role]['enabled']
                or now - self._python_last_eval[role] < PYTHON_PERIOD_S - 1e-6):
            return
        self._python_last_eval[role] = now
        try:
            output = self._python[role].decide(self.program_state(role, now))
            if type(output.get('wake', False)) is not bool:
                raise ValueError('python_program_wake_not_bool')
            if role == 'logistics':
                plan = output.get('plan')
                if not isinstance(plan, dict) or set(plan) != ECONOMY_KEYS:
                    raise ValueError('python_logistics_exact_plan_keys')
                trial = EconomyCommanderV5()
                trial.set_plan(plan)
                if self.authority == 'macro':
                    self.economy.set_plan(deepcopy(plan))
            else:
                tasks = self._validate_tasks(output.get('tasks'))
                if self.authority == 'macro':
                    self._set_tasks(tasks, now)
            self._python_meta[role]['last_output'] = deepcopy(output)
            active = 'commander' if self.architecture == 'single' else role
            if (output.get('wake') and self.wake == 'program' and active in self.roles
                    and now - self._python_last_wake[role] >= COOLDOWN[active]):
                self._python_last_wake[role] = now
                self._dirty(role, 'model_written_script', now)
                self._python_receipt('python_program_wake', role, now,
                                     source_sha256=self._python[role].sha256)
        except Exception as exc:
            self._disable(role, now, type(exc).__name__ + ': ' + str(exc)[:200])

    def _task_commands(self, pb, now):
        units = self.tactics._combat(self.view)
        enemies = self.view['visible_enemies']
        commands = []
        assigned = set()
        for task in self._tasks:
            for uid in task['unit_ids']:
                if uid not in units:
                    continue
                assigned.add(uid)
                unit, target, mode = units[uid], task['target'], task['mode']
                signature = (task['task_id'], mode, tuple(target))
                old = self._task_orders.get(uid)
                close_threat = any((e.get('cell_x', 0) - unit.get('cell_x', 0)) ** 2
                                   + (e.get('cell_y', 0) - unit.get('cell_y', 0)) ** 2 <= 144 for e in enemies)
                urgent = mode in {'retreat', 'hold'} or mode == 'defend' and close_threat
                gap = .4 if urgent else 2.
                if old and (now - old[0] < gap or old[1] == signature and now - old[0] < 6.):
                    continue
                if mode == 'hold' and hasattr(pb, 'STOP'):
                    command = pb.Command(action=pb.STOP, actor_id=uid)
                else:
                    action = pb.MOVE if mode in {'retreat', 'hold'} and hasattr(pb, 'MOVE') else pb.ATTACK_MOVE
                    command = pb.Command(action=action, actor_id=uid, target_x=target[0], target_y=target[1])
                commands.append(command)
                self._task_orders[uid] = now, signature
        self._task_orders = {uid: order for uid, order in self._task_orders.items() if uid in assigned}
        return commands, assigned

    def tick(self, obs, pb, now):
        if self.view is None or self.view.get('done'):
            return []
        self._evaluate('logistics', now)
        self._evaluate('tactics', now)
        economy_commands = self.economy.tick(self.view, pb, now)
        default_commands = self.tactics.tick(self.view, pb, now)
        coded_commands, assigned = self._task_commands(pb, now) if self.scripts and self.authority == 'macro' else ([], set())
        for uid in assigned | self._previous_assigned:
            self.tactics.last_sent.pop(uid, None)
        # The handwritten head can continue monitoring every unit, but only
        # commands for actors assigned by valid code are replaced.
        default_commands = [c for c in default_commands if getattr(c, 'actor_id', None) not in assigned]
        self.tactics.sent = [s for s in self.tactics.sent
                             if not (s.get('tick') == self.view['tick'] and s.get('unit_id') in assigned)]
        self._previous_assigned = assigned
        return economy_commands + default_commands + coded_commands

    def snapshot(self):
        return dict(super().snapshot(), execution_version='rush-programmable-v5',
                    python_runtime=dict(enabled=self.scripts, cadence_hz=5,
                                        programs=self._program_summaries(include_source=True),
                                        current_tasks=deepcopy(self._tasks), task_generation=self._task_generation,
                                        micro_control=self.micro_context(),
                                        ownership='current own combat actors, exclusive per task',
                                        receipt_semantics='command submission only, not engine acceptance'))

    def micro_context(self):
        """Keep shared combat micro inside explicit Python task permissions.

        Coded holding/retreating units cannot be retasked to engage. Other coded
        cohorts can use local combat skills, but never the single global cohort's
        regroup/formation rule. Unassigned units retain the ordinary v5 policy.
        """
        own = set(self.tactics._combat(self.view)) if self.view else set()
        coded = {uid for task in self._tasks for uid in task['unit_ids']} & own
        protected = {uid for task in self._tasks if task['mode'] in {'hold', 'retreat'}
                     for uid in task['unit_ids']} & own
        mode = (self.tactics.plan or {}).get('mode', 'auto')
        return dict(controlled_ids=sorted(own - protected),
                    cohort_ids=sorted((self.tactics.committed & own) - coded),
                    engage=mode not in {'hold', 'retreat'})


def messages_for(request):
    """The corrected v5 full-game contract, including actual Python generation."""
    role = request['role']
    plans = dict(
        strategy=dict(objective='pressure',
                      logistics_directive='Grow covered income to 6 harvesters/3 refineries and field mixed armor/artillery.',
                      tactical_directive='Scout early, mass coherently, protect income and siege defenses.'),
        logistics=dict(harvester_target=6, refinery_target=3, reserve=100,
                       unit_targets={'e1': 18, 'e3': 12, '1tnk': 2, '2tnk': 18, '3tnk': 18,
                                     'arty': 5, 'v2rl': 5, 'ftrk': 2}, tech_level='advanced'),
        tactics=dict(mode='auto', target_x=None, target_y=None, unit_ids=[], squad_size=40))
    example = {k: request[k] for k in ('request_id', 'episode_id', 'observation_tick', 'role', 'task_version')}
    example.update(plan=plans if role == 'commander' else plans[role],
                   valid_for_seconds=120, reason='Brief evidence and concrete decision.')
    prompt = (
        'Return one JSON object, no markdown. Command a real-time OpenRA Red Alert full game against stock Rush. '
        'The world continues while you think. Use only the supplied legal observations and own actor IDs. '
        'Visible enemies are current sightings. Last-seen enemy buildings are uncertain history; never assume a hidden spawn or current target existence. '
        'cash+ore is spendable money; ore is already money, not an unmined resource. Production pays over time: remaining_cost is unpaid future cost, '
        'so v5 reserves only part of it and can fund parallel queues. Aim for covered growth toward 6 harvesters/3 refineries; do not recreate a savings deadlock. '
        'v5 opens power/refinery/barracks/two refineries/factory, then a covered third refinery and workers. Additional workers become eligible with '
        'one tank plus six infantry, ten infantry, or after220s; heavy local danger temporarily favors defense. Four static defenses are the default target. '
        'Advanced tech adds repair/radar and artillery. ALLIES tent/1tnk/2tnk/arty; SOVIET barr/3tnk/v2rl/ftrk; e1 rifle screens e3 antiarmor. '
        'Infer faction from legal own buildings/available_production. Persistent unit targets are stocks including replacements. '
        'v5 sends cheap early infantry scouts while the mixed main force masses; normally six tanks/two artillery/six infantry, '
        'or equivalent larger force, precedes main attack. Artillery can siege defenses behind a screen, and new units reinforce the living main force. '
        'Avoid futile split attacks into fog, isolated replacements, repeated coordinate resets and infantry-only assaults on static defenses. '
        'The main plan may remain auto while Python assigns stable scout/screen/siege/raid/guard cohorts when useful. '
        'Copy response identity and integer types exactly. valid_for_seconds MUST be120, reason string<=800chars. '
        'Strategy plan has exact keys objective/logistics_directive/tactical_directive; objective balanced/expand/pressure/defend/tech, directives<=500chars. '
        'Logistics plan has exactly harvester_target1..8, refinery_target1..4, reserve0..3000, unit_targets (shown ground kinds, integer stocks0..40), '
        'tech_level basic/armor/advanced. Tactics plan has exactly mode(auto/defend/attack/scout/retreat/hold), target_x,target_y (both null or map integers), '
        'unit_ids (own combat IDs shown in this request; [] delegates army selection), squad_size1..40. '
        'Regular tactics revert to auto after120s; economy stock targets persist. No air/naval/arbitrary building control is exposed. '
        'threat_pressure and other metrics are heuristic proxies, never calibrated probabilities. ')
    if request.get('scripts_enabled'):
        prompt += (
            'You may retain the existing optional JSON DSL program/programs: {name,rules:[{id,when:{metric,op,value},cooldown_seconds,action}]}, '
            'max8 rules, cooldown1..120s, metric threat_pressure/base_hp_drop/harvester_loss/idle_combat_ratio/balance/visible_enemy_count/army_readiness/plan_survival_ratio, '
            'op gt/gte/lt/lte/eq. Action wake(role); logistics may set_reserve(value0..3000)/set_defense_target(value0..4); tactics set_mode(mode). '
            'Strategy can wake any role, others only themselves. DSL expires180s. ')
    if request.get('python_program_contract', {}).get('enabled'):
        prompt += (
            'NEW persistent Python: logistics and tactics should write useful adaptive source in optional python_program (a JSON string); '
            'commander may supply python_programs:{logistics:source,tactics:source}. Strategy has no Python authority. '
            'Code must be exactly one def decide(state): function, <=6144 UTF8 bytes. No imports, I/O, globals, while, try or engine access. '
            'Use bounded for loops/comprehensions and plain JSON. Safe builtins include len/min/max/sum/abs/round/sorted/any/all/int/float/list/dict/set/tuple/'
            'enumerate/zip/bool/str/range/next/reversed/isinstance; safe dictionary/list/string methods include get/items/values/keys/append/extend/copy/pop/'
            'count/index/update/setdefault/remove/insert/reverse/sort/clear/lower/upper/startswith/endswith. No math import or attribute access beyond those methods. '
            'Each function runs on fresh legal JSON state at5Hz until replaced or disabled by error; computation must fit10000 iterations. '
            'A missing Python field preserves the previous source; null explicitly clears it. Code errors fall back to the handwritten v5 head. '
            'state includes all own units/buildings, production/economy/available_production, current visible_enemies/visible_enemy_buildings, '
            'explicitly stale last_seen_enemy_buildings, public map_info, now,tick,strategy,economy_plan,tactics_plan,metrics,current_tasks and program summaries. '
            'Use current_tasks to preserve cohort identity/ownership across evaluations; newly built units may join or reinforce. '
            'Logistics return {"plan": exact full five-key economy plan, "wake": bool}. Start from a copy of state["economy_plan"] and adapt to current income/losses/army. '
            'Tactics return {"tasks":[{"task_id":"stable name","unit_ids":[current own combat IDs],"mode":"attack|defend|hold|retreat","target":[x,y]}],"wake":bool}. '
            'At most16 tasks, unique IDs, exclusive unit ownership; no harvesters/MCVs/enemy/dead IDs; targets must be in public map bounds. '
            'attack/defend issue attack-move, retreat issues move, hold stops in place (target still required). Task names may describe scout/screen/siege/raid/guard; '
            'scouting uses attack with a small safe cohort. Empty tasks delegates the whole army to v5; all unassigned units always retain v5. '
            'Change cohorts/targets only with a reason; stable orders persist and refresh slowly, urgent changes can react faster. '
            'wake:true requests your own model role under existing cooldowns only in program-wake mode. '
            'When current data is inadequate, preserve a sensible economy plan or return empty tasks. Include useful code when it can improve execution; '
            'the code must be your actual generated source and will be recorded with its SHA. ')
    prompt += 'Exact regular-plan envelope example (adapt values, copy identity):\n' + json.dumps(example, separators=(',', ':'))
    return [dict(role='system', content=prompt), dict(role='user', content=json.dumps(request, separators=(',', ':')))]
