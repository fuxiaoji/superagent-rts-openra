"""Render a paired native trace of a superseded interpretation reused across roles."""
from pathlib import Path
import json

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"cache-scope"
DEST=ROOT/"manuscript"
DEST.mkdir(exist_ok=True)
atlas=json.loads((DATA/"attribution.json").read_bytes())
anchor=next(w for w in atlas["cross_role_witnesses"] if w["seed"]==86300 and
            w["shared_hold_tick"] is not None and w["local_hold_tick"] is None)
design=json.loads((DATA/"design.json").read_bytes())
case=next(c for c in design["cases"] if c["seed"]==anchor["seed"])
goal=case["checkpoints"][anchor["final_goal"]]
query=anchor["other_role_dispatch"][0]/25
reply=anchor["cache_tick"]/25
reuse=anchor["memo_tick"]/25
hold=anchor["shared_hold_tick"]/25
origin=next(iter(anchor["other_role_dispatch"][2]))
receiver=anchor["recipient"]

ink="#172a3b"
blue="#17647c"
teal="#136952"
amber="#ab6027"
light="#c7d3dc"
fig, (initial, later)=plt.subplots(1,2,figsize=(6.95,1.32),gridspec_kw={"width_ratios":[.34,.66]})
fig.subplots_adjust(left=.025,right=.982,top=.77,bottom=.21,wspace=.19)
for ax in (initial,later):
    ax.set_ylim(-.30,1.68)
    ax.set_yticks([])
    ax.tick_params(length=0,labelsize=7,pad=2,colors=ink)
    for spine in ax.spines.values():
        spine.set_visible(False)

initial.set_xlim(2.6,6.1)
initial.set_xticks((3,4,5,6))
initial.set_title(f"A   {origin}'s earlier consultation",loc="left",fontsize=10,fontweight="bold",color=ink)
initial.hlines(.9,2.7,5.9,color=light)
initial.plot([query,reply],[.9,.9],lw=2.1,color=blue)
initial.scatter([query],[.9],s=17,color=blue,zorder=4)
initial.scatter([reply],[.9],s=25,color=amber,marker="x",zorder=4)
initial.annotate("Query",(query,.9),xytext=(-9,9),textcoords="offset points",
                 fontsize=7.5,color=blue,ha="center")
initial.annotate("Reject stale action\nRetain typed reply",(reply,.9),xytext=(7,5),
                 textcoords="offset points",fontsize=7.5,color=ink,ha="left")
initial.text(2.65,-.22,"Game time (s)",fontsize=7.5,color=ink,ha="left")

later.set_xlim(19.6,35.6)
later.set_xticks((20,23,26,29,32,35))
later.set_title(f"B   {receiver}'s final instruction",loc="left",fontsize=10,fontweight="bold",color=ink)
for y in (.88,.18):
    later.hlines(y,20.25,goal["time"],color=light)
later.text(20.12,.88,"Shared",fontsize=7.8,color=ink,va="center",ha="right")
later.text(20.12,.18,"Local",fontsize=7.8,color=ink,va="center",ha="right")
later.axvline(goal["time"],ymin=.11,ymax=.82,color=amber,ls="--",lw=.8)
later.text(goal["time"]-.05,1.39,"Deadline",fontsize=7.5,color=amber,ha="right")
later.hlines(.88,reuse,hold,color=teal,lw=2.3)
later.scatter([reuse,hold],[.88,.88],color=teal,s=22,zorder=4)
later.annotate(f"Reuse from {origin}",(reuse,.88),xytext=(0,9),
               textcoords="offset points",fontsize=7.5,color=teal,ha="center")
later.annotate("Hold verified",(hold,.88),xytext=(6,-13),
               textcoords="offset points",fontsize=7.5,color=teal,ha="left")
later.text(25,-.02,"Cap spent before release",fontsize=7.5,color=ink,va="center",ha="left")
later.scatter([goal["time"]],[.18],s=26,color=amber,marker="x",zorder=4)
fig.savefig(DEST/"cross-role-trace.pdf",metadata={"Author":"","Title":"Native trace of shared reply reuse"})
