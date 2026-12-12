"""Every paired full game and the application-level outcome of every dispatch."""
from pathlib import Path
import csv
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle,Patch
ROOT=Path(__file__).resolve().parents[1]
def load(path):
    with path.open(encoding='utf8') as f:return list(csv.DictReader(f))
def draw(root,dest):
    studies=[root,root/'high-budget']
    rows=[load(s/'full-matches.csv') for s in studies];jobs=[load(s/'full-calls.csv') for s in studies]
    seeds=sorted({int(r['seed']) for r in rows[0]})
    settings=[(0,'resident','Resident only'),(0,'deepseek-flash','DeepSeek Flash · 2k'),
        (0,'glm-5.3-flash','GLM Flash · 2k'),(1,'glm-5.3-flash','GLM Flash · 8k / low'),
        (0,'minimax-m3.1-flash','MiniMax Flash · 2k'),(1,'minimax-m3.1-flash','MiniMax Flash · 8k / low')]
    colors={'win':'#117e79','loss':'#ead9d4','time_cap':'#e8dfb8','interrupted':'#d4d6da'}
    marks={'win':'W','loss':'L','time_cap':'T','interrupted':'?'}
    table={(i,int(r['seed']),r['model']):r for i,study in enumerate(rows) for r in study}
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8,'pdf.fonttype':42})
    fig,(a,b)=plt.subplots(1,2,figsize=(7.12,2.72),sharey=True,gridspec_kw={'width_ratios':[.86,1.4]},layout='constrained')
    shades=['#187e78','#89bcb0','#c9cfd2','#bd835c']
    for row,(i,m,_) in enumerate(settings):
        for col,s in enumerate(seeds):
            result=table[i,s,m]
            o=result['outcome']
            minutes=float(result['tick'])/1500 if result['tick'] else None
            label=f"{marks[o]} {minutes:.1f}" if minutes is not None else marks[o]
            a.add_patch(Rectangle((col-.465,row-.37),.93,.74,facecolor=colors[o],edgecolor='none'))
            a.text(col,row,label,fontsize=7,color='white' if o=='win' else '#22313b',ha='center',va='center',weight='bold')
        selected=[c for c in jobs[i] if c['model']==m]
        groups=[0,0,0,0]
        for c in selected:
            k=0 if int(c['installed']) else 1 if int(c['accepted']) else 3 if c['finish_reason']=='length' else 2
            groups[k]+=1
        start=0
        for val,color in zip(groups,shades):
            b.barh(row,val,left=start,height=.64,color=color,linewidth=0);start+=val
        b.text(start+2,row,str(start),va='center',fontsize=7)
    a.set(yticks=range(len(settings)),yticklabels=[s[2] for s in settings],xticks=range(len(seeds)),
          xticklabels=[str(s) for s in seeds],xlim=(-.55,len(seeds)-.45),ylim=(len(settings)-.5,-.5))
    a.tick_params(axis='both',length=0,pad=3,labelsize=7.5);a.set_xlabel('Matched seed (minutes in cells)')
    b.set_xlim(0,1.14*max(sum(c['model']==m for c in jobs[i]) for i,m,_ in settings))
    b.tick_params(axis='y',length=0);b.set_xlabel('Calls across three games')
    for ax in (a,b):
        for s in ('top','right','left'):ax.spines[s].set_visible(False)
    a.spines['bottom'].set_visible(False)
    a.set_title('a   Native outcome',loc='left',fontsize=9,weight='bold')
    b.set_title('b   What did the controller accept?',loc='left',fontsize=9,weight='bold')
    b.legend(handles=[Patch(color=c,label=l) for c,l in zip(shades,['Installed code','Accepted plan only','Other / failed','Token limit'])],
             loc='upper center',bbox_to_anchor=(.5,-.30),ncol=2,frameon=False,fontsize=7,handlelength=.9,columnspacing=1)
    for ext in ['pdf','png']:fig.savefig(dest/('multimodel-fullgames.'+ext),bbox_inches='tight',pad_inches=.045,dpi=220)
    plt.close(fig)
if __name__=='__main__':draw(ROOT/'multi-model',ROOT/'paper')

