"""Vector figures built from released, reduced event data."""
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyBboxPatch
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data"
OUT=ROOT/"paper"
plt.rcParams.update({"font.family":"DejaVu Sans","font.size":8,"pdf.fonttype":42,"svg.fonttype":"none",
                     "axes.spines.right":False,"axes.spines.top":False,"axes.labelcolor":"#263842",
                     "axes.edgecolor":"#9FABB1","text.color":"#192F3C","xtick.color":"#415764","ytick.color":"#415764"})
navy="#153C57"; teal="#007C76"; gold="#AD631C"; pale="#E3EDEF"; light="#EFF5F3"

def title(ax,letter,label):
    ax.set_title(letter+"   "+label,loc="left",size=9,weight="bold",pad=8)

def save(fig,name):
    for suffix in ["pdf","png","svg"]:
        fig.savefig(OUT/f"{name}.{suffix}",dpi=210,bbox_inches="tight",pad_inches=.07,facecolor="white")
    plt.close(fig)

def mechanism():
    f=plt.figure(figsize=(7.35,3.95))
    gs=f.add_gridspec(2,3,width_ratios=[.92,1.05,1.29],height_ratios=[1.18,.9],hspace=.55,wspace=.28)
    a=f.add_subplot(gs[0,0]); title(a,"A","Crossfire")
    a.imshow(plt.imread(DATA/"crossfire-preview.png"),extent=(.5,128.5,128.5,.5),interpolation="nearest")
    a.scatter(62,33,facecolors="none",edgecolors="white",s=150,lw=1.7)
    a.annotate("base",(62,33),(83,18),color="white",weight="bold",arrowprops=dict(arrowstyle="-",color="white"))
    a.set_axis_off()
    a=f.add_subplot(gs[0,1]); title(a,"B","Public observation")
    a.set_facecolor("#F1F4ED")
    frame=json.loads((DATA/"case-frame.json").read_text())
    labels={"fact":("Yard",-.1,-.65),"powr":("Power",-.3,-.65),"proc":("Refinery",0,-.65),"harv":("Harvester",0,1.0)}
    for unit in frame["buildings"]+frame["units"]:
        x,y=unit["cell_x"],unit["cell_y"]; typ=unit["type"]; label,dx,dy=labels[typ]
        a.scatter(x,y,marker="s" if typ!="harv" else "D",c=navy if typ!="harv" else teal,s=45)
        a.text(x+dx,y+dy,label,ha="center",va="center",fontsize=6.7)
    a.set_xlim(58,68);a.set_ylim(36,30); a.set_aspect("equal",adjustable="box")
    a.set_xticks([60,62,65]);a.set_yticks([33,35]);a.set_xlabel("Map cell x",fontsize=7,labelpad=1)
    a.tick_params(labelsize=6.5,length=2)
    a=f.add_subplot(gs[0,2]); title(a,"C","Program requests a review");a.axis("off")
    a.text(0,.91,"Installed at tick 85",weight="bold",color=navy,transform=a.transAxes)
    a.text(0,.73,"The logistics program checks the\nnumber of harvesters and available cash.",fontsize=7.4,va="top",transform=a.transAxes)
    a.text(0,.45,"1 harvester   •   1 refinery\n3,300 credits",fontsize=8.7,color=teal,weight="bold",va="top",transform=a.transAxes)
    a.text(0,.08,"Tick 1,075   →   logistics wakes",weight="bold",fontsize=8.2,transform=a.transAxes)
    a=f.add_subplot(gs[1,:]); title(a,"D","World motion during the logistics request")
    motion=np.array(json.loads((DATA/"case-motion.json").read_text()))
    a.step(motion[:,0],motion[:,1],where="post",color=teal,lw=1.9)
    a.scatter(motion[:,0],motion[:,1],s=17,color=teal,zorder=3)
    a.axvspan(1075,1135,color=teal,alpha=.07)
    a.set(xlim=(1070,1140),ylim=(64.5,69.1),xticks=[1075,1090,1105,1120,1135],yticks=[65,66,67,68],ylabel="Harvester cell x",xlabel="Native engine tick   (y = 34 throughout)")
    a.text(1076,68.6,"Request dispatched",size=7.3,color=navy);a.text(1134,68.6,"Reply accepted",ha="right",size=7.3,color=navy)
    save(f,"wake-in-play")

