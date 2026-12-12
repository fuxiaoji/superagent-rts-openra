"""Plot one native economic/military indicator over every complete Crossfire comparison."""
from pathlib import Path
import csv
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from score_multimodel import read,stream,save_csv

ROOT=Path(__file__).resolve().parents[1]
COLORS={'resident':'#444b57','deepseek-flash':'#2c67a3','glm-5.3-flash':'#108271','minimax-m3.1-flash':'#bd6734'}
LABELS={'resident':'Resident','deepseek-flash':'DeepSeek','glm-5.3-flash':'GLM','minimax-m3.1-flash':'MiniMax'}
def trajectories(root):
    rows=[]
    for name,folder in [('initial',root),('adjusted',root/'high-budget')]:
        with (folder/'full-matches.csv').open(encoding='utf8') as f:matches=list(csv.DictReader(f))
        for match in matches:
            case=folder/'paired'/(match['seed']+'-'+match['model'])
            def sampled(e):
                return dict(series=name,seed=match['seed'],model=match['model'],tick=e['tick'],
                            standing_buildings=sum(e['buildings'].values()),army_value=e['military_outcome']['army_value'],
                            outcome=match['outcome'],terminal_tick=match['tick'])
            last_bin=-1
            previous=None
            for event in stream(case,'events.jsonl'):
                if event['kind']!='control_state':continue
                previous=sampled(event)
                bucket=event['tick']//750
                if bucket!=last_bin:
                    rows.append(previous);last_bin=bucket
            if previous and rows[-1]!=previous:rows.append(previous)
    save_csv(root/'native-trajectories.csv',rows)
    return rows
def plot(root,dest):
    rows=trajectories(root)
    seeds=sorted({r['seed'] for r in rows})
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8.5,'pdf.fonttype':42})
    fig,axes=plt.subplots(3,2,figsize=(7.05,5.05),sharex=True,sharey=True,layout='constrained')
    for a,seed in enumerate(seeds):
        for b,series in enumerate(('initial','adjusted')):
            ax=axes[a,b]
            for model,color in COLORS.items():
                g=[r for r in rows if r['model']==model and r['seed']==seed and r['series']==series]
                if not g:continue
                x=[r['tick']/1500 for r in g];y=[r['standing_buildings'] for r in g]
                ax.step(x,y,where='post',lw=1.25,color=color,alpha=.95,label=LABELS[model])
                ax.plot(x[-1],y[-1],{'win':'o','loss':'x','time_cap':'s','interrupted':'+'}[g[-1]['outcome']],
                        color=color,ms=4.4)
            ax.spines[['top','right']].set_visible(False)
            ax.grid(axis='y',alpha=.16)
            if b==0:ax.set_ylabel(f"{seed}\nStructures")
            if a==2:ax.set_xlabel('Game minutes')
            if a==0:ax.set_title(['Original generation settings','8k output, low effort'][b],fontsize=10,weight='bold')
    handles,labels=axes[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,loc='outside upper center',ncol=4,frameon=False)
    fig.savefig(dest/'multimodel-trajectories.pdf',bbox_inches='tight')
    plt.close(fig)
if __name__=='__main__':plot(ROOT/'multi-model',ROOT/'paper')

