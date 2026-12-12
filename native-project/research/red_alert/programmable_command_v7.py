"""Capacity-bounded ownership leases for model-proposed persistent tasks."""
from __future__ import annotations

from copy import deepcopy
import json

from .programmable_command_v6 import ProgrammableCoordinatorV6, messages_for as v6_messages_for


class ProgrammableCoordinatorV7(ProgrammableCoordinatorV6):
    """Keep short-lived task ownership while allowing immediate safety orders.

    A lease only retains a unit in an existing compatible task, within that
    task's newly requested capacity. It never creates a task or increases its
    requested headcount. Defense can preempt ordinary leases; hold/retreat
    always use the exact explicitly requested actors immediately.
    """

    def __init__(self, architecture='multi', wake='periodic', scripts=True, authority='macro', *, lease_seconds=10.):
        super().__init__(architecture, wake, scripts, authority)
        self.lease_seconds = float(lease_seconds)
        if not 0 <= self.lease_seconds <= 120:
            raise ValueError('lease_seconds_outside_0_to_120')
        self._owners = {}
        self._last_requested_owners = {}
        self.lease_metrics = dict(proposal_batches=0, requested_changes=0, effective_changes=0,
                                  held_actor_evaluations=0, emergency_preemptions=0, unfilled_slots=0)

    @staticmethod
    def _defensive(task):
        return task['mode'] == 'defend' or task.get('skill') == 'defend'

    @staticmethod
    def _compatible(old, new):
        if old['mode'] != new['mode'] or old.get('skill', 'direct') != new.get('skill', 'direct'):
            return False
        a, b = old['target'], new['target']
        if (a is None) != (b is None):
            return False
        return a is None or sum((x-y) ** 2 for x, y in zip(a, b)) < 16

    def _set_tasks(self, tasks, now, reason='program_output'):
        if reason == 'program_replaced':
            return super()._set_tasks(tasks, now, reason)
        if reason != 'program_output' or not tasks:
            self._owners.clear()
            self._last_requested_owners.clear()
            return super()._set_tasks(tasks, now, reason)

        live = set(self.tactics._combat(self.view))
        previous = {t['task_id']: t for t in self._tasks}
        proposed = {t['task_id']: deepcopy(t) for t in tasks}
        requested = {uid: t['task_id'] for t in tasks for uid in t['unit_ids'] if uid in live}
        old_owners = {uid: value for uid, value in self._owners.items() if uid in live}
        result = {task_id: [] for task_id in proposed}
        assigned = {}

        def put(uid, task_id):
            if uid in live and uid not in assigned:
                assigned[uid] = task_id
                result[task_id].append(uid)

        def reserve(task_id):
            task = proposed[task_id]
            if task_id not in previous or not self._compatible(previous[task_id], task):
                return
            candidates = [uid for uid, (owner, since) in old_owners.items()
                          if uid in requested and owner == task_id and now - since < self.lease_seconds]
            # Keep the overlap first if the model explicitly reduces capacity.
            candidates.sort(key=lambda uid: (requested.get(uid) != task_id, old_owners[uid][1], uid))
            for uid in candidates:
                if len(result[task_id]) >= len(task['unit_ids']):
                    break
                put(uid, task_id)

        def fill(task_id):
            for uid in proposed[task_id]['unit_ids']:
                if len(result[task_id]) >= len(proposed[task_id]['unit_ids']):
                    break
                put(uid, task_id)

        safety = [t['task_id'] for t in tasks if t['mode'] in {'hold', 'retreat'}]
        defense = [t['task_id'] for t in tasks if t['task_id'] not in safety and self._defensive(t)]
        ordinary = [t['task_id'] for t in tasks if t['task_id'] not in safety + defense]
        for task_id in safety:
            fill(task_id)
        for task_id in defense:
            reserve(task_id)
        for task_id in defense:
            fill(task_id)
        for task_id in ordinary:
            reserve(task_id)
        for task_id in ordinary:
            fill(task_id)
        # A retained defender can displace an expired ordinary member that the
        # new proposal wanted for defense. Return that proposed actor to its
        # compatible old ordinary task if it has room. Never recruit an actor
        # omitted by the program, or invent a new owner it never had/requested.
        for uid in sorted(requested):
            if uid in assigned or uid not in old_owners:
                continue
            owner = old_owners[uid][0]
            if (owner in ordinary and owner in previous
                    and self._compatible(previous[owner], proposed[owner])
                    and len(result[owner]) < len(proposed[owner]['unit_ids'])):
                put(uid, owner)

        effective = []
        for task in tasks:
            ids = sorted(result[task['task_id']])
            if ids:
                effective.append(dict(deepcopy(task), unit_ids=ids))
        held = sum(assigned.get(uid) != requested.get(uid) for uid in live
                   if assigned.get(uid) == old_owners.get(uid, (None,))[0] and uid in assigned)
        requested_changes = sum(self._last_requested_owners.get(uid) != requested.get(uid)
                                for uid in live if uid in self._last_requested_owners or uid in requested)
        effective_changes = sum(old_owners.get(uid, (None,))[0] != assigned.get(uid)
                                for uid in live if uid in old_owners or uid in assigned)
        emergency = sum(uid in old_owners and old_owners[uid][0] != task_id
                        and (task_id in safety or task_id in defense
                             and old_owners[uid][0] in previous
                             and not self._defensive(previous[old_owners[uid][0]]))
                        for uid, task_id in assigned.items())
        unfilled = sum(len(t['unit_ids']) - len(result[t['task_id']]) for t in tasks)
        self.lease_metrics['proposal_batches'] += 1
        for key, value in (('requested_changes', requested_changes), ('effective_changes', effective_changes),
                           ('held_actor_evaluations', held), ('emergency_preemptions', emergency),
                           ('unfilled_slots', unfilled)):
            self.lease_metrics[key] += value
        self._owners = {
            uid: (task_id, old_owners[uid][1] if uid in old_owners and old_owners[uid][0] == task_id
                  and task_id in previous and self._compatible(previous[task_id], proposed[task_id]) else now)
            for uid, task_id in assigned.items()}
        self._last_requested_owners = requested
        if held or emergency:
            self._python_receipt('python_task_lease_resolution', 'tactics', now,
                                 lease_seconds=self.lease_seconds, held_actor_evaluations=held,
                                 requested_changes=requested_changes, effective_changes=effective_changes,
                                 emergency_preemptions=emergency, unfilled_slots=unfilled)
        return super()._set_tasks(effective, now, reason)

    def _lease_summary(self):
        return dict(minimum_seconds=self.lease_seconds, metrics=dict(self.lease_metrics),
                    owners={str(uid): dict(task_id=owner, assigned_wall_s=since)
                            for uid, (owner, since) in sorted(self._owners.items())},
                    semantics='capacity-bounded compatible-task retention; immediate explicit hold/retreat; defense preempts ordinary tasks')

    def program_state(self, role, now):
        state = super().program_state(role, now)
        state['ownership_leases'] = self._lease_summary()
        return state

    def build_request(self, role, now):
        request = super().build_request(role, now)
        request['state'].update(execution_version='rush-programmable-v7', ownership_leases=self._lease_summary())
        request['python_program_contract']['state_fields'].append('ownership_leases')
        return request

    def snapshot(self):
        state = super().snapshot()
        state['execution_version'] = 'rush-programmable-v7'
        state['python_runtime']['ownership_leases'] = self._lease_summary()
        return state


def messages_for(request):
    messages = v6_messages_for(request)
    if request.get('python_program_contract', {}).get('enabled'):
        lease = request.get('state', {}).get('ownership_leases', {}).get('minimum_seconds', 10.)
        messages[0]['content'] += (
            '\nV7 TASK OWNERSHIP. Compatible existing tasks retain actors for at least ' + str(lease) + ' seconds '
            'when capacity permits. This filters ordinary nearest-unit reassignment jitter; current_tasks shows effective ownership. '
            'Task removal or material mode/skill/goal changes release leases. Explicit hold/retreat immediately controls exactly its requested actors. '
            'Defense can preempt ordinary tasks, but existing defenders are retained before new recruits, within your requested defender count. '
            'Keep stable tasks and purposeful capacity changes. Do not count unarmed harv/mcv or husks as armed base pressure; '
            'a visible MCV can still be an important conquest attack target. '
            'Persistent code can request wake:true for fresh reasoning after meaningful base HP or harvester loss, insufficient defense, '
            'or stalled tasks. Existing coordinator cooldowns apply; wake does not pause the world. '
            'Ownership stability is a candidate execution mechanism, not proof of higher win rate.')
    messages[1]['content'] = json.dumps(request, separators=(',', ':'))
    return messages
