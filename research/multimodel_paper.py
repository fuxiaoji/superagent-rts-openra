"""Render the full-game paragraph from the same scored CSVs as the published figure."""
from pathlib import Path
import csv
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))

def main():
    root = ROOT / 'multi-model'
    base = rows(root / 'full-matches.csv')
    extra = rows(root / 'high-budget/full-matches.csv')
    primary_go = [r for r in base if r['model'] in ('glm-5.3-flash','minimax-m3.1-flash')]
    def tally(records, field):
        return sum(int(r[field]) for r in records)
    def pipeline(records):
        return f"{tally(records,'accepted')}/{tally(records,'calls')}"
    winners = [r for r in base + extra if r['outcome']=='win']
    verified = sum(r['terminal_source']=='world_audit' for r in base + extra)
    nouns = {'win':'wins','loss':'losses','time_cap':'time caps','interrupted':'interruptions'}
    counts = Counter(r['outcome'] for r in base+extra)
    counts_text = ' and '.join(f'{counts[key]} {label}' for key,label in nouns.items() if counts[key])
    text = r"""
\begin{figure*}[t]
\centering\includegraphics[width=.91\textwidth]{multimodel-fullgames.pdf}
\caption{Backend substitution in complete Red Alert matches. A column holds the native seed fixed. W and L are the engine's win and loss for SuperAgent. Numbers in cells are observed game minutes. Right, each call appears once, classified by its furthest recorded acceptance or its failure mode. The number at the end is the total across the three starts. The resident reference made zero calls.}
\label{fig:backends}
\end{figure*}
""".lstrip()
    text += (f"Figure~\\ref{{fig:backends}} records {counts_text} in 18 starts. The engine audit resolved the winner in {verified} of the 18 starts after a missed terminal read. "
             f"Across the two Go backends the controller accepted {pipeline(primary_go)} calls with the initial settings and {pipeline(extra)} with the second settings. "
             f"The respective numbers of new program installations were {tally(primary_go,'installed')} and {tally(extra,'installed')}. ")
    initial_wins=sum(r['outcome']=='win' for r in primary_go)
    adjusted_wins=sum(r['outcome']=='win' for r in extra)
    text+=f"Across these six model--seed combinations, native wins went from {initial_wins} to {adjusted_wins}. "
    if winners and not any(int(r['installed']) for r in winners):
        text+="The wins involved zero newly installed Python programs. "
    reference={(r['seed'],r['model']):r for r in base}
    example=reference['97701','minimax-m3.1-flash'];control=reference['97701','resident']
    if example['outcome']==control['outcome']=='win':
        text+=(f"On 97701, MiniMax and the resident reference both won, in {int(example['tick'])/1500:.1f} and {int(control['tick'])/1500:.1f} game minutes respectively. ")
    linked=tally(base+extra,'source_linked_wakes')
    accepted=tally(base+extra,'accepted_linked_wakes')
    text += f"Across model-backed games {linked} requests matched a condition firing and an installed source hash for the same role. Of these, {accepted} led to an accepted reply. "
    live_w = [r for r in winners if r['model']!='resident' and int(r['installed'])]
    if live_w:
        best=next((r for r in live_w if int(r['program_wakes'])>0),live_w[0])
        text += (f"One such win ({best['model']}, seed {best['seed']}) included {best['installed']} installations and {best['program_wakes']} program-triggered requests. ")
    text += "The three paired starts per setting describe full-game capability and expose the role of generation settings. They give little precision for ranking win rates.\n\n"
    diag = rows(root / 'fixed-input/results.csv')
    def formatted(model):
        return ', '.join(str(sum(int(r['well_formed']) for r in diag if (r['model'],r['cap'],r['effort'])==(model,cap,effort))) for cap,effort in [('2048','default'),('8192','default'),('2048','low'),('8192','low')])
    text += (r"\paragraph{Does a larger ceiling explain acceptance?} "
             "We replayed six identical inputs per backend from two times in one match across four conditions, with a common 110-s timeout. "
             "A complete plan had to echo its request, role, episode, tick and task version. In order of 2k/default, 8k/default, 2k/low and 8k/low, "
             f"MiniMax produced {formatted('minimax-m3.1-flash')} complete plans out of six. GLM produced six in every cell. "
             "For these MiniMax prompts, lowering effort at 2k sufficed to complete every plan. "
             "Live games also changed the prompts encountered as the controller acted.\n")
    (ROOT/'paper/multimodel-results.tex').write_text(text,encoding='utf8')
    print('Native outcome totals:', dict(counts))

if __name__=='__main__':
    main()

