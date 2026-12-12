"""Reproducible, nonviolent civilian checkpoint tasks.

The language model only interprets a complete checkpoint request against a
public logical catalog.  Role-specific map cells are resolved by the resident
game adapter.  There is no combat, routing advice, or action generation in
this module.  Final user revisions, rather than provisional drafts, define
the six scored visits.  Evaluation uses actual observed arrival cells.
"""
from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from typing import Any


COLORS = ("amber", "azure", "jade")
SHAPES = ("circle", "square")
COLOR_GLOSS = {
    "amber": "a warm yellow-orange shade, named after fossilized tree resin",
    "azure": "a clear daytime-sky blue shade",
    "jade": "the green shade named after a gemstone",
}
SHAPE_GLOSS = {
    "circle": "a round outline, with no corners",
    "square": "an outline with four equal straight sides and four right angles",
}
CHECKPOINTS = tuple(f"{color}_{shape}" for color in COLORS for shape in SHAPES)
FAMILIES = ("burst", "late")


def public_catalog() -> dict[str, dict[str, str]]:
    """The abstract signs are public labels for the virtual map checkpoints."""
    return {
        f"{color}_{shape}": {
            "label": f"{color} {shape}",
            "color": color,
            "shape": shape,
            "color_description": COLOR_GLOSS[color],
            "shape_description": SHAPE_GLOSS[shape],
        }
        for color in COLORS
        for shape in SHAPES
    }


def _normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower().replace("_", " ")))


