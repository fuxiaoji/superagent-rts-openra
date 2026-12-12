"""Three independent LLM planners sharing restricted state and persistent executors.

An engineering prototype inspired by asynchronous hierarchical RTS agents, not
an author implementation. Models choose macro plans; programs keep executing
between responses. Submission receipts never imply engine acknowledgement.
"""
from collections import Counter
from copy import deepcopy
import json

from adapters.openra.policy_view import sanitize_observation
from research.red_alert.framework_economy import EconomyCommander
from research.red_alert.framework_tactics import TacticalCommander


ROLES = ('strategy', 'logistics', 'tactics')
INTERVAL = dict(strategy=45.0, logistics=18.0, tactics=12.0)
COOLDOWN = dict(strategy=20.0, logistics=8.0, tactics=6.0)


class FrameworkCoordinator:
    def __init__(self):
        self.economy = EconomyCommander()
        self.tactics = TacticalCommander()
        self.strategy = dict(objective='balanced', logistics_directive='Establish economy, mixed army and adequate power.',
                             tactical_directive='Guard the base, scout and attack with a coherent force.')
        self.strategy_version = 0
        self.roles = {r: dict(version=0, pending=None, last=-1000.0, dirty=True,
                              accepted=0, rejected=0, failures=0) for r in ROLES}
        self.view = None
        self.events = []
        self.seq = 0

    def observe(self, obs, now):
        view = sanitize_observation(obs)
        if self.view:
            old = self.view
            old_ids = {e['actor_id'] for e in old['visible_enemies'] + old['visible_enemy_buildings']}
            new = {e['actor_id'] for e in view['visible_enemies'] + view['visible_enemy_buildings']} - old_ids
            events = []
            if new:
                events.append('new_visible_contacts')
                self.roles['tactics']['dirty'] = True
            if set(view['available_production']) - set(old['available_production']):
                events.append('new_available_production')
                self.roles['logistics']['dirty'] = True
            if view['economy'].get('harvester_count', 0) < old['economy'].get('harvester_count', 0):
                events.append('harvester_loss')
                self.roles['logistics']['dirty'] = self.roles['strategy']['dirty'] = True
            old_hp = {b['actor_id']: b['hp_percent'] for b in old['buildings']}
            if any(b['hp_percent'] < old_hp.get(b['actor_id'], b['hp_percent']) for b in view['buildings']):
                events.append('base_damage')
                self.roles['tactics']['dirty'] = self.roles['strategy']['dirty'] = True
            for event in events:
                self.events.append(dict(tick=view['tick'], wall_s=now, event=event))
            self.events = self.events[-32:]
        self.view = view

    def due_roles(self, now):
        return [r for r in ROLES if self.roles[r]['pending'] is None
                and now - self.roles[r]['last'] >= COOLDOWN[r]
                and (self.roles[r]['dirty'] or now - self.roles[r]['last'] >= INTERVAL[r])]

    def build_request(self, role, now):
        v = self.view
        if role not in ROLES or v is None:
            raise ValueError('unknown role or no observation')
        state = self.roles[role]
        self.seq += 1
        own = sorted(v['units'], key=lambda u: u['actor_id'])
        combat = [u for u in own if u.get('can_attack') and u['type'] not in ('mcv', 'harv', 'husk')]
        common = dict(economy=v['economy'], own_unit_counts=dict(Counter(u['type'] for u in own)),
                      own_building_counts=dict(Counter(b['type'] for b in v['buildings'])),
                      map_info=v['map_info'], visible_enemies=v['visible_enemies'][:96],
                      visible_enemy_buildings=v['visible_enemy_buildings'][:64],
                      enemy_list_truncated=len(v['visible_enemies']) > 96,
                      events=self.events[-8:], strategy=deepcopy(self.strategy), strategy_version=self.strategy_version)
        if role == 'strategy':
            common.update(logistics_plan=self.economy.snapshot()['plan'], tactics_plan=self.tactics.snapshot()['plan'])
        elif role == 'logistics':
            common.update(available_production=v['available_production'], production=v['production'],
                          buildings=v['buildings'][:64], current_plan=self.economy.snapshot()['plan'])
        else:
            common.update(combat_units=combat[:96], combat_list_truncated=len(combat) > 96,
                          own_buildings=v['buildings'][:64], current_plan=self.tactics.snapshot()['plan'],
                          recent_tactical_state={k: val for k, val in self.tactics.snapshot().items()
                                                 if k in ('fast_active', 'progress')})
        return deepcopy(dict(request_id=f"framework-{self.seq:05d}-{role}", episode_id=v['episode_id'],
                    observation_tick=v['tick'], role=role, task_version=state['version'] + 1,
                    based_on_strategy_version=self.strategy_version, created_wall_s=now, state=common))

    def mark_dispatched(self, request, now):
        state = self.roles[request['role']]
        if state['pending'] is not None:
            raise ValueError('one pending call per role')
        state.update(version=request['task_version'], pending=request['request_id'], last=now, dirty=False)

    def apply_response(self, request, response, obs, now):
        role = request['role']
        state = self.roles[role]
        if state['pending'] != request['request_id']:
            return dict(accepted=False, reason='not_pending')
        state['pending'] = None
        try:
            if not isinstance(response, dict):
                raise ValueError('response_not_object')
            for key in ('request_id', 'episode_id', 'observation_tick', 'role', 'task_version'):
                if type(response.get(key)) is not type(request[key]) or response[key] != request[key]:
                    raise ValueError('identity_mismatch_' + key)
            ttl = response.get('valid_for_seconds')
            if type(ttl) is not int or not 30 <= ttl <= 180:
                raise ValueError('invalid_plan_lifetime')
            if obs.episode_id != request['episode_id'] or now - request['created_wall_s'] > min(ttl, 120):
                raise ValueError('expired_or_cross_episode')
            plan = response.get('plan')
            if not isinstance(plan, dict) or not isinstance(response.get('reason'), str) or len(response['reason']) > 800:
                raise ValueError('invalid_plan_or_reason')
            if role == 'strategy':
                if set(plan) != {'objective', 'logistics_directive', 'tactical_directive'}:
                    raise ValueError('strategy_permissions')
                if plan['objective'] not in ('balanced', 'expand', 'pressure', 'defend', 'tech'):
                    raise ValueError('invalid_objective')
                if any(not isinstance(plan[k], str) or len(plan[k]) > 500 for k in ('logistics_directive', 'tactical_directive')):
                    raise ValueError('invalid_directive')
                self.strategy = deepcopy(plan)
                self.strategy_version += 1
                for r in ('logistics', 'tactics'):
                    self.roles[r]['dirty'] = True
            elif role == 'logistics':
                if set(plan) != {'harvester_target', 'refinery_target', 'reserve', 'unit_targets', 'tech_level'}:
                    raise ValueError('logistics_permissions')
                self.economy.set_plan(plan)
            else:
                if set(plan) != {'mode', 'target_x', 'target_y', 'unit_ids', 'squad_size'}:
                    raise ValueError('tactics_permissions')
                ids = plan.get('unit_ids')
                allowed = {u['actor_id'] for u in request['state']['combat_units']}
                if not isinstance(ids, list) or any(type(i) is not int or i not in allowed for i in ids):
                    raise ValueError('unobserved_combat_actor')
                plan = deepcopy(plan)
                alive = self.tactics._combat(obs)
                plan['unit_ids'] = [i for i in ids if i in alive]
                # Empty selected group caused by deaths must not turn into selecting all.
                if ids and not plan['unit_ids']:
                    plan['mode'] = 'hold'
                self.tactics.set_plan(plan, obs, now)
                self.tactics.TTL = ttl
            if role != 'strategy' and request['based_on_strategy_version'] < self.strategy_version:
                state['dirty'] = True
            state['accepted'] += 1
            return dict(accepted=True, reason=response['reason'], applied_plan=plan,
                        based_on_strategy_version=request['based_on_strategy_version'],
                        current_strategy_version=self.strategy_version)
        except (ValueError, TypeError, KeyError) as exc:
            state['rejected'] += 1
            state['dirty'] = True
            return dict(accepted=False, reason=str(exc))

    def fail(self, request):
        state = self.roles[request['role']]
        state['pending'] = None
        state['failures'] += 1
        state['dirty'] = True

    def tick(self, obs, pb, now):
        # Programs receive the same restricted information as the models.
        return self.economy.tick(self.view, pb, now) + self.tactics.tick(self.view, pb, now)

    def snapshot(self):
        return dict(strategy=deepcopy(self.strategy), strategy_version=self.strategy_version,
                    roles=deepcopy(self.roles), economy=self.economy.snapshot(), tactics=self.tactics.snapshot(),
                    permissions=dict(strategy='directives_only', logistics='economy_and_production',
                                     tactics='own_combat_units_only'), engine_acceptance='unknown')


