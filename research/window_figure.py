"""Draw a recorded construction pair and the matched dispatch-delay intervention."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from queue_window import FIELD, OUT, read


def draw():
    rows=list(csv.DictReader((FIELD.parent/"commit-window"/"decisions.csv").open()))
    # First pair with equal first-producer ticks, avoiding an artificial time shift.
    seed=next(r["seed"] for r in rows[::2] if len({x["first"] for x in rows if x["seed"]==r["seed"]})==1)
    pair=[r for r in rows if r["seed"]==seed]
    stats=read(OUT/"summary.json")
    plt.rcParams.update({"font.family":"Arial","font.size":8,"pdf.fonttype":42,"axes.spines.right":False,"axes.spines.top":False})
    fig,(a,b)=plt.subplots(1,2,figsize=(7.05,2.37),gridspec_kw={"width_ratios":[1.36,1]})
    fig.subplots_adjust(left=.09,right=.98,bottom=.3,top=.81,wspace=.63)
    teal="#00766d";red="#b3472f";blue="#29486a"
    a.set_title("A   Advice and the native production queue",loc="left",fontsize=8.6,fontweight="bold")
    for y,r in zip((1,0),pair):
        release=int(r["first"]);apply=int(r["apply"])
        a.plot([0,50],[y,y],color="#bfc6c9",lw=.8)
        start=(int(r["offer"])-release)/25;finish=(apply-release)/25
        a.plot([start,finish],[y,y],lw=3,color=teal,solid_capstyle="butt")
        a.scatter([finish],[y],color=teal,s=23,marker="o",zorder=3)
        if r["second_queue"]:
            a.scatter([(int(r["second_queue"])-release)/25],[y],color=red,s=25,marker="^",zorder=3)
            a.scatter([(int(r["second_placed"])-release)/25],[y],color=blue,s=22,marker="s",zorder=3)
    a.set(xlim=(-1,51),ylim=(-.5,1.47),yticks=[0,1],yticklabels=["Periodic","On event"],xlabel="Seconds since first refinery became visible")
    a.spines["left"].set_visible(False);a.tick_params(axis="y",length=0)
    fig.legend(handles=[Line2D([],[],color=teal,lw=3,marker="o",markersize=4,label="Service to application"),
        Line2D([],[],color=red,ls="None",marker="^",markersize=5,label="Queued"),
        Line2D([],[],color=blue,ls="None",marker="s",markersize=4,label="Placed")],
        loc="lower left",bbox_to_anchor=(.065,.002),frameon=False,ncol=3,fontsize=6.5,columnspacing=.75,handlelength=1.2)
    b.set_title("B   When can review wait?",loc="left",fontsize=8.6,fontweight="bold")
    for duration,color,marker in [(445,teal,"o"),(325,blue,"s"),(210,red,"^")]:
        vals=stats["by_duration"][str(duration)]
        b.plot([0,60,120],vals,color=color,lw=1.4,marker=marker,ms=4)
        b.text(125,vals[-1],str(duration)+" ticks",ha="left",va="center",color=color,fontsize=7)
    b.set(xlim=(-5,173),ylim=(-.35,6.55),xlabel="Offer delay (ticks)",ylabel="Investments prevented (of 6)",xticks=[0,60,120],yticks=[0,2,4,6])
    b.grid(axis="y",alpha=.19)
    root=Path(__file__).resolve().parents[1]/"paper"
    fig.savefig(root/"commitment-window.pdf",metadata={"Title":"Commitment timing in the native production queue","Author":""})
    plt.close(fig)


if __name__=="__main__":draw()
