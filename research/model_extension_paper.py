"""Generate the new figures and text directly from the two matched study ledgers."""
from pathlib import Path
import csv
import json
import statistics
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Patch
import numpy as np

ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'multi-model/model-extension';PAPER=ROOT/'paper'
def csvrows(p):
    with p.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))
def main():
    st=json.loads((OUT/'results.json').read_text(encoding='utf8'))
    discovery=csvrows(OUT/'deadline-factors/effects.csv');f=csvrows(OUT/'factor-confirmation/effects.csv');matches=csvrows(OUT/'matches.csv')
    conds=st['all'];common=st['common'];base=st['primary_deepseek']
    effective=csvrows(OUT/'effective-matches.csv')
    plt.rcParams.update({'font.size':8,'font.family':'DejaVu Sans','pdf.fonttype':42,'axes.spines.top':False,'axes.spines.right':False})
    fig,axes=plt.subplots(2,2,figsize=(7.15,3.2),gridspec_kw=dict(height_ratios=[1,.95],width_ratios=[2,1]),layout='constrained')
    gs=axes[0,0].get_gridspec()
    for a in axes[0]:a.remove()
    ax=fig.add_subplot(gs[0,:]);ax.set_xlim(-.58,26.9);ax.set_ylim(3.6,-1.37)
    ax.spines[:].set_visible(False);ax.tick_params(length=0,pad=1)
    allrows={(int(r['seed']),r['condition']):r for r in matches}
    colors=dict(win='#137665',loss='#E1E4DD',time_cap='#DDBE76',interrupted='#A14944')
    for iy,k in enumerate(['Resident','DeepSeek','GLM','MiniMax']):
        for ix in range(24):
            r=allrows.get((880301+ix,k))
            if r is None:
                ax.text(ix,iy,'·',ha='center',va='center',color='#707975',fontsize=9)
                continue
            ax.add_patch(Rectangle((ix-.445,iy-.41),.89,.82,color=colors[r['outcome']],lw=0))
            if k!='Resident' and int(r['replies'])==0:
                ax.plot(ix-.26,iy-.19,marker='v',ms=2.8,color='#20242B',linestyle='none')
            if r['outcome'] in ['win','time_cap','interrupted']:
                ax.text(ix,iy,{'win':'W','time_cap':'T','interrupted':'!'}[r['outcome']],ha='center',va='center',fontsize=6,color='white' if r['outcome']=='win' else 'black')
        v=conds[k];ax.text(24.1,iy,"{}/{}".format(v['wins'],v['n']),va='center',fontsize=8)
    ax.set_yticks(range(4),['Resident only','DeepSeek','GLM','MiniMax'])
    ax.set_xticks(range(24),[str(s) for s in range(301,325)],fontsize=6)
    ax.text(-.4,-1.04,'a   Match outcome by shared seed',weight='bold',fontsize=9)
    ax.text(11.2,-1.04,'W win    gray loss    T cap    ! interruption    · unrun',fontsize=7,color='#495660')
    ax.text(24.1,-1.04,'Wins',fontsize=7,color='#495660')
    ax=axes[1,0];keys=['Cap30','Cap60','Cap120','OneWorker']
    vals=[conds[k]['wins'] for k in keys];xx=np.arange(4)
    ax.bar(xx,vals,color=['#557687','#267A69','#557687','#BA945E'],width=.55)
    ax.scatter(xx+.27,[st['service_recovery']['group_wins'][k] for k in keys],
               marker='D',s=19,facecolor='white',edgecolor='#20242B',linewidth=.9,zorder=3,clip_on=False)
    ax.set(ylim=(0,8.1),yticks=[0,4,8],ylabel='Wins / 8 starts')
    ax.set_xticks(xx,['30 / 3','60 / 3','120 / 3','60 / 1'])
    for i,y in enumerate(vals):ax.text(i,y+.15,str(y),ha='center',va='bottom',fontsize=7)
    ax.set_xlabel('Call ceiling / workers');ax.set_title('b   Call budget and concurrency',loc='left',weight='bold',fontsize=9)
    ax=axes[1,1]
    calls=[conds[k]['mean_calls'] for k in keys]
    ax.bar(xx,calls,color=['#557687','#267A69','#557687','#BA945E'],width=.55)
    ax.scatter(xx+.27,[statistics.mean(int(r['calls']) for r in effective if r['condition']==k) for k in keys],
               marker='D',s=19,facecolor='white',edgecolor='#20242B',linewidth=.9,zorder=3,clip_on=False)
    ax.set(ylim=(0,130),yticks=[0,60,120],ylabel='Requests / game')
    ax.set_xticks(xx,['30 / 3','60 / 3','120 / 3','60 / 1'])
    for i,y in enumerate(calls):ax.text(i,y+3,format(y,'.1f'),ha='center',fontsize=7)
    ax.set_xlabel('Call ceiling / workers');ax.set_title('c   Calls actually used',loc='left',weight='bold',fontsize=9)
    fig.savefig(PAPER/'model-factors.pdf',bbox_inches='tight');plt.close(fig)
    short=f"""\\subsection{{Backend, resident skills and call budget}}
DeepSeek and MiniMax played the same 24 Crossfire seeds as the earlier GLM cohort, using programmable wake and three workers. A zero-call controller played the same seeds using only the resident executor. DeepSeek admission followed a fixed seed order and a cash reservation per game. On eight matched seeds, we varied the GLM call ceiling across 30, 60 and 120 requests with three workers. At 60 calls we also reduced the pool to one worker while retaining all three roles. The endpoint was a native win within 50 minutes. Backend differences include the deployed service and decoding settings.
"""
    def line(k):
        g=common[k];return str(g['wins'])
    short+=f"Across the {common['DeepSeek']['n']} common starts, DeepSeek, GLM, MiniMax and resident-only control won {', '.join(line(k) for k in ['DeepSeek','GLM','MiniMax','Resident'])}, respectively. "
    short+=f"On the fixed first ten the corresponding counts were {', '.join(str(base[k]['wins']) for k in ['DeepSeek','GLM','MiniMax','Resident'])}. "
    mm_vs_res=next(c for c in st['contrasts'] if c['a']=='MiniMax' and c['b']=='Resident')
    short+=f"In the paired MiniMax--resident comparison, MiniMax won {mm_vs_res['a_only']} seeds on which the resident controller did not win, and the reverse occurred on {mm_vs_res['b_only']}. "
    core_names=['DeepSeek','GLM','MiniMax','Resident']
    core_tests=[c for c in st['contrasts'] if c['a'] in core_names and c['b'] in core_names]
    if all(c['holm']>.05 for c in core_tests):
        short+="The six paired backend comparisons left the full-game win ranking unresolved after Holm correction. "
    cap_wins='/'.join(str(conds[k]['wins']) for k in keys[:3])
    cap_use='/'.join(format(conds[k]['mean_calls'],'.1f') for k in keys[:3])
    short+=f"The 30/60/120-call arms won {cap_wins} of eight starts, consuming {cap_use} calls per game. Single-worker control won {conds['OneWorker']['wins']}/8. "
    short+=f"In the 120-call arm, {conds['Cap120']['over_60']}/8 starts logged a 61st call. "
    resource_tests=[c for c in st['contrasts'] if c['a'] in ('Cap60','Cap120')]
    if all(c['holm']>.05 for c in resource_tests):
        short+="The paired comparisons leave the effect of call ceiling and worker count on wins unresolved. "
    wm=st['minimax_wakes']
    mini_counts='/'.join(str(wm[k]['wins']) for k in ['MiniFixed','MiniEvent','MiniMax'])
    mini_calls='/'.join(format(wm[k]['mean_calls'],'.1f') for k in ['MiniFixed','MiniEvent','MiniMax'])
    short+=f"Eight MiniMax starts also crossed fixed, event and model wake ({mini_counts} wins, {mini_calls} mean calls). "
    rec=st['recovery'];redone='/'.join(str(rec['group_wins'][k]) for k in keys[:3])
    short+=f"{rec['primary_interruptions']} registered starts had infrastructure interruptions and counted as nonwins. In a separate exact-seed technical-repeat sensitivity analysis, the 30/60/120-call win counts were {redone}. "
    sr=st['service_recovery']
    short+=f"MiniMax returned at least one reply in {conds['MiniMax']['n']-conds['MiniMax']['no_reply_starts']}/24 primary starts. A Go subscription outage also affected resource controls. We retained those endpoints and repeated the affected configurations with zero replies. "
    fallback_wins=sum(r['condition']=='MiniMax' and r['outcome']=='win' and int(r['replies'])==0 for r in matches)
    if fallback_wins:
        short+=f"On {fallback_wins} of MiniMax's {conds['MiniMax']['wins']} first-attempt wins, the resident executor played the entire match without a model reply. "
    short+=f"The recovery set includes {sr['direct_minimax']['starts']} starts on the official MiniMax service. "
    covered=st['endpoint_completion']['paired']
    if covered['n']:
        wins=', '.join(str(covered['wins'][m]) for m in ['DeepSeek','GLM','MiniMax','Resident'])
        short+=f"A separate direct run targeted the single MiniMax seed with two interrupted matches. After these substitutions, {covered['n']} common starts had observed endpoints and service replies for every model arm. DeepSeek, GLM, MiniMax and resident control won {wins} on this subset. "
    short+="Figure~\\ref{fig:factorial} shows the full backend denominators. The supplement reports paired discordances and inference acceptance.\n"
    short+=r"""\begin{figure*}[t]
\centering\includegraphics[width=.98\textwidth]{model-factors.pdf}
\caption{Backend and resource interventions. In (a), each column identifies a Crossfire seed from 880301 to 880324. A triangle marks a model-backed start with zero provider replies. The GLM row reuses the earlier three-worker study. In (b) and (c), bars show first attempts and open diamonds show the same eight seeds after the technical and service substitutions. Calls count logged provider attempts.}
\label{fig:factorial}
\end{figure*}
"""
    labels={'faster':'reducing service from eight seconds to one','selection':'changing role selection from earliest deadline to predicted coverage','correct_answer':'repairing the answer'}
    def effect(family):return {r['intervention']:float(r['effect_pp']) for r in f if r['family']==family}
    tight=effect('tight');generous=effect('generous');top=max(tight,key=tight.get)
    discover_tight={r['intervention']:float(r['effect_pp']) for r in discovery if r['family']=='tight'}
    confirm=json.loads((OUT/'factor-confirmation/contrasts.json').read_text())
    qa=json.loads((OUT/'factor-confirmation/answer-quality.json').read_text())['models']
    (PAPER/'model-factor-results.tex').write_text(short,encoding='utf8')
    supp="\\section{Backend and resource substitution}\nAll 24 common map seeds were specified before the expanded MiniMax and resident study. The 60-call GLM reference was collected in the previous session. For the resource interventions a contemporaneous 60-call, three-worker condition supplied a new reference. The additional filmed game was excluded from all comparisons. Each DeepSeek controller enforced a 2 CNY peak-equivalent spending cap. The allocator reserved 2 CNY per start and released the remainder after closure. The operator requested immediate admission of the final two seeds, which retained the same per-game controls. Every admission and outcome is available in the archive.\\par\n"
    supp+="\\begin{center}\\begin{tabular}{lrrrrrr}\\toprule Setting & Starts & Wins & Calls & Accepted & Installs$^*$ & Sec.$^\\dagger$\\\\\\midrule\n"
    for k in ['Resident','DeepSeek','GLM','MiniMax','Cap30','Cap60','Cap120','OneWorker','MiniFixed','MiniEvent']:
        v=conds[k];lat='--' if not v['median_latency'] else f"{v['median_latency']:.1f}"
        label={'MiniFixed':'MiniMax, periodic','MiniEvent':'MiniMax, event','Cap30':'GLM, 30 calls','Cap60':'GLM, 60 calls','Cap120':'GLM, 120 calls','OneWorker':'GLM, one worker'}.get(k,k)
        supp+=f"{label} & {v['n']} & {v['wins']} & {v['calls']} & {v['accepted']} & {v['installed']} & {lat}\\\\\n"
    supp+="\\bottomrule\\end{tabular}\\end{center}\n$^*$Calls installing at least one Python program. $^\\dagger$Median of each game's median service duration among replies.\\par\n"
    supp+="\\begin{center}\\begin{tabular}{llrrrrr}\\toprule First & Reference & Seeds & First only & Ref. only & Holm $p$ & Range (pp)\\\\\\midrule\n"
    for c in st['contrasts']:
        lo,hi=c['lower_difference']*100,c['upper_difference']*100
        supp+=f"{c['a']} & {c['b']} & {c['n']} & {c['a_only']} & {c['b_only']} & {c['holm']:.3f} & $[{lo:.1f},{hi:.1f}]$\\\\\n"
    supp+="\\bottomrule\\end{tabular}\\end{center}\nA win is a native win before the cap. Paired exact two-sided McNemar tests use the common starts. Holm correction covers the displayed exploratory family. A scheduling signal and its subsequent dispatch can be separated by the role cooldown. The ledger includes both exact-tick matches and unique same-role firings between successive dispatches. Neither figure measures the counterfactual value of one program.\n"
    supp+=" The range gives the smallest and largest first-minus-reference win-rate difference on these seeds across all binary completions of technical interruptions. A measured timeout remains a nonwin. The range describes missing outcomes on these starts and excludes sampling uncertainty."
    supp+=" To trace where model intervention first changed execution, we compared the sequence of production-order types and items to the corresponding resident game, ignoring tick jitter."
    for name in ['DeepSeek','GLM','MiniMax']:
        subset=[r for r in matches if r['condition']==name and r['outcome'] in ('win','loss','time_cap') and allrows[int(r['seed']),'Resident']['outcome'] in ('win','loss','time_cap')]
        divergences=[int(r['first_distinct_production_tick']) for r in subset if r['first_distinct_production_tick']]
        supp+=f" {name} showed a first differing production order in {len(divergences)}/{len(subset)} comparable traces"
        if divergences:supp+=f" (median game time {statistics.median(divergences)/25:.1f} seconds among observed differences)"
        supp+="."
    supp+=" A shared order prefix is censored at the shorter stream. An order difference establishes a change in command history, without identifying whether that order caused the terminal outcome."
    terminal=st['terminal_economy']
    if terminal[0]['n']:
        supp+="\\paragraph{Economy at the native endpoint.} On "+str(terminal[0]['n'])+" common starts all four conditions have a reported terminal outcome or time cap and a game statistics snapshot within five seconds. Cost exchange is the sum of enemy value destroyed divided by the sum of own value lost. Remaining assets are medians at the end of each game. These endpoint statistics reflect game duration as well as strategy.\n"
        supp+="\\begin{center}\\begin{tabular}{lrrr}\\toprule Agent & Starts & Cost exchange & Assets\\\\\\midrule\n"
        for v in terminal:
            ratio='--' if v['cost_ratio'] is None else format(v['cost_ratio'],'.2f')
            supp+=f"{v['condition']} & {v['n']} & {ratio} & {v['median_assets']:.0f}\\\\\n"
        supp+="\\bottomrule\\end{tabular}\\end{center}\n"
    used='/'.join(str(conds[k]['at_call_cap']) for k in keys[:3])
    last='/'.join(format(conds[k]['median_last_min'],'.1f') for k in keys[:3])
    supp+=f" In the 30/60/120 comparison, {used} of eight starts used the entire allowance. In the 60-call arm, {conds['Cap60']['over_30']}/8 starts logged a 31st call. In the 120-call arm, {conds['Cap120']['over_60']}/8 logged a 61st call. Among starts with a call record, the median final dispatch occurred at game minutes {last}, respectively. "
    supp+="\\paragraph{Observed concurrency.} A request overlaps another role when their recorded service intervals intersect for positive wall-clock time. We exclude initial dispatches from the numerator and denominator so that the opening burst alone cannot explain later concurrency."
    for condition,workers in [('Cap60','three workers'),('OneWorker','one worker')]:
        v=conds[condition]
        supp+=f" With {workers} and a 60-call ceiling, {v['overlapping_after_initial']}/{v['after_initial']} later requests overlapped a different role. This occurred in {v['games_with_later_overlap']}/{v['n']} starts."
    supp+=" These counts establish how often the extra slots were used. The paired match outcomes measure their combined downstream effect."
    supp+="\\paragraph{Service availability.} The Go interface returned HTTP 429 during a rolling quota outage. A role could continue issuing resident actions after the controller disabled its provider. A run without a provider reply therefore tests deployed fallback behavior. The primary outcomes above retain those games."
    for k in ['MiniMax','Cap30','Cap60','Cap120','OneWorker','MiniFixed','MiniEvent']:
        v=conds[k]
        supp+=f" {k} logged {v['http429_calls']} HTTP 429 errors across {v['http429_starts']}/{v['n']} starts."
    supp+=f" We registered a separate repeat rule before the first service repeat. After technical substitution, we repeated a Go configuration once if its log contained a 429 and zero provider replies. Of {sr['attempts']} repeat starts, {sr['with_reply']} received a reply. A game with any earlier reply remained eligible for the original comparison even if service later stopped."
    mm=sr['direct_minimax']
    supp+=f" After the operator supplied a direct MiniMax subscription, a dated route assignment sent outstanding MiniMax repeats to the official endpoint. It returned {mm['replies']} identified replies across {mm['with_reply']}/{mm['starts']} starts. Both routes requested low reasoning effort and an 8,192-token ceiling. The direct endpoint documents a fixed temperature of 1. Service routing and timing can therefore contribute to recovery outcomes. The ledger labels every route."
    ep=st['endpoint_completion']
    restart=st['host_restart']
    supp+=f" A later Windows restart interrupted {restart['attempts']} supplemental runs. All {restart['replies']} recorded replies and the interrupted outcomes remain in a separate ledger. We reran the same registered seeds and service configurations."
    supp+=f" Seed 880301 had two interrupted MiniMax autonomous runs, the latter with identified replies. A separate endpoint-completion run on the official service logged {ep['replies']} replies. The backend-completion ledger retains the identity of the attempt used on each seed."
    cc=sr['common_resources']
    if cc['n']:
        w='/'.join(str(cc['wins'][key]) for key in keys)
        supp+=f" After both substitutions, {cc['n']}/8 common resource seeds had an observed outcome or time cap and at least one receipt in each arm. The 30/60/120-call and one-worker arms won {w} games on these seeds. This descriptive subset conditions on service availability."
        resource_rows=[r for r in effective if int(r['seed']) in cc['seeds'] and r['condition'] in keys]
        used=[statistics.mean(int(r['calls']) for r in resource_rows if r['condition']==k) for k in keys]
        crossed=sum(int(r['calls'])>60 for r in resource_rows if r['condition']=='Cap120')
        supp+=" Across the same seeds, the mean numbers of logged requests were "+", ".join(f"{v:.1f}" for v in used)+f", respectively. The 120-call controller used more than 60 requests in {crossed}/{cc['n']} games."
    supp+=f" Infrastructure interruptions left {rec['primary_interruptions']} original starts without a known endpoint. These include a host memory incident and a later loss of local collector processes. Their first outcomes remain in the main analysis. Reduced-concurrency reruns used identical configurations on the same seeds and yielded {rec['native_endpoints']} native endpoints in {rec['attempts']} attempts. Replacing only interrupted outcomes gives the following sensitivity win counts: "+", ".join(f"{k} {rec['group_wins'][k]}" for k in ['DeepSeek','GLM','MiniMax','Resident','Cap30','Cap60','Cap120','OneWorker'])+". "
    cr=st['crossday_repeat']
    supp+=f"Repeating the same 60-call, three-worker GLM condition on eight starts across collection sessions yielded {cr['tied']}/8 identical binary outcomes. A shared seed fixes initialization while asynchronous inference timings and outputs may still diverge. "
    spend=json.loads((OUT/'paired/receipt-release.json').read_text())
    supp+=f"Closed DeepSeek token receipts and conservative reservations for missing receipts gave an aggregate cost bound of {spend['receipt_upper_cny']:.2f} CNY. The DeepSeek-only cash admission rule is a resource constraint in the backend comparison."
    supp+="\\section{Held-out native timing intervention}\nWe fixed the primary contrast (deadline-aware selection versus service acceleration) after the nine-seed discovery study and before collecting the 24 confirmation starts. Each seed and role has one newly collected original answer per backend. Uncompilable responses remain misses. Both simulated service times deliver the identical stored output, and role choice never changes its contents. Each oracle condition is played once and shared when computing the equal-weight marginal effects. The six-sign language, two couriers and deadline families carry over to confirmation. Two generous-window native runs lost their observation stream and were repeated with their original stored answers. The 16 tight-window starts required no such repeats. "
    for comp in confirm:
        supp+=f" For {comp['comparison'].replace('correct_answer', 'answer repair')}, {comp['positive']} tight seeds favored selection, {comp['negative']} favored the comparator and {comp['ties']} tied (Holm-adjusted exact sign $p={comp['holm']:.3g}$)."
    supp+=" The factored trials identify effects within these native courier missions. They do not estimate a latency treatment effect on a complete Crossfire match."
    abstract_path=PAPER/'live-abstract.tex'
    abstract=(
        "A correct answer can arrive too late to change a real-time game. SuperAgent lets strategic, logistics and tactical roles execute persistent programs while asynchronous workers prepare their next decisions. "
        "A role can request its own review. When one inference call remains, the scheduler chooses the question whose answer is predicted to let the most roles finish on time. "
        f"In 288 held-out Red Alert courier episodes, {labels[top]} produced the largest gain under tight deadlines ({tight[top]:.0f} percentage points in timely arrival). "
        f"Shortening service from eight seconds to one gained {tight['faster']:.0f} points and supplying the correct label gained {tight['correct_answer']:.0f}. With generous deadlines only label correction improved arrival ({generous['correct_answer']:.0f} points). "
        "Across 24 matched full-game starts against stock Rush, fixed, event and model-written wakes won 4, 3 and 6 games. Model-written wakes used 55\\% fewer calls than event triggers in matched openings. "
        "A separate study substituted DeepSeek, GLM, MiniMax and zero-call resident control and varied the call ceiling and worker count. "
    )
    if covered['n']:
        w=', '.join(str(covered['wins'][k]) for k in ['DeepSeek','GLM','MiniMax','Resident'])
        abstract+=f"After documented technical and service substitutions, the four controllers won {w} games, respectively, on {covered['n']} common starts with a verified endpoint for each controller and replies for each online backend. "
    abstract+="In full matches, the clearest scheduling effect was the shift in calls from the opening to later play."
    abstract_path.write_text(abstract+'\n',encoding='utf8')
    (PAPER/'model-factor-supplement.tex').write_text(supp,encoding='utf8')
if __name__=='__main__':main()