def _contains(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def lexical_target(request: str, catalog: Mapping[str, Any]) -> str | None:
    """Deterministic shared parser for direct and controlled explicit forms.

    The parser recognizes the ordinary label vocabulary and common color and
    shape synonyms. It also handles an explicit two-reference composition.
    Ambiguous or unhandled descriptions are left unresolved for *all* arms;
    it never receives the case seed, expected target, or future requests.
    """
    text = _normalized(request)
    if not text:
        return None
    labels = {key: _normalized(str(value["label"])) for key, value in catalog.items()}

    # A controlled relational form: combine one public sign's color with
    # another public sign's shape. Resolve it compositionally, not by answers.
    composed = re.search(
        r"\bcolor (?:of|as) (?:the )?(amber|azure|jade) (circle|square)"
        r" and (?:the )?(?:shape|outline) (?:of|as) (?:the )?"
        r"(amber|azure|jade) (circle|square)\b", text,
    )
    if composed:
        result = f"{composed.group(1)}_{composed.group(4)}"
        return result if result in catalog else None

    # Negation/comparison may reference a sign different from the destination.
    # Returning None is better than accepting a misleading label mention.
    if any(_contains(text, marker) for marker in (
        "not", "except", "rather than", "same as", "different from",
        "instead of", "other than", "matches", "matching",
    )):
        return None

    mentioned = [key for key, label in labels.items() if _contains(text, label)]
    if len(mentioned) == 1:
        return mentioned[0]
    if len(mentioned) > 1:
        return None

    color_terms = {
        "amber": ("amber", "golden", "yellow orange", "resin"),
        "azure": ("azure", "sky blue", "blue sky", "blue"),
        "jade": ("jade", "green gemstone", "green stone", "green"),
    }
    shape_terms = {
        "circle": ("circle", "round", "circular", "no corners", "without corners"),
        "square": ("square", "four equal sides", "four equal straight sides", "four right angles"),
    }
    colors = [color for color, terms in color_terms.items()
              if any(_contains(text, term) for term in terms)]
    shapes = [shape for shape, terms in shape_terms.items()
              if any(_contains(text, term) for term in terms)]
    if len(colors) == len(shapes) == 1:
        result = f"{colors[0]}_{shapes[0]}"
        return result if result in catalog else None
    return None


def validate_target(value: Any, catalog: Mapping[str, Any]) -> str | None:
    """Validate a language-model reply with exactly one logical checkpoint."""
    if isinstance(value, Mapping):
        if set(value) != {"target"}:
            return None
        value = value["target"]
    if isinstance(value, str) and value in catalog:
        return value
    return None


def schema_for(case: Mapping[str, Any]) -> str:
    """The only static prompt data: shared catalog and a typed reply schema."""
    parts = [
        "Interpret a complete request for a visit in a nonviolent civilian checkpoint puzzle.",
        "Choose exactly one checkpoint using its public color and outline signs.",
        "Use only the checkpoint catalog below. Output one JSON object with the key",
        '"target" and one catalog ID as its value, for example {"target":"amber_circle"}.',
        "Do not produce movement instructions or coordinates. A different role may use the same sign ID.",
        "Checkpoint catalog:",
    ]
    for key, entry in case["catalog"].items():
        parts.append(f"- {key}: {entry['label']}; {entry['color_description']}; {entry['shape_description']}.")
    return "\n".join(parts)


def _request_for(target: str, form: int, rng: random.Random) -> str:
    """Fixed request families; generator answers do not enter the public event."""
    color, shape = target.split("_")
    if form == 0:
        return rng.choice((f"Visit the {color} {shape} checkpoint.",
                           f"Please visit {target}."))
    if form == 1:
        # Common lexical synonyms, intentionally covered by the shared parser.
        color_term = {"amber": "golden", "azure": "sky blue", "jade": "green gemstone"}[color]
        shape_term = {"circle": "round", "square": "four equal sides"}[shape]
        return f"Visit the checkpoint with a {color_term} color and {shape_term} outline."
    if form == 2:
        # A controlled attribute composition, also covered by the shared parser.
        other_color = rng.choice(tuple(c for c in COLORS if c != color))
        other_shape = next(s for s in SHAPES if s != shape)
        return (f"Find the checkpoint with the color of the {color} {other_shape} "
                f"and the shape of the {other_color} {shape}.")
    if form == 3:
        # An indirect description that remains grounded in the public legend.
        color_clue = {
            "amber": "the shade named for ancient fossilized sap",
            "azure": "the hue of the daytime heavens on a cloudless day",
            "jade": "the shade named for the ornamental mineral used in carved pendants",
        }[color]
        shape_clue = {
            "circle": "a boundary whose points are equally far from its center",
            "square": "four edges of the same length meeting at perpendicular angles",
        }[shape]
        return f"Please visit the sign with {color_clue}, shaped with {shape_clue}."
    if form == 4:
        # Natural comparison. Both mentioned signs are reference objects,
        # rather than direct destination labels.
        others = tuple(c for c in COLORS if c != color)
        other_shape = next(s for s in SHAPES if s != shape)
        a = rng.choice(others)
        return (f"Go to the checkpoint whose hue matches the {color} {other_shape}, "
                f"but whose outline matches the {a} {shape}.")
    # Select the complementary outline inside the explicitly identified pair.
    other_shape = next(s for s in SHAPES if s != shape)
    return (f"Of the two checkpoints that match the {color} color, choose the one "
            f"with a boundary different from the {color} {other_shape} checkpoint.")


def _cell(value: Sequence[int]) -> list[int]:
    if len(value) != 2 or any(type(x) is not int for x in value):
        raise ValueError("map cells must be pairs of integers")
    return list(value)


def _normalize_cells(checkpoints: Mapping[str, Any], roles: tuple[str, ...]) -> dict[str, dict[str, list[int]]]:
    """Accept a shared physical catalog or separate cells with common logical IDs."""
    if set(checkpoints) == set(CHECKPOINTS):
        maps = {role: checkpoints for role in roles}
    else:
        if set(checkpoints) != set(roles):
            raise ValueError("checkpoint map must contain the same roles as starts")
        maps = checkpoints
    result = {}
    for role in roles:
        if set(maps[role]) != set(CHECKPOINTS):
            raise ValueError(f"role {role} must have the six public sign IDs")
        result[role] = {name: _cell(maps[role][name]) for name in CHECKPOINTS}
        if len({tuple(v) for v in result[role].values()}) != len(CHECKPOINTS):
            raise ValueError("one role's sign IDs must denote distinct cells")
    return result


def build_instance(
    seed: int,
    checkpoints: Mapping[str, Any],
    starts: Mapping[str, Sequence[int]],
    family: str = "burst",
    *,
    phase_s: float = 19.0,
    min_slack_s: float = 8.5,
) -> dict[str, Any]:
    """Build six final visit tasks, three per role, plus superseded drafts.

    `seed` determines the request forms, final sign order, timings, and role
    order before execution. Each of six distinct logical signs becomes a final
    target once. Drafts may repeat an identical full question across roles.
    The same question has the same logical answer for both roles even when
    actual cells differ. `min_slack_s` can be calibrated on development maps
    with the measured unarmed walking time; no agent's results are used here.
    """
    if family not in FAMILIES:
        raise ValueError("unknown workload family")
    if len(starts) != 2:
        raise ValueError("exactly two civilian roles are required")
    if phase_s < min_slack_s + 8.0:
        raise ValueError("phase must leave time for draft edits and travel")
    roles = tuple(sorted(starts))
    cells = _normalize_cells(checkpoints, roles)
    catalog = public_catalog()
    timing = random.Random(seed ^ 0xBBA31)
    content = random.Random(seed ^ 0xCD14A)

    # Each case has a fixed balanced vocabulary: 3 controlled/explicit request
    # forms and 3 semantic forms. Random assignment is independent of the cells
    # and results. We deliberately use the same six complete questions for
    # draft edits and final requirements so exact-question reuse is testable.
    forms = list(range(6))
    content.shuffle(forms)
    questions = {target: _request_for(target, form, content)
                 for target, form in zip(CHECKPOINTS, forms)}
    final_targets = list(CHECKPOINTS)
    content.shuffle(final_targets)
    versions = {role: 0 for role in roles}
    events: list[dict[str, Any]] = []
    scored: list[dict[str, Any]] = []
    last = {role: None for role in roles}

    def session(role: str, phase: int, order: int, final_target: str) -> None:
        base = phase * phase_s
        start = base + timing.uniform(0.6, 0.95) + 0.35 * order
        if phase == 0:
            count = timing.randint(4, 7)
            span = timing.uniform(3.05, 3.75)
        elif phase == 1:
            count = timing.randint(1, 3)
            span = timing.uniform(0.45, 1.25)
        else:
            count = timing.randint(1, 2)
            span = timing.uniform(0.35, 0.75)
        if family == "burst" and phase > 0 and timing.random() < 0.45:
            count = timing.randint(3, 4)
            span = timing.uniform(1.1, 1.6)

        if count == 1:
            times = [start]
        else:
            gaps = [timing.uniform(0.6, 1.4) for _ in range(count - 1)]
            total = sum(gaps)
            times = [start]
            for gap in gaps:
                times.append(times[-1] + gap / total * span)
        times = [round(t, 3) for t in times]

        prob_tight = (0.25, 0.40, 0.55)[phase] if family == "burst" else (0.60, 0.80, 0.85)[phase]
        if timing.random() < prob_tight:
            slack = timing.uniform(min_slack_s, min_slack_s + 1.5)
        else:
            slack = timing.uniform(min_slack_s + 2.5, min_slack_s + 5.0)
        deadline = round(min(times[-1] + slack, base + phase_s - 0.5), 3)
        if deadline - times[-1] < min_slack_s - 0.001:
            raise ValueError("calibrated minimum final travel window does not fit phase")

        for i, time in enumerate(times):
            if i == len(times) - 1:
                target = final_target
            else:
                # Current session's final question is not deliberately exposed
                # in an earlier draft of the same role. Other users may have
                # asked it independently, enabling legitimate reuse.
                choices = [target for target in CHECKPOINTS
                           if target != final_target and target != last[role]]
                target = content.choice(choices)
            versions[role] += 1
            events.append(dict(time=time, role=role, version=versions[role],
                               request=questions[target], deadline=deadline))
            last[role] = target
        scored.append(dict(time=deadline, role=role, version=versions[role],
                           expected=final_target, release=times[-1]))

    # Role order varies by phase, preserving both independent actor streams.
    for phase in range(3):
        order = list(roles)
        timing.shuffle(order)
        for i, role in enumerate(order):
            session(role, phase, i, final_targets[phase * 2 + i])

    return dict(seed=seed, family=family, duration=3.0 * phase_s,
                phase_s=phase_s, min_slack_s=min_slack_s,
                roles=list(roles), starts={role: _cell(starts[role]) for role in roles},
                catalog=catalog, cells=cells,
                initial={role: dict(request=None, target=None, version=0) for role in roles},
                events=sorted(events, key=lambda x: (x["time"], x["role"])),
                checkpoints=sorted(scored, key=lambda x: (x["time"], x["role"])))


def arrival_results(case: Mapping[str, Any], observations: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Independent task outcome from observed actor cells at actual times.

    Observations must be of the form ``{"time": seconds, "positions":
    {role: [x, y]}}``. A goal is achieved when the observed actor is at its
    exact checkpoint cell within [final revision release, public deadline].
    Intermediate drafts, model replies, and issued move commands do not score.
    Already standing on the requested checkpoint at final release counts.
    If no observation in the admissible window exists, the task fails rather
    than inferring arrival by interpolation or by a later sample.
    """
    results = []
    ordered = sorted(observations, key=lambda x: x["time"])
    for check in case["checkpoints"]:
        role = check["role"]
        cell = tuple(case["cells"][role][check["expected"]])
        hit = next((obs for obs in ordered
                    if check["release"] <= obs["time"] <= check["time"]
                    and obs["positions"].get(role) is not None
                    and tuple(obs["positions"][role]) == cell), None)
        results.append(dict(check, target_cell=list(cell), success=hit is not None,
                            arrival_s=hit["time"] if hit else None,
                            elapsed_since_release_s=(hit["time"] - check["release"]) if hit else None))
    return results

