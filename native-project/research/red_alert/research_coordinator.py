"""Versioned experimental coordinator: comparable planners, scripted execution.

Historical enemy observations are explicitly stale, never current truth. DSL
metrics are proxies derived from the same legal observations as every baseline.
"""
from collections import Counter
from copy import deepcopy
import json

from adapters.openra.policy_view import sanitize_observation
from research.red_alert.framework_coordinator import ROLES
from research.red_alert.economy_v2 import EconomyCommanderV2
from research.red_alert.tactics_v2 import TacticalCommanderV2
from research.red_alert.script_runtime import ScriptRuntime, compute_metrics

INTERVAL = dict(strategy=90., logistics=45., tactics=30., commander=20.)
COOLDOWN = dict(strategy=30., logistics=15., tactics=12., commander=15.)
STRATEGY_KEYS = {'objective', 'logistics_directive', 'tactical_directive'}
ECONOMY_KEYS = {'harvester_target', 'refinery_target', 'reserve', 'unit_targets', 'tech_level'}
TACTICS_KEYS = {'mode', 'target_x', 'target_y', 'unit_ids', 'squad_size'}


class ResearchCoordinator:
    def __init__(self, architecture='multi', wake='periodic', scripts=True, authority='macro'):
        if architecture not in ('scripted', 'single', 'multi') or wake not in ('periodic', 'event', 'program'):
            raise ValueError('invalid architecture or wake policy')
        if authority not in ('macro', 'advisory'):
            raise ValueError('invalid authority')
        self.architecture, self.wake, self.scripts, self.authority = architecture, wake, scripts, authority
        self.active_roles = [] if architecture == 'scripted' else ['commander'] if architecture == 'single' else list(ROLES)
        self.roles = {r: dict(version=0, pending=None, last=-1000., dirty=True, accepted=0, rejected=0, failures=0)
                      for r in self.active_roles}
        self.economy, self.tactics = EconomyCommanderV2(), TacticalCommanderV2()
        self.runtime = ScriptRuntime()
        self.strategy = dict(objective='pressure', logistics_directive='Maintain 4 harvesters, 2 refineries; mixed armor and artillery with positive power.',
                             tactical_directive='Mass a coherent army, defend raids and attack last-known production/economy. Confirm stale targets by scouting.')
        self.strategy_version = 0
        self.view = None
        self.memory = {}
        self.metrics = {}
        self.events, self.receipts = [], []
        self._outbox = []
        self.seq = 0
        self.current_time = 0.

    def _dirty(self, role, event, now):
        active = 'commander' if self.architecture == 'single' else role
        if active in self.roles:
            self.roles[active]['dirty'] = True
        self.events.append(dict(event=event, role=role, wall_s=now, tick=self.view['tick']))
        self._outbox.append(dict(kind='monitor_event',**self.events[-1]))
        self.events = self.events[-32:]

    def observe(self, obs, now):
        view, previous = sanitize_observation(obs), self.view
        self.view, self.current_time = view, now
        visible = {e['actor_id']: e for e in view['visible_enemy_buildings']}
        for uid, item in visible.items():
            old = self.memory.get(uid, {})
            self.memory[uid] = dict(**item, first_seen_tick=old.get('first_seen_tick', view['tick']),
                                    last_seen_tick=view['tick'], last_seen_wall_s=now, currently_visible=True)
        for uid, item in self.memory.items():
            item['currently_visible'] = uid in visible
            item['age_seconds'] = now-item['last_seen_wall_s']
            item['existence_uncertain'] = uid not in visible
        self.memory = dict(sorted(self.memory.items(), key=lambda x:x[1]['last_seen_tick'], reverse=True)[:96])
        self.tactics.set_intel(list(deepcopy(self.memory).values()))
        plan_ids = (self.tactics.snapshot().get('plan') or {}).get('unit_ids', [])
        self.metrics = compute_metrics(view, previous, plan_ids)
        if previous:
            old_ids = {x['actor_id'] for x in previous['visible_enemies']+previous['visible_enemy_buildings']}
            if {x['actor_id'] for x in view['visible_enemies']+view['visible_enemy_buildings']}-old_ids:
                self._dirty('tactics', 'new_contact', now)
            if set(view['available_production'])-set(previous['available_production']):
                self._dirty('logistics', 'new_production', now)
            if self.metrics.get('harvester_loss', 0)>0:
                self._dirty('logistics', 'harvester_loss', now)
            if self.metrics.get('base_hp_drop', 0)>0:
                self._dirty('strategy', 'base_damage', now)
                self._dirty('tactics', 'base_damage', now)
        for receipt in self.runtime.evaluate(view, self.metrics, now):
            self._record(dict(kind='script_trigger', wall_s=now, tick=view['tick'], **receipt))
            action = receipt.get('action', receipt.get('op', {}))
            if action.get('type') == 'wake':
                if self.wake == 'program':
                    self._dirty(action['role'], 'model_written_script', now)
            elif self.scripts and self.authority == 'macro':
                if action.get('type') == 'set_reserve':
                    plan = deepcopy(self.economy.snapshot()['plan'])
                    plan['reserve'] = action['value']
                    self.economy.set_plan(plan)
                elif action.get('type') == 'set_defense_target':
                    self.economy.set_defense_target(action['value'])
                elif action.get('type') == 'set_mode':
                    self.tactics.set_plan(dict(mode=action['mode'], target_x=None,target_y=None,unit_ids=[],squad_size=24), view, now)
        for receipt in self.runtime.take_receipts():
            self._outbox.append(dict(kind='script_evaluation' if 'trigger' in receipt else 'script_runtime_event',
                                     wall_s=now,tick=view['tick'],episode_id=view['episode_id'],**receipt))
        self.receipts = self.receipts[-64:]

    def due_roles(self, now):
        due=[]
        for role in self.active_roles:
            state=self.roles[role]
            if state['pending'] is not None or now-state['last']<COOLDOWN[role]: continue
            periodic=now-state['last']>=INTERVAL[role]
            first=state['version']==0
            heartbeat=now-state['last']>=120
            # Program mode scheduling is driven by model-written wake receipts;
            # initial/heartbeat dispatches are reported separately, not autonomous.
            scripted_wake=any(x['event']=='model_written_script' and x['wall_s']>state['last']
                              and (x['role']==role or role=='commander') for x in self.events)
            if first or (self.wake=='periodic' and periodic) or (self.wake=='event' and (state['dirty'] or heartbeat)) or (self.wake=='program' and (scripted_wake or heartbeat)):
                due.append(role)
        return due

    def build_request(self, role, now):
        state=self.roles[role]; v=self.view; self.seq+=1
        combat=sorted((u for u in v['units'] if u.get('can_attack') and 'husk' not in u['type']),key=lambda x:x['actor_id'])
        counts=Counter(u['type'] for u in v['units'] if 'husk' not in u['type'])
        data=dict(economy={**v['economy'],'spendable_balance':v['economy'].get('cash',0)+v['economy'].get('ore',0)},
                  map_info=v['map_info'], own_unit_counts=dict(counts), buildings=v['buildings'][:48],
                  available_production=v['available_production'], production=v['production'],
                  visible_enemies=v['visible_enemies'][:64],visible_enemy_buildings=v['visible_enemy_buildings'][:48],
                  last_seen_enemy_buildings=list(deepcopy(self.memory).values())[:48],
                  combat_units=combat[:96], combat_truncated=len(combat)>96,
                  metrics=self.metrics, risk_is_probability=False, strategy=self.strategy,
                  economy_plan=self.economy.snapshot()['plan'], tactics_plan=self.tactics.snapshot().get('plan'),
                  tactical_execution={k:val for k,val in self.tactics.snapshot().items() if k in ('phase','progress','force_survival','reassess_reason','fast_active')},
                  events=self.events[-10:], recent_script_receipts=self.receipts[-5:])
        wake_reason=('initial' if state['version']==0 else 'periodic' if self.wake=='periodic'
                     else 'model_written_script' if self.wake=='program' and now-state['last']<120
                     else 'heartbeat' if now-state['last']>=120 else 'objective_event')
        return deepcopy(dict(request_id=f'research-{self.seq:05d}-{role}',role=role,episode_id=v['episode_id'],
                             wake_policy=self.wake,wake_reason=wake_reason,
                             observation_tick=v['tick'],task_version=state['version']+1,created_wall_s=now,
                             based_on_strategy_version=self.strategy_version,scripts_enabled=self.scripts,state=data))

    def mark_dispatched(self, request, now):
        state=self.roles[request['role']]
        if state['pending'] is not None: raise ValueError('role already pending')
        state.update(pending=request['request_id'],version=request['task_version'],last=now,dirty=False)

    def _validate_plan(self, role, plan, request, obs, now):
        if not isinstance(plan,dict): raise ValueError('plan_not_object')
        if role=='strategy':
            if set(plan)!=STRATEGY_KEYS or plan['objective'] not in ('balanced','expand','pressure','defend','tech'):
                raise ValueError('strategy_contract')
            if any(not isinstance(plan[k],str) or len(plan[k])>500 for k in ('logistics_directive','tactical_directive')):
                raise ValueError('directive_contract')
        elif role=='logistics':
            if set(plan)!=ECONOMY_KEYS: raise ValueError('logistics_contract')
            deepcopy(self.economy).set_plan(plan)
        else:
            if set(plan)!=TACTICS_KEYS: raise ValueError('tactics_contract')
            ids=plan.get('unit_ids'); permitted={u['actor_id'] for u in request['state']['combat_units']}
            if not isinstance(ids,list) or any(type(i)is not int or i not in permitted for i in ids):
                raise ValueError('unobserved_combat_actor')
            original=len(ids)
            alive={u['actor_id'] for u in sanitize_observation(obs)['units'] if u.get('can_attack') and 'husk' not in u['type']}
            plan['unit_ids']=[i for i in ids if i in alive]
            if original and len(plan['unit_ids'])<original*.5:
                plan.update(mode='auto',unit_ids=[],target_x=None,target_y=None)
                self._record(dict(kind='proposal_degraded',reason='force_lost_during_thinking',wall_s=now))
            deepcopy(self.tactics).set_plan(plan,sanitize_observation(obs),now)
        return plan

    def apply_response(self, request, response, obs, now):
        role=request['role']; state=self.roles[role]
        if state['pending']!=request['request_id']: return dict(accepted=False,reason='not_pending')
        state['pending']=None
        try:
            if not isinstance(response,dict): raise ValueError('not_object')
            for key in ('request_id','episode_id','observation_tick','role','task_version'):
                if type(response.get(key))is not type(request[key]) or response[key]!=request[key]: raise ValueError('identity_'+key)
            if obs.episode_id!=request['episode_id'] or now-request['created_wall_s']>120: raise ValueError('expired_or_other_episode')
            if response.get('valid_for_seconds')!=120: raise ValueError('lifetime_must_equal_120')
            if not isinstance(response.get('reason'),str) or len(response['reason'])>800: raise ValueError('invalid_reason')
            raw=response.get('plan')
            plans=raw if role=='commander' else {role:raw}
            if role=='commander' and (not isinstance(plans,dict) or set(plans)!=set(ROLES)): raise ValueError('commander_contract')
            plans={r:self._validate_plan(r,deepcopy(p),request,obs,now) for r,p in plans.items()}
            programs={}
            if self.scripts:
                programs=response.get('programs',{}) if role=='commander' else {role:response['program']} if 'program'in response else {}
                if not isinstance(programs,dict) or any(r not in plans for r in programs): raise ValueError('program_owner')
                for r,p in programs.items():
                    self.runtime.validate(p)
                    # validate permissions on an isolated runtime before any changes.
                    trial=ScriptRuntime(); trial.install(p,r,now=now)
            if self.authority=='macro':
                for r,p in plans.items():
                    if r=='strategy': self.strategy=p; self.strategy_version+=1
                    elif r=='logistics': self.economy.set_plan(p)
                    else: self.tactics.set_plan(p,sanitize_observation(obs),now)
            for r,p in programs.items():
                p=deepcopy(p);p['name']=r
                self.runtime.install(p,r,now=now)
                script_version=self.runtime.snapshot()['versions'][r]
                self._record(dict(kind='script_installed',owner=r,version=script_version,
                                  task_version=state['version'],wall_s=now,program=p))
            if request['based_on_strategy_version']<self.strategy_version:
                state['dirty']=True
            state['accepted']+=1
            return dict(accepted=True,reason=response['reason'],applied_plan=plans,installed_programs=programs,
                        authority=self.authority,based_on_strategy_version=request['based_on_strategy_version'])
        except (ValueError,TypeError,KeyError) as exc:
            state['rejected']+=1;state['dirty']=True
            return dict(accepted=False,reason=str(exc))

    def fail(self, request):
        state=self.roles[request['role']];state['pending']=None;state['failures']+=1;state['dirty']=True

    def tick(self, obs, pb, now):
        return self.economy.tick(self.view,pb,now)+self.tactics.tick(self.view,pb,now)

    def finish(self):
        for state in self.roles.values(): state['pending']=None

    def _record(self, receipt):
        self.receipts.append(receipt)
        self.receipts=self.receipts[-64:]
        self._outbox.append(receipt)

    def take_receipts(self):
        records=self._outbox
        self._outbox=[]
        return records

    def snapshot(self):
        return dict(architecture=self.architecture,wake=self.wake,authority=self.authority,strategy=self.strategy,
                    strategy_version=self.strategy_version,roles=deepcopy(self.roles),economy=self.economy.snapshot(),
                    tactics=self.tactics.snapshot(),last_seen_enemy_buildings=list(deepcopy(self.memory).values()),
                    metrics=self.metrics,risk_is_probability=False,script_runtime=self.runtime.snapshot(),receipts=self.receipts[-32:])


