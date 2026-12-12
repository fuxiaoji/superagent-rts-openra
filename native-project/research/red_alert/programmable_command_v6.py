"""Candidate composition of model-written tasks with persistent v5 skills.

This adds a small mid-level execution choice, not a new planner or observation
channel. All production, combat skills, model permissions and source recording
remain those of the v5 full-game candidate.
"""
from __future__ import annotations

from copy import deepcopy
import json

from .programmable_command_v5 import ProgrammableCoordinatorV5, messages_for as v5_messages_for
from .rush_skills_v5 import TacticalCommanderV5, TANKS, ARTILLERY
from .task_program_v3 import SAFE_BUILTINS, SAFE_METHODS


SKILLS = {'direct', 'assault', 'recon', 'defend'}
TASK_KEYS = {'task_id', 'unit_ids', 'mode', 'target'}
ACTOR_SCHEMA = dict(
    identity='actor_id (integer), never id', kind='type (RA code), never English building names',
    position='cell_x/cell_y (public map integer cells), never position/pos/x/y',
    own_combat='can_attack == true, excluding harv/mcv and any husk',
    health='hp_percent',
    buildings='fact construction yard; powr/apwr power; proc refinery; weap war factory; '
              'tent Allied barracks; barr Soviet barracks; fix repair; dome radar; '
              'pbox/hbox/gun/ftur/tsla ground defenses')


