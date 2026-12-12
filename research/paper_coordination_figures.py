"""Render the paper's controller schematic and native-match evidence."""

import csv
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, Rectangle


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "multi-model/model-extension/minimax-unlocked-gate"
INK = "#172a3b"
SLATE = "#53677a"
BLUE = "#146382"
PALE_BLUE = "#edf5fa"
TEAL = "#14755e"
PALE_TEAL = "#e8f3ed"
AMBER = "#a15825"
PALE_AMBER = "#f8efe6"
LINE = "#c4d0d9"
PALE = "#f3f6f8"


def label(ax, x, y, value, size=8, color=INK, weight="normal", **kwargs):
    ax.text(x, y, value, fontsize=size, color=color, weight=weight,
            va="center", **kwargs)


def area(ax, x, y, w, h, color, border="none"):
    ax.add_patch(Rectangle((x, y), w, h, facecolor=color,
                           edgecolor=border, linewidth=.7))


def arrow(ax, start, end, color=BLUE, style="-", width=1):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>",
                                mutation_scale=8, shrinkA=0, shrinkB=0,
                                linewidth=width, linestyle=style, color=color))


def canvas(w, h, xlim, ylim):
    fig = plt.figure(figsize=(w, h))
    ax = fig.add_axes([.012, .033, .976, .94], xlim=xlim, ylim=ylim)
    ax.set_axis_off()
    return fig, ax


def save(fig, name, title):
    fig.savefig(ROOT / "paper" / f"{name}.pdf",
                metadata={"Author": "", "Title": title})
    plt.close(fig)


def block(ax, x, y, w, h, title, subtitle, fill=PALE, border=LINE):
    area(ax, x, y, w, h, fill, border)
    label(ax, x+w/2, y+h*.65, title, 8, weight="bold", ha="center")
    label(ax, x+w/2, y+h*.28, subtitle, 7, ha="center")


