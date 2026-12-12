# Independent audit of economic decisions and physical production

The registered analysis follows a logistics decision from the native V9 admission check to the production queue and the player's observed inventory. It reads existing game logs and never calls a model or starts an engine.

Three commands run from the project root with ordinary Python 3.10 or later.

- `python -B research/unlocked_effect.py history_score` reconstructs the five-case historical check from `decision-effect-history.json.gz`.
- `python -B research/unlocked_effect.py previous_score` reconstructs the check of all 36 earlier online-gate-recovery games from `decision-effect-previous.json.gz`.
- `python -B research/unlocked_effect.py score` reconstructs the new paired study from the production registration, `decision-effect-registration.json`, and the released `decision-effect-runs/*.json.gz` records. The raw extraction command is `python -B research/unlocked_effect.py study_extract --raw RAW_DIRECTORY`. Scoring never needs that directory.

## What counts as evidence

For each independent mature study, `python -B research/unlocked_refresh_trace.py score --suite-dir STUDY_DIRECTORY` rebuilds `refresh-execution-results.json` from `refresh-execution-observations.json.gz`, the assigned cases, and the released regular decision records. This additional descriptive check was requested after the 938402 example was observed. It selects every explicitly linked logistics re-request after a blocked active version crossing, counts each subsequent admission and regular-plan change, and includes every source-linked regular-plan order that met the previous stock ceiling. Outcome is never a selection criterion. The released observations include each queue sample, actor and refinery IDs, relevant original commands, gate and provider receipts, accepted strategy text, and raw terminal projections for both registered arms where available. Queue exit and the first newly observed actor are checked in the next 25 native ticks. For a harvester, a concurrent refinery arrival or placement is a competing source. An accepted re-request follows the evolving game state; a cross-arm comparison uses the registered seed pairs. These physical traces are already in the regular decision ledger.

The mature study's `request_denominators_by_arm` reconciles each native logistics request with its result or its pending status at game end. It also counts provider receipts, recorded service failures, and requests without a provider attempt. Every returned request appears once under the applicable stage (before unlock, ordinary first request, ordinary grace period, or active policy). The stage follows the controller at return. The native task version identifies an exempt first request even when the provider ledger is absent. The table gives distinct counts for returned, rejected, accepted, accepted with unlocked economy, and accepted with a different effective target. A paired policy comparison requires a process-complete game in both arms of the registered seed.

The native gate exposes the resident plan and the offered plan. An accepted logistics result supplies the effective plan after applying the V9 rules. We separate ordinary first assignments and the initial grace interval from decisions subject to the new admission policy. The per-run records also preserve rejected and invalid decisions, fresh requests, and missing replies.

A strict production witness needs a submitted matching BUILD or TRAIN, a legal item, its own empty queue, and a same-tick public count already at the old target but still below the new target. This proves that this order satisfied the new target condition at a point where the previous target condition was already filled. The target must still be active. Replacements, time limits and missing observations shorten the follow-up. Each batch and command index is counted once. The queue receipt and a subsequently observed new actor ID answer different questions. Physical growth additionally requires net inventory above the pre-order stock. A new actor is temporally linked; game observations do not carry the originating request ID. The engine does not return per-order acceptance.

Terminal wins and losses use the native winner and the manifest's registered player roster (Multi1 controls the studied agent, Multi0 controls stock Rush). A winner-only native terminal state is a known outcome even if the last public observation precedes the terminal tick. The archive reports this gap, the last visible assets, and whether an endpoint-matched physical observation exists. A game stopped at the registered horizon remains a time-limited game. Missing physical measurements are not assigned zero. Per-seed statistical comparisons concern the two full scheduling policies.

## Historical validation

The earlier 72-game census identified five demonstrable changes in effective targets among 56 accepted logistics results that crossed a strategy revision after economic unlock. These five decisions increased seven stock targets. Four decisions were followed by a production order for an increased item. Two had a strict witness. Both raised the refinery target from three to four while the player already had three, and both produced a newly observed fourth refinery.

| Seed | Accepted logistics request | BUILD tick | First queue observation | PLACE submission | New refinery ID and tick | Native outcome |
| --- | --- | ---: | ---: | ---: | --- | --- |
| 880313 | research-00038-logistics | 13,520 | 13,525 | 14,365 | 489 at 14,375 | Win |
| 880322 | research-00044-logistics | 15,855 | 15,865 | 16,705 | 498 at 16,715 | Loss |

Two other decisions raised the tank target from 18 to 20 while the actual tank stocks were only six and five. Subsequent training was compatible with both targets. In the remaining decision the new harvester target of seven was already met. These cases remain in the denominator. Four of the five games ended in a loss and one in a win.

The separate 36-game check covers all 12 seeds and all three policies in the earlier recovery study. A useful truncated chain occurred under StrictWait on seed 932802. A logistics return was rejected at tick 14,745. A fresh request was accepted at 17,740, and the refinery target rose from three to four. The fourth refinery was ordered at 17,765 and entered the observed queue at 17,770. The registered horizon at 18,000 arrived before a new refinery appeared. Across the whole 36-game check, there were 35 horizon stops and one native loss.
