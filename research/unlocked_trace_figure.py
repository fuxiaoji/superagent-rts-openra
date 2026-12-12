"""Draw the version-to-production trace from its archived native observations."""
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / "multi-model/model-extension/minimax-unlocked-gate"


def draw():
    scored = json.loads((STUDY / "refresh-execution-results.json").read_text(encoding="utf8"))
    with gzip.open(STUDY / "refresh-execution-observations.json.gz", "rt", encoding="utf8") as stream:
        observed = json.load(stream)
    trace = next(r for r in scored["traces"] if r["seed"] == 938402 and r["item"] == "harv")
    raw = next(r for r in observed["records"] if r["seed"] == trace["seed"] and r["request"] == trace["revised_request"])
    assert trace["redispatch_tick"] == trace["rejection_tick"]
    assert trace["refinery_ids_constant_over_observations"]
    def seconds(tick):
        return (tick-trace["rejection_tick"])/25
    first = next(e["observation_tick"] for e in raw["events"] if e["kind"] == "model_request" and e["request_id"] == trace["blocked_request"])
    strategy = raw["accepted_strategy_events"][-1]
    assert "7 harvesters" in strategy["logistics_directive"] and trace["old_effective"] == 7 and trace["new_effective"] == 8
    qt, qp = [], []
    for view in raw["observations"]:
        job = next((q for q in view["queue"] if q["item"] == "harv"), None)
        if job:
            qt.append(seconds(view["tick"]))
            qp.append(job["progress"])
    end = seconds(trace["queue_disappeared"])
    accepted = seconds(trace["accepted_tick"])
    revised = seconds(strategy["tick"])
    assert max(qp) == 1 and qt[-1] < end
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":9,
                         "pdf.fonttype":42,"ps.fonttype":42,"axes.unicode_minus":True})
    fig, ax = plt.subplots(figsize=(7.05,2.45))
    fig.subplots_adjust(left=.15,right=.97,top=.95,bottom=.23)
    ax.set(xlim=(-44,57),ylim=(-.37,3.17),xticks=[-40,-20,0,20,40],
           yticks=[2.47,1.48,.25],yticklabels=["Strategy","Logistics","Native queue"],
           xlabel="Game seconds relative to rejection of the stale logistics reply")
    for side in ("left","top","right"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#808589")
    ax.tick_params(axis="y",length=0,pad=6)
    ax.tick_params(axis="x",length=3,color="#808589")
    ax.vlines(0,-.14,2.22,colors="#a3aaae",linewidth=.9,linestyles=":",zorder=0)
    ax.plot([revised,accepted],[2.47,2.47],color="#70436b",lw=2)
    ax.plot(revised,2.47,marker="D",ms=5,color="#70436b")
    ax.text(revised,2.72,"Strategy v4: maintain 7 harvesters",ha="left",va="center")
    old=seconds(first)
    ax.plot([old,0],[1.48,1.48],lw=2.4,color="#76828b",ls="--",dash_capstyle="butt")
    ax.plot([0,accepted],[1.48,1.48],lw=3,color="#1c5882",solid_capstyle="butt")
    ax.plot(0,1.48,marker="x",ms=6,mew=1.6,color="#26323c")
    ax.plot(accepted,1.48,marker="o",ms=5,color="#1c5882")
    ax.text((old+0)/2,1.79,"v3 request in service",ha="center",va="center")
    ax.text(accepted/2,1.11,"v4 retry",ha="center",va="center",color="#1c5882")
    ax.text(accepted+1.3,1.69,"Accepted target: 8",ha="left",va="center")
    ax.plot([accepted,accepted],[.13,1.42],ls=":",lw=.9,color="#67777b")
    base=-.03
    top=[base+.61*p for p in qp]
    ax.fill_between(qt,base,top,step="post",color="#c3ded3")
    ax.step(qt,top,where="post",color="#237051",lw=1.5)
    ax.plot(accepted,base,marker="|",ms=7,color="#237051")
    ax.plot(end,base+.61,marker="o",ms=5,color="#237051")
    ax.text((qt[0]+qt[-1])/2,base-.17,"Training",ha="center",va="center",fontsize=8)
    ax.text(end+1.0,.55,"8th harvester\nappears",ha="left",va="center",fontsize=8)
    fig.savefig(ROOT / "paper/unlocked-harvester-trace.pdf",metadata={"Author":"","Title":"From version rejection to a delivered harvester"})
    plt.close(fig)


if __name__ == "__main__":
    draw()
