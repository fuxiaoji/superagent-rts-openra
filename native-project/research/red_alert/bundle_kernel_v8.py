"""Small spatial force-bundle gate over already exclusive, legal task cohorts.

These launch/continue/recovery thresholds are development initial values, not
learned combat probabilities. Production and distant reinforcements are never
counted as currently fighting units. No task ownership or objective is changed.
"""
from copy import deepcopy
from math import hypot

from .rush_skills_v5 import ARTILLERY, TANKS


def _point(actor):
    return [actor.get('cell_x', 0), actor.get('cell_y', 0)]


def _distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def _alive(actor):
    return not actor.get('is_dead', False) and actor.get('hp_percent', 1) > 0


def _combat(actor):
    kind = actor.get('type', '').lower()
    return (_alive(actor) and actor.get('can_attack', False)
            and kind not in {'harv', 'mcv'} and 'husk' not in kind)


def _counts(group):
    kinds = [u.get('type', '').lower() for u in group]
    return dict(tanks=sum(k in TANKS for k in kinds),
                artillery=sum(k in ARTILLERY for k in kinds),
                infantry=sum(k in {'e1', 'e3'} for k in kinds), combat=len(group))


class BundleKernel:
    """Reconcile a complete post-lease task batch before any command is sent.

    The caller retains the returned runtime and may refresh its ``phase`` from
    the skill child. Only ``newly_active`` authorizes resetting a child cohort.
    """

    def __init__(self, map_info=None):
        self.map_info = dict(map_info or {})

    def _assembly_anchor(self, buildings, map_info):
        bases = [b for b in buildings if _alive(b)]
        if not bases:
            return None
        base = next((b for b in bases if b.get('type', '').lower() == 'fact'), bases[0])
        width, height = int(map_info.get('width', 130)), int(map_info.get('height', 130))
        origin, center = _point(base), [width // 2, height // 2]
        distance = _distance(origin, center)
        length = min(4, distance)
        point = [round(origin[i] + length * (center[i] - origin[i]) / max(.01, distance))
                 for i in range(2)]
        return [max(0, min(width - 1, point[0])), max(0, min(height - 1, point[1]))]

    @staticmethod
    def _near(group, anchor, radius):
        return [u for u in group if anchor is not None and _distance(_point(u), anchor) <= radius]

    def _front(self, committed, previous, target, map_info):
        tanks = [u for u in committed if u.get('type', '').lower() in TANKS]
        if not tanks:
            return deepcopy((previous.get('checkpoint') or {}).get('anchor') or previous.get('anchor'))
        goal = target or [int(map_info.get('width', 130)) // 2,
                          int(map_info.get('height', 130)) // 2]
        # New base production cannot become the frontline merely by being dense.
        lead = max(tanks, key=lambda u: (len(self._near(tanks, _point(u), 12)),
                                         -_distance(_point(u), goal), str(u['actor_id'])))
        cluster = self._near(tanks, _point(lead), 12)
        return [round(sum(_point(u)[i] for u in cluster) / len(cluster), 2) for i in range(2)]

    def reconcile(self, tasks, units, buildings, now, previous_runtime=None, map_info=None):
        """Return task runtime and gather/execute choices without mutating inputs.

        ``tasks`` have already passed exclusive V7 leases. Thus a borrowed unit
        is absent from its donor's group in this same batch, before continuation
        is checked. Missing tasks naturally disappear from the returned runtime.
        """
        previous_runtime = previous_runtime or {}
        info = dict(self.map_info, **(map_info or {}))
        live = {str(u['actor_id']): u for u in units if _combat(u)}
        base_anchor = self._assembly_anchor(buildings, info)
        runtime, actions = {}, {}
        for task in tasks:
            task_id = task['task_id']
            intent = dict(skill=task.get('skill', 'direct'), mode=task['mode'],
                          target=deepcopy(task['target']))
            previous = previous_runtime.get(task_id, {})
            if previous.get('intent') != intent:
                previous = {}
            group = [live[str(uid)] for uid in task['unit_ids'] if str(uid) in live]
            if intent['skill'] != 'assault' or intent['mode'] != 'attack':
                runtime[task_id] = dict(state='DELEGATED', intent=intent, anchor=None,
                                        ready_counts=_counts(group), inbound_ids=[],
                                        blocked_reason=None, checkpoint=None, committed_ids=[],
                                        phase=task['mode'], newly_active=False)
                actions[task_id] = dict(action='execute', gather_target=None, newly_active=False)
                continue

            safe_anchor = deepcopy(base_anchor or previous.get('safe_anchor'))
            state = previous.get('state', 'ASSEMBLING')
            if state not in {'ASSEMBLING', 'ACTIVE', 'REGROUP'}:
                state = 'ASSEMBLING'
            checkpoint = deepcopy(previous.get('checkpoint'))
            phase = previous.get('phase', 'attack')
            committed_ids = {str(uid) for uid in previous.get('committed_ids', [])}
            committed = [u for u in group if str(u['actor_id']) in committed_ids]
            anchor, newly_active, blocked = safe_anchor, False, None
            continue_counts = None

            if state == 'ACTIVE':
                front = self._front(committed, previous, task['target'], info)
                ready = self._near(group, front, 12)
                continue_counts = _counts(ready)
                can_continue = (bool(committed) and continue_counts['tanks'] >= 3
                                and continue_counts['combat'] >= 8)
                if can_continue:
                    anchor = front
                    committed = list({str(u['actor_id']): u for u in committed + ready}.values())
                    checkpoint = dict(target=deepcopy(task['target']), phase=phase,
                                      anchor=deepcopy(front), saved_at=now)
                else:
                    state = 'REGROUP'
                    checkpoint = dict(target=deepcopy(task['target']), phase=phase,
                                      anchor=deepcopy(front), saved_at=now)
                    ready = self._near(group, safe_anchor, 10)
                    blocked = 'continue_bundle_depleted'
            else:
                ready = self._near(group, safe_anchor, 10)
                counts = _counts(ready)
                launch = (counts['tanks'] >= 6 and counts['artillery'] >= 2
                          and counts['infantry'] >= 6)
                recover = (counts['tanks'] >= 6 and counts['artillery'] >= 1
                           and counts['combat'] >= 10)
                if safe_anchor is None:
                    blocked = 'no_own_base'
                elif (launch if state == 'ASSEMBLING' else recover):
                    phase = (checkpoint or {}).get('phase', 'attack')
                    state, newly_active = 'ACTIVE', True
                    committed = list(ready)
                    anchor = self._front(committed, {}, task['target'], info) or safe_anchor
                    if checkpoint is None:
                        checkpoint = dict(target=deepcopy(task['target']), phase=phase,
                                          anchor=deepcopy(anchor), saved_at=now)
                else:
                    blocked = ('launch_bundle_not_ready' if state == 'ASSEMBLING'
                               else 'recover_bundle_not_ready')

            ready_ids = {str(u['actor_id']) for u in ready}
            runtime[task_id] = dict(state=state, intent=intent, anchor=deepcopy(anchor),
                                    safe_anchor=safe_anchor, ready_counts=_counts(ready),
                                    inbound_ids=[u['actor_id'] for u in group
                                                 if str(u['actor_id']) not in ready_ids],
                                    committed_ids=[u['actor_id'] for u in committed],
                                    blocked_reason=blocked, checkpoint=checkpoint, phase=phase,
                                    continue_counts=continue_counts, newly_active=newly_active)
            actions[task_id] = dict(action='execute' if state == 'ACTIVE' else 'gather',
                                    gather_target=deepcopy(safe_anchor) if state != 'ACTIVE' else None,
                                    newly_active=newly_active)
        return runtime, actions
