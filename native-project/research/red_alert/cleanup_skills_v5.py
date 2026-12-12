"""Small full-game cleanup corrections; v5 and its evidence remain immutable."""
from __future__ import annotations

from .combat_skills_v3 import CombatMicroV3
from .framework_tactics import _get
from .rush_skills_v5 import TacticalCommanderV5, _point, _dist, _clip


class TacticalCommanderV51(TacticalCommanderV5):
    """Check stale sightings locally, then visit the nearest unchecked region.

    A nearby own unit plus absence from the current visible-building list is a
    search observation, not proof of destruction. A new sighting reopens it.
    No evaluator state, hidden positions, or preloaded map resources are used.
    """

    def __init__(self):
        super().__init__()
        self._cleanup_goal = None
        self._cleanup_distance = None
        self._cleanup_changed = 0.
        self._deferred = {}
        self._sweep_checked = set()
        self.cleanup_metrics = dict(locally_checked_sightings=0, deferred_stalled_goals=0)

    def _check_sightings(self, obs, now):
        own = list(self._combat(obs).values())
        visible = {int(_get(b, 'actor_id')) for b in _get(obs, 'visible_enemy_buildings', [])}
        for item in self.intel:
            point = _point(item)
            seen = int(_get(item, 'last_seen_tick', 0))
            if int(_get(item, 'actor_id', 0)) in visible:
                continue
            old = self.searched.get(point, {})
            if old.get('last_seen_tick', -1) >= seen:
                continue
            if any(_dist(_point(u), point) <= 3 for u in own):
                self.searched[point] = dict(status='searched_no_current_contact', last_seen_tick=seen)
                self.cleanup_metrics['locally_checked_sightings'] += 1
                self._event('local_search_completed', target=list(point), status='no_current_contact')

    def tick(self, obs, pb, now):
        self.last_now = now
        self._check_sightings(obs, now)
        return super().tick(obs, pb, now)

    def _target(self, obs, group, now):
        if self.plan['target'] is not None or _get(obs, 'visible_enemy_buildings', []):
            return super()._target(obs, group, now)
        if not group:
            return self.rally
        centroid = (sum(_point(u)[0] for u in group.values()) / len(group),
                    sum(_point(u)[1] for u in group.values()) / len(group))
        candidates = {}
        for item in self.intel:
            point = _point(item)
            if self.searched.get(point, {}).get('last_seen_tick', -1) >= int(_get(item, 'last_seen_tick', 0)):
                continue
            if self._deferred.get(point, 0) <= now:
                candidates[point] = item
        goal = self._cleanup_goal
        if goal in candidates:
            distance = min(_dist(_point(u), goal) for u in group.values())
            if self._cleanup_distance is None or distance < self._cleanup_distance - .5:
                self._cleanup_distance = distance
                self._cleanup_changed = now
            elif now - self._cleanup_changed >= 25:
                # Failed motion is not proof that the remembered building died.
                # Try another known coordinate and revisit this one later.
                self._deferred[goal] = now + 90
                candidates.pop(goal)
                self.cleanup_metrics['deferred_stalled_goals'] += 1
                goal = None
        else:
            goal = None
        if goal is None and candidates:
            goal = min(candidates, key=lambda p: _dist(centroid, p))
            self._cleanup_distance = min(_dist(_point(u), goal) for u in group.values())
            self._cleanup_changed = now
        self._cleanup_goal = goal
        return goal if goal is not None else self._explore(obs, group, now)

    def _explore(self, obs, group, now):
        # The old eight geometric points leave large gaps after the army has
        # beaten an expanding bot. Sweep the public rectangle systematically.
        info = _get(obs, 'map_info', {})
        width, height = int(_get(info, 'width', 130)), int(_get(info, 'height', 130))
        points = [(x, y) for x in range(6, width - 3, 10) for y in range(6, height - 3, 10)]
        if not points:
            return super()._explore(obs, group, now)
        for p in points:
            if any(_dist(_point(u), p) <= 4 for u in group.values()):
                self._sweep_checked.add(p)
        available = [p for p in points if p not in self._sweep_checked and self._deferred.get(p, 0) <= now]
        if not available:
            self._sweep_checked.clear()
            available = points
        centroid = (sum(_point(u)[0] for u in group.values()) / len(group),
                    sum(_point(u)[1] for u in group.values()) / len(group))
        goal = self.progress.get('waypoint')
        if goal not in available:
            goal = min(available, key=lambda p: _dist(centroid, p))
            self.progress.update(waypoint=goal, last_change=now, last_centroid=centroid, stalled=False)
        elif _dist(centroid, self.progress.get('last_centroid') or centroid) > 1:
            self.progress.update(last_change=now, last_centroid=centroid, stalled=False)
        elif now - self.progress['last_change'] > 25:
            self._deferred[goal] = now + 90
            self.progress.update(waypoint=None, last_change=now, stalled=True)
            return self._explore(obs, group, now)
        return _clip(goal, obs)

    def snapshot(self):
        return dict(super().snapshot(), execution_version='rush-v5.1',
                    cleanup=dict(metrics=dict(self.cleanup_metrics), goal=self._cleanup_goal,
                                 sweep_checked=len(self._sweep_checked)))


class CombatMicroV51(CombatMicroV3):
    """Keep combat micro; prevent formation from vetoing movement indefinitely."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._formation_started = None
        self._formation_release_until = 0.
        self._macro_intents = {}

    def apply(self, obs, pb, now, commands, *, controlled_ids=None, cohort_ids=None, engage=True):
        old_formation = self.formation
        own = {int(_get(u, 'actor_id')) for u in _get(obs, 'units', [])}
        allowed = own if controlled_ids is None else own & set(controlled_ids)
        for c in commands:
            uid = int(_get(c, 'actor_id', 0))
            if uid in allowed and engage and _get(c, 'action') in {pb.MOVE, pb.ATTACK_MOVE}:
                self._macro_intents[uid] = c
            elif uid:
                # Explicit STOP/attack or a new non-movement owner supersedes the
                # old march. Restoring that march would violate current intent.
                self._macro_intents.pop(uid, None)
        self._macro_intents = {uid: c for uid, c in self._macro_intents.items()
                               if uid in allowed and engage}
        waiting = {uid for uid, (_, signature) in self.last.items()
                   if uid in allowed and engage and signature[0] in {'formation_wait', 'regroup'}}
        if waiting and self._formation_started is None:
            self._formation_started = now
        if self._formation_started is not None and now - self._formation_started >= 8:
            self._formation_release_until = now + 45
            self._formation_started = None
            self.metrics['bounded_formation_releases'] += 1
        released = now < self._formation_release_until
        if released:
            self.formation = False
            # A previous STOP must be actively replaced: the macro may remember
            # its suppressed move as sent and otherwise wait six seconds.
            macro_ids = {int(_get(c, 'actor_id', 0)) for c in commands}
            for uid in waiting - macro_ids:
                if uid in self._macro_intents:
                    commands = list(commands) + [self._macro_intents[uid]]
            self.last = {uid: v for uid, v in self.last.items() if v[1][0] not in {'formation_wait', 'regroup'}}
        try:
            out = super().apply(obs, pb, now, commands, controlled_ids=controlled_ids,
                                cohort_ids=cohort_ids, engage=engage)
        finally:
            self.formation = old_formation
        active = any(signature[0] in {'formation_wait', 'regroup'} for _, signature in self.last.values())
        if not active:
            self._formation_started = None
        return out
