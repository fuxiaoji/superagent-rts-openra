# Behavior of the retained logistics programs

This follow-up uses all 36 hosted responses already banked in the paired logistics experiment. The program protocol was frozen after the regular-plan result and before the first program comparison.

Run `python -B research/natural_program_probe.py score` from the project root. The scoring path needs the original response files, the original registration and the files prefixed `program-` in this directory. Python 3.10 or later is sufficient. The fixed inputs, constrained game interpreter and native economy validator are included for offline use.

For each seed, all three programs receive each of four identical legal runtime inputs. The dispatch input joins the original logistics inbox to the untruncated same-tick observation. Later inputs join an original sampled controller snapshot to a legal observation with identical time, tick and episode. We use the first sampled control tick on or after each predeclared offset. The realized delays range from 255 to 340, 1,005 to 1,090, and 3,010 to 3,095 ticks. All 48 inputs have distinct checksums. Each is assembled by the archived V9 `program_state` methods using recorded controller values. Later snapshots describe the trajectory of the historical game.

The native restricted interpreter compiled all 36 programs and returned valid plans on all 144 evaluations. It validates the Python syntax tree and methods, restricts builtins, limits iteration, and gives each call a private copy of plain JSON. No program is installed in an engine. A true wake output records the program's request. Actual wake dispatch would depend on the historical wake policy and cooldown.

| Comparison against the original response | Revised directive | Identical directive, fresh response |
| --- | ---: | ---: |
| Programs with a different syntax tree, out of 12 | 12 | 12 |
| Inputs with a different proposed economy plan, out of 48 | 15 | 15 |
| Inputs with a different effective economy plan | 8 | 8 |
| Inputs with a different wake request | 2 | 10 |
| Inputs with a different effective plan or wake request | 10 | 14 |
| Seeds with a behavioral difference on any input, out of 12 | 3 | 5 |

The per-seed difference in counts of changed inputs was positive once, negative three times, and tied eight times (two-sided exact sign test, p = .625). The detailed output records proposals, effective targets, wake requests, error stages and pairwise differences at each input. Agreement on the sampled states leaves behavior on other states untested.
