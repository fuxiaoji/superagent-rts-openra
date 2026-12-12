"""Goal-directed cleanup progress using legal own positions only."""
from __future__ import annotations

from .cleanup_skills_v5 import TacticalCommanderV51
from .framework_tactics import _get
from .rush_skills_v5 import _point, _dist, _clip


class TacticalCommanderV52(TacticalCommanderV51):
    """Defer blocked sweep goals even when the army shuffles around them."""

    def __init__(self):
        super().__init__()
        self._sweep_goal = None
        self._sweep_best_distance = None
        self._sweep_progress_time = 0.
        self.cleanup_metrics['deferred_blocked_sweep_goals'] = 0

    def _target(self, obs, group, now):
        # An MCV is a required conquest actor. This is a current visible contact,
        # never a request for the engine's hidden actor list.
        if self.plan['target'] is None and not _get(obs, 'visible_enemy_buildings', []):
            mcvs = [u for u in _get(obs, 'visible_enemies', []) if _get(u, 'type', '').lower() == 'mcv']
            if mcvs and group:
                target = min(mcvs, key=lambda e: min(_dist(_point(u), _point(e)) for u in group.values()))
                return _point(target)
        return super()._target(obs, group, now)

    def _explore(self, obs, group, now):
        if not group:
            return self.rally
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
            available = [p for p in points if self._deferred.get(p, 0) <= now]
        centroid = (sum(_point(u)[0] for u in group.values()) / len(group),
                    sum(_point(u)[1] for u in group.values()) / len(group))
        goal = self._sweep_goal
        if goal in available:
            distance = min(_dist(_point(u), goal) for u in group.values())
            if self._sweep_best_distance is None or distance < self._sweep_best_distance - .5:
                self._sweep_best_distance = distance
                self._sweep_progress_time = now
            elif now - self._sweep_progress_time >= 25:
                self._deferred[goal] = now + 300
                available.remove(goal)
                self.cleanup_metrics['deferred_blocked_sweep_goals'] += 1
                self._event('sweep_goal_deferred', target=list(goal), best_distance=distance)
                goal = None
        else:
            goal = None
        if goal is None and available:
            goal = min(available, key=lambda p: _dist(centroid, p))
            self._sweep_best_distance = min(_dist(_point(u), goal) for u in group.values())
            self._sweep_progress_time = now
        self._sweep_goal = goal
        self.progress.update(waypoint=goal, last_change=self._sweep_progress_time,
                             last_centroid=centroid, stalled=goal is None)
        return _clip(goal, obs) if goal is not None else self.rally

    def snapshot(self):
        state = super().snapshot()
        state['execution_version'] = 'rush-v5.2'
        state['cleanup'].update(sweep_best_distance=self._sweep_best_distance,
                                sweep_progress_time=self._sweep_progress_time)
        return state