def messages_for(request):
    role=request['role']
    examples={
        'strategy':dict(objective='pressure',logistics_directive='Maintain 4 harvesters, power, armor and artillery. Spend cash PLUS ore.',tactical_directive='Mass troops, retain guards, attack last-known production after confirming stale targets.'),
        'logistics':dict(harvester_target=4,refinery_target=2,reserve=150,unit_targets={'e1':8,'e3':10,'1tnk':4,'2tnk':10,'3tnk':10,'arty':3,'v2rl':3,'ftrk':2},tech_level='advanced'),
        'tactics':dict(mode='auto',target_x=None,target_y=None,unit_ids=[],squad_size=32)}
    program_examples={
        'strategy':dict(name='strategy',rules=[dict(id='danger',when=dict(metric='threat_pressure',op='gte',value=1.2),cooldown_seconds=30,action=dict(type='wake',role='strategy'))]),
        'logistics':dict(name='logistics',rules=[dict(id='lost_harvester',when=dict(metric='harvester_loss',op='gt',value=0),cooldown_seconds=15,action=dict(type='wake',role='logistics'))]),
        'tactics':dict(name='tactics',rules=[dict(id='threat',when=dict(metric='threat_pressure',op='gt',value=.6),cooldown_seconds=15,action=dict(type='wake',role='tactics'))])}
    example={k:request[k] for k in ('request_id','episode_id','observation_tick','role','task_version')}
    example.update(plan=examples if role=='commander' else examples[role],valid_for_seconds=120,reason='Brief evidence and decision, at most 500 characters.')
    if request['scripts_enabled']:
        example.update({'programs':program_examples} if role=='commander' else {'program':program_examples[role]})
    prompt=('Return one JSON object, no markdown. You command a real-time OpenRA Red Alert game. World keeps advancing while you think. Shared scripted executors handle build prerequisites, production, coherent squads, defense and exploration. '
            'You choose macro intent and can WRITE persistent conditional programs. Use only legal observations; last_seen_enemy_buildings is uncertain history, not current truth. '
            'spendable_balance=cash+ore: ore is already spendable MONEY, NOT unmined ore. Cash=0 does not mean broke if ore>0. '
            'Ground roster: e1 rifle, e3 antiarmor, ALLIES tent/1tnk/2tnk/arty, SOVIET barr/3tnk/v2rl/ftrk. Use own available_production/buildings to identify faction. '
            'Basic tech infantry; armor permits tanks; advanced adds artillery/radar. Prefer advanced combined arms, massed attacks and consistent targets; do not keep resetting scout coordinates or attack with single replacements. '
            'Executor first establishes up to two refineries, then barracks/factory and repair/radar. Extra harvesters beyond two wait for 3 combat vehicles or 16 infantry. Two anti-infantry static defenses are default; logistics programs may change their target. Economy targets are persistent stocks; tactics expire to auto after120s and programs after180s. '
            'No arbitrary buildings/air/navy/salvage tools exist. Strategy is directives only; logistics supports the exact five example keys, harvester1..8/refinery1..4/reserve0..3000/unitstocks0..40; tactics supports exact five keys, mode auto/defend/attack/scout/retreat/hold, null target pair or public-map integer coords, own shown combat IDs only ([] uses executor-managed army), squad1..40. '
            'Keep valid_for_seconds EXACTLY120. Objective enum balanced/expand/pressure/defend/tech; directive strings<=500chars. '
            'DSL program has name and <=8 rules: rule id,when(metric,op,value),cooldown_seconds1..120,action. Metrics threat_pressure/base_hp_drop/harvester_loss/idle_combat_ratio/balance/visible_enemy_count/army_readiness/plan_survival_ratio. '
            'threat_pressure is an uncalibrated relative combat proxy, NOT a damage probability. Ops gt/gte/lt/lte/eq. Actions wake(role); logistics may set_reserve(value0..3000),set_defense_target(value0..4); tactics may set_mode(mode). Strategy can only wake roles. Other roles can only wake themselves. '
            'Programs persist180s and run between model calls; write useful conditions and cooldowns. Exact output example (adapt values but copy identity/types exactly):\n'+json.dumps(example,separators=(',',':')))
    return [dict(role='system',content=prompt),dict(role='user',content=json.dumps(request,separators=(',',':')))]
