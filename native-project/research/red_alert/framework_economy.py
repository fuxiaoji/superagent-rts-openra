"""Persistent, observation-grounded economy and ground production commander."""
from __future__ import annotations

import json
from pathlib import Path


_CATALOG = Path(__file__).resolve().parents[2] / "resources/catalog/red-alert-public-tech-20261111.json"
_RULES = {row["actor"]: row for row in json.loads(_CATALOG.read_text(encoding="utf-8"))["actors"]}
_GROUND = {"e1", "e3", "1tnk", "2tnk", "3tnk", "arty", "v2rl", "ftrk"}
_FACTION_UNITS = {"1tnk": "allies", "2tnk": "allies", "arty": "allies",
                  "3tnk": "soviet", "v2rl": "soviet", "ftrk": "soviet"}
_TECH = {"basic": 0, "armor": 1, "advanced": 2}


def _get(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _command(pb, name, **fields):
    action = getattr(pb, name, None)
    if action is None:
        return None
    return pb.Command(action=action, **fields)


class EconomyCommander:
    """Issue paced commands; only observations establish completed work."""

    def __init__(self):
        self.plan = {"harvester_target": 3, "refinery_target": 2, "reserve": 300,
                     "unit_targets": {"e1": 8, "e3": 2, "2tnk": 4, "3tnk": 4,
                                      "arty": 1, "v2rl": 1, "ftrk": 1},
                     "tech_level": "advanced"}
        self._last: dict[object, float] = {}
        self._last_now = None
        self._faction = None
        self._round_robin = 0
        self._repair_latched = set()

    def set_plan(self, plan):
        if not isinstance(plan, dict):
            raise TypeError("plan must be a mapping")
        merged = dict(self.plan)
        merged.update(plan)
        for key, low, high in (("harvester_target", 1, 8), ("refinery_target", 1, 4), ("reserve", 0, 3000)):
            if type(merged[key]) is not int or not low <= merged[key] <= high:
                raise ValueError(f"{key} must be an integer in [{low}, {high}]")
        targets = merged["unit_targets"]
        if not isinstance(targets, dict) or any(k not in _GROUND or type(v) is not int or not 0 <= v <= 40
                                                   for k, v in targets.items()):
            raise ValueError("unit_targets must contain legal ground units with absolute targets in [0, 40]")
        if merged["tech_level"] not in _TECH:
            raise ValueError("tech_level must be basic, armor, or advanced")
        merged["unit_targets"] = dict(targets)
        self.plan = merged

    def snapshot(self):
        return {"plan": {**self.plan, "unit_targets": dict(self.plan["unit_targets"])},
                "faction": self._faction, "last_action_times": {str(k): v for k, v in self._last.items()},
                "round_robin": self._round_robin}

    def _due(self, key, now, cooldown):
        previous = self._last.get(key)
        if previous is not None and now - previous < cooldown:
            return False
        self._last[key] = now
        return True

    def tick(self, obs, pb, now):
        if self._last_now is not None and now < self._last_now:
            self._last.clear()
        self._last_now = now
        if _get(obs, "done", False):
            return []
        buildings = list(_get(obs, "buildings", []))
        units = list(_get(obs, "units", []))
        queues = list(_get(obs, "production", []))
        available = {str(x).lower() for x in _get(obs, "available_production", [])}
        btypes = [str(_get(b, "type", "")).lower() for b in buildings]
        bset = set(btypes)
        if "barr" in bset:
            self._faction = "soviet"
        elif "tent" in bset:
            self._faction = "allies"
        else:
            if "barr" in available and "tent" not in available:
                self._faction = "soviet"
            elif "tent" in available and "barr" not in available:
                self._faction = "allies"
            else:
                faction_cues = {"allies" if x in ("1tnk", "2tnk") else "soviet"
                                for x in available.intersection({"1tnk", "2tnk", "3tnk"})}
                self._faction = next(iter(faction_cues)) if len(faction_cues) == 1 else None

        eco = _get(obs, "economy", {})
        balance = max(0, int(_get(eco, "cash", 0)) + int(_get(eco, "ore", 0)))
        reserve = self.plan["reserve"]
        qtypes = {str(_get(q, "queue_type", "")).lower(): q for q in queues}
        qitems = [str(_get(q, "item", "")).lower() for q in queues]
        commands = []

        # Deploy the first visible MCV promptly; deployment itself is idempotently
        # gated by the next observation no longer containing that MCV.
        mcv = next((u for u in units if str(_get(u, "type", "")).lower() == "mcv"), None)
        if mcv is not None and self._due("deploy", now, 0.8):
            cmd = _command(pb, "DEPLOY", actor_id=_get(mcv, "actor_id"))
            if cmd is not None:
                commands.append(cmd)

        # Finish placement only when an observed building queue has completed.
        building_queue = qtypes.get("building")
        if building_queue and float(_get(building_queue, "progress", 0) or 0) >= 0.999:
            cmd = _command(pb, "PLACE_BUILDING", item_type=_get(building_queue, "item"), target_x=0, target_y=0)
            if cmd is not None and self._due("place", now, 0.4):
                commands.append(cmd)

        # Repairs are bounded by both observed repair state and a per-actor cadence.
        for b in buildings:
            hp = _get(b, "hp_percent", 1)
            actor_id = _get(b, "actor_id")
            if hp is not None and float(hp) >= 0.95 and actor_id is not None:
                self._repair_latched.discard(actor_id)
            if _get(b, "is_repairing", False) and actor_id is not None:
                self._repair_latched.add(actor_id)
            if hp is not None and float(hp) < 0.65 and not _get(b, "is_repairing", False) and balance > reserve:
                if actor_id is not None and actor_id not in self._repair_latched and self._due(("repair", actor_id), now, 10.0):
                    cmd = _command(pb, "REPAIR", actor_id=actor_id)
                    if cmd is not None:
                        commands.append(cmd)
                        self._repair_latched.add(actor_id)

        # Choose the next public build goal from observed structures and queues.
        build = None
        if not building_queue and "building" not in qtypes:
            completed_procs = btypes.count("proc")
            power = int(_get(eco, "power_provided", 0) or 0)
            drain = int(_get(eco, "power_drained", 0) or 0)
            has_power = bool(bset.intersection({"powr", "apwr"}))
            if drain > 0 and power < drain * 1.15:
                build = next((x for x in ("apwr", "powr") if x in available), None)
            elif not has_power:
                build = next((x for x in ("powr", "apwr") if x in available), None)
            elif completed_procs < self.plan["refinery_target"]:
                build = "proc" if "proc" in available else None
            elif not ("barr" in bset or "tent" in bset):
                build = next((x for x in ("barr", "tent") if x in available), None)
            elif "weap" not in bset:
                build = "weap"
            elif self.plan["tech_level"] in ("armor", "advanced") and "fix" not in bset and "fix" in available:
                build = "fix"
            elif self.plan["tech_level"] == "advanced" and "dome" not in bset and "dome" in available:
                build = "dome"
            if build and build in available:
                cost = _cost(build)
                if cost is not None and balance >= cost + reserve and self._due(("build", build), now, 3.2):
                    cmd = _command(pb, "BUILD", item_type=build)
                    if cmd is not None:
                        commands.append(cmd)
                        balance -= cost

        # Harvesters delivered by a completed/queued refinery count toward the
        # target, so refinery expansion never double-schedules a harvester.
        harv_count = int(_get(eco, "harvester_count", 0) or 0)
        pending_refineries = qitems.count("proc")
        pending_harvs = qitems.count("harv")
        harv_goal = max(0, self.plan["harvester_target"] - harv_count - pending_refineries - pending_harvs)
        occupied = set(qtypes)
        if harv_goal and build != "proc" and "vehicle" not in occupied and "harv" in available:
            cost = _cost("harv")
            if cost is not None and balance >= cost + reserve and self._due(("train", "harv"), now, 3.2):
                cmd = _command(pb, "TRAIN", item_type="harv")
                if cmd is not None:
                    commands.append(cmd)
                    balance -= cost
                    occupied.add("vehicle")

        # One choice per independent production queue permits infantry and armor
        # to start in the same tick while reserving each cost from shared balance.
        observed = {}
        for unit in units:
            name = str(_get(unit, "type", "")).lower()
            observed[name] = observed.get(name, 0) + 1
        for q in queues:
            name = str(_get(q, "item", "")).lower()
            if name:
                observed[name] = observed.get(name, 0) + 1
        queue_for = {"e1": "infantry", "e3": "infantry", "1tnk": "vehicle", "2tnk": "vehicle",
                     "3tnk": "vehicle", "arty": "vehicle", "v2rl": "vehicle", "ftrk": "vehicle"}
        for queue in ("infantry", "vehicle"):
            if queue in occupied:
                continue
            candidates = []
            for item, target in self.plan["unit_targets"].items():
                if queue_for[item] != queue or _FACTION_UNITS.get(item, self._faction) not in (self._faction, None):
                    continue
                tier = (0 if item in ("e1", "e3") else 2 if item in ("v2rl", "arty") else 1)
                if _TECH[self.plan["tech_level"]] < tier or observed.get(item, 0) >= target or item not in available:
                    continue
                cost = _cost(item)
                if cost is not None and balance >= cost + reserve:
                    candidates.append((item, cost))
            if not candidates:
                continue
            candidates.sort(key=lambda pair: (pair[0],))
            item, cost = candidates[self._round_robin % len(candidates)]
            self._round_robin += 1
            if self._due(("train", item), now, 3.2):
                cmd = _command(pb, "TRAIN", item_type=item)
                if cmd is not None:
                    commands.append(cmd)
                    balance -= cost
        return commands


def _cost(item):
    try:
        return int(_RULES[item]["cost"])
    except (KeyError, TypeError, ValueError):
        return None
