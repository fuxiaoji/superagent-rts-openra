"""Pinned native economy validation and V8/V9 normalization extracted from the original match snapshot."""
from copy import deepcopy
from types import SimpleNamespace
_GROUND = ['1tnk', '2tnk', '3tnk', 'arty', 'e1', 'e3', 'ftrk', 'v2rl']
_TECH = {'basic': 0, 'armor': 1, 'advanced': 2}
CAMPAIGN_STOCKS = {'e1': 18, 'e3': 12, '1tnk': 2, '2tnk': 18, '3tnk': 18, 'arty': 5, 'v2rl': 5, 'ftrk': 2}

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

def normalize_campaign_economy(proposal):
    """Normalize an already schema-validated proposal, returning an audit diff."""
    effective = deepcopy(proposal)
    for key, low, high in (('harvester_target', 6, 8), ('refinery_target', 3, 4), ('reserve', 0, 100)):
        effective[key] = max(low, min(high, proposal[key]))
    effective['tech_level'] = 'advanced'
    for kind, floor in CAMPAIGN_STOCKS.items():
        effective['unit_targets'][kind] = max(floor, proposal['unit_targets'].get(kind, 0))
    clamps = []
    for key in ('harvester_target', 'refinery_target', 'reserve', 'tech_level'):
        if effective[key] != proposal[key]:
            clamps.append(dict(field=key, requested=proposal[key], effective=effective[key]))
    for kind in CAMPAIGN_STOCKS:
        if effective['unit_targets'][kind] != proposal['unit_targets'].get(kind):
            clamps.append(dict(field='unit_targets.' + kind, requested=proposal['unit_targets'].get(kind),
                               effective=effective['unit_targets'][kind]))
    return effective, clamps

def _staged(proposal):
    normalized, clamps = normalize_campaign_economy(proposal)
    effective = deepcopy(normalized)
    deferred = []
    for key, value in (('harvester_target', 6), ('refinery_target', 3), ('reserve', 100),
                       ('tech_level', 'advanced')):
        if effective[key] != value:
            deferred.append(dict(field=key, requested=proposal[key], effective=value,
                                 reason='campaign_unlock_deferred'))
            effective[key] = value
    return effective, clamps + deferred
