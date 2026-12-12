"""Online choice of the next economic review condition on an unpaused native opening."""
import json
from concurrent.futures import ThreadPoolExecutor
from live_qwen import LiveQwen

GUARDS=("harvesters_change","refineries_change","power_change","credits_move_750")
SYSTEM=("You manage the economy in the opening of a Red Alert match. Choose which future public "
        "change should wake you to reconsider this economic state. You may wait for a change in "
        "harvesters, refineries, power (supply or demand), or a change of 750 credits in cash plus ore. "
        "Choose a single useful next review condition.")
def guards(old, new):
    return dict(harvesters_change=old["harvesters"]!=new["harvesters"],
                refineries_change=old["refineries"]!=new["refineries"],
                power_change=(old["supply"],old["load"])!=(new["supply"],new["load"]),
                credits_move_750=abs(old["credits"]-new["credits"])>=750)

class WakeReview:
    def __init__(self,out,arm):
        self.arm=arm
        self.client=LiveQwen(out/'wake-calls.jsonl')
        self.log=(out/'wake-events.jsonl').open('w',encoding='utf8')
        self.pool=ThreadPoolExecutor(1)
        self.pending=None
        self.anchor=None
        self.guard=None
        self.launch=-1
        self.milestones=set()
        self.applied=0

    def emit(self, **row):
        self.log.write(json.dumps(row)+'\n')
        self.log.flush()

    def step(self,obs,coordinator):
        tick=int(obs.tick)
        if tick>4500:return
        e=obs.economy
        state=dict(harvesters=int(e.harvester_count),refineries=sum(b.type=='proc' for b in obs.buildings),
                   supply=int(e.power_provided),load=int(e.power_drained),credits=int(e.cash+e.ore))
        milestones={"power":state["supply"]>0,"refinery":state["refineries"]>0,"second_harvester":state["harvesters"]>=2}
        for m,seen in milestones.items():
            if seen and m not in self.milestones:
                self.milestones.add(m)
                self.emit(event="milestone",name=m,tick=tick)
        if self.pending is not None:
            if not self.pending.done():return
            try:
                cid,self.guard=self.pending.result()
                self.applied+=1
                self.emit(event="install",call=cid,guard=self.guard,tick=tick,requested_tick=self.launch)
            except Exception as exc:
                self.emit(event="error",message=str(exc),tick=tick)
            self.pending=None
        if self.client.count>=8:return
        if self.anchor is None:
            reason="opening"
        else:
            age=tick-self.launch
            changes=guards(self.anchor,state)
            if age>=750:reason="periodic" if self.arm=="Fixed" else "heartbeat"
            elif age<125:return
            elif self.arm=="Event" and any(changes.values()):reason="public_event"
            elif self.arm=="Authored" and changes.get(self.guard,False):reason="model_guard"
            else:return
        self.emit(event="request",tick=tick,reason=reason,trigger_guard=self.guard,state=state)
        self.anchor=state
        self.launch=tick
        self.pending=self.pool.submit(self.client.choose,
            [{"role":"system","content":SYSTEM},{"role":"user","content":json.dumps(state,sort_keys=True)}],
            GUARDS,dict(tick=tick,arm=self.arm))
    def close(self):
        self.pool.shutdown()
        self.log.close()
        return dict(arm=self.arm,calls=self.client.count,installed=self.applied)

