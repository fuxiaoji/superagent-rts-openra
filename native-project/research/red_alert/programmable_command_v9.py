"""Small, opt-in V9 candidate over V8; does not alter the frozen runner."""
from __future__ import annotations

from copy import deepcopy
import json

from .bundle_kernel_v8 import BundleKernel, _combat, _counts, _distance, _point
from .programmable_command_v8 import (
    CAMPAIGN_BOUNDARY, ProgrammableCoordinatorV8, normalize_campaign_economy,
    messages_for as v8_messages_for,
)
from .rush_skills_v5 import ARTILLERY, TANKS

REPAIR_TYPES = TANKS | ARTILLERY | {'ftrk'}


def _v52_launch(counts):
    return ((counts['combat'] >= 28 and counts['tanks'] >= 4 and counts['artillery'] >= 1)
            or (counts['combat'] >= 20 and counts['tanks'] >= 10)
            or (counts['tanks'] >= 6 and counts['artillery'] >= 2 and counts['infantry'] >= 6))


class BundleKernelV9(BundleKernel):
    """Allow the two V52 mixed-force launch alternatives after actual arrival."""

    def reconcile(self, tasks, units, buildings, now, previous_runtime=None, map_info=None):
        runtime, actions = super().reconcile(tasks, units, buildings, now,
                                             previous_runtime=previous_runtime, map_info=map_info)
        info = dict(self.map_info, **(map_info or {}))
        live = {str(u['actor_id']): u for u in units if _combat(u)}
        for task in tasks:
            tid = task['task_id']
            row, action = runtime[tid], actions[tid]
            if (task.get('skill') != 'assault' or task.get('mode') != 'attack'
                    or row['state'] != 'ASSEMBLING' or action['action'] != 'gather'):
                continue
            anchor = row.get('safe_anchor')
            arrived = [live[str(uid)] for uid in task['unit_ids'] if str(uid) in live
                       and anchor is not None and _distance(_point(live[str(uid)]), anchor) <= 10]
            counts = _counts(arrived)
            if not _v52_launch(counts):
                continue
            point = self._front(arrived, {}, task.get('target'), info) or anchor
            phase = (row.get('checkpoint') or {}).get('phase', row.get('phase', 'attack'))
            row.update(state='ACTIVE', anchor=deepcopy(point), ready_counts=counts,
                       committed_ids=[u['actor_id'] for u in arrived], blocked_reason=None,
                       phase=phase, newly_active=True,
                       checkpoint=deepcopy(row.get('checkpoint') or dict(
                           target=deepcopy(task.get('target')), phase=phase,
                           anchor=deepcopy(point), saved_at=now)))
            action.update(action='execute', gather_target=None, newly_active=True)
        return runtime, actions


