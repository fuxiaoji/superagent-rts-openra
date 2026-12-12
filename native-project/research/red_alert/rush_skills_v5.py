"""Full-game ground skills, using only policy-visible observations.

The v3 full-game loss kept two miners for eighteen minutes. These skills remove
the worker/army savings deadlock, keep an economical defensive opening, and
require a mixed force before sending the main army through unexplored terrain.
They are development heuristics; a command is submitted, never acknowledged.
"""
from __future__ import annotations

from collections import Counter
from math import hypot

from .economy_v2 import _command, _cost, _DEFENSE_COSTS, _FACTION_UNITS
from .economy_v3 import EconomyCommanderV3
from .framework_tactics import _get
from .tactics_v2 import TacticalCommanderV2


TANKS = {'1tnk', '2tnk', '3tnk', '4tnk', 'ttnk', 'stnk'}
ARTILLERY = {'arty', 'v2rl'}
DEFENSES = {'pbox', 'hbox', 'gun', 'ftur', 'tsla', 'sam', 'agun'}
GROUND_DEFENSES = DEFENSES - {'sam', 'agun'}


def _kind(a):
    return str(_get(a, 'type', '')).lower()


def _point(a):
    return int(_get(a, 'cell_x', 0)), int(_get(a, 'cell_y', 0))