class ProgrammableCoordinatorV6(ProgrammableCoordinatorV5):
    """Let actual model programs select direct orders or persistent v5 skills."""

    SKILL_COMMANDER = TacticalCommanderV5

    def __init__(self, architecture='multi', wake='periodic', scripts=True, authority='macro'):
        super().__init__(architecture, wake, scripts, authority)
        self._task_skills = {}
        self._skill_goals = {}
        self._task_progress = {}
        self._progress_centroids = {}

    def _validate_tasks(self, tasks):
        if not isinstance(tasks, list) or len(tasks) > 16:
            raise ValueError('python_tasks_requires_list_max16')
        # Use v5's exact ownership/map checks after removing the one optional
        # field. A legal placeholder validates a delegated null goal only.
        plain, skills, targets = [], {}, {}
        for task in tasks:
            if not isinstance(task, dict) or set(task) not in (TASK_KEYS, TASK_KEYS | {'skill'}):
                raise ValueError('python_task_exact_keys_with_optional_skill')
            skill = task.get('skill', 'direct')
            if not isinstance(skill, str) or skill not in SKILLS:
                raise ValueError('python_task_unknown_skill')
            if skill == 'recon' and isinstance(task['unit_ids'], list) and len(task['unit_ids']) > 2:
                raise ValueError('python_recon_max_two_units')
            target = task['target']
            if target is None and skill not in {'assault', 'recon'}:
                raise ValueError('python_task_null_target_requires_assault_or_recon')
            item = {k: deepcopy(task[k]) for k in TASK_KEYS}
            if target is None:
                item['target'] = [0, 0]
            plain.append(item)
            # The parent validates task_id's type before it is used as a key.
            skills[len(plain) - 1], targets[len(plain) - 1] = skill, target
        validated = super()._validate_tasks(plain)
        by_id = {task['task_id']: (skills[i], targets[i]) for i, task in enumerate(plain)}
        for task in validated:
            task['skill'], target = by_id[task['task_id']]
            task['target'] = deepcopy(target)
        return validated

    def _set_tasks(self, tasks, now, reason='program_output'):
        if reason == 'program_replaced':
            # A new function is evaluated before the next command batch. Let it
            # inspect existing cohorts and preserve matching skill instances;
            # invalid output still clears everything via the normal fallback.
            return
        before = {t['task_id']: t.get('skill', 'direct') for t in self._tasks}
        super()._set_tasks(tasks, now, reason)
        active = {t['task_id']: t.get('skill', 'direct') for t in tasks}
        for task_id in list(self._task_skills):
            if task_id not in active or active[task_id] != before.get(task_id):
                self._task_skills.pop(task_id, None)
                self._skill_goals.pop(task_id, None)
        self._task_progress = {key: value for key, value in self._task_progress.items() if key in active}
        self._progress_centroids = {key: value for key, value in self._progress_centroids.items() if key in active}
        for task_id, skill in active.items():
            if task_id in before and before[task_id] != skill:
                self._python_receipt('python_task_skill_changed', 'tactics', now,
                                     task_id=task_id, previous_skill=before[task_id], skill=skill)

    def _subview(self, ids):
        # Other own buildings and all legal sightings remain observable. Only
        # the explicitly assigned own units can enter a child commander's army.
        return dict(self.view, units=[u for u in self.view['units'] if u['actor_id'] in ids])

    @staticmethod
    def _effective_mode(task):
        if task['mode'] in {'hold', 'retreat', 'defend'}:
            return task['mode']
        return {'assault': 'auto', 'recon': 'scout', 'defend': 'defend'}[task['skill']]

    def _child(self, task, subview, now):
        task_id = task['task_id']
        if task_id not in self._task_skills:
            self._task_skills[task_id] = self.SKILL_COMMANDER()
        child = self._task_skills[task_id]
        mode = self._effective_mode(task)
        target = tuple(task['target']) if task['target'] is not None else None
        previous = self._skill_goals.get(task_id)
        changed = previous is None or previous[0] != mode or (previous[1] is None) != (target is None)
        if previous and previous[1] is not None and target is not None:
            changed = changed or sum((a - b) ** 2 for a, b in zip(previous[1], target)) >= 16
        if changed:
            child.set_plan(dict(mode=mode, target_x=target[0] if target else None,
                                target_y=target[1] if target else None, unit_ids=[],
                                squad_size=2 if task['skill'] == 'recon' else 40), subview, now)
            self._skill_goals[task_id] = mode, target
            if task['skill'] == 'recon':
                child._scout_goal = target
                child._scout_changed = now
        # The program owns a persistent task lease. Renewing it does not reset
        # phase, surviving cohort, exploration progress or last_sent orders.
        child.started = now
        child.set_intel(list(deepcopy(self.memory).values()))
        return child

    def _direct_target(self, task, units):
        if task['target'] is not None:
            return task['target']
        buildings = self.view['buildings']
        base = next((b for b in buildings if b['type'] == 'fact'), buildings[0] if buildings else None)
        actor = base or next(iter(units.values()), None)
        return [actor.get('cell_x', 0), actor.get('cell_y', 0)] if actor else [0, 0]

    def _direct_commands(self, task, units, pb, now):
        # Backward-compatible direct control, including explicit hold/retreat
        # overrides on a skill task. No child can override those permissions.
        commands = []
        target = self._direct_target(task, units)
        for uid in task['unit_ids']:
            if uid not in units:
                continue
            unit, mode = units[uid], task['mode']
            signature = task['task_id'], mode, tuple(target)
            old = self._task_orders.get(uid)
            nearby = any((e.get('cell_x', 0) - unit.get('cell_x', 0)) ** 2
                         + (e.get('cell_y', 0) - unit.get('cell_y', 0)) ** 2 <= 144
                         for e in self.view['visible_enemies'])
            gap = .4 if mode in {'hold', 'retreat'} or mode == 'defend' and nearby else 2.
            if old and (now - old[0] < gap or old[1] == signature and now - old[0] < 6.):
                continue
            if mode == 'hold' and hasattr(pb, 'STOP'):
                command = pb.Command(action=pb.STOP, actor_id=uid)
            else:
                action = pb.MOVE if mode in {'retreat', 'hold'} and hasattr(pb, 'MOVE') else pb.ATTACK_MOVE
                command = pb.Command(action=action, actor_id=uid, target_x=target[0], target_y=target[1])
            commands.append(command)
            self._task_orders[uid] = now, signature
        return commands

    def _progress(self, task, units, now, child=None):
        task_id, skill = task['task_id'], task.get('skill', 'direct')
        group = [units[i] for i in task['unit_ids'] if i in units]
        centroid = [round(sum(u.get(k, 0) for u in group) / len(group), 2)
                    for k in ('cell_x', 'cell_y')] if group else None
        old = self._task_progress.get(task_id, {})
        prior = self._progress_centroids.get(task_id)
        moved = centroid is not None and (prior is None or sum((a-b) ** 2 for a, b in zip(centroid, prior)) >= 1)
        if moved:
            self._progress_centroids[task_id] = centroid
        phase = child.phase if child else task['mode']
        last_progress = now if moved or old.get('phase') != phase else old.get('last_progress_wall_s', now)
        armor = sum(u['type'] in TANKS for u in group)
        arty = sum(u['type'] in ARTILLERY for u in group)
        infantry = sum(u['type'] in {'e1', 'e3'} for u in group)
        ready = ((armor >= 6 and arty >= 2 and infantry >= 6) or
                 (len(group) >= 28 and armor >= 4 and arty >= 1) or
                 (armor >= 10 and len(group) >= 20))
        blocked = None
        if skill == 'assault' and task['mode'] == 'attack' and phase not in {'attack', 'siege'}:
            blocked = 'mixed_force_not_ready' if not ready else None
        if not self.view['buildings'] and child:
            blocked = 'own_base_not_observed'
        self._task_progress[task_id] = dict(
            task_id=task_id, skill=skill, phase=phase, alive_count=len(group), centroid=centroid,
            last_target=(list(child.last_target or child._scout_goal or child.plan['target'])
                         if child and (child.last_target or child._scout_goal or child.plan['target'])
                         else deepcopy(task['target'])),
            blocked_readiness=blocked, last_progress_wall_s=last_progress,
            stalled=bool(group and now - last_progress >= 20),
            readiness_counts=dict(armor=armor, artillery=arty, infantry=infantry),
            source='legal own positions and persistent execution state only')

    def _task_commands(self, pb, now):
        units = self.tactics._combat(self.view)
        commands, assigned, direct_ids = [], set(), set()
        for task in self._tasks:
            ids = set(task['unit_ids']) & set(units)
            assigned.update(ids)
            skill = task.get('skill', 'direct')
            if skill == 'direct' or task['mode'] in {'hold', 'retreat'}:
                commands.extend(self._direct_commands(task, units, pb, now))
                direct_ids.update(ids)
                self._progress(task, units, now)
            else:
                subview = self._subview(ids)
                child = self._child(task, subview, now)
                # Even a future change in the shared skill cannot claim units
                # outside this task's explicit, currently living own cohort.
                commands.extend(c for c in child.tick(subview, pb, now) if c.actor_id in ids)
                self._progress(task, units, now, child)
        self._task_orders = {uid: order for uid, order in self._task_orders.items() if uid in direct_ids}
        return commands, assigned

    def micro_context(self):
        context = super().micro_context()
        own = set(self.tactics._combat(self.view)) if self.view else set()
        candidates = []
        for task in self._tasks:
            child = self._task_skills.get(task['task_id'])
            if (task.get('skill') == 'assault' and task['mode'] == 'attack' and child
                    and child.phase in {'attack', 'siege'}):
                candidates.append(set(child.committed) & set(task['unit_ids']) & own)
        candidates = [ids for ids in candidates if ids]
        if candidates:
            # One primary assault receives formation support. Never merge
            # unrelated goals into a synthetic global marching cohort.
            context['cohort_ids'] = sorted(max(candidates, key=lambda ids: (len(ids), tuple(sorted(ids)))))
        return context

    def program_state(self, role, now):
        state = super().program_state(role, now)
        state.update(task_execution=deepcopy(self._task_progress), actor_schema=deepcopy(ACTOR_SCHEMA))
        return state

    def build_request(self, role, now):
        request = super().build_request(role, now)
        request['state'].update(execution_version='rush-programmable-v6',
                                task_execution=deepcopy(self._task_progress), actor_schema=deepcopy(ACTOR_SCHEMA),
                                current_tasks=deepcopy(self._tasks), units=deepcopy(self.view['units'][:128]),
                                units_truncated=len(self.view['units']) > 128)
        request['python_program_contract'].update(
            source_required_for_this_variant=self.scripts and role in {'logistics', 'tactics', 'commander'},
            task_optional_skill=sorted(SKILLS),
            tactics_result='{"tasks": [{"task_id": str, "unit_ids": [own combat IDs], "mode": attack|defend|hold|retreat, "target": [int x,int y] or null for assault/recon, "skill": optional direct|assault|recon|defend}], "wake": bool}',
            skill_execution='persistent per-task v5; assault uses normal mixed-force auto gate, recon uses at most two units',
            actor_schema=deepcopy(ACTOR_SCHEMA))
        request['python_program_contract']['state_fields'].extend(['task_execution', 'actor_schema'])
        return request

    def snapshot(self):
        state = super().snapshot()
        state['execution_version'] = 'rush-programmable-v6'
        state['python_runtime'].update(
            task_execution=deepcopy(self._task_progress),
            task_skills={task_id: child.snapshot() for task_id, child in self._task_skills.items()},
            skill_semantics='persistent v5 controller on exclusively assigned legal own-unit subview')
        return state


