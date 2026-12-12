"""Plot the first registered tight start and the matched intervention effects."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"multi-model/model-extension/factor-confirmation"
def read(path):
    return json.loads(path.read_text(encoding="utf8"))

def main():
    seed=read(DATA/"registration.json")["seeds"][0]
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":8,"pdf.fonttype":42})
    fig,(timeline,effect)=plt.subplots(1,2,figsize=(7.1,2.05),width_ratios=[1.04,1],layout="constrained")
    teal="#127668";red="#A44E35";neutral="#667886"
    for i,(policy,label) in enumerate([("EDF","Earliest deadline"),("Coverage","Reachable goal")]):
        trial=read(DATA/f"{seed}-glm-5.3-flash-{policy}-8s/result.json")
        send=next(t for t in trial["trace"] if t["kind"]=="dispatch")
        ret=next(t for t in trial["trace"] if t["kind"]=="return")
        target=next(t for t in trial["checkpoints"] if t["role"]==send["role"])
        due=target["time"];y=1-i
        timeline.hlines(y,0,20,color="#D5DCD9",lw=1)
        timeline.plot([send["game_s"],ret["game_s"]],[y,y],lw=7,c=neutral,solid_capstyle="butt")
        timeline.vlines(due,y-.11,y+.15,color=red,linestyle="--",lw=1.5)
        timeline.text(due,y-.23,f'due {due}s',ha="center",fontsize=7,color=red)
        if target["first_arrival_tick"] is None:
            timeline.scatter(ret["game_s"],y,s=26,marker="x",color=red,zorder=4)
            timeline.text(ret["game_s"]+.6,y-.07,"reply too late",color=red,fontsize=7)
        else:
            t=target["first_arrival_tick"]/25
            timeline.plot([ret["game_s"],t],[y,y],lw=7,color=teal,solid_capstyle="butt")
            timeline.scatter(t,y,s=25,marker="o",color=teal,zorder=4)
            timeline.text(t,y-.22,f'arrival {t:.1f}s',ha="center",color=teal,fontsize=7)
        timeline.text(.5,y+.22,f'{label}  /  role {send["role"]}',fontsize=7,weight="bold")
    timeline.set(xlim=(-.5,20),ylim=(-.43,1.48),yticks=[],xticks=[0,5,10,15,20],xlabel='Game seconds from mission start')
    timeline.set_title("a   One call, two deadlines",loc="left",weight="bold",fontsize=9)
    rows=list(csv.DictReader((DATA/"effects.csv").open(encoding="utf8")))
    for i,(k,label) in enumerate([("selection","Role choice"),("faster","Faster reply"),("correct_answer","Correct label")]):
        for fam,shift,color,marker in [("tight",.12,teal,"o"),("generous",-.12,red,"s")]:
            row=next(r for r in rows if r["family"]==fam and r["intervention"]==k)
            y=2-i+shift;val=float(row["effect_pp"])
            effect.hlines(y,0,val,color=color,lw=1.6,alpha=.8)
            effect.scatter(val,y,color=color,s=22,marker=marker,zorder=3)
            effect.text(val+2,y,f'{val:.1f}',va="center",color=color,fontsize=7)
    effect.set(xlim=(-2,78),ylim=(-.52,2.63),yticks=[2,1,0],yticklabels=["Role choice","Faster reply","Correct label"],xticks=[0,20,40,60],xlabel="Increase in on-time arrival (percentage points)")
    effect.text(.00,.99,"●  Tight (16 seeds)",transform=effect.transAxes,va="top",fontsize=7,color=teal)
    effect.text(.50,.99,"■  Generous (8)",transform=effect.transAxes,va="top",fontsize=7,color=red)
    effect.set_title("b   Which intervention helps?",loc="left",weight="bold",fontsize=9)
    for ax in (timeline,effect):
        ax.spines[["right","left","top"]].set_visible(False)
        ax.spines["bottom"].set_color("#9AA6A1");ax.tick_params(axis="y",length=0)
    fig.savefig(ROOT/"paper/deadline-crossover.pdf",bbox_inches="tight");plt.close(fig)
if __name__=="__main__":main()

