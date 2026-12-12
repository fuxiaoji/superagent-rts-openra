"""Reconstruct the first mixed-trigger, three-role intersection by seed/time."""
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np
from figures import DATA, title, save, teal, navy, gold

jobs=pd.read_csv(DATA/"calls.csv")
jobs=jobs[(jobs.arm=="S") & (jobs.reason!="initial") & jobs.finish.notna()].sort_values(["case","start","request"])
for _,r in jobs.iterrows():
    group=jobs[(jobs.case==r["case"]) & (jobs.start<=r.start) & (jobs.finish>r.start)]
    if len(set(group.role))==3 and "model_written_script" in set(group.reason):
        break
else:
    raise ValueError("no eligible interval")
assert group.case.iloc[0]=="95201-S"
f=plt.figure(figsize=(7.35,2.35));gs=f.add_gridspec(1,2,width_ratios=[1,1.03],wspace=.39)
a=f.add_subplot(gs[0,0]);title(a,"A","Three roles in flight")
a.axvspan(group.start.max(),group.finish.min(),color="#DEEEE9",zorder=0)
for i,role in enumerate(["Strategy","Tactics","Logistics"]):
    r=group[group.role==role.lower()].iloc[0]
    c=teal if r.reason=="model_written_script" else navy
    a.barh(i,r.finish-r.start,left=r.start,height=.42,color=c)
    a.text((r.start+r.finish)/2,i,"Program" if c==teal else "Heartbeat",color="white",ha="center",va="center",fontsize=6.5)
a.set(xlim=(360,368),ylim=(2.6,-.65),xticks=[360,362,364,366,368],yticks=[0,1,2],yticklabels=["Strategy","Tactics","Logistics"],xlabel="Observed wall time (s)")
a.tick_params(axis="y",length=0);a.spines["left"].set_visible(False)
a=f.add_subplot(gs[0,1]);title(a,"B","Queueing on fixed job traces")
p=pd.read_csv(DATA/"capacity-replay.csv")
pivot=p.pivot(index="case",columns="workers",values="queue_seconds")
for name,row in pivot.iterrows():
    arm=name[-1];color={"E":gold,"P":navy,"S":teal}[arm]
    a.plot([1,2,3],row[[1,2,3]],lw=.75,alpha=.68,color=color)
    a.scatter([1,2,3],row[[1,2,3]],s=8,color=color)
a.set(xticks=[1,2,3],xlabel="Available worker slots",ylabel="Total queue wait per match (s)",ylim=(-8,None),xlim=(.8,3.2))
for arm,c,txt in [("P",navy,"Periodic"),("E",gold,"Event"),("S",teal,"Program")]:
    a.plot([],[],color=c,lw=1.6,label=txt)
a.legend(loc="upper right",frameon=False,fontsize=6.4,handlelength=1)
save(f,"workers-in-play")
