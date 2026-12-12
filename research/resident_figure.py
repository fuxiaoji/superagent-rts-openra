"""Draw native travel while a reply is pending and the measured resource bounds."""
import argparse
import csv
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from resident_slot import OUT as FIRST, prepared
from resident_controls import OUT
from shared_slot import holds,read


def draw(qa=None):
    summary=read(OUT/"summary.json")
    rows=list(csv.DictReader((OUT/"decisions.csv").open()))
    cases={c["seed"]:c for c in prepared()}
    # Use the lowest registered seed and first board showing a consequential redirection.
    for row in rows:
        c=cases[int(row["seed"])]
        found=False
        for g in ("shared","single"):
            info=c["groups"][g]
            if info["expected"]==c["old"]:continue
            move=read(FIRST/f"{c['seed']}-{g}.json")
            park=read(OUT/f"{c['seed']}-{g}-park.json")
            for role in info["roles"]:
                board=role["board"]
                if (board in holds(c,g,move["observations"],move["cells"]))!=(board in holds(c,g,park["observations"],park["cells"])):
                    found=True;break
            if found:break
        if found:break
    if not found:raise ValueError("No illustrative discordant redirection")
    plt.rcParams.update({"font.family":"sans-serif","font.sans-serif":["Arial","Helvetica","DejaVu Sans"],
                         "font.size":8,"pdf.fonttype":42,"ps.fonttype":42,"svg.fonttype":"none",
                         "axes.spines.right":False,"axes.spines.top":False})
    fig,(left,right)=plt.subplots(1,2,figsize=(7.05,2.5))
    fig.subplots_adjust(left=.085,right=.965,bottom=.23,top=.84,wspace=.73)
    col=1 if board=="A" else 2
    target=move["cells"][board][info["expected"]]
    for trace,color,style in [(move,"#217776","-"),(park,"#a34526","--")]:
        samples=[r for r in trace["observations"] if r[0]<=role["deadline"]*25]
        left.step([r[0]/25 for r in samples],[math.dist(r[col],target) for r in samples],where="post",
                  color=color,linestyle=style,linewidth=1.8)
    left.axvline(info["delay"],color=".35",linewidth=1,linestyle=":")
    left.set(xlim=(0,role["deadline"]),ylim=(-.25,8),xlabel="Game time (s)",ylabel="Distance to goal (cells)")
    left.set_title("A courier changes destination",loc="left",fontsize=9,pad=8)
    left.legend(handles=[Line2D([],[],color="#217776",label="Continue"),
                         Line2D([],[],color="#a34526",ls="--",label="Park"),
                         Line2D([],[],color=".35",ls=":",label="Reply")],
                frameon=False,ncol=3,loc="upper left",bbox_to_anchor=(-.03,1.01),fontsize=6.6,
                handlelength=1.3,columnspacing=.65)
    totals=summary["totals"]
    names=["No call","One, forecast","One, hindsight","Both, observed delay","Both, instant"]
    nums=[totals["no_call"],totals["actual"],totals["oracle_one"],summary["both"]["moving"],summary["both"]["instant"]]
    for y,(name,num) in enumerate(zip(names,nums)):
        right.hlines(y,80,num,color="#b3bec1",linewidth=1.1)
        right.plot(num,y,"o",color="#34556b",markersize=4.5)
        right.annotate(str(num),(num,y),xytext=(4,0),textcoords="offset points",va="center",fontsize=7)
    right.set_yticks(range(len(names)),names,fontsize=7)
    right.set(xlim=(80,207),ylim=(4.6,-.6),xlabel="Timely holds (192 possible)",xticks=(80,120,160,192))
    right.set_title("What another dispatch can recover",loc="left",fontsize=9,pad=8)
    for ax in (left,right):ax.tick_params(length=3,pad=2)
    fig.canvas.draw()
    if qa:
        from audit_panel_alignment import require_matplotlib_panel_alignment
        require_matplotlib_panel_alignment(fig,json_out=qa)
    dest=FIRST.parents[2]/"paper"/"resident-headroom.pdf"
    fig.savefig(dest)
    fig.savefig(dest.with_suffix(".svg"))
    fig.savefig(dest.with_suffix(".png"),dpi=350)
    print(c["seed"],g,board,role["deadline"],role["dwell"],info["delay"],dest.name)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--qa",type=Path);draw(p.parse_args().qa)
