"""Render a traced native handoff alongside both models' timed physical outcomes."""
import csv
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "multi-model" / "model-extension"

def load(path):
    return json.loads(path.read_text(encoding="utf8"))

def main():
    cloud = BASE / "agent-handoff-minimax"
    local = BASE / "agent-handoff"
    case = next(c for c in load(cloud / "registration.json")["cases"] if c["ticket"] != c["old"])
    run = load(cloud / f"{case['seed']}-TeamAsync.json")
    fig, (ax, panel) = plt.subplots(1, 2, figsize=(7.05, 2.65), gridspec_kw={"width_ratios":[1, 1.24]})
    blue, orange = "#21617a", "#aa551f"
    for i, role in enumerate(("dispatcher", "A", "B")):
        events = [e for e in run["events"] if e["role"] == role]
        start, end = [next(e["tick"] / 25 for e in events if e["kind"] == k) for k in ("request","return")]
        ax.plot([start,end], [i,i], lw=6, color=blue, solid_capstyle="butt")
        if role == "dispatcher":
            ax.plot([end, end], [0, 2], color=blue, lw=.8, ls=":", zorder=1)
        if role != "dispatcher":
            target = run["cells"][role][case["sheets"][role][case["ticket"]]]
            arrival = next(o[0]/25 for o in run["observations"] if o[i] == target)
            ax.plot([end,arrival], [i,i], lw=1.4, color=orange)
            ax.plot(arrival, i, "o", ms=5, color=orange)
            ax.text(end, i-.23, f"{end:.1f} s", color=blue, fontsize=7.6,
                    ha="center", va="bottom")
    ax.axvline(case["deadline"], color="#777777", ls="--", lw=1)
    ax.text(case["deadline"]-.35, -.41, f"{case['deadline']} s deadline", fontsize=7.5,
            color="#515b64", ha="right", va="center")
    ax.set(yticks=[0,1,2],yticklabels=["Dispatcher","Station A","Station B"],ylim=(2.55,-.65),xlim=(-.3,15.6),
           xlabel="Native game time (seconds)", xticks=[0,5,10,15])
    ax.set_title("A   A revised ticket in flight", loc="left", weight="bold")
    trace_key = [
        Line2D([0], [0], color=blue, lw=3, label="Model in service"),
        Line2D([0], [0], color=orange, lw=1.4, marker="o", ms=3.8,
               label="Travel / arrival"),
    ]
    ax.legend(handles=trace_key, loc="upper left", bbox_to_anchor=(-.025, -.34),
              ncol=2, frameon=False, fontsize=7.8, handlelength=1.25,
              columnspacing=1.05, borderaxespad=0)
    arms=["TeamAsync","MaskedAsync","TeamSerial","MaskedSerial","PooledAsync","CentralBatch","Rule"]
    labels=["Visible, parallel","Masked, parallel","Visible, serial","Masked, serial","Pooled, 3 calls","Central, 1 call","Parser, 0 calls"]
    ticks=np.arange(len(arms))
    for src,offset,name,col,marker in [(cloud,-.18,"MiniMax",orange,"o"),(local,.18,"Qwen2.5",blue,"s")]:
        d=load(src/"summary.json")
        stations = 2*d["seeds"]
        ratios = [100*d["totals"][arm]["arrived"]/stations for arm in arms]
        panel.plot(ratios, ticks+offset, ls="none", marker=marker, ms=4.8,
                   color=col, label=f"{name} ({stations})")
    panel.set(yticks=ticks,yticklabels=labels,ylim=(6.6,-.6),xlim=(0,104),xlabel="On-time station arrivals (%)",xticks=[0,25,50,75,100])
    panel.legend(loc="upper left", bbox_to_anchor=(-.015,-.34), ncol=2,
                 frameon=False, fontsize=8, borderaxespad=0)
    panel.set_title("B   Physical outcomes by policy",loc="left",weight="bold")
    for a in (ax,panel):
        a.spines[["top","right","left"]].set_visible(False)
        a.tick_params(axis="y",length=0,labelsize=8)
        a.tick_params(axis="x",labelsize=8)
        a.set_axisbelow(True)
        a.title.set_fontsize(9);a.xaxis.label.set_fontsize(8)
    panel.xaxis.grid(True, lw=.4, color="#dddddd")
    fig.subplots_adjust(left=.105,right=.985,bottom=.33,top=.87,wspace=.72)
    fig.savefig(ROOT/"paper"/"team-handoff.pdf",bbox_inches="tight",pad_inches=.055,
                metadata={"Author": ""})
    plt.close(fig)