def fullgames():
    m=pd.read_csv(DATA/"matches.csv");jobs=pd.read_csv(DATA/"calls.csv")
    f=plt.figure(figsize=(7.35,3.05));gs=f.add_gridspec(1,2,width_ratios=[1,1.27],wspace=.4)
    a=f.add_subplot(gs[0,0]); title(a,"A","All six matched starts")
    enc={"win":(teal,"W"),"loss":("#E3EAEE","L"),"missing":("white","?"),"timeout":("#F6E2C7","T")}
    order=["P","E","S"]
    for _,r in m.iterrows():
        x=order.index(r.arm);y=r.seed-95201;color,letter=enc[r.status]
        a.add_patch(Rectangle((x-.46,y-.43),.92,.86,facecolor=color,edgecolor="#A3B3BC",lw=.7,linestyle=":" if letter=="?" else "-"))
        a.text(x,y,letter,ha="center",va="center",fontweight="bold",color="white" if letter=="W" else navy,fontsize=9)
    a.set(xlim=(-.54,2.54),ylim=(5.55,-.55),xticks=range(3),xticklabels=["Periodic","Event","Program"],yticks=range(6),yticklabels=sorted(m.seed.unique()));a.tick_params(length=0)
    for s in a.spines.values():s.set_visible(False)
    a.set_xlabel("W  win     L  loss     T  time cap     ?  missing",fontsize=6.9,labelpad=8)
    a=f.add_subplot(gs[0,1]); title(a,"B","What triggered the request?")
    levels=[("initial","Opening","#BFCBD2"),("heartbeat","Heartbeat","#7D8B95"),("periodic","Timer",navy),("objective_event","Public event",gold),("model_written_script","Program",teal)]
    for i,arm in enumerate(order):
        group=jobs[jobs.arm==arm];start=0
        for key,label,color in levels:
            n=sum(group.reason==key)
            if n==0:continue
            a.barh(i,n/len(group),left=start,color=color,height=.52)
            if n/len(group)>.20:a.text(start+n/len(group)/2,i,str(n),ha="center",va="center",color="white",weight="bold")
            start+=n/len(group)
        a.text(1.025,i,f"{len(group)}",va="center",fontsize=7.5)
    a.set(yticks=range(3),yticklabels=["Periodic","Event","Program"],xlim=(0,1.13),ylim=(3.0,-.7),xticks=[0,.5,1],xticklabels=["0","50","100%"])
    a.tick_params(length=0);a.spines["left"].set_visible(False)
    a.legend([Rectangle((0,0),1,1,color=c) for _,_,c in levels],[l for _,l,_ in levels],loc="lower center",bbox_to_anchor=(.5,-.26),frameon=False,ncol=3,fontsize=6.7,columnspacing=.9,handlelength=1.1)
    save(f,"fullgame-wakes")

def join():
    t=pd.read_csv(DATA/"native-sessions.csv")
    f=plt.figure(figsize=(7.35,2.65));gs=f.add_gridspec(1,2,width_ratios=[1.1,1],wspace=.36)
    a=f.add_subplot(gs[0,0]);title(a,"A","One reply, two destinations")
    run=json.loads((ROOT/"native-pilot/96301-Join/result.json").read_text())
    events=run["trace"]
    start=next(e["game_s"] for e in events if e["kind"]=="dispatch")
    bound=next(e["game_s"] for e in events if e["kind"]=="cache_hit")
    end=run["checkpoints"][0]["first_arrival_tick"]/25
    a.barh(1,bound-start,left=start,height=.18,color=navy)
    a.text((start+bound)/2,1.23,"Interpret",ha="center",size=7,color=navy)
    a.annotate("",xy=(bound,.12),xytext=(bound,.88),arrowprops=dict(arrowstyle="->",color=navy,lw=1.2))
    a.text(bound+.09,.49,"Share label",va="center",size=6.8,color=navy)
    dests=next(o["positions"] for o in run["observations"] if o["tick"]==end*25)
    for i,role in [(1,"A"),(0,"B")]:
        a.plot([1,start if i else bound],[i,i],ls=":",color="#8F9FA5",lw=1.4)
        a.plot([bound,end],[i,i],lw=2,color=teal)
        a.scatter([1,bound,end],[i]*3,c=["#8F9FA5",teal,teal],s=[15,18,28])
        a.text(end+.07,i,"(%d, %d)"%tuple(dests[role]),va="center",fontsize=6.8)
    a.set(yticks=[0,1],yticklabels=["Role B","Role A"],ylim=(-.4,1.52),xlim=(.85,5.78),
          xlabel="Native game time (s)",xticks=[1,start,bound,end])
    a.tick_params(axis="y",length=0)
    a.spines["left"].set_visible(False)
    a=f.add_subplot(gs[0,1]);title(a,"B","Native checkpoint arrivals")
    groups=["overlap","disjoint"];arms=["Shared","Join","Serial"];colors=["#849CAB",teal,navy]
    for i,(arm,c) in enumerate(zip(arms,colors)):
        counts=[t[(t.family==g)&(t.arm==arm)].correct.sum() for g in groups]
        x=np.arange(2)+(i-1)*.24
        a.bar(x,counts,width=.205,color=c,label={"Shared":"2 workers","Join":"2 + join","Serial":"1 worker"}[arm])
        for xx,n in zip(x,counts):a.text(xx,n+.4,str(n),ha="center",size=7)
    a.set(xticks=[0,1],xticklabels=["Shared questions","Distinct questions"],ylim=(0,21),yticks=[0,6,12,18],ylabel="Arrivals (of 18)")
    a.legend(loc="upper center",bbox_to_anchor=(.5,-.13),ncol=3,frameon=False,fontsize=6.7,columnspacing=.6,handlelength=1)
    save(f,"shared-inflight")

if __name__=="__main__":
    mechanism()
    fullgames()
    if (DATA/"native-sessions.csv").exists():join()
