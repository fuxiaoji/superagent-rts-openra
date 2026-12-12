"""Independent executable battlefield tasks on a continuously running world."""
from collections import Counter
from copy import deepcopy
import json

from adapters.openra.policy_view import sanitize_observation


class MissionCoordinatorV3:
    def __init__(self, briefing, architecture='multi', wake='event', scripts=True,
                 code_programs=False, execute_programs=True, task_handoffs=True):
        self.briefing = deepcopy(briefing)
        self.tasks = {t['id']: deepcopy(t) for t in briefing['tasks']}
        self.architecture, self.wake, self.scripts = architecture, wake, scripts
        self.active_roles = ([] if architecture == 'scripted' else
                             ['commander'] if architecture == 'single' else list(self.tasks))
        self.roles = {r:dict(pending=None,version=0,last=-1000.,accepted=0,rejected=0,failures=0,dirty=True)
                      for r in self.active_roles}
        self.plans, self.owners, self.previous_contacts, self.last_sent = {}, {}, {}, {}
        self.events, self.view, self.seq, self.now = [], None, 0, 0.
        self.program_wakes, self.rule_last = set(), {}
        self.active_modes = {}
        self.code_programs, self.execute_programs = code_programs, execute_programs
        self.compiled = {}
        self.target_seen = set()
        self.objective_evidence = {}
        self.task_handoffs = task_handoffs
        self.transit_ids = set()
        if architecture == 'scripted':
            self.plans = {k:dict(mode=t['kind'],target=t['target'],rules=[])
                          for k,t in self.tasks.items()}

    def observe(self, obs, now):
        self.view, self.now = sanitize_observation(obs), now
        for u in self.view['units']:
            if u.get('can_attack') and 'husk' not in u['type'] and u['actor_id'] not in self.owners:
                self.owners[u['actor_id']] = min(self.tasks, key=lambda k:self._distance(u,self.tasks[k]['assembly']))
        for name,task in self.tasks.items():
            target_visible=any(self._distance(b,task['target'])<=3 and b['type']==task['target_type']
                               for b in self.view['visible_enemy_buildings'])
            if target_visible:self.target_seen.add(name)
            inspected=any(self._distance(u,task['target'])<=4 for u in self.units(name))
            previous_evidence=self.objective_evidence.get(name,{})
            evidence=dict(target_seen=name in self.target_seen,target_currently_visible=target_visible,
                          inspected_without_target=(name in self.target_seen and inspected and not target_visible)
                          or (previous_evidence.get('inspected_without_target',False) and not target_visible))
            self.objective_evidence[name]=evidence
            if evidence['inspected_without_target'] and not previous_evidence.get('inspected_without_target'):
                role='commander' if self.architecture=='single' else name
                if role in self.roles:self.roles[role]['dirty']=True
                self.events.append(dict(kind='objective_inspected_empty',task_id=name,tick=self.view['tick'],wall_s=now))
            contacts = {e['actor_id'] for e in self.contacts(name)}
            old = self.previous_contacts.get(name,set())
            if contacts-old:
                # Every cohort can reinforce another front. Notify all task
                # workers when a front reports a new contact.
                for state in self.roles.values():state['dirty']=True
                self.events.append(dict(kind='task_new_contact',task_id=name,tick=self.view['tick'],wall_s=now,
                                        actor_ids=sorted(contacts-old),notified_roles=list(self.roles)))
            self.previous_contacts[name]=contacts
            plan=self.plans.get(name,{})
            units=self.units(name)
            metrics=dict(enemy_count=len(contacts),own_count=len(units),
                         mean_hp=sum(u['hp_percent'] for u in units)/max(1,len(units)))
            for index,rule in enumerate(plan.get('rules',[]) if self.scripts else []):
                if not rule.get('wake'):continue
                value=metrics[rule['metric']]
                match=value>=rule['value'] if rule['op']=='gte' else value<=rule['value']
                if match and now-self.rule_last.get((name,index),-1000)>=rule.get('cooldown_seconds',20):
                    self.program_wakes.add('commander' if self.architecture=='single' else name)
                    self.rule_last[name,index]=now
                    self.events.append(dict(kind='task_program_wake',task_id=name,tick=self.view['tick'],wall_s=now))

    @staticmethod
    def _distance(u,p):
        return abs(u['cell_x']-p[0])+abs(u['cell_y']-p[1])

    def units(self,name):
        return [u for u in self.view['units'] if self.owners.get(u['actor_id'])==name and 'husk' not in u['type']]

    def contacts(self,name):
        t=self.tasks[name]; own=self.units(name)
        return [e for e in self.view['visible_enemies'] if self._distance(e,t['target'])<=28
                or any(self._distance(e,[u['cell_x'],u['cell_y']])<=16 for u in own)]

    def due_roles(self,now):
        due=[]
        for role,state in self.roles.items():
            if state['pending'] is not None or now-state['last']<8:continue
            initial=state['version']==0
            heartbeat=now-state['last']>=60
            trigger=(now-state['last']>=40 if self.wake=='periodic' else
                     state['dirty'] or heartbeat if self.wake=='event' else
                     role in self.program_wakes or heartbeat)
            if initial or trigger:due.append(role)
        return due

    def build_request(self,role,now):
        self.seq+=1
        names=list(self.tasks) if role=='commander' else [role]
        tasks=[]
        for name in names:
            tasks.append(dict(**self.tasks[name],own_units=self.units(name),
                currently_visible_enemies=self.contacts(name),
                objective_evidence=self.objective_evidence.get(name),
                current_plan=self.plans.get(name)))
        return dict(request_id=f'mission-{self.seq:05d}-{role}',role=role,
                    episode_id=self.view['episode_id'],observation_tick=self.view['tick'],
                    task_version=self.roles[role]['version']+1,created_wall_s=now,
                    mission=self.briefing['mission'],map_info=self.view['map_info'],
                    tasks=tasks,scripts_enabled=self.scripts,
                    code_programs_enabled=self.code_programs,
                    shared_front_summary=[dict(id=name,target=task['target'],kind=task['kind'],
                        own_unit_count=len(self.units(name)),own_types=dict(Counter(u['type'] for u in self.units(name))),
                        visible_enemy_types=dict(Counter(e['type'] for e in self.contacts(name))),
                        objective_evidence=self.objective_evidence.get(name),
                        current_plan={k:v for k,v in self.plans.get(name,{}).items() if k!='python_program'}) for name,task in self.tasks.items()],
                    all_visible_enemies=self.view['visible_enemies'],
                    visible_enemy_buildings=self.view['visible_enemy_buildings'],
                    own_buildings=self.view['buildings'])

    def mark_dispatched(self,request,now):
        self.roles[request['role']].update(pending=request['request_id'],
            last=now,version=request['task_version'],dirty=False)
        self.program_wakes.discard(request['role'])

    def apply_response(self,request,response,obs,now):
        state=self.roles[request['role']];state['pending']=None
        allowed={t['id'] for t in request['tasks']}
        try:
            if response['request_id']!=request['request_id']:raise ValueError('request_id')
            proposals=response['plans']
            if {p['task_id'] for p in proposals}!=allowed:raise ValueError('task_set')
            for proposal in proposals:
                if proposal['mode'] not in ('attack','defend','hold','retreat'):raise ValueError('mode')
                point=proposal['target']
                w,h=self.view['map_info']['width'],self.view['map_info']['height']
                if len(point)!=2 or any(type(n)is not int for n in point) or not(0<=point[0]<w and 0<=point[1]<h):raise ValueError('point')
                for rule in proposal.get('rules',[]):
                    if rule['metric'] not in ('enemy_count','own_count','mean_hp'):raise ValueError('metric')
                    if rule['op'] not in ('gte','lte'):raise ValueError('op')
                    if rule['mode'] not in ('attack','defend','hold','retreat'):raise ValueError('rule_mode')
                    if len(rule['target'])!=2 or any(type(x)is not int for x in rule['target']):raise ValueError('rule_point')
            programs={}
            if self.code_programs:
                from research.red_alert.task_program_v3 import TaskProgram
                for p in proposals:
                    if p.get('python_program'):programs[p['task_id']]=TaskProgram(p['python_program'])
            for p in proposals:self.plans[p['task_id']]=deepcopy(p)
            self.compiled.update(programs)
            state['accepted']+=1
            return dict(accepted=True,applied_plan=deepcopy(proposals),reason=response.get('reason',''))
        except (KeyError,TypeError,ValueError) as exc:
            state['rejected']+=1
            return dict(accepted=False,reason=str(exc))

    def fail(self,request):
        s=self.roles[request['role']];s['pending']=None;s['failures']+=1

    def tick(self,obs,pb,now):
        commands=[]
        self.transit_ids=set()
        fronts=[dict(id=name,target=task['target'],assembly=task['assembly'],kind=task['kind'],
                     units=self.units(name),enemies=self.contacts(name),
                     objective_evidence=self.objective_evidence.get(name)) for name,task in self.tasks.items()]
        for name,task in self.tasks.items():
            plan=self.plans.get(name)
            if not plan:continue
            mode,target=plan['mode'],plan['target'];units=self.units(name)
            if name in self.compiled and self.execute_programs:
                try:
                    decision=self.compiled[name].decide(dict(task=dict(**task,
                        objective_evidence=self.objective_evidence.get(name)),fronts=fronts,units=units,
                        enemies=self.view['visible_enemies'],enemy_buildings=self.view['visible_enemy_buildings'],
                        buildings=self.view['buildings'],objective_evidence=self.objective_evidence.get(name),
                        now=now,tick=self.view['tick']))
                    mode,target=decision['mode'],decision['target']
                    w,h=self.view['map_info']['width'],self.view['map_info']['height']
                    if mode not in ('attack','defend','hold','retreat') or len(target)!=2 or any(type(x)is not int for x in target) or not(0<=target[0]<w and 0<=target[1]<h):
                        raise ValueError('generated_decision_contract')
                    self.events.append(dict(kind='task_code_action',task_id=name,tick=self.view['tick'],
                        wall_s=now,mode=mode,target=target,program_sha256=self.compiled[name].summary()['sha256']))
                    if decision.get('wake'):
                        self.program_wakes.add('commander' if self.architecture=='single' else name)
                except Exception as exc:
                    self.events.append(dict(kind='task_code_failure',task_id=name,tick=self.view['tick'],
                                            wall_s=now,error_type=type(exc).__name__))
                    del self.compiled[name]
                    mode,target=plan['mode'],plan['target']
            metrics=dict(enemy_count=len(self.contacts(name)),own_count=len(units),
                         mean_hp=sum(u['hp_percent'] for u in units)/max(1,len(units)))
            if self.scripts and not (name in self.compiled and self.execute_programs):
                for rule in plan.get('rules',[]):
                    value=metrics[rule['metric']]
                    match=value>=rule['value'] if rule['op']=='gte' else value<=rule['value']
                    if match:
                        mode,target=rule['mode'],rule['target']
                        self.events.append(dict(kind='task_program_action',task_id=name,
                            tick=self.view['tick'],wall_s=now,metric=rule['metric'],mode=mode,target=target))
                        break
            self.active_modes[name]=mode
            if mode=='hold':continue
            if mode=='retreat':target=task['assembly']
            reserve=set()
            own_site_exists=any(self._distance(b,task['target'])<=4 for b in self.view['buildings'])
            if self.task_handoffs and task['kind']=='defend' and target!=task['target'] and own_site_exists:
                reserve={u['actor_id'] for u in sorted(units,key=lambda u:(u['type']!='e1',self._distance(u,task['target'])))[:min(2,len(units)//2)]}
            for u in units:
                uid=u['actor_id'];point=task['target'] if uid in reserve else target
                transit=(self.task_handoffs and mode=='defend' and point!=task['target'] and self._distance(u,point)>12)
                if transit:self.transit_ids.add(uid)
                action=pb.MOVE if mode=='retreat' or transit else pb.ATTACK_MOVE
                signature=(mode,tuple(point),action)
                last=self.last_sent.get(uid)
                if last and last[1]==signature and now-last[0]<4:continue
                commands.append(pb.Command(action=action,actor_id=uid,target_x=point[0],target_y=point[1]))
                self.last_sent[uid]=(now,signature)
        return commands

    def take_receipts(self):
        result,self.events=self.events,[]
        return result

    def snapshot(self):
        return dict(roles=deepcopy(self.roles),plans=deepcopy(self.plans),
                    compiled_programs={k:p.summary() for k,p in self.compiled.items()},
                    task_handoffs=self.task_handoffs,transit_ids=sorted(self.transit_ids),
                    ownership=dict(self.owners),task_counts={k:len(self.units(k)) for k in self.tasks} if self.view else {})

    def micro_ids(self):
        return [uid for uid,owner in self.owners.items() if self.active_modes.get(owner)!='retreat' and uid not in self.transit_ids]

    def finish(self):
        for state in self.roles.values():state['pending']=None


def mission_messages(request):
    examples=[dict(task_id=t['id'],mode=t['kind'],target=t['target'],rules=[
        dict(metric='enemy_count',op='gte',value=2,mode='defend',target=t['target'])]) for t in request['tasks']]
    code_prompt=(' For each task also WRITE python_program, a Python source string defining only def decide(state). '
        'It runs every0.2s on legal current observations while models think. Return {"mode":...,"target":[x,y]} and optional "wake":true. '
        'state keys: task (this public task), fronts (ALL tasks: id,kind,target,assembly,units,enemies), units (your own task units), '
        'enemies (ALL currently visible enemy units), enemy_buildings (currently visible), buildings (own), now (wall seconds), tick. '
        'objective_evidence is available both inside task and at the state top level; each front also has objective_evidence. '
        'Use loops, conditions, comprehensions, dict/list operations and basic builtins; no imports, while, recursion, file/network access, private attributes, globals or exceptions. '
        'Generate a practical state-dependent coordination program using the same public task semantics as ordinary plans. '
        'Return a COMPLETE short function under6000 characters per task. Use integers for coordinates and state["task"]["target"] for the default target. '
        'Use rules:[] when supplying a complete Python program. Set wake:true only for situations your existing program cannot handle. '
        'No markdown fences inside source. The same primitives are provided to every method.' if request.get('code_programs_enabled') else '')
    return [dict(role='system',content=(
        'Command OpenRA real-time battlefield tasks. The world advances while you think. '
        'Each task owns its shown units; all your tasks execute simultaneously and persist between calls. '
        'Task IDs identify unit cohorts, not permanent locations. You may set any supplied task plan to attack or defend '
        'another public task target or any valid map coordinate. A completed assault group can defend a friendly site '
        'by changing its own plan target; no transfer of unit ownership is required. '
        'objective_evidence records legal observation history: target_seen means the target was observed earlier; '
        'target_currently_visible means it is observed now; inspected_without_target means your task units have '
        'inspected the previously seen target location without finding the target. This is evidence the raid is complete; '
        'absence under fog alone is uncertain. Release a completed task force to help an endangered friendly site '
        'instead of idling at a destroyed factory, when useful. Decide using visible enemy types/positions and remaining '
        'friendly units, preserve all mission objectives, and reconsider support if visible pressure changes. '
        'Use the public mission objectives and visible contacts. No future waves are known. '
        'Return JSON with request_id, plans, reason. Provide exactly one plan for EVERY supplied task. '
        'mode attack advances to target, defend guards target, hold keeps existing orders, retreat returns to assembly. '
        'Plans automatically repeat through a native-like combat skill that targets visible enemies by unit role, '
        'keeps artillery at range and withdraws damaged valuable units. Do not over-manage individual movement. '
        'You may write up to four ordered conditional rules per task: metric enemy_count/own_count/mean_hp; '
        'op gte/lte; numeric value; mode; target [x,y]. The first matching rule runs immediately, '
        'A rule can also set wake:true,cooldown_seconds:20 to request local deep replanning when it matches. '
        'without a new model call. Choose useful responses that preserve BOTH mission objectives. '
        'Target and assembly are public coordinates. Keep your response concise. Example shape: '+
        json.dumps(dict(request_id=request['request_id'],plans=examples,reason='brief decision'))+code_prompt)),
        dict(role='user',content=json.dumps(request,separators=(',',':')))]