def messages_for(request):
    # Keep the common v5 RTS and DSL guidance, then supply the v6 Python
    # contract without carrying over v5's direct-order-only task description.
    common = deepcopy(request)
    if 'python_program_contract' in common:
        common['python_program_contract']['enabled'] = False
    messages = v5_messages_for(common)
    if request.get('python_program_contract', {}).get('enabled'):
        messages[0]['content'] += (
            '\nV6 PERSISTENT PYTHON AND SKILLS. This is the programmable-task variant: logistics and tactics MUST include '
            'a useful python_program source string in this response, in addition to the regular plan and reason. Commander MUST include '
            'python_programs:{logistics:source,tactics:source}; strategy cannot install Python. Write the program for future observations '
            'even when the current opening has few or zero units: handle the empty case, then create tasks as units become available. '
            'Do not wait for a mixed army before writing the program; the persistent assault skill itself waits for readiness. '
            'Source is exactly def decide(state):, '
            '<=6144 UTF8 bytes. No imports/I/O/globals/while/try/engine access, bounded for/comprehensions, <=10000 iterations. '
            'Allowed builtins: ' + '/'.join(sorted(SAFE_BUILTINS)) + '. Allowed methods only: ' + '/'.join(sorted(SAFE_METHODS)) + '. '
            'set.add is unsupported; deduplicate with a list plus append or dictionary keys. '
            'Code runs at5Hz on fresh legal JSON, persists until replacement/clear/error, and source/SHA are recorded from your actual response. '
            'Missing source preserves existing code; null clears it. Runtime errors return control to handwritten v5. '
            'state contains units/buildings/production/economy/available_production/visible_enemies/visible_enemy_buildings, '
            'explicitly historical last_seen_enemy_buildings, map_info, now,tick,strategy,economy_plan,tactics_plan,metrics,current_tasks,task_execution. '
            'All actor objects use actor_id integer (NOT id), type RA code, cell_x and cell_y integer map cells (NOT position/pos/x/y); '
            'own units have can_attack and hp_percent. Combat means can_attack true, excluding harv/mcv/husks. '
            'Building codes: fact construction yard, proc refinery, weap factory, tent Allied barracks, barr Soviet barracks, '
            'powr/apwr power, fix repair, dome radar, pbox/hbox/gun/ftur/tsla ground defenses. '
            'Logistics returns {"plan": exact full five-key economy plan,"wake":bool}; start from state["economy_plan"].copy(). '
            'Tactics returns {"tasks":[{"task_id":"stable name","unit_ids":[own current combat IDs],"mode":"attack|defend|hold|retreat",'
            '"target":[x,y],"skill":"assault"}],"wake":bool}. skill is optional, defaults to direct; choices direct/assault/recon/defend. '
            'At most16 tasks, exclusive own-unit ownership, unique stable IDs, map-bounded integer targets. '
            'target may be null ONLY for assault/recon, letting legal intel and exploration choose a persistent goal. '
            'Prefer skill:assault,mode:attack,target:null for a main mixed cohort: it invokes the competent persistent v5 controller with its normal '
            'mixed-force readiness gate, cheap scouting, defense, regrouping, siege and reinforcements. It preserves its phase/orders as membership grows. '
            'skill:recon uses persistent v5 scouting with at most two assigned cheap units; skill:defend uses v5 defense at the requested target. '
            'Direct is for specialized actions you actually intend to control: attack/defend attack-move, retreat move, hold stop in place. '
            'Explicit mode hold/retreat always overrides skill behavior; mode defend also keeps a delegated skill defensive. '
            'Changing task identity or goal can reset useful progress, so preserve stable task IDs and surviving cohorts and add new production as reinforcement. '
            'Do not continually replace main-army execution with flat rally coordinates or tiny fog attacks. '
            'The assault skill already reacts to visible base threats. In ordinary conditions, preserve a viable main mixed cohort rather than '
            'assigning the whole army to a permanent guard task; use small reconnaissance and a modest reserve unless current legal danger justifies more. '
            'Empty tasks delegates all units to the common v5 executor. Unassigned units always retain that executor. '
            'task_execution reports each task phase,last_target,alive_count,centroid,blocked_readiness,last_progress_wall_s,stalled; '
            'use that legal feedback to repair a depleted/stalled task. These are execution heuristics, not calibrated success probabilities. '
            'Local combat micro is shared; formation support uses one primary assault cohort and never merges unrelated tasks. '
            'wake:true requests your own model role under existing cooldowns only with program wake. '
            'This is a candidate control boundary; choosing a script or skill does not itself establish an improvement. ')
    # The actual user message must include the enabled v6 contract.
    messages[1]['content'] = json.dumps(request, separators=(',', ':'))
    return messages
