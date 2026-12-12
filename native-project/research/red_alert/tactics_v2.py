"""Persistent cohorts and legal-information tactical state machines."""
from copy import deepcopy
from .framework_tactics import _get, _cmd


class TacticalCommanderV2:
    TTL=120.
    COOLDOWN=100  # four seconds at the locked 25 tick/s clock

    def __init__(self):
        self.plan=None; self.version=0; self.started=0.; self.last_now=0.
        self.signature=None; self.committed=set(); self.loss_baseline=set(); self.guard_ids=set()
        self.phase='rally'; self.rally=None; self.last_target=None
        self.intel=[]; self.searched={}; self.events=[]; self.sent=[]; self.last_sent={}
        self.fast_until=0.; self.fast_events=[]; self.waypoint_index=0
        self.metrics=dict(regrouped=0,cancelled=0,fast_versions=0)
        self.progress=dict(waypoint=None,last_change=0.,last_centroid=None,stalled=False)
        self.force_survival=1.; self.reassess_reason=None

    @staticmethod
    def _combat(obs):
        return {int(_get(u,'actor_id')):u for u in _get(obs,'units',[])
                if _get(u,'can_attack',False) and 'husk' not in _get(u,'type','').lower()
                and _get(u,'type','').lower() not in ('harv','mcv')}

    @staticmethod
    def _dist(unit, point):
        return abs(_get(unit,'cell_x',0)-point[0])+abs(_get(unit,'cell_y',0)-point[1]) if point else 0

    def _event(self, kind, **fields):
        self.events.append(dict(kind=kind,time=self.last_now,**fields)); self.events=self.events[-32:]

    def set_intel(self, last_seen_buildings):
        self.intel=deepcopy(list(last_seen_buildings or []))

    def set_plan(self, plan, obs, now):
        if not isinstance(plan,dict) or plan.get('mode') not in ('auto','attack','scout','defend','retreat','hold'):
            raise ValueError('invalid_tactical_mode')
        x,y=plan.get('target_x'),plan.get('target_y')
        width=_get(_get(obs,'map_info'),'width',0);height=_get(_get(obs,'map_info'),'height',0)
        if (x is not None or y is not None) and (type(x)is not int or type(y)is not int or not 0<=x<width or not 0<=y<height):
            raise ValueError('target_outside_map')
        ids=plan.get('unit_ids',[]); size=plan.get('squad_size',32)
        if not isinstance(ids,list) or any(type(i)is not int or i not in self._combat(obs) for i in ids):
            raise ValueError('unit_not_current_own_combat')
        if type(size)is not int or not 1<=size<=40: raise ValueError('invalid_squad_size')
        signature=(plan['mode'],x,y,tuple(sorted(ids)))
        self.started=now
        if self.signature==signature:
            self.plan['squad_size']=size
            return
        self.version+=1; self.signature=signature
        self.plan=dict(mode=plan['mode'],target=(x,y) if x is not None else None,unit_ids=set(ids),squad_size=size,explicit=bool(ids))
        self.phase='rally' if plan['mode'] in ('auto','attack') else plan['mode']
        self.committed=set();self.loss_baseline=set();self.last_target=self.plan['target']
        self.progress=dict(waypoint=None,last_change=now,last_centroid=None,stalled=False)
        self._event('plan',version=self.version,mode=plan['mode'])

    def _explore(self, obs, group, now):
        width=_get(_get(obs,'map_info'),'width',1);height=_get(_get(obs,'map_info'),'height',1)
        points=[(width//5,height//2),(4*width//5,height//2),(width//2,height//5),(width//2,4*height//5),
                (width//5,height//5),(4*width//5,4*height//5),(width//5,4*height//5),(4*width//5,height//5)]
        if self.rally: points.sort(key=lambda p:abs(p[0]-self.rally[0])+abs(p[1]-self.rally[1]),reverse=True)
        centroid=(sum(_get(u,'cell_x',0) for u in group.values())/len(group),sum(_get(u,'cell_y',0) for u in group.values())/len(group)) if group else None
        prior=self.progress['last_centroid']
        if centroid is not None and (prior is None or abs(centroid[0]-prior[0])+abs(centroid[1]-prior[1])>1):
            self.progress.update(last_centroid=centroid,last_change=now,stalled=False)
        target=self.progress['waypoint']
        reached=bool(target and group and sum(self._dist(u,target)<=5 for u in group.values())>=max(1,len(group)//2))
        stalled=now-self.progress['last_change']>20
        if target is None or reached or stalled:
            if target is not None:
                self.searched[tuple(target)]=dict(status='searched_no_contact',last_seen_tick=0)
                self.waypoint_index+=1
            target=points[self.waypoint_index%len(points)]
            self.progress.update(waypoint=target,last_change=now,stalled=stalled)
        return target

    def _target(self, obs, group, now):
        if self.plan['target'] is not None: return self.plan['target']
        visible=list(_get(obs,'visible_enemy_buildings',[]))
        if visible:
            priority={'weap':0,'proc':1,'fact':2,'barr':3,'tent':3,'powr':4}
            target=min(visible,key=lambda b:priority.get(_get(b,'type',''),5))
            return (_get(target,'cell_x'),_get(target,'cell_y'))
        for item in sorted(self.intel,key=lambda i:_get(i,'last_seen_tick',0),reverse=True):
            target=(_get(item,'cell_x'),_get(item,'cell_y'))
            if None in target: continue
            searched=self.searched.get(target)
            if searched and searched.get('last_seen_tick',0)>=_get(item,'last_seen_tick',0): continue
            if group and sum(self._dist(u,target)<=5 for u in group.values())>=max(1,len(group)//2):
                self.searched[target]=dict(status='searched_no_contact',last_seen_tick=_get(item,'last_seen_tick',0))
                self._event('search_completed',target=list(target),status='no_current_contact')
                continue
            return target
        return self._explore(obs,group,now)

    def tick(self, obs, pb, now):
        self.last_now=now
        if self.plan is None or now-self.started>=self.TTL:
            self.set_plan(dict(mode='auto'),obs,now)
        units=self._combat(obs); all_ids=set(units)
        selected=(self.plan['unit_ids']&all_ids) if self.plan['explicit'] else all_ids
        buildings=list(_get(obs,'buildings',[]))
        base=next((b for b in buildings if _get(b,'type','')=='fact'),buildings[0] if buildings else None)
        self.rally=(_get(base,'cell_x'),_get(base,'cell_y')) if base else None
        guards=set(sorted(all_ids,key=lambda i:self._dist(units[i],self.rally))[:min(len(all_ids),max(1,round(len(all_ids)*.22)))]) if self.rally else set()
        mobile=selected-guards if not self.plan['explicit'] else selected
        armor=sum('tnk' in _get(units[i],'type','') for i in selected)
        ready=len(selected)>=10 or armor>=4
        mode=self.plan['mode']; target=self.plan['target']; chosen=set()
        if self.committed:
            survivors=self.committed&all_ids;self.force_survival=len(survivors)/len(self.committed)
            if self.force_survival<.5:
                self.phase='rally';self.committed=set();self.metrics['regrouped']+=1;self.metrics['cancelled']+=1
                self.reassess_reason='committed_force_lost_half';self._event('force_loss_regroup',survivors=len(survivors))
        if mode in ('auto','attack'):
            if self.phase in ('hold','rally'):
                self.phase='rally'
                gathered=sum(self._dist(units[i],self.rally)<=8 for i in mobile) if self.rally else len(mobile)
                if ready and gathered>=max(1,round(len(mobile)*.7)):
                    self.committed=set(sorted(mobile)[:self.plan['squad_size']]);self.loss_baseline=set(self.committed)
                    self.phase='attack';self.force_survival=1.;self._event('cohort_committed',size=len(self.committed))
            if self.phase=='attack':
                chosen=self.committed&all_ids;target=self._target(obs,{i:units[i] for i in chosen},now)
            else:
                chosen=mobile;target=self.rally
        elif mode in ('defend','retreat'):
            chosen=selected;target=target if mode=='defend' and target is not None else self.rally
        elif mode=='scout':
            chosen=set(sorted(mobile)[:self.plan['squad_size']]);target=self._target(obs,{i:units[i] for i in chosen},now)
        enemies=[e for e in _get(obs,'visible_enemies',[]) if 'husk' not in _get(e,'type','') and _get(e,'type','') not in ('harv','mcv')]
        threats=[e for e in enemies if buildings and min(self._dist(e,(_get(b,'cell_x'),_get(b,'cell_y'))) for b in buildings)<=18]
        orders={i:(target,'plan') for i in sorted(chosen)[:self.plan['squad_size']] if target is not None}
        if threats:
            threat=min(threats,key=lambda e:self._dist(e,self.rally));fast_target=(_get(threat,'cell_x'),_get(threat,'cell_y'))
            self.guard_ids=set(sorted(all_ids,key=lambda i:self._dist(units[i],fast_target))[:max(1,round(len(all_ids)*.6))])
            self.fast_until=now+12
            ids=sorted(_get(e,'actor_id') for e in threats)
            if not self.fast_events or self.fast_events[-1]['visible_ids']!=ids or now-self.fast_events[-1]['time']>=1:
                self.fast_events.append(dict(time=now,tick=_get(obs,'tick',0),visible_ids=ids,target=list(fast_target)))
                self.fast_events=self.fast_events[-32:];self.metrics['fast_versions']+=1
            for i in self.guard_ids: orders[i]=(fast_target,'fast')
        elif now<self.fast_until:
            for i in self.guard_ids&all_ids:
                if self.rally: orders[i]=(self.rally,'fast')
        else: self.guard_ids=set()
        commands=[];tick=int(_get(obs,'tick',0))
        for uid,(point,authority) in orders.items():
            previous=self.last_sent.get(uid)
            if previous and tick-previous[0]<self.COOLDOWN and authority==previous[2]: continue
            commands.append(_cmd(pb,uid,point));self.last_sent[uid]=(tick,point,authority)
            self.sent.append(dict(unit_id=uid,target=list(point),tick=tick,plan_version=self.version,authority=authority,reported='sent_unconfirmed'))
        self.sent=self.sent[-64:];self.last_target=target
        return commands

    def snapshot(self):
        return dict(plan_version=self.version,plan=self.plan and {**self.plan,'unit_ids':sorted(self.plan['unit_ids'])},
                    phase=self.phase,force_survival=self.force_survival,reassess_reason=self.reassess_reason,
                    committed_ids=sorted(self.committed),fast_active=self.last_now<self.fast_until,
                    fast_events=deepcopy(self.fast_events),progress=deepcopy(self.progress),metrics=dict(self.metrics),
                    events=deepcopy(self.events),searched=[dict(target=list(k),**v) for k,v in list(self.searched.items())[-32:]],
                    sent=deepcopy(self.sent),receipt_semantics='submitted only, not engine acceptance')
