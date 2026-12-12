"""Native win matrix and dispatch timing for every preregistered seed."""
import csv
from collections import defaultdict
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Patch
from wake_full_study import OUT,ROOT,ARMS

def read_csv(p):
    with p.open(encoding='utf8') as f:return list(csv.DictReader(f))

def draw():
    rows=read_csv(OUT/'matches.csv')
    calls=read_csv(OUT/'calls.csv')
    seeds=sorted({int(r['seed']) for r in rows})
    outcomes={(int(r['seed']),r['arm']):r['outcome'] for r in rows}
    labels=['Fixed period','Public event','Model wake']
    palettes=['#446a96','#af713d','#168378']
    fills={'win':'#1b8377','loss':'#e8e7e3','time_cap':'#e9cc90','interrupted':'#bcadc8'}
    marks={'win':'W','loss':'','time_cap':'T','interrupted':'?'}
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8,'pdf.fonttype':42})
    fig,(a,b)=plt.subplots(2,1,figsize=(7.05,3.42),gridspec_kw={'height_ratios':[.87,1.5]},layout='constrained')
    for i,arm in enumerate(ARMS):
        for j,seed in enumerate(seeds):
            z=outcomes[seed,arm]
            a.add_patch(Rectangle((j-.44,i-.4),.88,.8,linewidth=0,facecolor=fills[z]))
            a.text(j,i,marks[z],ha='center',va='center',fontsize=6.5,color='white' if z=='win' else '#41434a')
    a.set(yticks=list(range(3)),yticklabels=labels,xticks=list(range(len(seeds))),
          xticklabels=[str(s)[-3:] for s in seeds],ylim=(2.55,-.55),xlim=(-.55,len(seeds)-.45))
    a.tick_params(length=0,pad=1.5,labelsize=7)
    a.set_title('a   Match outcomes on the same 24 starts',loc='left',weight='bold',fontsize=9)
    a.legend(handles=[Patch(color=fills[k],label=v) for k,v in [('win','Win'),('loss','Loss'),('time_cap','Cap'),('interrupted','Interrupted')] if k in outcomes.values()],
             loc='lower right',bbox_to_anchor=(1,1),ncol=4,frameon=False,fontsize=7,handlelength=.85)
    for spine in a.spines.values():spine.set_visible(False)
    times=defaultdict(list)
    for c in calls:times[int(c['seed']),c['arm']].append(float(c['tick'])/1500)
    # Every scheduled game stays in the denominator after it ends or uses all credits.
    grid=np.arange(0,50.01,.25)
    for label,color,arm in zip(labels,palettes,ARMS):
        counts=np.array([np.searchsorted(sorted(times[s,arm]),grid,side='right') for s in seeds])
        b.plot(grid,counts.mean(axis=0),color=color,label=label,lw=1.9)
    b.axhline(60,color='#929399',ls=':',lw=1)
    b.set(xlim=(0,50),ylim=(0,64),xlabel='Game minutes',ylabel='Mean cumulative calls')
    b.set_title('b   When each policy used its 60 calls',loc='left',weight='bold',fontsize=9)
    b.legend(loc='lower right',ncol=3,frameon=False,fontsize=7.5)
    b.spines[['top','right']].set_visible(False);b.grid(axis='y',alpha=.16)
    for ext in ('pdf','png'):fig.savefig(ROOT/'paper'/('wake-full-24.'+ext),bbox_inches='tight',dpi=230)
    plt.close(fig)
    wins=[r for r in rows if r['arm']=='program' and r['outcome']=='win' and int(r['accepted_linked_wakes'])]
    if wins:
        case_figure(rows,calls,min(int(r['seed']) for r in wins))

def case_figure(rows,calls,seed):
    fig,axes=plt.subplots(3,1,figsize=(7.1,3.25),layout='constrained',sharex=True)
    fig.suptitle(f'Seed {seed}    |    Role dispatches during live play',fontsize=10,weight='bold')
    roles=['strategy','logistics','tactics']
    labels=dict(periodic='Fixed period',event='Public event',program='Model wake')
    for ax,arm in zip(axes,ARMS):
        match=next(r for r in rows if int(r['seed'])==seed and r['arm']==arm)
        end=float(match['tick'])/1500
        for y,role in enumerate(roles):
            ax.hlines(y,0,end,color='#cdd3d7',lw=1)
            jobs=[c for c in calls if int(c['seed'])==seed and c['arm']==arm and c['role']==role]
            other=[int(c['tick'])/1500 for c in jobs if not c['source_link']]
            linked=[int(c['tick'])/1500 for c in jobs if c['source_link']]
            ax.scatter(other,[y]*len(other),marker='|',color='#496380',s=22,linewidths=1.2)
            ax.scatter(linked,[y]*len(linked),marker='o',color='#148275',s=15,edgecolors='white',linewidths=.4,zorder=4)
        ax.axvline(end,color='#59616a',lw=.85,ls=':')
        ax.set(yticks=range(3),yticklabels=['Strategy','Logistics','Tactics'],ylim=(2.5,-.6))
        ax.set_title(f"{labels[arm]}   |   {match['outcome'].capitalize()} at {end:.1f} min",loc='left',fontsize=8.5,weight='bold')
        ax.spines[['top','right','left']].set_visible(False)
        ax.tick_params(axis='y',length=0,labelsize=7)
    axes[-1].set_xlabel('Native game minutes')
    fig.savefig(ROOT/'paper'/'wake-full-case.pdf',bbox_inches='tight')
    plt.close(fig)

if __name__=='__main__':draw()


