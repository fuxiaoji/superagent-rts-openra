"""Bounded declarative event-response scripts for the Red Alert framework.

Programs are data, never code: no eval/exec, imports, file access, or I/O.
Metrics are supplied by the trusted observation adapter and accepted only from
the fixed public-policy metric allowlist.  Returned actions are proposals for
the normal role/action validators; this module has no game side effects.
"""
from __future__ import annotations

import copy
import math
import threading
from collections import OrderedDict
from typing import Any, Mapping


METRICS = frozenset({
    "threat_pressure", "base_hp_drop", "harvester_loss", "idle_combat_ratio",
    "balance", "visible_enemy_count", "army_readiness", "plan_survival_ratio",
})
ROLES = frozenset({"strategy", "logistics", "tactics"})
OPS = frozenset({"gt", "gte", "lt", "lte", "eq"})
ACTION_FIELDS = {
    "wake": {"type", "role"},
    "set_mode": {"type", "mode"},
    "set_reserve": {"type", "value"},
    "set_defense_target": {"type", "value"},
}
MODES = frozenset({"auto", "defend", "attack", "retreat", "hold"})
MAX_SCRIPTS = 8
MAX_RULES = 8
MAX_HISTORY = 64
SCRIPT_TTL_SECONDS = 180
VIEW_KEYS = frozenset({"units", "buildings", "visible_enemies", "economy"})
ENTITY_KEYS = frozenset({"actor_id", "type", "cell_x", "cell_y", "hp_percent", "is_idle"})
OWN_ENTITY_KEYS = ENTITY_KEYS | {"can_attack"}
ECONOMY_KEYS = frozenset({"cash", "ore", "harvester_count"})
COMBAT_WEIGHTS = {
    "tnk": 3, "1tnk": 3, "2tnk": 3, "3tnk": 3, "4tnk": 3,
    "arty": 2, "v2rl": 2, "v2rl2": 2, "jeep": 2, "apc": 2,
}
INFANTRY_TYPES = frozenset({"e1", "e2", "e3", "e4", "e6", "e7", "e8", "shok", "dog"})
EXCLUDED_TYPES = frozenset({"husk", "harv", "harvester", "mcv"})


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _validated_view(view: Mapping) -> tuple[list[dict], list[dict], list[dict], dict]:
    """Project a larger sanitized observation onto the public metric schema."""
    if not isinstance(view, Mapping):
        raise ValueError("view must be an object")
    groups = []
    for group_name, own in (("units", True), ("buildings", True), ("visible_enemies", False)):
        values = view.get(group_name, [])
        if not isinstance(values, list):
            raise ValueError(f"{group_name} must be a list")
        clean = []
        ids = set()
        for i, entity in enumerate(values):
            if not isinstance(entity, Mapping):
                raise ValueError(f"{group_name}[{i}] must be an object")
            required = {"actor_id", "type", "cell_x", "cell_y", "hp_percent"}
            if not required.issubset(entity):
                raise ValueError(f"{group_name}[{i}] is missing required public fields")
            actor_id = entity["actor_id"]
            if isinstance(actor_id, bool) or not isinstance(actor_id, (int, str)) or actor_id in ids:
                raise ValueError(f"{group_name}[{i}] actor_id must be unique")
            ids.add(actor_id)
            kind = entity["type"]
            if not isinstance(kind, str) or not kind:
                raise ValueError(f"{group_name}[{i}] type must be nonempty")
            # Deliberately project fields; extra engine metadata (including
            # hidden-state fields accidentally present upstream) never enters
            # a derived metric.
            item = {key: entity[key] for key in required}
            item["is_idle"] = entity.get("is_idle", False) if own and group_name == "units" else False
            item["can_attack"] = entity.get("can_attack", False) if own and group_name == "units" else False
            for field in ("cell_x", "cell_y"):
                if isinstance(item[field], bool) or not isinstance(item[field], int):
                    raise ValueError(f"{group_name}[{i}] {field} must be an integer")
            hp = _finite_number(item["hp_percent"], f"{group_name}[{i}] hp_percent")
            if not 0 <= hp <= 1:
                raise ValueError("hp_percent must be in 0..1")
            if type(item["is_idle"]) is not bool or type(item["can_attack"]) is not bool:
                raise ValueError(f"{group_name}[{i}] boolean fields invalid")
            clean.append(item)
        groups.append(clean)
    economy = view.get("economy", {})
    if not isinstance(economy, Mapping):
        raise ValueError("economy must be an object")
    econ = {}
    for key in ("cash", "ore"):
        amount = _finite_number(economy[key], f"economy.{key}")
        if amount < 0:
            raise ValueError(f"economy.{key} must be nonnegative")
        econ[key] = amount
    count = economy["harvester_count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("economy.harvester_count must be a nonnegative integer")
    econ["harvester_count"] = count
    return groups[0], groups[1], groups[2], econ


def _combat_weight(kind: str) -> int:
    kind = kind.lower()
    if kind in EXCLUDED_TYPES:
        return 0
    return COMBAT_WEIGHTS.get(kind, 1 if kind in INFANTRY_TYPES else 0)


def compute_metrics(view: Mapping, previous_view: Mapping | None = None,
                    own_plan_ids: list | tuple = ()) -> dict[str, float]:
    """Derive bounded metrics from own state and currently visible enemies only.

    The view has an exact field allowlist, so hidden engine fields cannot leak
    into a script metric. HP is a 0..1 fraction; distance uses Manhattan cells.
    """
    units, buildings, enemies, economy = _validated_view(view)
    prev_units, prev_buildings, _prev_enemies, prev_economy = (
        _validated_view(previous_view) if previous_view is not None else ([], [], [], economy)
    )
    own = units + buildings
    own_by_id = {x["actor_id"]: x for x in own}
    own_buildings_by_id = {x["actor_id"]: x for x in buildings}
    prev_by_id = {x["actor_id"]: x for x in prev_buildings}
    base_hp_drop = 0.0
    for actor_id, old in prev_by_id.items():
        current = own_buildings_by_id.get(actor_id)
        base_hp_drop += max(0.0, old["hp_percent"] - (current["hp_percent"] if current else 0.0))
    base_hp_drop = max(0.0, base_hp_drop)
    harvester_loss = max(0, prev_economy["harvester_count"] - economy["harvester_count"])
    combat = [(u, _combat_weight(u["type"])) for u in units
              if u["can_attack"] and u["type"].lower() not in EXCLUDED_TYPES]
    combat = [(u, w or 1) for u, w in combat]
    idle_combat_ratio = (sum(w for u, w in combat if u["is_idle"]) / sum(w for _, w in combat)
                         if combat else 0.0)
    combat_count = len(combat)
    plan_ids = list(own_plan_ids)
    if len(set(plan_ids)) != len(plan_ids):
        raise ValueError("own_plan_ids must be unique")
    plan_survival_ratio = (sum(actor_id in own_by_id for actor_id in plan_ids) / len(plan_ids)
                           if plan_ids else 1.0)
    bases = [b for b in buildings if b["type"].lower() in {"fact", "afac", "proc", "powr"}]
    # If a base structure is not present, use the own-force centroid as a
    # deterministic fallback; with neither, no enemy is considered nearby.
    if bases:
        anchors = [(b["cell_x"], b["cell_y"]) for b in bases]
    elif units:
        anchors = [(round(sum(u["cell_x"] for u in units) / len(units)),
                    round(sum(u["cell_y"] for u in units) / len(units)))]
    else:
        anchors = []
    near_own = [u for u, w in combat if anchors and min(abs(u["cell_x"] - x) + abs(u["cell_y"] - y)
                for x, y in anchors) <= 24]
    own_defense = sum(_combat_weight(u["type"]) for u in near_own)
    pressure = 0.0
    if anchors:
        for enemy in enemies:
            weight = _combat_weight(enemy["type"])
            if not weight or enemy["type"].lower() in EXCLUDED_TYPES:
                continue
            distance = min(abs(enemy["cell_x"] - x) + abs(enemy["cell_y"] - y) for x, y in anchors)
            if distance <= 24:
                pressure += weight * enemy["hp_percent"] / (1 + distance / 12)
    threat_pressure = pressure / max(1, own_defense)
    return {
        "threat_pressure": threat_pressure,
        "base_hp_drop": base_hp_drop,
        "harvester_loss": float(harvester_loss),
        "idle_combat_ratio": idle_combat_ratio,
        "balance": economy["cash"] + economy["ore"],
        "visible_enemy_count": float(sum(1 for e in enemies if e["type"].lower() not in EXCLUDED_TYPES)),
        "army_readiness": min(1.0, combat_count / 12),
        "plan_survival_ratio": plan_survival_ratio,
    }


def _check_keys(obj: Mapping, allowed: set[str], label: str) -> None:
    unknown = set(obj) - allowed
    missing = allowed - set(obj)
    if unknown or missing:
        raise ValueError(f"{label} keys invalid (unknown={sorted(unknown)}, missing={sorted(missing)})")


def _allowed(owner: str, action: Mapping) -> bool:
    kind = action["type"]
    if kind == "wake":
        return owner == "strategy" or action["role"] == owner
    if kind == "set_mode":
        return owner == "tactics"
    if kind in ("set_reserve", "set_defense_target"):
        return owner == "logistics"
    return False


class ScriptRuntime:
    """In-memory, versioned script store and deterministic rule evaluator."""

    def __init__(self, max_scripts: int = MAX_SCRIPTS, history_limit: int = MAX_HISTORY):
        if not 1 <= max_scripts <= MAX_SCRIPTS:
            raise ValueError("max_scripts must be 1..8")
        if not 1 <= history_limit <= MAX_HISTORY:
            raise ValueError("history_limit must be 1..64")
        self.max_scripts = max_scripts
        self.history_limit = history_limit
        self._lock = threading.RLock()
        self._scripts: OrderedDict[str, dict] = OrderedDict()
        self._versions: dict[str, int] = {}
        self._last_fired: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._receipts: list[dict] = []
        self._outbox: list[dict] = []

    def validate(self, program: Mapping) -> dict:
        """Validate and normalize a role-independent DSL program atomically."""
        if not isinstance(program, Mapping):
            raise ValueError("program must be an object")
        _check_keys(program, {"name", "rules"}, "program")
        name = program["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("name must be a nonempty string of at most 80 characters")
        rules = program["rules"]
        if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_RULES:
            raise ValueError("rules must contain 1..8 rules")
        normalized = []
        seen = set()
        for index, rule in enumerate(rules):
            if not isinstance(rule, Mapping):
                raise ValueError(f"rule {index} must be an object")
            _check_keys(rule, {"id", "when", "cooldown_seconds", "action"}, f"rule {index}")
            rid = rule["id"]
            if not isinstance(rid, str) or not rid or len(rid) > 64 or rid in seen:
                raise ValueError("rule ids must be unique nonempty strings of at most 64 characters")
            seen.add(rid)
            cond = rule["when"]
            if not isinstance(cond, Mapping):
                raise ValueError(f"rule {rid} when must be an object")
            _check_keys(cond, {"metric", "op", "value"}, f"rule {rid} when")
            metric, op = cond["metric"], cond["op"]
            if metric not in METRICS:
                raise ValueError(f"unsupported metric: {metric!r}")
            if op not in OPS:
                raise ValueError(f"unsupported operator: {op!r}")
            value = _finite_number(cond["value"], f"rule {rid} threshold")
            cooldown = rule["cooldown_seconds"]
            if isinstance(cooldown, bool) or not isinstance(cooldown, int) or not 1 <= cooldown <= 120:
                raise ValueError(f"rule {rid} cooldown_seconds must be an integer 1..120")
            action = rule["action"]
            if not isinstance(action, Mapping) or "type" not in action:
                raise ValueError(f"rule {rid} action must be an object with type")
            kind = action["type"]
            if kind not in ACTION_FIELDS:
                raise ValueError(f"unsupported action: {kind!r}")
            _check_keys(action, ACTION_FIELDS[kind], f"rule {rid} action")
            norm_action = dict(action)
            if kind == "wake" and norm_action["role"] not in ROLES:
                raise ValueError("wake role must be strategy, logistics, or tactics")
            if kind == "set_mode" and norm_action["mode"] not in MODES:
                raise ValueError("unsupported mode")
            if kind == "set_reserve":
                amt = norm_action["value"]
                if isinstance(amt, bool) or not isinstance(amt, int) or not 0 <= amt <= 3000:
                    raise ValueError("reserve amount must be an integer 0..3000")
            if kind == "set_defense_target":
                target = norm_action["value"]
                if isinstance(target, bool) or not isinstance(target, int) or not 0 <= target <= 4:
                    raise ValueError("defense target must be an integer 0..4")
            normalized.append({
                "id": rid,
                "when": {"metric": metric, "op": op, "value": value},
                "cooldown_seconds": cooldown,
                "action": norm_action,
            })
        return {"name": name.strip(), "rules": normalized}

    def install(self, program: Mapping, owner: str, version: int | None = None,
                now: float = 0.0) -> dict:
        """Install validated program for an owner; replace that owner's prior script.

        Validation and permission checks occur before mutation. TTL is fixed at
        180 seconds so a model wait cannot leave scripts active indefinitely.
        """
        now = _finite_number(now, "now")
        if owner not in ROLES:
            raise ValueError("owner must be strategy, logistics, or tactics")
        normalized = self.validate(program)
        for rule in normalized["rules"]:
            if not _allowed(owner, rule["action"]):
                raise ValueError(f"{owner} may not install action {rule['action']['type']}")
        with self._lock:
            next_version = self._versions.get(owner, 0) + 1
            if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version != next_version):
                raise ValueError(f"version must be next owner version {next_version}")
            if owner not in self._scripts and len(self._scripts) >= self.max_scripts:
                raise ValueError("script store capacity reached")
            # Renewing an unchanged rule must not reset its cooldown. A model
            # can refresh a program without creating a fresh identical alarm.
            previous = self._scripts.get(owner)
            old_rules = {r['id']: r for r in previous['program']['rules']} if previous else {}
            new_rules = {r['id']: r for r in normalized['rules']}
            preserved = [key[1] for key in self._last_fired if key[0] == owner
                         and old_rules.get(key[1]) == new_rules.get(key[1]) and key[1] in new_rules]
            # Stage all state before replacing the old entry.
            entry = {"owner": owner, "version": next_version, "program": normalized,
                     "installed_at": now, "expires_at": now + SCRIPT_TTL_SECONDS}
            self._scripts[owner] = entry
            self._scripts.move_to_end(owner)
            self._versions[owner] = next_version
            for key in [k for k in self._last_fired if k[0] == owner and k[1] not in preserved]:
                del self._last_fired[key]
            receipt = {"event": "installed", "owner": owner, "version": next_version,
                       "name": normalized["name"], "installed_at": now,
                       "preserved_cooldown_rule_ids": sorted(preserved),
                       "expires_at": now + SCRIPT_TTL_SECONDS}
            self._record(receipt)
            return copy.deepcopy(receipt)

    def evaluate(self, view: Mapping, metrics: Mapping, now: float) -> list[dict]:
        """Evaluate installed rules against strictly whitelisted public metrics.

        `view` is accepted for caller symmetry/audit context, but is never used
        to infer hidden state. The caller must create metrics from its policy
        projection (own economy/units/buildings and visible enemies only).
        """
        if not isinstance(view, Mapping):
            raise ValueError("view must be a policy-view object")
        now = _finite_number(now, "now")
        if not isinstance(metrics, Mapping) or set(metrics) - METRICS:
            raise ValueError("metrics must contain only whitelisted metrics")
        clean = {k: _finite_number(v, f"metric {k}") for k, v in metrics.items()}
        decisions = []
        with self._lock:
            for owner, entry in list(self._scripts.items()):
                if now >= entry["expires_at"]:
                    del self._scripts[owner]
                    for key in [k for k in self._last_fired if k[0] == owner]:
                        del self._last_fired[key]
                    self._record({"event": "expired", "owner": owner, "version": entry["version"], "at": now})
                    continue
                for rule in entry["program"]["rules"]:
                    cond = rule["when"]
                    if cond["metric"] not in clean:
                        continue
                    observed = clean[cond["metric"]]
                    triggered = _compare(observed, cond["op"], cond["value"])
                    key = (owner, rule["id"])
                    last = self._last_fired.get(key)
                    cooled = last is None or now - last >= rule["cooldown_seconds"]
                    fired = triggered and cooled
                    receipt = {
                        "owner": owner, "version": entry["version"], "program": entry["program"]["name"],
                        "rule_id": rule["id"], "trigger": {"metric": cond["metric"], "op": cond["op"],
                        "threshold": cond["value"], "observed": observed, "matched": triggered},
                        "cooldown_ready": cooled, "fired": fired, "at": now,
                        "risk_estimate": {"value": 0.0, "is_probability": False,
                                          "basis": "no calibrated action-risk model"},
                    }
                    if fired:
                        self._last_fired[key] = now
                        receipt["action"] = copy.deepcopy(rule["action"])
                        decisions.append(copy.deepcopy(receipt))
                    self._record(receipt)
        return decisions

    def snapshot(self) -> dict:
        with self._lock:
            return {"scripts": copy.deepcopy(list(self._scripts.values())),
                    "versions": dict(self._versions), "receipts": copy.deepcopy(self._receipts),
                    "risk_is_probability": False}

    def take_receipts(self) -> list[dict]:
        """Return all newly recorded receipts and clear the drainable outbox.

        Unlike ``snapshot()['receipts']``, this is not limited by the recent
        history ring. Callers should drain it regularly; evaluation decisions
        and firing behavior are independent of receipt draining.
        """
        with self._lock:
            result = copy.deepcopy(self._outbox)
            self._outbox.clear()
            return result

    def _record(self, receipt: dict) -> None:
        saved = copy.deepcopy(receipt)
        self._receipts.append(saved)
        if len(self._receipts) > self.history_limit:
            del self._receipts[:-self.history_limit]
        self._outbox.append(copy.deepcopy(saved))


def _compare(left: float, op: str, right: float) -> bool:
    return {"gt": left > right, "gte": left >= right, "lt": left < right,
            "lte": left <= right, "eq": left == right}[op]