def controller():
    scored = json.loads((DATA / "refresh-execution-results.json").read_bytes())
    trace = next(row for row in scored["traces"]
                 if row["seed"] == 938402 and row["item"] == "harv")
    with gzip.open(DATA / "refresh-execution-observations.json.gz", "rt", encoding="utf8") as stream:
        observed = json.load(stream)
    case = next(row for row in observed["records"]
                if row["seed"] == trace["seed"] and row["request"] == trace["revised_request"])
    first = next(e["observation_tick"] for e in case["events"]
                 if e["kind"] == "model_request" and e["request_id"] == trace["blocked_request"])
    revision = case["accepted_strategy_events"][-1]["tick"]
    rejection = trace["rejection_tick"]
    accept = trace["accepted_tick"]
    queued = trace["queue_entered"]
    delivery = trace["queue_disappeared"]

    fig, ax = canvas(6.95, 2.98, (0, 103), (0, 66))
    label(ax, 0, 64.1, "A   Controller and wake policies", 10, weight="bold")
    label(ax, 0, 59.1, "Ordinary wakes", 7.5, SLATE, weight="bold")
    for j, name in enumerate(("Fixed interval", "Visible event", "Program condition")):
        area(ax, 16 + 17*j, 57, 15.6, 4.3, PALE_BLUE)
        label(ax, 23.8 + 17*j, 59.1, name, 7.35, ha="center")
    block(ax, 73, 56.1, 25, 7.05, "Allocate a call", "pending role reviews", PALE_BLUE, BLUE)
    arrow(ax, (66, 59.1), (73, 59.1), SLATE, width=.8)
    label(ax, 42, 55.9, "Legal state and current version at dispatch", 7.2, SLATE, ha="center")
    block(ax, 2.4, 41.2, 16.6, 8.4, "Legal state", "observation + tick")
    block(ax, 27, 41.2, 20, 8.4, "Strategy", "objective + directives", PALE_BLUE)
    block(ax, 52, 41.2, 20, 8.4, "Logistics", "economy + production", PALE_BLUE)
    block(ax, 78, 41.2, 20, 8.4, "Tactics", "unit orders", PALE_BLUE)
    ax.plot([19, 22, 22, 94], [46.6, 46.6, 54, 54], color=SLATE, lw=.8)
    arrow(ax, (85.5, 56.1), (85.5, 54), SLATE, width=.8)
    for x in (36, 60, 83):
        arrow(ax, (x, 54), (x, 49.6), SLATE, width=.8)
    # The short gap keeps the observation and directive lines distinct.
    for left, right in ((46, 58.8), (61.2, 81.8), (84.2, 91)):
        ax.plot([left, right], [51.25, 51.25], color=BLUE, lw=1)
    ax.plot([46, 46], [49.6, 51.25], color=BLUE, lw=1)
    label(ax, 71, 52.65, "Versioned directives", 6.6, BLUE, ha="center")
    for x in (68, 91):
        arrow(ax, (x, 51.25), (x, 49.6))
    label(ax, 60.5, 39.35, "Link replies to their request versions", 7.15, ha="right")
    ax.plot([62, 62], [41.2, 37.7], color=BLUE, lw=1)
    ax.plot([88, 88, 62], [41.2, 37.7, 37.7], color=BLUE, lw=1)
    arrow(ax, (62, 37.7), (62, 36.7))
    block(ax, 48, 29.4, 28, 7.3, "Commit gate", "check current directive", PALE_BLUE, BLUE)
    block(ax, 79, 29.4, 19, 7.3, "Rejected reply", "keep standing plan", PALE_AMBER)
    arrow(ax, (76, 33.05), (79, 33.05), AMBER)
    block(ax, 2.4, 29.4, 36.6, 7.3, "Persistent executor", "installed plans and Python programs", PALE_TEAL)
    arrow(ax, (48, 33.05), (39, 33.05), TEAL)
    label(ax, 43.6, 34.8, "install", 6.9, TEAL, ha="center")
    block(ax, 2.4, 19.5, 36.6, 7.2, "OpenRA", "simulation advances during inference", PALE_TEAL)
    arrow(ax, (24, 29.4), (24, 26.7), TEAL)
    ax.plot([2.4, .35, .35], [23.5, 23.5, 45.3], color=SLATE, lw=.8)
    arrow(ax, (.35, 45.3), (2.4, 45.3), SLATE, width=.8)
    ax.plot([88.5, 88.5, 60.5], [29.4, 28, 28], color=AMBER, lw=.85)
    arrow(ax, (60.5, 28), (60.5, 26.45), AMBER, width=.85)
    arrow(ax, (86.5, 28), (86.5, 26.45), AMBER, width=.85)
    block(ax, 48, 19.8, 25, 6.65, "Wait", "until the ordinary wake")
    block(ax, 74, 19.8, 25, 6.65, "Requery same role", "once per strategy version", PALE_BLUE)
    ax.plot([99, 101, 101], [23.1, 23.1, 59.1], color=BLUE, lw=.75, ls="--")
    arrow(ax, (101, 59.1), (98, 59.1), BLUE, style="--", width=.75)

    ax.plot([0, 98], [18.3, 18.3], color=LINE, lw=.7)
    label(ax, 0, 15.8, "B   Observed in one native match", 10, weight="bold")
    label(ax, 98.5, 15.8, "MiniMax · seed 938402", 7.6, SLATE, ha="right")
    def x_at(tick):
        return 12 + 77*(tick-first)/(delivery-first)

    for y, role in ((10.7, "Strategy"), (6.6, "Logistics"), (2.8, "OpenRA")):
        label(ax, 0, y, role, 7.1, SLATE)
        ax.plot([12, 98], [y, y], lw=.6, color=LINE)
    x_r, x_a, x_d = map(x_at, (rejection, accept, delivery))
    x_v = x_at(revision)
    ax.plot([x_v, 98], [10.7, 10.7], color=INK, lw=1.55)
    ax.scatter([x_v], [10.7], marker="D", c=INK, s=15, zorder=4)
    label(ax, x_v+1.0, 12.55, f"{revision:,} · v4 directs 7 harvesters", 7.5)
    ax.plot([12, x_r], [6.6, 6.6], color=SLATE, lw=2.05, ls="--")
    label(ax, 12.6, 8.25, "v3 request in service", 7.15, SLATE)
    ax.plot([x_r, x_a], [6.6, 6.6], color=BLUE, lw=2.3)
    ax.scatter([x_r], [6.6], color=AMBER, marker="x", s=27, zorder=4)
    label(ax, x_r-.65, 4.75, "Reject + retry", 7.1, AMBER, ha="right")
    ax.scatter([x_a], [6.6], color=BLUE, s=18, zorder=4)
    label(ax, x_a+1.0, 7.82, "Accept v4 reply: target 8", 7.25, BLUE)
    ax.plot([x_a, x_a], [2.8, 6.3], ":",
            color=TEAL, lw=1)
    ax.plot([x_at(queued), x_d], [2.8, 2.8], color=TEAL, lw=2.1)
    ax.scatter([x_d], [2.8], color=TEAL, s=20, zorder=4)
    label(ax, (x_r+x_a)/2, 8.45, f"{(accept-rejection)/25:.1f} s", 7.2, BLUE, ha="center")
    label(ax, x_a+1.1, 4.45, f"{queued:,} · order queues", 7.1, TEAL)
    label(ax, x_d+1.7, 5.0, "8th harvester", 7.1, TEAL)
    for tick in (first, rejection, accept, delivery):
        label(ax, x_at(tick), .48, f"{tick:,}", 7.05, SLATE, ha="center")
    label(ax, 0, .48, "Native tick", 7.05, SLATE)
    save(fig, "team-controller", "An asynchronous team from request to delivery")