def messages_for(request):
    role = request['role']
    examples = {
        'strategy': dict(objective='balanced', logistics_directive='Grow to 3 harvesters and 2 refineries, maintain power and build a mixed ground army.',
                         tactical_directive='Defend against raids; scout with a small group and attack known enemy structures when strong.'),
        'logistics': dict(harvester_target=3, refinery_target=2, reserve=200,
                          unit_targets=dict(e1=12, e3=6, **{'1tnk': 4, '2tnk': 6, '3tnk': 6, 'arty': 2, 'v2rl': 2, 'ftrk': 2}), tech_level='advanced'),
        'tactics': dict(mode='auto', target_x=None, target_y=None, unit_ids=[], squad_size=16),
    }
    envelope = {k: request[k] for k in ('request_id', 'episode_id', 'observation_tick', 'role', 'task_version')}
    envelope.update(plan=examples[role], valid_for_seconds=120, reason='Explain the situation and chosen plan briefly.')
    instructions = {
        'strategy': 'You own high-level objectives only. Publish actionable independent logistics and tactical directives. Do not output direct orders.',
        'logistics': 'You own economic expansion, tech and ground production absolute stock targets. Supported units: e1/e3, Allied 1tnk/2tnk/arty, Soviet 3tnk/v2rl/ftrk. Infer faction only from OWN available production/buildings; executor filters impossible faction units. harvester_target1..8, refinery_target1..4, reserve0..3000, unit targets0..40, tech_level basic/armor/advanced. Existing executor deploys MCV, builds prerequisites, maintains power, repairs, and fills independent queues continuously. Avoid starving economy or infantry by excessive reserves/tech.',
        'tactics': 'You own own combat actors only. Modes auto/defend/attack/scout/retreat/hold. target_x/y both null or both integer within public bounds. unit_ids must be from shown combat_units; [] selects currently alive combat units. squad_size1..40. Auto retains a base guard and explores/attacks; program reflex overrides a guard group for nearby visible threats while preserving your plan. Prefer auto before contact; when enemy structures are seen choose a coherent attack target. Attack/scout need a target to move if no visible enemy. Never infer hidden spawns.'
    }
    return [dict(role='system', content='You are the ' + role + ' commander of a REALTIME OpenRA Red Alert agent. The world advances while you think. Other roles run concurrently; previous plans keep executing. Use only this legal observation. ' + instructions[role] + ' Return one JSON object, no markdown. Copy identity fields exactly including their types. Use exactly the plan keys in this example; adapt values to current state. Example:\n' + json.dumps(envelope, separators=(',', ':'))),
            dict(role='user', content=json.dumps(request, separators=(',', ':'), ensure_ascii=False))]
