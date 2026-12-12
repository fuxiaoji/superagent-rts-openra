"""Review a common public economy snapshot from two resident role subscriptions."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
from live_qwen import LiveQwen

OPTIONS = {"income": (100, 6), "liquidity": (450, 4), "steady": (200, 5)}
SYSTEM = ("Review the current public economy of a Red Alert player. Choose income for growing the "
          "harvester fleet, liquidity for conserving cash, or steady for balanced investment. "
          "Return the best single assessment for this snapshot.")

class EconomyReview:
    def __init__(self, out, arm):
        self.client = LiveQwen(out / "economic-calls.jsonl")
        self.log = (out / "economic-events.jsonl").open("w", encoding="utf8")
        self.pool = ThreadPoolExecutor(2)
        self.arm = arm
        self.pending = []
        self.last = -750
        self.memo = {}
        self.applied = 0
        self.changed = 0
        self.joins = 0

    def emit(self, **row):
        self.log.write(json.dumps(row) + "\n")
        self.log.flush()

    def step(self, obs, coordinator):
        tick = int(obs.tick)
        for future, roles, key, start in self.pending[:]:
            if not future.done():
                continue
            self.pending.remove((future, roles, key, start))
            try:
                call, choice = future.result()
            except Exception as exc:
                self.emit(event="error", tick=tick, message=str(exc))
                continue
            self.memo[key] = (call, choice)
            for role in roles:
                self.apply(coordinator, role, choice, call, tick, start)
        if tick-self.last < 750 or self.pending:
            return
        self.last = tick
        eco = obs.economy
        snapshot = {field:int(getattr(eco, field)) for field in (
            "cash", "ore", "harvester_count", "power_provided", "power_drained")}
        snapshot["refineries"] = sum(b.type == "proc" for b in obs.buildings)
        key = json.dumps(snapshot,sort_keys=True)
        roles = ["strategy", "logistics"]
        if key in self.memo:
            call, choice = self.memo[key]
            for role in roles:
                self.apply(coordinator, role, choice, call, tick, tick)
            return
        groups = [roles] if self.arm == "Join" else [[r] for r in roles]
        for group in groups:
            future = self.pool.submit(self.client.choose,
                [{"role":"system","content":SYSTEM},{"role":"user","content":key}],
                OPTIONS, {"tick":tick,"roles":group,"snapshot":snapshot})
            self.pending.append((future, group, key, tick))
            self.emit(event="dispatch", tick=tick, roles=group, snapshot=snapshot)
        self.joins += int(len(groups)==1)

    def apply(self, coordinator, role, choice, call, tick, start):
        field, value = (("reserve", OPTIONS[choice][0]) if role == "strategy"
                        else ("harvester_target", OPTIONS[choice][1]))
        plan = coordinator.economy.plan
        old = plan[field]
        plan[field] = value
        self.applied += 1
        self.changed += int(old != value)
        self.emit(event="apply",tick=tick,dispatch_tick=start,role=role,call=call,
                  choice=choice,field=field,before=old,after=value)

    def close(self):
        self.pool.shutdown()
        self.log.close()
        return dict(arm=self.arm, calls=self.client.count, role_applications=self.applied,
                    changed_settings=self.changed, joined_reviews=self.joins)

