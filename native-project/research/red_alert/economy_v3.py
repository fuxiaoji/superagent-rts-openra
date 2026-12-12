"""Build the requested combined-arms proportions instead of starving artillery."""
from .economy_v2 import EconomyCommanderV2


class EconomyCommanderV3(EconomyCommanderV2):
    def _choose_candidate(self, queue, candidates, observed, obs):
        targets = self.plan['unit_targets']
        # A stock target is a composition, including replacements. Always preferring
        # tanks can prevent the first artillery piece from ever being produced.
        return min(candidates, key=lambda pair: (
            (observed.get(pair[0], 0) + .5) / max(1, targets[pair[0]]), pair[0]))