def _dist(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def _towards(a, b, length):
    distance = max(.01, _dist(a, b))
    return round(a[0] + length * (b[0] - a[0]) / distance), round(a[1] + length * (b[1] - a[1]) / distance)


def _clip(point, obs):
    info = _get(obs, 'map_info', {})
    return (max(1, min(int(_get(info, 'width', 130)) - 2, point[0])),
            max(1, min(int(_get(info, 'height', 130)) - 2, point[1])))


class EconomyCommanderV5(EconomyCommanderV3):
    """Income growth has its own budget; cheap cover cannot block every miner."""

    def __init__(self):
        super().__init__()
        self.plan.update(harvester_target=6, refinery_target=3, reserve=100,
                         unit_targets={'e1': 18, 'e3': 12, '1tnk': 2, '2tnk': 18,
                                       '3tnk': 18, 'arty': 5, 'v2rl': 5, 'ftrk': 2})
        self._defense_target = 4
        self.stage = 'opening'
        self.decisions = []
        self._front = None

    def _placement(self, item, obs, buildings, units):
        base = next((b for b in buildings if _kind(b) == 'fact'), buildings[0] if buildings else None)
        if base is None:
            return 0, 0
        origin = _point(base)
        info = _get(obs, 'map_info', {})
        center = int(_get(info, 'width', 130)) // 2, int(_get(info, 'height', 130)) // 2
        visible = list(_get(obs, 'visible_enemies', [])) + list(_get(obs, 'visible_enemy_buildings', []))
        if visible:
            near = min(visible, key=lambda e: _dist(_point(e), origin))
            self._front = _point(near)
        front = self._front or center
        if item in DEFENSES:
            # Extend from our own observed structures; engine validates adjacency
            # and falls back to its unchanged legal placement search if blocked.
            anchor = min(buildings, key=lambda b: _dist(_point(b), front))
            return _clip(_towards(_point(anchor), front, 3), obs)
        if item == 'proc' and sum(_kind(b) == 'proc' for b in buildings) >= 2:
            miners = [u for u in units if _kind(u) == 'harv']
            if miners:
                miner = max(miners, key=lambda u: _dist(_point(u), origin))
                anchor = min(buildings, key=lambda b: _dist(_point(b), _point(miner)))
                return _clip(_towards(_point(anchor), _point(miner), 4), obs)
        return 0, 0

    def tick(self, obs, pb, now):
        if _get(obs, 'done', False):
            return []
        self._last_now = now
        buildings = list(_get(obs, 'buildings', []))
        units = [u for u in _get(obs, 'units', []) if 'husk' not in _kind(u)]
        queues = list(_get(obs, 'production', []))
        available = {str(x).lower() for x in _get(obs, 'available_production', [])}
        count = Counter(_kind(b) for b in buildings)
        observed = Counter(_kind(u) for u in units)
        pending = Counter(str(_get(q, 'item', '')).lower() for q in queues)
        qtypes = {str(_get(q, 'queue_type', '')).lower() for q in queues}
        if count['tent'] or ('tent' in available and 'barr' not in available):
            self._faction = 'allies'
        elif count['barr'] or ('barr' in available and 'tent' not in available):
            self._faction = 'soviet'
        eco = _get(obs, 'economy', {})
        credits = int(_get(eco, 'cash', 0)) + int(_get(eco, 'ore', 0))
        committed = sum(max(0, int(_get(q, 'remaining_cost', 0))) for q in queues)
        # Production consumes credits over time. Reserve part of outstanding work,
        # rather than demanding every queue's whole future cost up front.
        balance = max(0, credits - committed * .35)
        reserve = min(self.plan['reserve'], 150) if now < 180 else self.plan['reserve']
        miners = int(_get(eco, 'harvester_count', observed['harv']))
        workers = miners + pending['harv'] + pending['proc']
        armor = sum(observed[k] for k in TANKS)
        infantry = observed['e1'] + observed['e3']
        artillery = sum(observed[k] for k in ARTILLERY)
        threats = [e for e in _get(obs, 'visible_enemies', [])
                   if 'husk' not in _kind(e) and _kind(e) not in {'harv', 'mcv'}
                   and buildings and min(_dist(_point(e), _point(b)) for b in buildings) < 16]
        emergency = len(threats) >= 5 and armor + infantry < len(threats) * 1.5
        out = []

        def issue(action, item=None, queue=None, fraction=1., fields=None):
            nonlocal balance
            cost = _DEFENSE_COSTS.get(item, _cost(item)) if item else 0
            if item and (item not in available or cost is None):
                return False
            if queue and (queue in qtypes or not self._due(('queue', queue), now, 1.)):
                return False
            needed = max(50., cost * fraction) if cost else 0
            if balance < needed + reserve:
                return False
            cmd = _command(pb, action, **({'item_type': item} if item else {}), **(fields or {}))
            if cmd is None:
                return False
            out.append(cmd)
            balance -= needed
            if queue:
                qtypes.add(queue)
            self.decisions.append(dict(wall_s=now, tick=int(_get(obs, 'tick', 0)),
                                       action=action, item=item, stage=self.stage))
            self.decisions = self.decisions[-32:]
            return True

        mcv = next((u for u in units if _kind(u) == 'mcv'), None)
        if mcv and self._due('deploy', now, 1.):
            cmd = _command(pb, 'DEPLOY', actor_id=int(_get(mcv, 'actor_id')))
            if cmd is not None:
                out.append(cmd)
        for q in queues:
            kind = str(_get(q, 'queue_type', '')).lower()
            if kind in {'building', 'defense'} and float(_get(q, 'progress', 0)) >= .999:
                if self._due(('place', kind), now, .6):
                    item = str(_get(q, 'item', '')).lower()
                    x, y = self._placement(item, obs, buildings, units)
                    cmd = _command(pb, 'PLACE_BUILDING', item_type=item, target_x=x, target_y=y)
                    if cmd is not None:
                        out.append(cmd)
        for b in buildings:
            uid = int(_get(b, 'actor_id'))
            hp = float(_get(b, 'hp_percent', 1.))
            if hp >= .96:
                self._repair_latched.discard(uid)
            if .05 < hp < .85 and uid not in self._repair_latched and credits > 100:
                if self._due(('repair', uid), now, 12.):
                    cmd = _command(pb, 'REPAIR', actor_id=uid)
                    if cmd is not None:
                        out.append(cmd)
                        self._repair_latched.add(uid)

        power = int(_get(eco, 'power_provided', 0))
        drain = int(_get(eco, 'power_drained', 0))
        barracks = count['tent'] + count['barr']
        build = None
        self.stage = 'cover' if workers < 4 else 'income' if workers < self.plan['harvester_target'] else 'army'
        if not count['powr'] and not count['apwr']:
            build = 'powr'
        elif power < drain or (count['weap'] and power - drain < 30):
            build = 'apwr' if 'apwr' in available else 'powr'
        elif not count['proc']:
            build = 'proc'
        elif not barracks:
            build = 'tent' if 'tent' in available else 'barr'
        elif count['proc'] < min(2, self.plan['refinery_target']):
            build = 'proc'
        elif not count['weap']:
            build = 'weap'
        elif count['proc'] < self.plan['refinery_target'] and (armor >= 2 or infantry >= 8) and not emergency:
            build = 'proc'
        elif workers >= min(4, self.plan['harvester_target']) and self.plan['tech_level'] != 'basic' and not count['fix']:
            build = 'fix'
        elif workers >= min(4, self.plan['harvester_target']) and armor >= 2 and self.plan['tech_level'] == 'advanced' and not count['dome']:
            build = 'dome'
        elif miners >= 5 and credits >= 4500 and count['weap'] < 2:
            build = 'weap'
        elif miners >= 5 and credits >= 4000 and barracks < 2:
            build = 'tent' if self._faction == 'allies' else 'barr'
        if 'building' not in qtypes and build:
            issue('BUILD', build, 'building', fraction=.65 if build in {'proc', 'weap'} else 1.)

        # One covering tank plus six infantry suffices to add workers. There is
        # no conjunction requiring a large army financed by those missing workers.
        cover = armor >= 1 and infantry >= 6 or infantry >= 10 or now >= 220
        need_worker = workers < self.plan['harvester_target'] and (workers < 2 or cover) and not emergency
        if need_worker and not (build == 'proc' and 'building' in qtypes):
            issue('TRAIN', 'harv', 'vehicle', fraction=.35)

        # Protect the opening and mineral line. Alternate anti-infantry cover
        # with anti-armor once the initial two nests are present.
        built_def = sum(count[k] + pending[k] for k in DEFENSES)
        if barracks and built_def < self._defense_target and (count['proc'] >= 2 or emergency):
            options = ('gun', 'tsla', 'pbox', 'ftur') if built_def >= 2 else ('pbox', 'ftur', 'hbox', 'gun')
            defense = next((k for k in options if k in available), None)
            if defense and (armor >= 1 or built_def < 2 or emergency):
                issue('BUILD', defense, 'defense', fraction=.7)

        totals = observed + pending
        targets = self.plan['unit_targets']
        for queue in ('infantry', 'vehicle'):
            if queue in qtypes:
                continue
            candidates = []
            for item, target in targets.items():
                if item not in available or totals[item] >= target:
                    continue
                if _FACTION_UNITS.get(item, self._faction) not in (self._faction, None):
                    continue
                if (item in {'e1', 'e3'}) != (queue == 'infantry'):
                    continue
                if item in ARTILLERY and self.plan['tech_level'] != 'advanced':
                    continue
                if item not in {'e1', 'e3'} and self.plan['tech_level'] == 'basic':
                    continue
                # Medium/heavy armor supersedes the light-tank opening.
                if item == '1tnk' and ('2tnk' in available) and totals['1tnk'] >= 1:
                    continue
                candidates.append((item, _cost(item)))
            if not candidates:
                continue
            if queue == 'infantry':
                # Riflemen screen rockets and artillery from flame/dog assaults.
                desired = 'e1' if observed['e1'] < max(6, observed['e3'] * 1.5) else 'e3'
                candidates.sort(key=lambda p: (p[0] != desired, (totals[p[0]] + .5) / max(1, targets[p[0]])))
            else:
                candidates.sort(key=lambda p: (
                    0 if p[0] in ARTILLERY and artillery < max(2, armor // 3) else
                    1 if p[0] in {'2tnk', '3tnk'} else 2,
                    (totals[p[0]] + .5) / max(1, targets[p[0]])))
            # Keep some cash towards an unavailable core structure; after the
            # factory is placed, no next-tank savings floor suppresses infantry.
            if queue == 'infantry' and not count['weap'] and infantry >= 6 and not emergency:
                continue
            item = candidates[0][0]
            issue('TRAIN', item, queue, fraction=.3 if queue == 'vehicle' else .5)
        return out

    def snapshot(self):
        return dict(super().snapshot(), execution_version='rush-v5', stage=self.stage,
                    recent_decisions=list(self.decisions))


class TacticalCommanderV5(TacticalCommanderV2):
    """Build up, scout cheaply, reinforce the main force, and siege defenses."""

    def __init__(self):
        super().__init__()
        self.scouts = set()
        self._scout_goal = None
        self._scout_changed = 0.
        self._base = None
        self._front = None

    def _order(self, pb, uid, point, now, tick, authority, out, move=False):
        point = tuple(point)
        previous = self.last_sent.get(uid)
        if previous and previous[1] == point and previous[2] == authority and tick - previous[0] < 150:
            return
        if previous and previous[2] == authority and tick - previous[0] < 20:
            return
        action = pb.MOVE if move and hasattr(pb, 'MOVE') else pb.ATTACK_MOVE
        out.append(pb.Command(action=action, actor_id=uid, target_x=point[0], target_y=point[1]))
        self.last_sent[uid] = (tick, point, authority)
        self.sent.append(dict(unit_id=uid, target=list(point), tick=tick, plan_version=self.version,
                              authority=authority, reported='sent_unconfirmed'))

    def tick(self, obs, pb, now):
        self.last_now = now
        if _get(obs, 'done', False):
            return []
        if self.plan is None or now - self.started >= self.TTL:
            self.set_plan(dict(mode='auto'), obs, now)
        all_units = self._combat(obs)
        units = {i: u for i, u in all_units.items() if i in self.plan['unit_ids']} if self.plan['explicit'] else all_units
        buildings = list(_get(obs, 'buildings', []))
        base = next((b for b in buildings if _kind(b) == 'fact'), buildings[0] if buildings else None)
        if base:
            self._base = _point(base)
        self.rally = self._base
        if not units or self.rally is None:
            return []
        tick = int(_get(obs, 'tick', 0))
        info = _get(obs, 'map_info', {})
        center = int(_get(info, 'width', 130)) // 2, int(_get(info, 'height', 130)) // 2
        enemies = [e for e in _get(obs, 'visible_enemies', []) if 'husk' not in _kind(e) and _kind(e) not in {'harv', 'mcv'}]
        visible_b = list(_get(obs, 'visible_enemy_buildings', []))
        contacts = enemies + visible_b
        if contacts:
            self._front = _point(min(contacts, key=lambda e: _dist(_point(e), self.rally)))
        forward = self._front or center
        front = _clip(_towards(self.rally, forward, 7), obs)
        rear = _clip(_towards(self.rally, forward, 3), obs)
        armor = sum(_kind(u) in TANKS for u in units.values())
        artillery = sum(_kind(u) in ARTILLERY for u in units.values())
        infantry = sum(_kind(u) in {'e1', 'e3'} for u in units.values())
        mode = self.plan['mode']
        out = []
        if mode in {'hold', 'retreat', 'defend'}:
            self.phase = mode
            target = self.plan['target'] if mode == 'defend' and self.plan['target'] else rear if mode == 'retreat' else front
            if mode != 'hold':
                for uid, u in units.items():
                    point = rear if _kind(u) in ARTILLERY and mode == 'defend' else target
                    self._order(pb, uid, point, now, tick, mode, out, move=mode == 'retreat')
            self.sent = self.sent[-64:]
            return out

        # Early contact should be fought under cover instead of triggering a
        # ten-infantry expedition. Attack intent can deliberately lower the gate.
        ready = ((armor >= 6 and artillery >= 2 and infantry >= 6) or
                 (len(units) >= 28 and armor >= 4 and artillery >= 1) or
                 (armor >= 10 and len(units) >= 20))
        if mode == 'attack':
            ready = ready or armor >= 4 and len(units) >= 14
        if self.phase not in {'attack', 'siege'} and ready and mode != 'scout':
            self.phase = 'attack'
            self.committed = set(units)
            self.loss_baseline = set(units)
            self._event('cohort_committed', size=len(units), armor=armor, artillery=artillery)
        if self.phase in {'attack', 'siege'}:
            self.force_survival = len(self.loss_baseline & set(units)) / max(1, len(self.loss_baseline))
            if armor < 3 or (len(units) < 12 and self.force_survival < .55):
                self.phase = 'rally'
                self.committed.clear()
                self.metrics['regrouped'] += 1
                self.reassess_reason = 'mixed_force_depleted'
                self._event('force_loss_regroup', survivors=len(units))

        threats = [e for e in enemies if buildings and min(_dist(_point(e), _point(b)) for b in buildings) <= 21]
        self.guard_ids = set()
        if threats:
            threat = min(threats, key=lambda e: _dist(_point(e), self.rally))
            target = _point(threat)
            guard_n = len(units) if self.phase not in {'attack', 'siege'} else min(len(units), max(6, len(threats) * 2))
            self.guard_ids = set(sorted(units, key=lambda i: _dist(_point(units[i]), target))[:guard_n])
            self.fast_until = now + 3
            ids = sorted(int(_get(e, 'actor_id')) for e in threats)
            if not self.fast_events or ids != self.fast_events[-1]['visible_ids'] or now - self.fast_events[-1]['time'] >= 2:
                self.fast_events.append(dict(time=now, tick=tick, visible_ids=ids, target=list(target)))
                self.fast_events = self.fast_events[-32:]
                self.metrics['fast_versions'] += 1
            for uid in self.guard_ids:
                self._order(pb, uid, target, now, tick, 'fast', out)

        main = set(units) - self.guard_ids
        if self.phase in {'attack', 'siege'}:
            # Newly produced units reinforce the living army, rather than waiting
            # at the factory until the original fixed cohort has been annihilated.
            self.committed = set(main)
            group = {i: units[i] for i in main}
            if group:
                cx = sum(_point(u)[0] for u in group.values()) / len(group)
                cy = sum(_point(u)[1] for u in group.values()) / len(group)
                centroid = cx, cy
                local_def = [b for b in visible_b if _kind(b) in GROUND_DEFENSES and _dist(_point(b), centroid) < 24]
                siege = min(local_def, key=lambda b: _dist(_point(b), centroid)) if local_def and artillery else None
                if siege:
                    self.phase = 'siege'
                    target = _point(siege)
                    # Artillery outranges static ground weapons. The screen holds
                    # behind its firing line; shared micro handles mobile contacts.
                    for uid in main:
                        distance = 10 if _kind(units[uid]) in ARTILLERY else 11
                        point = _clip(_towards(target, centroid, distance), obs)
                        self._order(pb, uid, point, now, tick, 'siege', out)
                else:
                    self.phase = 'attack'
                    if self.plan['target'] is not None:
                        target = self.plan['target']
                    elif visible_b:
                        priority = {'weap': 0, 'proc': 1, 'fact': 2, 'barr': 3, 'tent': 3}
                        b = min(visible_b, key=lambda b: _dist(_point(b), centroid) + priority.get(_kind(b), 4) * 3)
                        target = _point(b)
                    else:
                        target = self._target(obs, group, now)
                    for uid in main:
                        # A distant reinforcement first joins the current force.
                        point = _clip((round(cx), round(cy)), obs) if _dist(_point(units[uid]), centroid) > 18 else target
                        self._order(pb, uid, point, now, tick, 'plan', out)
                self.last_target = target
        else:
            self.phase = 'rally'
            # Probe the geometrically opposite side with expendable infantry;
            # this uses the public map bounds, never the opponent's actual spawn.
            if not threats and (len(units) >= 10 or mode == 'scout'):
                self.scouts.intersection_update(main)
                if not self.scouts:
                    options = [i for i in main if _kind(units[i]) == 'e1'] or list(main)
                    self.scouts = set(sorted(options)[:1 if mode != 'scout' else min(3, self.plan['squad_size'])])
                scout_group = {i: units[i] for i in self.scouts}
                if self._scout_goal is None:
                    self._scout_goal = _clip((2 * center[0] - self.rally[0], 2 * center[1] - self.rally[1]), obs)
                    self._scout_changed = now
                if any(_dist(_point(u), self._scout_goal) < 4 for u in scout_group.values()) or now - self._scout_changed > 35:
                    self._scout_goal = self._target(obs, scout_group, now)
                    self._scout_changed = now
                for uid in self.scouts:
                    self._order(pb, uid, self._scout_goal, now, tick, 'scout', out)
                main -= self.scouts
            for uid in main:
                point = rear if _kind(units[uid]) in ARTILLERY else front
                self._order(pb, uid, point, now, tick, 'rally', out)
        self.last_sent = {i: v for i, v in self.last_sent.items() if i in all_units}
        self.sent = self.sent[-64:]
        return out

    def snapshot(self):
        return dict(super().snapshot(), execution_version='rush-v5', scout_ids=sorted(self.scouts),
                    scout_goal=self._scout_goal)
