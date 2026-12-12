"""Typeset the measured branch comparison and its descriptive sensitivity analyses."""
from pathlib import Path
import json

BASE=Path(__file__).resolve().parents[1]
OUT=BASE/"multi-model/model-extension/shared-slot"
PAPER=BASE/"paper"


def main():
    summary=json.loads((OUT/"summary.json").read_text())
    sensitivity=json.loads((OUT/"sensitivity.json").read_text())
    all_cases=summary["all"]
    totals=all_cases["totals"]
    wake=sensitivity["wake_openings"]
    w=[]
    for arm in ("periodic","event"):
        result=wake[arm]
        lo,hi=result["interval"]
        w.append(f"{result['reduction']:.1f}\\% ({lo:.1f}--{hi:.1f}\\%)")
    (PAPER/"wake-uncertainty.tex").write_text("The opening reductions relative to fixed and event dispatch were "+w[0]+" and "+w[1]+", respectively (descriptive 95\\% intervals from resampling 24 complete seed triples).\n",encoding="utf-8")
    methods=["EDF","Feasible EDF","Fanout","Maximum slack","Coverage","best measured"]
    labels=["Earliest deadline","Feasible EDF","Most subscribers","Largest remaining slack","Predicted coverage","Best measured branch"]
    rows=[]
    for k,label in zip(methods,labels):
        vals=[summary[family]["totals"][k] for family in ["stratified","independent","all"]]
        rows.append(label+" & "+" & ".join(map(str,vals))+r" \\")
    text=r"""\section{When Two Roles Can Use the Same Reply}
Three logical couriers request two distinct interpretations at the same instant. Two subscribe to one question and one to the other. A single call remains. The score is the number of subscribers that reach their own correct cell and hold it continuously for the required dwell before their deadline. Both possible dispatches are executed from reset, in seeded order. In the shared branch two native civilians move on separate lanes. In the singleton branch only one moves. Unserved couriers cannot reach a goal. These exclusive branches let every policy choosing the same question receive exactly the same observed outcome.

We fixed 48 scheduling instances, their branch order, and one primary comparison before collection. The 24 stratified instances balance zero, one and two feasible subscribers to the shared question against one feasible courier with an earlier deadline. In 24 additional instances each courier independently draws its deadline uniformly from 5--18 s and its dwell from 0--6 s (integer seconds). Each instance draws one service delay uniformly from 3, 5 and 7 s, common to both alternatives. We reuse correct GLM replies to 48 stored prompts across the two families. This isolates dispatch from answer accuracy. The dispatcher sees subscriptions, deadlines and dwell, with the same frozen service and travel estimates for both groups. The selected question becomes an observed movement order at the first observation at or after the assigned delay.

Feasible EDF chooses the question of the earliest individually feasible courier, falling back to EDF if none qualifies. Both it and coverage can reuse an answer across all subscribers. The other controls choose the earliest deadline, the largest group, or the subscriber with the largest deadline minus dwell. Ties on a group score go to the earliest subscribing deadline, then the fixed group order. The best measured branch is a hindsight upper bound obtained from the two native outcomes.
\begin{table}[t]
\centering\small
\caption{Timely role completions with one call per instance. Each 24-instance column has a theoretical maximum of 48. The last row uses the observed outcome of both branches.}
\label{tab:slot}
\begin{tabular}{lrrr}\toprule Dispatch rule & Stratified & Independent & Total \\ \midrule
"""+ "\n".join(rows)+r"""
\bottomrule\end{tabular}
\end{table}
"""
    lo,hi=all_cases["seed_interval"]
    text+=(f"Across the 48 paired instances, coverage and feasible EDF selected different questions on {all_cases['disagree']}. "
           f"Coverage increased timely completions on {all_cases['positive']}, decreased them on {all_cases['negative']}, and tied on {all_cases['ties']}. "
           f"The mean difference was {all_cases['mean']:+.2f} completions per call (descriptive 95\\% seed-bootstrap interval {lo:.2f}--{hi:.2f}, registered two-sided paired sign $p={all_cases['p']:.4f}$). ")
    random_cases=summary["independent"]
    text+=(f"In the independently sampled windows the two policies differed on {random_cases['disagree']}/24 choices and reached "
           f"{random_cases['totals']['Coverage']} and {random_cases['totals']['Feasible EDF']} timely completions. ")
    counter=sensitivity["duration_sensitivity"]
    text+=(f"A diagnostic ablation replaced each count with a Boolean feasibility flag and kept coverage's exact tie rule. It yielded {counter['all']['any_feasible']} completions. "
           f"All {counter['all']['strict_disagreements']} dispatch changes attributable to counting a second feasible subscriber occurred in the stratified family. "
           "In the independent family, the five disagreements with feasible EDF came from how the rules broke ties when each question had one predicted timely subscriber. At seed 893627 the shared question served nobody after a seven-second wait and the singleton served one. At seed 893648 a three-second wait allowed both subscribers to finish and the singleton served one. ")
    stochastic=sensitivity["duration_sensitivity"]["all"]["expected"]
    text+=(f"A secondary rule given the actual three-point service distribution sums the estimated probability of timely arrival across subscribers and obtained {stochastic} completions. "
           "The point-estimate rule uses one calibration and the tested workloads give limited information about forecasting under other service distributions.\n")
    (PAPER/"shared-slot-results.tex").write_text(text,encoding="utf-8")
    population=json.loads((BASE/"multi-model/model-extension/independent-slot/summary.json").read_text())
    n=population["schedules"];m=population["disagree"];gain=population["coverage"]-population["boolean"]
    lo,hi=population["interval"]
    sign_text="p<.001" if population["sign_p"]<.001 else f"p={population['sign_p']:.3f}"
    paragraph=r"""\subsection{How often does counting change the decision?}
The independent pilot produced no strict counting decisions. We next fixed a new census of 2,048 independent schedules, drawing each role's deadline and dwell from the same uniform ranges as the independent pilot. Both policies used the frozen estimates, returned labels were hidden at dispatch, and both reused the selected answer. The comparator used a Boolean feasibility flag per group with exactly the same tie rule as coverage. We uniformly sampled one of the two archived model services and a pair of its prompts for each schedule. Each branch replayed its own actual response and measured round-trip time, including wrong or invalid answers. A missing compilable label issued no movement command. This experiment measures scheduling with a fixed answer bank: a new workload draw does not create a new online response.

There is an exact check on how often these policies can differ. Let $m_d$ count the allowed dwell values $h$ satisfying $d-h\geq8.156$ at deadline $d$. Each role has 98 equiprobable deadline--dwell pairs. The rules differ only if both shared subscribers and the singleton are feasible and the singleton's deadline is strictly earlier than both shared deadlines. Equal deadlines favor the shared group. Thus the fraction of disagreement cases is
\[
\frac{\sum_d m_d(\sum_{e>d}m_e)^2}{98^3}
=\frac{33{,}453}{941{,}192}=3.55\%.
\]
This is the exact disagreement probability under the registered generator. A finite sample can have a higher or lower proportion. The native gain on those opportunities depends on the answer and physical execution.

"""
    paragraph+=(f"The rules differed on {m}/{n:,} draws ({100*m/n:.2f}\\%). Both possible dispatches were run for every disagreement ({2*m} native branches). "
                f"On the other {n-m:,} schedules the two rules chose the identical branch, so its paired difference was exactly zero and its absolute reward was unmeasured. "
                f"On the disagreements coverage produced {population['coverage']} timely completions versus {population['boolean']} for Boolean feasibility "
                f"({population['positive']} better, {population['negative']} worse, {population['measured_ties']} tied, registered two-sided sign ${sign_text}$). "
                f"The mean gain was {population['conditional']:.2f} completions per disagreement and {100*population['mean']:.2f} per 100 sampled schedules "
                f"(95\\% schedule-bootstrap interval {100*lo:.2f}--{100*hi:.2f} per 100). "
                "These estimates condition on the archived answer bank, the independent timing distribution and a last-call decision with two groups. They do not estimate how often such a decision arises in an ordinary match.\n")
    both=population["answer_cells"]["correct/correct"]
    wrong=population["answer_cells"]["other/correct"]
    paragraph+=(f"Both answers were correct on {both['n']} disagreement schedules and counting gained {both['delta']} completions there. "
                f"In {wrong['n']} cases the shared answer was wrong or invalid while the singleton answer was correct, for a net difference of {wrong['delta']}. "
                "A feasibility forecast alone cannot distinguish those semantic failures.\n")
    (PAPER/"independent-slot-results.tex").write_text(paragraph,encoding="utf-8")
    abstract=("An inference service can answer one question for several roles, yet each role must still complete its own action before its deadline. "
              "We evaluate this one-call broadcast decision using native OpenRA couriers and observed timely goal holds. In a 48-instance study, choosing the question with the most predicted timely subscribers yielded 60 completions versus 52 for feasibility-filtered earliest deadline. All eight additional completions came from a stratified workload. "
              f"A second study fixed {n:,} independently sampled schedules and replayed actual model answers and service times. Counting feasible subscribers changed the dispatch on {m} schedules. Across those cases it yielded {population['coverage']} completions versus {population['boolean']} for a Boolean feasibility filter with identical tie handling, a gain of {100*population['mean']:.2f} completions per 100 workload draws. "
              "A separate 288-episode experiment showed that choosing the role had a larger effect under tight deadlines than accelerating or correcting its reply, for the tested intervention sizes. In complete Red Alert matches the intervention was when to request a review. Model-written wake conditions used 55\\% fewer calls than event triggers on 24 matched openings, with no resolved win-rate advantage.")
    (PAPER/"dispatch-abstract.tex").write_text(abstract+"\n",encoding="utf-8")
    supp=r"""\section{Shared last-call measurement and sensitivity}
Seeds 893601--893648 were registered in one batch. The first 24 balance the number of feasible subscribers to the shared question, with the singleton's deadline uniform from 11 to 13 s and zero dwell. Shared deadlines are uniform from 15 to 18 s. A feasible shared subscriber has 0--3 s of dwell, and an infeasible one has only 2--4 s after release to receive the reply and reach its cell before starting its dwell, i.e., $d-h\in[2,4]$ s, where $h$ is dwell. Board assignment and the order of the two branches are seeded. The second 24 seeds use independently drawn windows and dwells. Timing is measured from reset. The release is simultaneous and the scheduler acts once at time zero. Each seed indexes a schedule; paired decisions share their board outcomes. The sign test omits ties. The descriptive interval resamples the 48 whole paired differences 10,000 times. Its interpretation depends on the chosen mixture of workloads.

The four processes collect independent instances. In each branch the native pair returns to its starting positions before tick zero. Dispatch uses actual board positions and the stored label to submit a movement command to each selected subscriber. The scorer rereads subsequent native positions, requiring an uninterrupted sequence spanning the assigned dwell at the expected role-specific cell. A gap above ten ticks starts a new sequence; no arrival is inferred by interpolation. The archived commands and samples suffice to reconstruct all scores. Initial transport retries occurred before any measured branch; no scheduling instance was dropped.

For a post hoc duration check we rescored both measured branch outcomes under three total service-plus-travel estimates. An additional policy uses the known design distribution for service with a fixed three-second travel time: each subscriber contributes the fraction of delays in $\{3,5,7\}$ for which service, travel and dwell fit its deadline. All policies share the original tie rule. This diagnostic gives the distribution-aware comparison information beyond the point forecast.
\begin{center}\begin{tabular}{lrrr}\toprule Prediction & Stratified & Independent & Total \\ \midrule
"""
    for k,label in [("6","6 s"),("8.156","8.156 s (frozen)"),("10","10 s"),("expected","Expected timely count")]:
        supp+=label+" & "+" & ".join(str(sensitivity["duration_sensitivity"][fam][k]) for fam in ["stratified","independent","all"])+r" \\"+"\n"
    supp+=r"\bottomrule\end{tabular}\end{center}"+"\n"
    supp+=r"""\section{Independent-window census}
The 2,048 seeds were fixed before the first branch measurement. For each seed the generator shuffled three independently drawn deadline--dwell pairs, drew a model and two-question instance uniformly from the 24 archived pairs, and randomized branch order. Both branches of a disagreement start from reset. Their service delays equal the individual recorded wall times converted to native ticks at 25 Hz, rounded up to the next available observation. The deadline, goal lookup and continuous-hold scorer match the preceding study. The roles have disjoint lanes. An unserved role cannot leave its spawn. A pair with identical selected questions is coupled to the same answer, delay and native trajectory by design. Thus its contribution to a paired policy difference is zero even when the absolute completion count is unknown.

"""
    supp+=(f"On the measured branches, replay delays ranged from {population['replay_latency_s'][0]:.2f} to {population['replay_latency_s'][2]:.2f} s "
           f"(median {population['replay_latency_s'][1]:.2f} s). ")
    for model,label in [("glm-5.3-flash","GLM"),("minimax-m3.1-flash","MiniMax")]:
        v=population["models"][model]
        supp+=f"{label} supplied both answers on {v['n']} disagreement schedules, with a net difference of {v['delta']:+d} timely completions. "
    supp+=r"""Group averages condition on the previously collected responses and service times. The primary test uses only nonzero seed differences. The bootstrap samples whole schedules, including all agreement zeros. A stratification by the two archived labels shows how many gains remain when their semantic quality differs.
\begin{center}\begin{tabular}{lrr}\toprule Shared/singleton label & Cases & Net completions \\ \midrule
"""
    for name,value in sorted(population["answer_cells"].items()):
        supp+=f"{name} & {value['n']} & {value['delta']:+d} "+r" \\"+"\n"
    supp+=r"\bottomrule\end{tabular}\end{center}"+"\n"
    (PAPER/"shared-slot-supplement.tex").write_text(supp,encoding="utf-8")


if __name__=="__main__":
    main()