def results():
    summary = json.loads((DATA / "summary.json").read_bytes())
    counts = json.loads((DATA / "refresh-execution-results.json").read_bytes())["counts"]
    decisions = json.loads((DATA / "decision-effect-results.json").read_bytes())
    with (DATA / "pairs.csv").open(newline="", encoding="utf8") as stream:
        pairs = list(csv.DictReader(stream))
    fig, ax = canvas(6.95, 1.55, (0, 100), (0, 25))
    label(ax, 0, 23, "A   Accepted within 30 s", 9.4, weight="bold")
    label(ax, 35, 23, "B   Explicit retries only", 9.4, weight="bold")
    label(ax, 70, 23, "C   Paired match outcomes", 9.4, weight="bold")
    for boundary in (32.3, 67.3):
        ax.plot([boundary, boundary], [1, 24.25], color=LINE, lw=.65)

    for y, arm, side, color in ((15.5, "StrictWait", "Wait", SLATE),
                                 (8.3, "StrictRefresh", "Immediate", BLUE)):
        measured = summary["arm"][arm]
        data = measured["rejection_followup"]["all"]
        complete = data["complete_750_tick_windows"]
        accepted = data["accept"]["within_750_among_complete"]
        label(ax, 0, y + 2.5, f"{side} · {measured['totals']['issued']} calls", 7.2)
        label(ax, 29.8, y + 2.5, f"{accepted/complete:.1%}  ({accepted}/{complete})", 7.6, color,
              weight="bold", ha="right")
        area(ax, 0, y-.5, 29.8, 1.85, PALE)
        area(ax, 0, y-.5, 29.8*accepted/complete, 1.85, color)
    ax.plot([0, 29.8], [5.2, 5.2], color=LINE, lw=.65)
    label(ax, 0, 2.5, "Plans with orders (all reviews)", 6.9, SLATE)
    wait, refresh = (decisions["groups"][arm]["anchor_counts"]["witness"]
                     for arm in ("StrictWait", "StrictRefresh"))
    label(ax, 29.8, 2.5, f"{wait} vs {refresh}", 8, BLUE, weight="bold", ha="right")

    labels = ("Explicit retries", "Current replies accepted", "Plans changed",
              "Orders queued", "New entities observed")
    keys = ("explicit_re_requests_after_active_block", "accepted_unlocked_re_requests",
            "changed_regular_plans", "orders_with_queue_entry",
            "orders_with_queue_exit_new_actor")
    for y, name, key in zip((18, 14, 10, 6, 2), labels, keys):
        if y == 6:
            ax.plot([35, 64.8], [8.15, 8.15], color=LINE, lw=.65)
        label(ax, 35, y, name, 7.55)
        label(ax, 64.8, y, str(counts[key]), 8.25, TEAL if y <= 6 else BLUE,
              weight="bold", ha="right")

    for y, name, map_id in ((15.1, "Keep Off the Grass 2", "keep-off-the-grass-2.oramap"),
                            (6.9, "Dual Cold Front", "dual-cold-front.oramap")):
        rows = [r for r in pairs if r["map"] == map_id]
        label(ax, 70, y+3.2, name, 7.4)
        label(ax, 70, y+.85, "Wait", 6.45, SLATE)
        label(ax, 70, y-1.60, "Retry", 6.45, SLATE)
        for i, row in enumerate(rows):
            x = 76 + i*1.98
            for level, col in ((y, "wait"), (y-2.45, "refresh")):
                win = row[col] == "win"
                area(ax, x, level, 1.52, 1.64, BLUE if win else PALE, LINE)
            if row["wait"] != row["refresh"]:
                ax.add_patch(Rectangle((x-.13, y-2.66), 1.78, 4.51,
                                       fill=False, edgecolor=AMBER, lw=.8))
    area(ax, 70, .5, 1.45, 1.6, BLUE, LINE)
    label(ax, 72.15, 1.3, "Win", 6.6, SLATE)
    area(ax, 77.2, .5, 1.45, 1.6, PALE, LINE)
    label(ax, 79.35, 1.3, "Loss", 6.6, SLATE)
    ax.add_patch(Rectangle((85.2, .5), 1.45, 1.6, fill=False, edgecolor=AMBER, lw=.8))
    label(ax, 87.25, 1.3, "Discordant", 6.6, SLATE)
    save(fig, "team-unlocked-evidence", "Timely replacements, delivered orders and paired outcomes")


if __name__ == "__main__":
    plt.rcParams.update({"font.family": "DejaVu Sans", "pdf.fonttype": 42})
    controller()
    results()