def original_team():
    games=load(BASE/"multiagent-audit"/"recipient-views.json")
    selected=None
    for game in games:
        rows=game["rows"]
        for row in rows:
            if row["role"]=="strategy" or not row["accepted"] or not row["version"]:continue
            changes=[u for u in rows if u["role"]=="strategy" and u["accepted"] and row["tick"]<u["completed"]<row["completed"]]
            if changes:
                u=max(changes,key=lambda z:z["completed"])
                if row["current"]!=u["strategy_update"]["objective"]:
                    selected=(rows,row,u);break
        if selected:break
    rows,row,u=selected
    lives=[x for x in rows if x.get("completed") and x["tick"]<=row["completed"] and x["completed"]>=u["tick"]]
    fig,ax=plt.subplots(figsize=(6.5,1.85))
    roles=["strategy","logistics","tactics"];colors=["#21617a","#aa551f","#507743"]
    t0=u["tick"];flip=(u["completed"]-t0)/25
    for x in lives:
        y=roles.index(x["role"]); start=(x["tick"]-t0)/25;end=(x["completed"]-t0)/25
        ax.barh(y,end-start,left=start,height=.26,color=colors[y])
        ax.scatter(end,y,s=32,facecolor="white",edgecolor=colors[y],linewidth=1.7,zorder=3)
        ax.text(end+.19,y,"accepted",va="center",fontsize=8,color=colors[y])
    ax.axvline(flip,color="#414141",lw=1.1,ls="--")
    ax.text(flip+.09,-.48,"New strategy: "+u["strategy_update"]["objective"],fontsize=8,va="center")
    ax.text(.00,-.48,"Objective: "+row["current"],fontsize=8,va="center")
    ax.set(yticks=range(3),yticklabels=["Strategy  #43","Logistics  #44","Tactics  #45"],ylim=(2.5,-.85),xlim=(-.16,8.6),xlabel="Native seconds since tick 15,570")
    ax.set_xticks([0,1,2,3,4,5,6,7,8])
    ax.tick_params(axis="both",labelsize=8);ax.tick_params(axis="y",length=0)
    ax.spines[["left","right","top"]].set_visible(False)
    ax.xaxis.grid(True,lw=.35,color="#ddd");ax.set_axisbelow(True);ax.xaxis.label.set_fontsize(8)
    fig.tight_layout(pad=.35);fig.savefig(ROOT/"paper"/"team-native-trace.pdf",bbox_inches="tight",pad_inches=.04);plt.close(fig)

def commissioning():
    folder=BASE/"strategy-revision"/"minimax-recovery"
    with (folder/"branches.csv").open(encoding="utf8") as f:rows=list(csv.DictReader(f))
    arms=["NewNew","NewOld","OldNew","OldOld","Direct"]
    keys=sorted({(r["new_priority"],int(r["seed"])) for r in rows})
    fig,ax=plt.subplots(figsize=(6.7,1.85))
    for row in rows:
        x=keys.index((row["new_priority"],int(row["seed"])))
        y=arms.index(row["arm"])
        if row["delivered"]=="1":label,bg,fg="C","#17675b","white"
        elif row["stock_tick"]:label,bg,fg="O","#e7b48b","#302117"
        else:label,bg,fg="—","#e8eaeb","#3c4346"
        ax.add_patch(plt.Rectangle((x-.49,y-.47),.98,.94,color=bg,lw=0))
        ax.text(x,y,label,ha="center",va="center",size=8,color=fg,weight="bold")
    ax.set(xlim=(-.5,7.5),ylim=(4.52,-.62),yticks=range(5),
        yticklabels=["Current / current","Current / stale","Stale / current","Stale / stale","Direct contract"],
        xticks=range(8),xticklabels=[str(seed) for _,seed in keys])
    ax.text(1.5,-.9,"Revised goal: power",ha="center",va="bottom",size=8)
    ax.text(5.5,-.9,"Revised goal: refinery",ha="center",va="bottom",size=8)
    ax.text(-.6,-.9,"Finance / works",ha="right",va="bottom",size=8,weight="bold")
    ax.axvline(3.5, color="white", linewidth=3)
    for x, value in enumerate(("C  Matches revised goal", "O  Other building", "—  No new building")):
        ax.text(x*.37, -.34, value, transform=ax.transAxes,
                fontsize=7.5, ha="left", va="center")
    ax.tick_params(length=0,labelsize=8);ax.spines[:].set_visible(False)
    fig.subplots_adjust(left=.25,right=.988,top=.77,bottom=.19)
    fig.savefig(ROOT/"paper"/"team-commissioning.pdf",bbox_inches="tight",pad_inches=.055,
                metadata={"Author": ""})
    plt.close(fig)

if __name__=="__main__":
    main()
    original_team()
    commissioning()