def _value(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _staged(proposal):
    normalized, clamps = normalize_campaign_economy(proposal)
    effective = deepcopy(normalized)
    deferred = []
    for key, value in (('harvester_target', 6), ('refinery_target', 3), ('reserve', 100),
                       ('tech_level', 'advanced')):
        if effective[key] != value:
            deferred.append(dict(field=key, requested=proposal[key], effective=value,
                                 reason='campaign_unlock_deferred'))
            effective[key] = value
    return effective, clamps + deferred


class ProgrammableCoordinatorV9(ProgrammableCoordinatorV8):
    """V8 plus arrived V52 launches, staged campaign permissions, and gather defense."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._bundle_kernel = BundleKernelV9()
        self._repair_orders = {}
        self._economy_unlocked = False
        self._deferred_economy = None
        initial = deepcopy(self._economy_baseline)
        effective, clamps = _staged(initial)
        self.economy.set_plan(effective)
        self._economy_baseline = deepcopy(effective)
        self._campaign_economy = dict(origin='campaign_default', requested=initial,
                                      effective=deepcopy(effective), clamps=clamps)
        self._deferred_economy = deepcopy(initial)

    def _enforce_economy(self, proposal, now, origin, *, record=True):
        if self._economy_unlocked:
            self._deferred_economy = deepcopy(proposal)
            return super()._enforce_economy(proposal, now, origin, record=record)
        if origin == 'shared_runtime' and self._deferred_economy is not None:
            proposal = deepcopy(self._deferred_economy)
        effective, clamps = _staged(proposal)
        self.economy.set_plan(effective)
        if record:
            previous = getattr(self, '_campaign_economy', {})
            changed = previous.get('requested') != proposal or previous.get('effective') != effective
            self._campaign_economy = dict(origin=origin, requested=deepcopy(proposal),
                                          effective=deepcopy(effective), clamps=clamps,
                                          permission='staged_until_fix_dome_and_launch_force')
            if changed:
                self._python_receipt('campaign_economy_normalized', 'logistics', now,
                                     **deepcopy(self._campaign_economy))
        self._deferred_economy = deepcopy(proposal)
        return effective

    def _unlock_conditions(self):
        if self.view is None:
            return False
        buildings = [b for b in self.view.get('buildings', [])
                     if not _value(b, 'is_dead', False) and _value(b, 'hp_percent', 1) > 0]
        kinds = {_value(b, 'type', '').lower() for b in buildings}
        if not {'fix', 'dome'} <= kinds:
            return False
        units = list(self.tactics._combat(self.view).values())
        counts = dict(combat=len(units), tanks=sum(_value(u, 'type', '').lower() in TANKS for u in units),
                      artillery=sum(_value(u, 'type', '').lower() in ARTILLERY for u in units),
                      infantry=sum(_value(u, 'type', '').lower() in {'e1', 'e3'} for u in units))
        return _v52_launch(counts)

    def _evaluate(self, role, now):
        if not self._economy_unlocked and self._unlock_conditions():
            self._economy_unlocked = True
            if self._deferred_economy is not None:
                super()._enforce_economy(self._deferred_economy, now, 'campaign_unlock')
        return super()._evaluate(role, now)

    def _gather_intercept(self, task, units):
        original = next((t for t in self._tasks if t['task_id'] == task.get('task_id')), None)
        if (not original or original.get('skill') != 'assault' or original.get('mode') != 'attack'
                or self._bundle_actions.get(original['task_id'], {}).get('action') != 'gather'
                or self._bundle_runtime.get(original['task_id'], {}).get('state') not in {'ASSEMBLING', 'REGROUP'}):
            return None
        own_buildings = [b for b in self.view.get('buildings', [])
                         if not _value(b, 'is_dead', False) and _value(b, 'hp_percent', 1) > 0]
        enemies = [e for e in self.view.get('visible_enemies', [])
                   if 'husk' not in _value(e, 'type', '').lower()
                   and _value(e, 'type', '').lower() not in {'harv', 'mcv'}]
        threats = [e for e in enemies if own_buildings and min(
            _distance(_point(e), _point(b)) for b in own_buildings) <= 21]
        if not threats:
            return None
        threat = min(threats, key=lambda e: min(_distance(_point(e), _point(b))
                                               for b in own_buildings))
        target = [int(_value(threat, 'cell_x', 0)), int(_value(threat, 'cell_y', 0))]
        ids = set(task.get('unit_ids', [])) & set(original['unit_ids']) & set(units)
        candidates = [uid for uid in ids if _value(units[uid], 'type', '').lower() not in ARTILLERY]
        guard_n = min(len(candidates), max(6, 2 * len(threats)))
        guards = sorted(candidates, key=lambda uid: _distance(_point(units[uid]), target))[:guard_n]
        return (guards, target) if guards else None

    def _direct_commands(self, task, units, pb, now):
        intercept = self._gather_intercept(task, units) if task.get('mode') == 'defend' else None
        if intercept is None:
            return super()._direct_commands(task, units, pb, now)
        guards, target = intercept
        rest = sorted(set(task.get('unit_ids', [])) - set(guards))
        out = super()._direct_commands(dict(task, unit_ids=guards, target=target), units, pb, now)
        if rest:
            out.extend(super()._direct_commands(dict(task, unit_ids=rest), units, pb, now))
        return out

    def _validate_tasks(self, tasks):
        if not isinstance(tasks, list):
            return super()._validate_tasks(tasks)
        repair_targets = {}
        prepared = []
        legal_units = self.tactics._combat(self.view)
        fixes = [b for b in (self.view or {}).get('buildings', [])
                 if _value(b, 'type', '').lower() == 'fix'
                 and not _value(b, 'is_dead', False) and _value(b, 'hp_percent', 1) > 0]
        fix_cells = {(int(_value(b, 'cell_x', 0)), int(_value(b, 'cell_y', 0))) for b in fixes}
        for task in tasks if isinstance(tasks, list) else []:
            if isinstance(task, dict) and task.get('skill', 'direct') == 'repair':
                if task.get('mode') != 'retreat':
                    raise ValueError('python_repair_requires_retreat_mode')
                ids = task.get('unit_ids', [])
                unsupported = sorted({_value(legal_units[uid], 'type', '').lower()
                                      for uid in ids if isinstance(ids, list) and type(uid) is int
                                      and uid in legal_units
                                      and _value(legal_units[uid], 'type', '').lower() not in REPAIR_TYPES})
                if unsupported:
                    raise ValueError('python_repair_unsupported_unit_types:' + ','.join(unsupported))
                target = task.get('target')
                if target is not None and (not isinstance(target, list) or len(target) != 2
                                           or any(type(v) is not int for v in target)
                                           or tuple(target) not in fix_cells):
                    raise ValueError('python_repair_target_must_be_own_fix_or_null')
                clone = deepcopy(task)
                clone['skill'] = 'direct'
                if target is None:
                    clone['target'] = [0, 0]
                prepared.append(clone)
                repair_targets[task.get('task_id')] = deepcopy(target)
            else:
                prepared.append(task)
        validated = super()._validate_tasks(prepared)
        for task in validated:
            if task['task_id'] in repair_targets:
                task['skill'] = 'repair'
                task['target'] = repair_targets[task['task_id']]
        return validated

    def _task_commands(self, pb, now):
        repair_tasks = [t for t in self._tasks if t.get('skill') == 'repair']
        ordinary = [t for t in self._tasks if t.get('skill') != 'repair']
        saved_tasks = self._tasks
        self._tasks = ordinary
        try:
            commands, assigned = super()._task_commands(pb, now)
        finally:
            self._tasks = saved_tasks
        units = self.tactics._combat(self.view)
        fixes = [b for b in self.view.get('buildings', [])
                 if _value(b, 'type', '').lower() == 'fix'
                 and not _value(b, 'is_dead', False) and _value(b, 'hp_percent', 1) > 0]
        active_repair_ids = set()
        for task in repair_tasks:
            ids = set(task['unit_ids']) & set(units)
            assigned.update(ids)
            active_repair_ids.update(ids)
            progress = self._task_progress.setdefault(task['task_id'], {})
            if not fixes:
                progress.update(blocked_reason='repair_no_own_fix', repair_status='blocked')
                for uid in ids:
                    self._repair_orders.pop(uid, None)
                continue
            progress['blocked_reason'] = None
            submitted = False
            below_threshold = False
            for uid in sorted(ids):
                if _value(units[uid], 'hp_percent', 1) >= .95:
                    self._repair_orders.pop(uid, None)
                    continue
                below_threshold = True
                signature = task['task_id'], tuple(task['target']) if task['target'] is not None else None
                if self._repair_orders.get(uid) != signature:
                    commands.append(pb.Command(action=pb.REPAIR, actor_id=uid))
                    self._repair_orders[uid] = signature
                    submitted = True
                elif self._repair_orders.get(uid) == signature:
                    submitted = True
            if not below_threshold:
                progress['repair_status'] = 'ready_to_release'
            elif submitted:
                progress['repair_status'] = 'order_submitted'
            else:
                progress['repair_status'] = 'blocked'
        self._repair_orders = {uid: order for uid, order in self._repair_orders.items()
                               if uid in active_repair_ids}
        return commands, assigned

    def _campaign_state(self):
        boundary = deepcopy(CAMPAIGN_BOUNDARY)
        boundary.update(phase='staged_until_fix_dome_and_launch_force',
                        unlock_required='own fix+dome and a V52 launch-force composition',
                        locked=not self._economy_unlocked)
        return dict(boundary=boundary,
                    **deepcopy(self._campaign_economy))

    def _unlock_state(self):
        return dict(unlocked=self._economy_unlocked, deferred=deepcopy(self._deferred_economy))

    def program_state(self, role, now):
        state = super().program_state(role, now)
        state['v9_campaign_unlock'] = self._unlock_state()
        return state

    def build_request(self, role, now):
        request = super().build_request(role, now)
        request['state']['execution_version'] = 'rush-programmable-v9'
        request['state']['v9_campaign_unlock'] = self._unlock_state()
        contract = request['python_program_contract']
        skills = set(contract.get('task_optional_skill', []))
        skills.add('repair')
        contract['task_optional_skill'] = sorted(skills)
        contract['tactics_result'] = (
            '{"tasks": [{"task_id": str, "unit_ids": [own combat IDs], '
            '"mode": attack|defend|hold|retreat, "target": [int x,int y] or null for assault/recon/repair, '
            '"skill": optional direct|assault|recon|defend|repair}], "wake": bool}')
        request['python_program_contract']['skill_execution'] = (
            'V8 spatial launch/continue/recovery plus arrived V52 launch alternatives, staged campaign economy unlock, '
            'visible-base-threat gather interception, and native own-unit repair')
        contract['state_fields'].append('v9_campaign_unlock')
        contract['repair_skill'] = ('skill:"repair" requires mode:"retreat" and target:null or an own fix cell; '
                                    'issues native REPAIR on assigned own units, which automatically seeks an own fix; '
                                    'no visible living own fix reports blocked and movement alone never implies healing')
        contract['repair_supported_unit_types'] = sorted(REPAIR_TYPES)
        return request

    def snapshot(self):
        state = super().snapshot()
        state['execution_version'] = 'rush-programmable-v9'
        state['python_runtime']['v9_campaign_unlock'] = self._unlock_state()
        return state


def messages_for(request):
    messages = v8_messages_for(request)
    messages[0]['content'] += (
        '\nV9 CANDIDATE adds three narrow rules: while ASSEMBLING, actually arrived members may also launch at '
        '28 combat/4 tanks/1 artillery, 20 combat/10 tanks, or the original 6 tanks/2 artillery/6 infantry; '
        'inbound members never count and V8 continue/recovery '
        'rules stay unchanged. Economy starts at 6 harvesters/3 refineries/reserve 100/advanced with V8 stock floors; '
        'requested increases are recorded and deferred until own fix+dome exist and the observed combat army meets a '
        'V52 launch composition, then V8 economy bounds unlock permanently. During assault gather only, visible enemy '
        'units within 21 cells of an own building can draw the nearest eligible non-artillery assigned members to '
        'intercept; remaining units and artillery keep gathering. Hold/retreat and other tasks are unaffected. '
        'Also use optional skill:"repair" with mode:"retreat" and target null or an own fix cell to issue the '
        'native REPAIR action on only assigned own units; the engine automatically searches for a legal own fix. '
        'If none exists, repair remains explicitly blocked; moving to a fix is not evidence of healing. Stop/reassign '
        'when your own visible hp_percent condition reaches .95. These rules use existing task fields; do not invent schema fields. This is a development candidate, not a '
        'claim about mission outcomes.')
    messages[1]['content'] = json.dumps(request, separators=(',', ':'))
    return messages
