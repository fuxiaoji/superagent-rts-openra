"""Write the native wake result from the final registered blocks."""
import csv
from wake_full_study import OUT, ROOT, ARMS
from score_multimodel import read
def main():
    stats=read(OUT/'results.json');arms=stats['arms']
    by=[arms[a] for a in ARMS];comps=stats['contrasts']
    def triplet(key):return ', '.join(str(r[key]) for r in by)
    text=r"""\subsection{Matched wake policies on 24 new starts}
We allocated all three policies the same 24 new Crossfire seeds against stock Rush, rotating through the six launch orders. Each ran the V9 controller with the same GLM-5.3-Flash backend, low reasoning effort, an 8,192-token output ceiling per call, three workers, 60 calls per match and a 50-minute wall limit. Fixed-period dispatch reviewed strategy, logistics and tactics every 90, 45 and 30 seconds. Event dispatch marked roles for review on new contact, production, harvester loss or base damage. Stale strategy versions and failed decisions could also mark a role for review. The third policy let a role's installed program request its next review. Both reactive arms used a 120-second heartbeat. Cooldowns were 30, 15 and 12 seconds by role. All arms could install and execute new role programs. The primary outcome was a native win before the cap; paired comparisons used the seed as the unit.
"""
    native_ends=sum(r['wins']+r['losses'] for r in by)
    text+=(f"The 72 games yielded {native_ends} native outcomes and one time cap in the public-event arm. "
           f"Fixed-period dispatch won {by[0]['wins']}/24, public-event dispatch {by[1]['wins']}/24, "
           f"and model-written wake {by[2]['wins']}/24. ")
    for i,c in enumerate(comps[:2]):
        name=('fixed period','public events')[i]
        text+=(f"Against {name}, model wake alone won in {c['favorable']} pairs and its comparator alone in {c['unfavorable']} "
               f"(two-sided exact McNemar, Holm-adjusted $p={c['p_holm']:.3g}$). ")
    text+=(f"The three policies used {triplet('total_calls')} calls. "
           f"Of {by[2]['reasons']['program_wakes']} requests attributed to a model-written wake, "
           f"{by[2]['matched_sources']} matched the installed source and firing tick. "
           "The supplemental budget table retains every match and service receipt.\n")
    with (OUT/'matches.csv').open(encoding='utf8') as f:
        rows=list(csv.DictReader(f))
    selected=next((r for r in sorted(rows,key=lambda r:int(r['seed'])) if r['arm']=='program' and r['outcome']=='win' and int(r['accepted_linked_wakes'])),None)
    if selected:
        seed=selected['seed']
        other={r['arm']:r['outcome'] for r in rows if r['seed']==seed}
        text+=(f"On the lowest-numbered winning program seed with a linked accepted wake ({seed}), "
               f"the controller recorded {selected['installed']} Python installations and {selected['accepted_linked_wakes']} source-linked wakes that returned accepted decisions. "
               f"The fixed arm recorded a {other['periodic']} and event dispatch a {other['event']} on that start. ")
    text+=("In a descriptive equal-exposure comparison, each seed contributed up to ten game minutes, cut at the earliest endpoint of its three runs. "
           f"The policies issued {triplet('matched_window_calls')} calls over these common prefixes. ")
    with (OUT/'matched-window.csv').open(encoding='utf8') as f:
        per_seed={}
        for row in csv.DictReader(f):
            per_seed.setdefault(row['seed'], {})[row['arm']]=int(row['calls'])
    fewer=[sum(v['program']<v[baseline] for v in per_seed.values()) for baseline in ('periodic','event')]
    text+=f"Model-written wake used fewer calls on {fewer[0]}/24 openings versus fixed periods and {fewer[1]}/24 versus events. "
    full=' / '.join(str(v['n_cap60']) for v in by)
    costs=' / '.join(f"{v['allowance']/v['n']:.3f}" for v in by)
    text+=f" The full 60-call allowance was used in {full} matches (fixed / event / model wake). Mean per-game subscription usage in that order was {costs} US dollars of plan allowance.\n"
    text+=r"""
\begin{figure*}[t]
\centering\includegraphics[width=.95\textwidth]{wake-full-24.pdf}
\caption{Complete wake comparison. Each column represents one fresh seed (880301--880324) shared across the three arms. The lower panel counts cumulative dispatches over all 24 starts per arm. A finished game retains its last count. Calls left after a terminal state count as unused.}
\label{fig:wakes24}
\end{figure*}

\subsection{Historical higher-budget comparison}
"""
    abstract_file=ROOT/'paper'/'live-abstract.tex'
    lead=abstract_file.read_text(encoding='utf8').split('Full Crossfire games')[0].strip()
    drop=100*(1-by[2]['matched_window_calls']/by[1]['matched_window_calls'])
    abstract=(f" Full Crossfire games compared fixed-period, public-event and model-written wake policies on the same 24 starts against stock Rush. "
              f"The policies won {triplet('wins')} matches, respectively. "
              f"Model-written wakes used {abs(drop):.0f}\\% {'fewer' if drop>=0 else 'more'} calls than public events over matched opening windows. "
              "Source-linked traces connect a running program, its next inference request and an accepted decision during a native victory.")
    abstract_file.write_text(lead+abstract+'\n',encoding='utf8')
    (ROOT/'paper'/'wake-full-results.tex').write_text(text,encoding='utf8')
if __name__=='__main__':main()
