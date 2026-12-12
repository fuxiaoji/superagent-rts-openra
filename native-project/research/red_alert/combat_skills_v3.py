"""Ground combat skills using current visible actors and public RA weapon roles.

This is a hand-written execution skill, not learned policy or calibrated combat
model.  Native OpenRA ground squads motivated retaining an active engagement and
regrouping a dispersed march; the implementation here is independent Python.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from math import hypot
from statistics import median

from .framework_tactics import _get
from .tactics_v2 import TacticalCommanderV2


INFANTRY = {'e1', 'e2', 'e3', 'e4', 'e6', 'e7', 'dog', 'shok', 'spy', 'medi', 'mech'}
ARTILLERY = {'arty', 'v2rl'}
ARMOR = {'1tnk', '2tnk', '3tnk', '4tnk', 'ttnk', 'stnk', 'apc', 'ftrk'}
AIR = {'mig', 'yak', 'heli', 'hind', 'tran', 'badr', 'u2'}
ANTI_AIR = {'e3', 'ftrk', '4tnk'}
# Public rules, pinned RA weapons/rules. Used when the restricted view omits range.
RANGE = {'e1': 5., 'e2': 4., 'e3': 5., 'e4': 5., 'e7': 7., 'dog': 1.5,
         '1tnk': 4.75, '2tnk': 4.75, '3tnk': 4.75, '4tnk': 6.5,
         'arty': 12., 'v2rl': 10., 'apc': 4., 'jeep': 4., 'ftrk': 6.,
         'ttnk': 7., 'stnk': 6.}
HP = {'e1': 5000., 'e2': 5000., 'e3': 4500., 'e4': 4000., 'dog': 1800.,
      '1tnk': 23000., '2tnk': 46000., '3tnk': 60000., '4tnk': 90000.,
      'arty': 10000., 'v2rl': 20000., 'apc': 35000., 'ftrk': 15000.}


def _type(actor):
    return str(_get(actor, 'type', '')).lower()


def _point(actor):
    return int(_get(actor, 'cell_x', 0)), int(_get(actor, 'cell_y', 0))


def _distance(a, b):
    ax, ay = _point(a)
    bx, by = _point(b)
    return hypot(ax - bx, ay - by)


def _range(actor):
    measured = float(_get(actor, 'attack_range', 0))
    return measured / 1024. if measured > 0 else RANGE.get(_type(actor), 5.)


def _combat(actor):
    kind = _type(actor)
    return ('husk' not in kind and kind not in {'harv', 'mcv', 'truk'}
            and _get(actor, 'can_attack', kind in RANGE))


def _preference(own, enemy, is_building=False):
    """Tactical preference, deliberately a heuristic rather than kill probability."""
    role, target = _type(own), _type(enemy)
    if target in AIR:
        return 5. if role in ANTI_AIR else 0.
    if is_building:
        return 1.4 if role in ARTILLERY else .8
    if role in ARTILLERY:
        return 5. if target in INFANTRY else 2.5
    if role in {'e1', 'jeep', 'apc', 'ftrk', 'e4', 'dog', 'e7'}:
        return {'e4': 7., 'e3': 6., 'e2': 5., 'e1': 4.}.get(target, 3. if target in INFANTRY else .7)
    if role == 'e3':
        return 5. if target in ARMOR | ARTILLERY else .65
    if role in ARMOR:
        return {'v2rl': 6., 'arty': 6., 'e3': 4.5, 'apc': 4.}.get(target, 3. if target in ARMOR else 1.5)
    return 1.


def _shot_damage(own, enemy):
    """Approximate public-rule volley for assignment saturation, not a simulator."""
    role, target = _type(own), _type(enemy)
    soft = target in INFANTRY
    if role == 'e1':
        return 1200. if soft else 120.
    if role == 'e3':
        return 1500. if soft else 5000.
    if role in ARTILLERY:
        return 12000. if soft else 6000.
    if role in {'apc', 'jeep', 'ftrk'}:
        return 2500. if soft else 800.
    if role == '1tnk':
        return 800. if soft else 2500.
    if role in {'2tnk', '3tnk', '4tnk'}:
        return 1200. if soft else 5000.
    return 1500.


class CombatMicroV3:
    """Postprocess macro commands; micro owns only nearby, current engagements.

    ``apply(raw_or_restricted_obs, pb, now, macro_commands)`` retains unrelated
    production/building commands. Optional ``controlled_ids`` limits authority;
    ``cohort_ids`` enables regrouping of a dispersed, out-of-contact marching
    cohort. The caller may disable this skill for the matched execution ablation.
    """

    def __init__(self, *, focus_fire=True, kite=True, preserve=True, formation=True):
        self.focus_fire = focus_fire
        self.kite = kite
        self.preserve = preserve
        self.formation = formation
        self.last = {}
        self.retreat_until = {}
        self.metrics = Counter()
        self.sent = []
        self.engaged_ids = set()
        self.last_now = 0.

    def _record(self, uid, kind, target, now, tick):
        self.sent.append(dict(unit_id=uid, skill=kind, target=target,
                              wall_s=now, tick=tick, reported='sent_unconfirmed'))
        self.sent = self.sent[-64:]
        self.metrics[kind] += 1

    def _emit(self, pb, unit, kind, target, now, tick):
        uid = int(_get(unit, 'actor_id'))
        signature = (kind, tuple(target) if isinstance(target, (list, tuple)) else target)
        old = self.last.get(uid)
        if old and old[1] == signature and kind == 'formation_wait' and _get(unit, 'is_idle', False):
            return None
        # Let an accepted attack continue; reissue only after a long interval or idle.
        interval = 8. if kind == 'focus' else 1.2
        if old and old[1] == signature and now - old[0] < interval and not _get(unit, 'is_idle', False):
            self.metrics['continued_without_reissue'] += 1
            return None
        if old and now - old[0] < .6:
            return None
        self.last[uid] = now, signature
        self._record(uid, kind, target, now, tick)
        if kind == 'focus':
            return pb.Command(action=pb.ATTACK, actor_id=uid, target_actor_id=int(target))
        if kind == 'formation_wait':
            return pb.Command(action=pb.STOP, actor_id=uid)
        return pb.Command(action=pb.MOVE if kind in {'kite', 'preserve'} else pb.ATTACK_MOVE,
                          actor_id=uid, target_x=target[0], target_y=target[1])

    @staticmethod
    def _away(unit, threat, obs, step=4):
        x, y = _point(unit)
        ex, ey = _point(threat)
        dx, dy = x - ex, y - ey
        norm = hypot(dx, dy)
        if norm < .1:
            dx, dy, norm = 1., 0., 1.
        # Small stable lateral offsets avoid an entire infantry group sharing a cell.
        flank = 1 if int(_get(unit, 'actor_id')) % 2 else -1
        nx = round(x + step * dx / norm - flank * dy / norm)
        ny = round(y + step * dy / norm + flank * dx / norm)
        info = _get(obs, 'map_info')
        return (max(0, min(int(_get(info, 'width', 1)) - 1, nx)),
                max(0, min(int(_get(info, 'height', 1)) - 1, ny)))

    def apply(self, obs, pb, now, commands, *, controlled_ids=None, cohort_ids=None, engage=True):
        self.last_now = now
        tick = int(_get(obs, 'tick', 0))
        units = {int(_get(u, 'actor_id')): u for u in _get(obs, 'units', [])
                 if _combat(u) and _type(u) not in AIR}
        if controlled_ids is not None:
            allowed = set(controlled_ids)
            units = {uid: u for uid, u in units.items() if uid in allowed}
        enemy_units = [e for e in _get(obs, 'visible_enemies', []) if 'husk' not in _type(e)]
        buildings = list(_get(obs, 'visible_enemy_buildings', []))
        building_ids = {int(_get(e, 'actor_id')) for e in buildings}
        enemies = enemy_units + buildings
        claimed = set()
        out = []
        assigned_damage = Counter()
        self.engaged_ids = set()

        # Assign specialists first, so riflemen do not inherit their armored targets.
        ordered = sorted(units, key=lambda uid: (0 if _type(units[uid]) in ARTILLERY else
                                                 1 if _type(units[uid]) == 'e3' else 2, uid))
        for uid in ordered:
            unit = units[uid]
            kind = _type(unit)
            weapon_range = _range(unit)
            local = [e for e in enemies if _distance(unit, e) <= weapon_range + 2.5
                     and _preference(unit, e, int(_get(e, 'actor_id')) in building_ids) > 0]
            threats = [e for e in enemy_units if _combat(e) and _distance(unit, e) <= 9]
            closest = min(threats, key=lambda e: _distance(unit, e)) if threats else None
            decision = None
            hp = float(_get(unit, 'hp_percent', 1.))

            if self.preserve and kind in ARMOR | ARTILLERY and hp <= .28 and closest is not None:
                self.retreat_until[uid] = now + 3.
            if closest is not None and self.retreat_until.get(uid, 0) > now:
                decision = 'preserve', self._away(unit, closest, obs, 6)
            elif self.kite and closest is not None:
                distance = _distance(unit, closest)
                # Artillery has a public 4-cell minimum range. Moving infantry away
                # from a close flame/dog contact also breaks tightly packed targets.
                too_close = ((kind in ARTILLERY and distance < 5.5) or
                             (kind in INFANTRY and _type(closest) in {'e4', 'dog'} and distance < 3.8))
                if too_close:
                    decision = 'kite', self._away(unit, closest, obs, 3)

            if decision is None and local and self.focus_fire and engage:
                def score(enemy):
                    eid = int(_get(enemy, 'actor_id'))
                    distance = _distance(unit, enemy)
                    hp_left = HP.get(_type(enemy), 40000.) * float(_get(enemy, 'hp_percent', 1.))
                    saturation = assigned_damage[eid] / max(1., hp_left)
                    preference = _preference(unit, enemy, eid in building_ids)
                    # Prefer enemies already in reach; do not chase a specialist target
                    # past a nearby threat just because its class score is higher.
                    return preference / (1 + distance / 5.) / (1 + max(0., distance - weapon_range)) / (1 + saturation * 2.)
                target = max(local, key=score)
                eid = int(_get(target, 'actor_id'))
                assigned_damage[eid] += _shot_damage(unit, target)
                decision = 'focus', eid

            if decision is not None:
                claimed.add(uid)
                self.engaged_ids.add(uid)
                command = self._emit(pb, unit, *decision, now, tick)
                if command is not None:
                    out.append(command)

        # Native-like march cohesion, restricted to the committed main cohort.
        cohort = {uid: units[uid] for uid in (cohort_ids or []) if uid in units}
        if self.formation and engage and len(cohort) >= 6 and not (set(cohort) & self.engaged_ids):
            cx = median(_point(u)[0] for u in cohort.values())
            cy = median(_point(u)[1] for u in cohort.values())
            anchor = min(cohort.values(), key=lambda u: hypot(_point(u)[0] - cx, _point(u)[1] - cy))
            distances = {uid: _distance(u, anchor) for uid, u in cohort.items()}
            if max(distances.values()) > 12 and sum(d <= 6 for d in distances.values()) < len(cohort) * .8:
                for uid, unit in cohort.items():
                    claimed.add(uid)
                    decision = ('formation_wait', None) if distances[uid] <= 6 else ('regroup', _point(anchor))
                    command = self._emit(pb, unit, *decision, now, tick)
                    if command is not None:
                        out.append(command)

        self.metrics['macro_orders_suppressed'] += sum(
            int(_get(c, 'actor_id', 0)) in claimed for c in commands)
        retained = [c for c in commands if int(_get(c, 'actor_id', 0)) not in claimed]
        if not engage:
            retained = [pb.Command(action=pb.MOVE, actor_id=_get(c, 'actor_id'),
                                   target_x=_get(c, 'target_x'), target_y=_get(c, 'target_y'))
                        if _get(c, 'action') == pb.ATTACK_MOVE and int(_get(c, 'actor_id', 0)) in units
                        else c for c in retained]
        # Forget vanished own actors; enemy targets are never retained as live actors.
        self.last = {uid: value for uid, value in self.last.items() if uid in units}
        self.retreat_until = {uid: expiry for uid, expiry in self.retreat_until.items() if uid in units and expiry > now}
        return retained + out

    def snapshot(self):
        return dict(enabled=dict(focus_fire=self.focus_fire, kite=self.kite,
                                 preserve=self.preserve, formation=self.formation),
                    metrics=dict(self.metrics), engaged_ids=sorted(self.engaged_ids),
                    sent=deepcopy(self.sent), receipt_semantics='submitted only, not engine acceptance')


class TacticalCommanderV3(TacticalCommanderV2):
    """Drop-in macro commander with shared combat micro for every research arm."""

    def __init__(self, **micro_options):
        super().__init__()
        self.micro = CombatMicroV3(**micro_options)

    def tick(self, obs, pb, now):
        commands = super().tick(obs, pb, now)
        controlled = self.plan['unit_ids'] if self.plan and self.plan['explicit'] else None
        return self.micro.apply(obs, pb, now, commands, controlled_ids=controlled,
                                cohort_ids=self.committed if self.phase == 'attack' else None,
                                engage=self.plan['mode'] not in {'retreat', 'hold'})

    def snapshot(self):
        return dict(super().snapshot(), combat_micro=self.micro.snapshot())
