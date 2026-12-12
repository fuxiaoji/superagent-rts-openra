"""Visible-threat reinforcement baseline for independently controlled missions."""
from copy import deepcopy
from math import hypot


INFANTRY = {'e1','e2','e3','e4','e6','e7','dog','shok','spy','medi','mech'}
ARMOR = {'1tnk','2tnk','3tnk','4tnk','apc','ftrk','ttnk','stnk'}


def _point(actor):
    return actor['cell_x'],actor['cell_y']


def _dist(a,b):
    return hypot(a[0]-b[0],a[1]-b[1])


def _strength(actor):
    # Transparent heuristic using only actor type and visible current HP.
    kind=actor.get('type','').lower()
    weight=3. if kind in ARMOR else 2.5 if kind in {'arty','v2rl'} else 1.
    if kind in {'e3','e4'}:
        weight=1.5
    return weight*max(.1,float(actor.get('hp_percent',1.)))


def _presence(distance,inner=16.,outer=24.):
    return 1. if distance<=inner else max(0.,(outer-distance)/(outer-inner))


def _arrival_eta(units,target):
    if not units:
        return 1000.
    values=[]
    for unit in units:
        raw_speed=float(unit.get('speed',0))
        cells_per_second=raw_speed*25/1024 if raw_speed>0 else 2. if unit.get('type') in ARMOR else 1.25
        values.append(max(0.,_dist(_point(unit),target)-12)/cells_per_second)
    return sum(values)/len(values)


class CrisisSupportProfile:
    """Keep local guards, support the most pressured neighbor, recycle a raid.

    ``apply(coordinator, now)`` returns task-plan dictionaries. It never reads the
    private scenario, future waves, evaluator logs or hidden enemy entities.
    Ownership remains unchanged: a supporting task sends its own unit group.
    """
    def __init__(self):
        self.seen_factory=set()
        self.completed_raids=set()
        self.assignment={}
        self.pressure={}
        self.last_plans=[]
        self.events=[]

    def _raid_complete(self,name,task,view,units,now):
        target=task['target']
        visible=[b for b in view.get('visible_enemy_buildings',[])
                 if b.get('type')=='weap' and _dist(_point(b),target)<=6]
        if visible:
            self.seen_factory.add(name)
            return False
        # An absence is informative only after a real sighting and with a live
        # own unit close enough to see the target location now (stock sight >=4).
        if name in self.seen_factory and any(_dist(_point(u),target)<=4 for u in units):
            if name not in self.completed_raids:
                self.events.append(dict(kind='fixed_profile_raid_completed_inferred',task_id=name,
                                        wall_s=now,tick=view['tick']))
            self.completed_raids.add(name)
        return name in self.completed_raids

    def apply(self,coordinator,now):
        view=coordinator.view
        if view is None:
            return []
        tasks=coordinator.tasks
        defensive={name:task for name,task in tasks.items() if task['kind']=='defend'}
        enemies=[e for e in view.get('visible_enemies',[]) if 'husk' not in e.get('type','')
                 and e.get('type','') not in {'harv','mcv','camera','truk'}]
        grouped={name:[] for name in defensive}
        for enemy in enemies:
            if not defensive:
                break
            site=min(defensive,key=lambda name:_dist(_point(enemy),defensive[name]['target']))
            if _dist(_point(enemy),defensive[site]['target'])<=32:
                grouped[site].append(enemy)
        # A task label is not a physical garrison. Count each own actor at its
        # nearest actual site, softly discounting units 16--24 cells away.
        presence={name:{site:0. for site in defensive} for name in tasks}
        counted=set()
        for name in tasks:
            for unit in coordinator.units(name):
                uid=unit['actor_id']
                if uid in counted or not defensive:
                    continue
                counted.add(uid)
                site=min(defensive,key=lambda site:_dist(_point(unit),defensive[site]['target']))
                distance=_dist(_point(unit),defensive[site]['target'])
                presence[name][site]+=_strength(unit)*_presence(distance)
        own_strength={site:sum(presence[name][site] for name in tasks) for site in defensive}
        threats={site:sum(_strength(e)*_presence(_dist(_point(e),defensive[site]['target']),16.,32.)
                         for e in grouped[site]) for site in defensive}
        self.pressure={site:dict(visible_threat=threats[site],local_force=own_strength[site],
                                  deficit=threats[site]-own_strength[site],
                                  present_task_forces={name:presence[name][site] for name in tasks})
                       for site in defensive}
        plans=[]
        for name,task in tasks.items():
            units=coordinator.units(name)
            if task['kind']=='attack' and not self._raid_complete(name,task,view,units,now):
                plans.append(dict(task_id=name,mode='attack',target=list(task['target']),rules=[]))
                continue
            target=list(task['target'])
            mode='defend' if task['kind']=='defend' else 'hold'
            candidates=[site for site in defensive if site!=name]
            # Evaluate the deficit without this group's currently present force.
            # An arriving supporter therefore stays until it is no longer needed,
            # instead of leaving as soon as its own arrival makes the count safe.
            deficit_without_group={site:threats[site]-(own_strength[site]-presence[name][site])
                                   for site in defensive}
            eta={site:_arrival_eta(units,defensive[site]['target']) for site in defensive}
            urgent=max(candidates,key=lambda site:deficit_without_group[site]/(1+eta[site]/12.),default=None)
            if urgent is not None:
                deficit=deficit_without_group[urgent]
                local_threat=threats.get(name,0.)
                # Do not abandon an equally urgent front to chase a smaller raid.
                can_spare=(task['kind']=='attack' or local_threat<=own_strength.get(name,0.)*.65)
                if deficit>1. and threats[urgent]>local_threat*1.4 and can_spare:
                    mode,target='defend',list(defensive[urgent]['target'])
            if task['kind']=='attack' and mode=='hold' and defensive:
                # Finished attackers become a mobile reserve for the currently
                # observed highest threat; with no contact use the nearest site.
                site=max(defensive,key=lambda site:(threats[site]-own_strength[site])/(1+eta[site]/12.))
                if threats[site]<=0 and units:
                    center=(sum(u['cell_x'] for u in units)/len(units),
                            sum(u['cell_y'] for u in units)/len(units))
                    site=min(defensive,key=lambda k:_dist(center,defensive[k]['target']))
                mode,target='defend',list(defensive[site]['target'])
            previous=self.assignment.get(name)
            assignment=(mode,tuple(target))
            if previous!=assignment:
                self.events.append(dict(kind='fixed_profile_task_assignment',task_id=name,
                    mode=mode,target=target,wall_s=now,tick=view['tick'],
                    arrival_eta_s=_arrival_eta(units,target),
                    source='handwritten_visible_threat_support_not_model_generated'))
                self.assignment[name]=assignment
            plans.append(dict(task_id=name,mode=mode,target=target,rules=[]))
        self.last_plans=deepcopy(plans)
        self.events=self.events[-64:]
        return plans

    def snapshot(self):
        return dict(seen_factory=sorted(self.seen_factory),completed_raids=sorted(self.completed_raids),
                    pressure=deepcopy(self.pressure),plans=deepcopy(self.last_plans),events=deepcopy(self.events))
