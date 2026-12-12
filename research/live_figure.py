"""Native positions and every paired difference in the two new inference studies."""
from pathlib import Path
import csv,json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec
from matplotlib.ticker import MultipleLocator
from collections import Counter
import numpy as np

root=Path(__file__).resolve().parents[1]
def render():
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8.1,'pdf.fonttype':42,
                         'axes.spines.top':False,'axes.spines.right':False})
    fig=plt.figure(figsize=(7.12,2.6),layout='constrained')
    gs=GridSpec(1,2,figure=fig,width_ratios=[1,1.27],wspace=.10)
    left=fig.add_subplot(gs[0,0]);right=fig.add_subplot(gs[0,1])
    base=root/'live-llm'/'confirmation'
    c=json.loads((base/'registration.json').read_text())['scenarios'][0]
    r=json.loads((base/f"{c['seed']}-Join"/'result.json').read_text())
    palette={'A':'#126f79','B':'#735682'}
    left.set_xlim(2.5,29.3);left.set_ylim(3,15)
    for role in 'AB':
        goals=c['checkpoints_by_role'][role]
        for key,(x,y) in goals.items():
            left.scatter(x,y,s=21,marker='o' if key.endswith('circle') else 's',facecolors='white',
                         edgecolors='#c5cbd1',linewidths=.8,zorder=2)
        goal=next(k for k in r['checkpoints'] if k['role']==role and k['version']==1)
        last=goal['first_arrival_tick']
        positions=[o['positions'][role] for o in r['observations'] if o['tick']<=last]
        x,y=zip(*positions)
        left.plot(x,y,color=palette[role],lw=2.6,zorder=3)
        left.scatter(x[0],y[0],s=43,c='white',edgecolor=palette[role],zorder=4,linewidth=1.6)
        left.scatter(x[-1],y[-1],s=61,marker='s',c=palette[role],edgecolor='white',zorder=5)
        left.text(x[0],13.3,'Courier '+role,ha='center',color=palette[role],weight='bold')
        left.text(x[0],3.45,f"Goal ({x[-1]}, {y[-1]})",ha='center',fontsize=7.4)
    left.set_aspect('equal');left.set_xticks([]);left.set_yticks([])
    for spine in left.spines.values():spine.set_visible(False)
    left.set_title('a   One reply, two destinations',loc='left',weight='bold',fontsize=9.1,pad=12)
    left.text(.50,-.12,"Each courier reaches its goal at 6.4 s",transform=left.transAxes,ha='center',fontsize=7.5)
    cases=[('live','overlap','Shared service · overlap'),('live','disjoint','Shared service · distinct'),
           ('isolated','overlap','Dedicated · overlap'),('isolated','disjoint','Dedicated · distinct')]
    for i,(study,fam,label) in enumerate(cases):
        with (root/'data'/f'{study}-arrivals.csv').open() as f:rs=list(csv.DictReader(f))
        pairs={(int(a['seed']),a['arm']):int(a['arrivals']) for a in rs if a['family']==fam}
        diffs=[pairs[s,'Join']-pairs[s,'Shared'] for s in sorted({k[0] for k in pairs})]
        for delta,n in Counter(diffs).items():
            ys=np.linspace(-.20,.20,n) if n>1 else [0]
            right.scatter([delta]*n,i+np.array(ys),s=16,edgecolors='white',linewidths=.45,
                          color='#147b79' if fam=='overlap' else '#786587',zorder=3)
    right.axvline(0,lw=.9,color='#8f99a0',zorder=1)
    right.set_yticks(range(4),[x[2] for x in cases],fontsize=7.0)
    right.set_xlim(-6.6,6.6);right.set_ylim(3.6,-.59)
    right.set_xticks(range(-6,7,2));right.grid(axis='x',color='#e2e7e8',lw=.55)
    right.spines['left'].set_visible(False);right.tick_params(axis='y',length=0,pad=2)
    right.set_title('b   Change in timely arrivals per seed',loc='left',weight='bold',fontsize=9.1,pad=8)
    right.set_xlabel('Completed + in-flight minus completed only',fontsize=7.5)
    for ext in ('pdf','png'):
        fig.savefig(root/'paper'/('live-evidence.'+ext),dpi=240,bbox_inches='tight',pad_inches=.04)
    plt.close(fig)
if __name__=='__main__':render()


