"""Declared stronger rule baseline, separate from model-generated programs."""


class CautiousProfile:
    """Hold for a mixed force, then attack; regroup with explicit hysteresis."""
    def __init__(self):
        self.mode = 'defend'
        self.last_refresh = -1000.

    def apply(self, coordinator, now):
        view = coordinator.view
        units = [u for u in view['units'] if u.get('can_attack')
                 and 'husk' not in u['type'] and u['type'] not in ('harv','mcv')]
        tanks = sum(u['type'] in ('1tnk','2tnk','3tnk') for u in units)
        previous = self.mode
        if self.mode == 'defend' and len(units) >= 18 and tanks >= 4:
            self.mode = 'auto'
        elif self.mode == 'auto' and (len(units) < 10 or tanks < 2):
            self.mode = 'defend'
        actual = (coordinator.tactics.snapshot().get('plan') or {}).get('mode')
        if actual != self.mode or now - self.last_refresh >= 60:
            coordinator.tactics.set_plan(dict(mode=self.mode,target_x=None,target_y=None,
                                             unit_ids=[],squad_size=32),view,now)
            self.last_refresh = now
        if previous != self.mode:
            return dict(kind='fixed_policy_transition',wall_s=now,tick=view['tick'],
                        previous=previous,mode=self.mode,combat_units=len(units),tanks=tanks,
                        source='handwritten_cautious_profile_not_model_generated')
        return None
