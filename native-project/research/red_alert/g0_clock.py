"""Analyze recorded game-clock samples; synthetic tests are not game validation."""
import math


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def analyze_clock_samples(samples, expected_tps=25.0, tolerance=0.2, min_duration_s=2.0):
    result = dict(passed=False, status="invalid_configuration", elapsed_s=None,
                  tick_delta=None, observed_tps=None, expected_tps=expected_tps,
                  ratio=None, sample_count=len(samples))
    if not (all(_finite_number(v) for v in (expected_tps, tolerance, min_duration_s))
            and expected_tps > 0 and 0 <= tolerance < 1 and min_duration_s >= 0):
        return result
    for s in samples:
        if not (isinstance(s, dict) and _finite_number(s.get("monotonic_s"))
                and isinstance(s.get("tick"), int) and not isinstance(s.get("tick"), bool)
                and s["tick"] >= 0 and isinstance(s.get("episode_id"), str)
                and bool(s["episode_id"].strip()) and isinstance(s.get("phase"), str)):
            result["status"] = "invalid_sample"
            return result
    if len(samples) < 2:
        result["status"] = "insufficient_samples"
        return result
    if len({s["episode_id"] for s in samples}) != 1:
        result["status"] = "cross_episode"
        return result
    for previous, current in zip(samples, samples[1:]):
        if current["monotonic_s"] <= previous["monotonic_s"]:
            result["status"] = "non_monotonic_time"
            return result
        if current["tick"] < previous["tick"]:
            result["status"] = "tick_regression"
            return result
    elapsed = samples[-1]["monotonic_s"] - samples[0]["monotonic_s"]
    delta = samples[-1]["tick"] - samples[0]["tick"]
    observed = delta / elapsed
    ratio = observed / expected_tps
    result.update(elapsed_s=elapsed, tick_delta=delta, observed_tps=observed, ratio=ratio)
    if samples[-1]["phase"] == "game_over":
        result["status"] = "inconclusive_game_over"
    elif any(s["phase"] != "playing" for s in samples):
        result["status"] = "inconclusive_phase"
    elif elapsed < min_duration_s:
        result["status"] = "short_window"
    elif ratio < 1 - tolerance:
        result["status"] = "paused" if delta == 0 else "slow"
    elif ratio > 1 + tolerance:
        result["status"] = "fast_forward"
    else:
        result.update(passed=True, status="passed")
    return result
