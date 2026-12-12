"""Actual model-selected targets and native harvester counts in the first registered game."""
import gzip,json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from analyze_live import ROOT,lines
def render():
    d=ROOT/'live-llm'/'crossfire'/'97201-Shared'
    metrics=lines(d/'economic-events.jsonl')
    logs=[x for x in metrics if x['event']=='apply' and x['role']=='logistics']
    strat=[x for x in metrics if x['event']=='apply' and x['role']=='strategy']
    seen=[];count=None
    with gzip.open(d/'legal-observations.jsonl.gz','rt',encoding='utf8') as f:
        for l in f:
            row=json.loads(l);v=row['view']['economy']['harvester_count']
            if v!=count:
                seen.append((row['tick']/1500,v));count=v
    t=row['tick']/1500
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8,'pdf.fonttype':42})
    fig,(a,b)=plt.subplots(2,1,figsize=(6.95,2.15),sharex=True,gridspec_kw={'height_ratios':[2.3,1],'hspace':.13})
    axc='#127572';orange='#a75729';purple='#726085'
    xy=lambda lst:tuple(zip(*lst))
    a.step(*xy([(0,6)]+[(r['tick']/1500,r['after']) for r in logs]+[(t,logs[-1]['after'])]),where='post',
           color=orange,lw=1.8,ls='--',label='Target set by logistics')
    a.step(*xy(seen+[(t,count)]),where='post',color=axc,lw=1.9,label='Observed in game')
    a.set_ylabel('Harvesters');a.set_yticks([0,2,4,6]);a.set_ylim(-.3,6.8)
    a.legend(loc='lower center',bbox_to_anchor=(.52,.02),ncol=2,frameon=False,fontsize=7)
    b.step(*xy([(0,100)]+[(r['tick']/1500,r['after']) for r in strat]+[(t,strat[-1]['after'])]),
        where='post',color=purple,lw=1.7)
    b.set_yticks([100,450]);b.set_ylabel('Reserve\n(credits)');b.set_ylim(0,550)
    b.set_xlabel('Game minutes on Crossfire');b.set_xlim(0,t+.4);b.set_xticks(range(0,17,2))
    for ax in (a,b):
        ax.spines[['top','right']].set_visible(False)
        ax.grid(axis='y',lw=.45,color='#dce2e3')
        ax.axvline(t,color='#444e54',lw=.85)
    a.text(t-.08,6.15,'Native win',ha='right',fontsize=7.4)
    fig.subplots_adjust(left=.11,bottom=.24,right=.97,top=.97)
    for ext in ['pdf','png']:fig.savefig(ROOT/'paper'/('crossfire-economy.'+ext),bbox_inches='tight',pad_inches=.045,dpi=240)
    plt.close(fig)
if __name__=='__main__':render()

