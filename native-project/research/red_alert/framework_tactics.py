"""Persistent, observation-bounded military executor for the Red Alert framework."""


def _cmd(pb, actor, target):
    return pb.Command(action=pb.ATTACK_MOVE, actor_id=actor,
                      target_x=target[0], target_y=target[1])


def _get(obj, name, default=None):
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)


class TacticalCommander:
    """Execute versioned tactical plans while retaining autonomous defense and progress."""
    TTL = 120.0
    COOLDOWN = 200
    FAST_HOLD = 20.0

    def __init__(self):
        self.plan = None
        self.version = 0
        self.started = 0.0
        self.last_tick = None
        self.last_sent = {}
        self.routes = {}
        self.fast_until = 0.0
        self.last_now = 0.0
        self.fast_events = []
        self.progress = {}
        self.sent = []

    def set_plan(self, plan, obs, now):
        mode = plan.get('mode')
        if mode not in ('auto', 'defend', 'attack', 'scout', 'retreat', 'hold'):
            raise ValueError('invalid tactical mode')
        width, height = _get(_get(obs, 'map_info'), 'width'), _get(_get(obs, 'map_info'), 'height')
        x, y = plan.get('target_x'), plan.get('target_y')
        if x is not None or y is not None:
            if type(x) is not int or type(y) is not int or width is None or height is None or not (0 <= x < width and 0 <= y < height):
                raise ValueError('target outside public map bounds')
        size = plan.get('squad_size', 8)
        if type(size) is not int or not 1 <= size <= 40:
            raise ValueError('squad_size must be 1..40')
        own = self._combat(obs)
        ids = plan.get('unit_ids', [])
        if not isinstance(ids, list) or any(type(i) is not int for i in ids):
            raise ValueError('unit_ids must be integer list')
        selected = set(ids) if ids else set(own)
        if not selected <= set(own):
            raise ValueError('unit_ids must identify observed own combat units')
        self.version += 1
        self.plan = dict(mode=mode, target=(x, y) if x is not None else None,
                         unit_ids=selected, squad_size=size, exploration=bool(plan.get('exploration', mode in ('auto', 'scout'))))
        self.started = now
        self.progress = dict(last_position={}, last_change=now, stalled=False, waypoint=None)
        self.last_now = now

    @staticmethod
    def _combat(obs):
        units = list(_get(obs, 'units', []) or [])
        return {int(_get(u, 'actor_id')): u for u in units
                if _get(u, 'can_attack', False) and _get(u, 'type', '').lower() not in ('harv', 'mcv', 'husk')}

    @staticmethod
    def _enemy_key(e):
        return _get(e, 'actor_id'), _get(e, 'cell_x'), _get(e, 'cell_y')

    def _waypoint(self, obs, units, now):
        mi = _get(obs, 'map_info'); w, h = _get(mi, 'width'), _get(mi, 'height')
        # Public geometric quadrants, rotated by episode/tick; never uses hidden spawn/resource data.
        points = [(max(0, w//5), max(0, h//5)), (max(0, 4*w//5), max(0, h//5)),
                  (max(0, 4*w//5), max(0, 4*h//5)), (max(0, w//5), max(0, 4*h//5))]
        previous = self.progress.get('waypoint')
        reached = False
        if previous is not None and units:
            near = sum(abs(_get(u,'cell_x')-previous[0])+abs(_get(u,'cell_y')-previous[1]) <= 3 for u in units.values())
            reached = near >= max(1, len(units)//2)
            if reached and previous in points:
                points.remove(previous)
        previous_positions = self.progress.get('last_position', {})
        moved = any(previous_positions.get(i) != (_get(u,'cell_x'), _get(u,'cell_y')) for i,u in units.items())
        if moved:
            self.progress['last_change'] = now
            self.progress['stalled'] = False
        elif now-self.progress.get('last_change', now) >= 12:
            self.progress['stalled'] = True
            if previous in points: points.remove(previous)
        if previous is not None and not reached and not self.progress.get('stalled'):
            return previous
        self.progress['last_position'] = {i: (_get(u,'cell_x'),_get(u,'cell_y')) for i,u in units.items()}
        index = (self.version + int(now//12)) % len(points)
        chosen = points[index]
        self.progress['waypoint'] = chosen
        return chosen

    def tick(self, obs, pb, now):
        self.last_now = now
        if self.plan is None or now-self.started >= self.TTL:
            self.set_plan(dict(mode='auto'), obs, now)
        units = self._combat(obs)
        # User-selected units are a snapshot; absent units are removed and never replaced implicitly.
        self.plan['unit_ids'].intersection_update(units)
        tick = int(_get(obs, 'tick', 0))
        enemies = list(_get(obs, 'visible_enemies', []) or [])
        enemy_buildings = list(_get(obs, 'visible_enemy_buildings', []) or [])
        own_buildings = list(_get(obs, 'buildings', []) or [])
        threats = [e for e in enemies if own_buildings and min(abs(_get(e,'cell_x')-_get(b,'cell_x'))+abs(_get(e,'cell_y')-_get(b,'cell_y')) for b in own_buildings) <= 20]
        if threats:
            self.fast_until = now+self.FAST_HOLD
            event = dict(time=now, kind='base_threat', visible_ids=[_get(e,'actor_id') for e in threats], expiry=self.fast_until)
            if not self.fast_events or self.fast_events[-1]['visible_ids'] != event['visible_ids'] or now-self.fast_events[-1]['time'] >= 1:
                self.fast_events.append(event)
        active_fast = bool(threats) or now < self.fast_until
        main_ids = set(self.plan['unit_ids'])
        squad_ids = set(sorted(main_ids)[:self.plan['squad_size']])
        chosen = set()
        target = self.plan['target']
        mode = self.plan['mode']
        if active_fast and units and own_buildings:
            guard_n = max(2, (len(units)+3)//4)
            guard_n = min(guard_n, max(1, len(units)*3//5))
            base = own_buildings[0]
            guards = sorted(units, key=lambda i: abs(_get(units[i],'cell_x')-_get(base,'cell_x'))+abs(_get(units[i],'cell_y')-_get(base,'cell_y')))[:guard_n]
            chosen.update(guards)
            target = (_get(threats[0],'cell_x'), _get(threats[0],'cell_y')) if threats else (_get(base,'cell_x'),_get(base,'cell_y'))
            # Guards respond to the emergency while the rest keep executing the saved plan.
            main_chosen, main_target = self._main_plan(mode, squad_ids, main_ids, units, obs, enemies, enemy_buildings, now)
            if main_target is not None:
                for uid in sorted(main_chosen - set(guards)):
                    key=(uid, tuple(main_target))
                    if self.last_sent.get(key) is not None and tick-self.last_sent[key] < self.COOLDOWN: continue
                    out_cmd = _cmd(pb, uid, main_target)
                    self.last_sent[key]=tick
                    self.sent.append(dict(unit_id=uid,target=list(main_target),tick=tick,plan_version=self.version,reported='sent_unconfirmed'))
                    # Preserve the guard commands' precedence, then append main-plan commands below.
                    self._pending_main = getattr(self, '_pending_main', [])
                    self._pending_main.append(out_cmd)
        elif mode == 'hold':
            chosen = set()
        elif mode == 'defend':
            chosen = squad_ids
            if target is None and own_buildings: target=(_get(own_buildings[0],'cell_x'),_get(own_buildings[0],'cell_y'))
        elif mode == 'retreat':
            chosen = squad_ids
            if own_buildings: target=(_get(own_buildings[0],'cell_x'),_get(own_buildings[0],'cell_y'))
        elif mode in ('attack','scout'):
            chosen = squad_ids
        else:
            # Auto retains 2 or roughly 25% near-base defenders. Small forces defend in place.
            guard_n = min(max(2, (len(units)+3)//4), max(0,len(units)-1))
            base = own_buildings[0] if own_buildings else None
            defenders = set(sorted(units, key=lambda i: (abs(_get(units[i],'cell_x')-_get(base,'cell_x'))+abs(_get(units[i],'cell_y')-_get(base,'cell_y'))) if base else 0)[:guard_n])
            combat_group = set(units)-defenders
            if len(combat_group) >= 6 and (enemies or enemy_buildings):
                chosen = combat_group
                target = self._enemy_key((enemies or enemy_buildings)[0])[1:]
            elif len(combat_group) >= 6:
                chosen = combat_group
                target = self._waypoint(obs, {i:units[i] for i in chosen}, now)
            else:
                chosen=set()
        if mode == 'scout' and target is None:
            target = self._waypoint(obs, {i:units[i] for i in main_ids}, now)
        if mode == 'attack' and target is None and (enemies or enemy_buildings):
            target = self._enemy_key((enemies or enemy_buildings)[0])[1:]
        if mode == 'auto' and not active_fast and enemy_buildings and len(chosen)>=6:
            target=self._enemy_key(enemy_buildings[0])[1:]
        out=[]
        for uid in sorted(chosen):
            if uid not in units or target is None: continue
            key=(uid, tuple(target))
            if self.last_sent.get(key) is not None and tick-self.last_sent[key] < self.COOLDOWN: continue
            out.append(_cmd(pb, uid, target)); self.last_sent[key]=tick
            self.sent.append(dict(unit_id=uid,target=list(target),tick=tick,plan_version=self.version,reported='sent_unconfirmed'))
        pending = getattr(self, '_pending_main', [])
        self._pending_main = []
        out.extend(pending)
        return out

    def _main_plan(self, mode, squad_ids, main_ids, units, obs, enemies, enemy_buildings, now):
        target=self.plan['target']
        if mode == 'auto':
            guard_n = min(max(2, (len(units)+3)//4), max(0,len(units)-1))
            buildings=_get(obs,'buildings',[])
            base=buildings[0] if buildings else None
            defenders=set(sorted(units, key=lambda i: (abs(_get(units[i],'cell_x')-_get(base,'cell_x'))+abs(_get(units[i],'cell_y')-_get(base,'cell_y'))) if base else 0)[:guard_n])
            group=set(units)-defenders
            if len(group)<6: return set(), None
            if enemies or enemy_buildings:
                target=self._enemy_key((enemies or enemy_buildings)[0])[1:]
            else:
                target=self._waypoint(obs,{i:units[i] for i in group},now)
            return group,target
        if mode == 'hold': return set(), None
        if mode == 'defend':
            if target is None and _get(obs,'buildings',[]):
                b=_get(obs,'buildings')[0]; target=(_get(b,'cell_x'),_get(b,'cell_y'))
            return squad_ids, target
        if mode == 'retreat':
            buildings=_get(obs,'buildings',[])
            return squad_ids, ((_get(buildings[0],'cell_x'),_get(buildings[0],'cell_y')) if buildings else target)
        if mode == 'attack' and target is None and (enemies or enemy_buildings):
            target=self._enemy_key((enemies or enemy_buildings)[0])[1:]
        if mode == 'scout' and target is None:
            target=self._waypoint(obs,{i:units[i] for i in squad_ids if i in units},now)
        return squad_ids, target

    def snapshot(self):
        return dict(plan_version=self.version, plan=self.plan and {**self.plan,'unit_ids':sorted(self.plan['unit_ids'])},
                    fast_events=list(self.fast_events[-32:]), fast_active=self.last_now < self.fast_until,
                    progress=dict(self.progress), sent=list(self.sent[-64:]),
                    receipt_semantics='sent is not confirmed execution')
