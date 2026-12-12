# SuperAgent in native Red Alert

## Reproduce the multi-agent results

From the extracted archive, run the following standard-library command with Python 3.10 or later.

```sh
python -B research/model_extension_release.py --score-teams
```

| Evidence under `multi-model/model-extension/` | Offline check |
| --- | --- |
| `agent-handoff/`, `agent-handoff-minimax/` | `agent_handoff_score.py` checks role observations, sender and receiver receipts, the exact messages received and native arrivals. It regenerates per-episode rows, handoff edges and paired contrasts. Historical acquisition failures and the route probe retain their own identities. |
| `multiagent-audit/` | `multiagent_audit.py score` checks recipient-visible teammate artifacts against their source tick and accepted request, and recounts version crossings using the 72-game extract. `natural_handoff.py score` links new installations to witnessed evaluations, child receipts and uniquely matching native submissions. |
| `strategy-revision/` | `strategy_revision.py score` and `strategy_revision.py recovery score` combine strategy, finance and works receipts with fixed-tick native commands and final inventories. The initial provider failure stays separate from the recovery. |
| `natural-revision-probe/` | `natural_revision_probe.py score` verifies exactly which fields of each real logistics input changed, then compares effective plan differences to an independent unchanged-prompt repeat. |
| `game-team/` | `game_team.py extract` reconstructs the three CSV tables from the 18 native openings in `multi-model/game-team-runs/`. It compares original controller messages to the actual provider input, reads building orders and counts physical assets at tick 6,000. `game_team.py score` reproduces the seed and arm totals. Each opening has its original engine replay. |

The two handoff cohorts share workloads but use separate model receipts. Compare within a study using its paired denominator. The published release contains requests, final answers and usage counts. Both the full evidence archive and the compact reviewer archive include the 18 team-opening replays. With Matplotlib and NumPy installed, `python research/team_figure.py` rebuilds the full-match overlap trace, courier handoff plot, and native commissioning matrix.


The paper, its source and figures are in `paper/`. An earlier validation study included 147 newly measured native game sessions, 145 with online inference plus two resident-only references. The retained 608 genuine completions contain 57,638 prompt tokens and 10,197 generated tokens. A separate connectivity check is excluded. The new studies use a running llama.cpp service. Each call record includes the complete request, returned text, model and service fingerprint, token usage and elapsed time. The original Flash studies and the two response-replay pilots are identified separately in the paper.

## Verify the new results without a game or model

Run from the directory that contains this file, with Python 3.10 or newer. Rescoring uses the standard library. The figure scripts also require Matplotlib and NumPy.

```sh
python -B research/analyze_live.py
python -B research/analyze_live.py isolated
python -B research/analyze_deadlines.py
python -B research/analyze_occupancy.py
python -B research/analyze_games.py whole openings
python -B research/live_figure.py
python -B research/deadline_figure.py
python -B research/economy_figure.py
```

The checkpoint scorers reload each seed, role, expected cell, observed positions, release and deadline. The expected label belongs to the evaluator. Inspect the HTTP request body to see the information actually available to the model. The sign test uses nonzero seed-level differences. Scores from two couriers in one episode are dependent. The first calibration sample used 90 successful role installations for which native arrival followed installation. A selected policy that misses a deadline can still return the correct semantic answer.

| Study directory in `live-llm/` | Experimental unit and outcome |
| --- | --- |
| `confirmation/` | 18 new seeds paired across two arms. Three game instances could use the same service. First two and last two requests overlap in the overlap family. Four model calls, six possible physical arrivals per episode. |
| `isolated/` | Nine fresh seeds, three arms with rotated order. One game at a time accesses a dedicated two-slot model server. Other game processes can use the same host. |
| `deadlines/` | 18 further seeds, paired EDF and predicted coverage. One credit for two distinct requests. Calibration and all chosen windows are in the registration. |
| `occupancy/` | 12 fresh starts, each scored under earliest deadline, latest deadline, and predicted coverage. The native position stream must stay at the target for the public dwell time, with gaps above 10 ticks resetting the dwell. |
| `wake-openings/` | Two stock Rush starts, three wake policies. The first 4,500 game ticks are scored. Model outputs select a predicate. The shared resident policy plays every opening. |
| `crossfire/` | Two more stock Rush starts, two live economic arms and the original resident-only reference. The reference was specified after the four online matches began and before any terminal result. The game cap is 1,800 wall seconds. |

Check the registration and individual logs before pooling. An opening's planned time cap is its measurement horizon. It is not a full-match result. The six-field economic interpretation uses the same public definition for both subscribers. Strategy sets the reserve and logistics sets the harvester target according to the three-entry table in `research/live_economy.py`. Scripted resident skills handle game actions. Player Multi1 is the evaluated player. Crossfire request records are genuine; the underlying game launcher still identifies its resident base as scripted.

## Launch new native sessions

The companion native project is needed for gRPC, legal observations and the resident game skills. Set `OPENRA_RESEARCH_ROOT` and `PYTHONPATH` to its absolute root. The package includes the research code needed by the entry points, the engine locks, the patch files, two pinned compiled assembly sets and their hash manifests under `native-project/`. The upstream URLs and exact Git commits are in `configs/red_alert/engine*.lock.json` there. Populate the engine/wrapper working trees and their installed Red Alert content at the paths in the locks. Full games use the V6 assembly set, and civilian checkpoints use V7. The verifier checks the Git revision, patched sources and assemblies. The software-analysis steps above can run directly on this archive without rebuilding those components.

The measured weight file is a Qwen2.5-family 7.616B Q3_K_M GGUF with SHA-256 `cf44e402252ca8679d76e19ea20c20a56c2967e9376e3dddb7f031559bce5dac`. Supply a matching local file, llama.cpp and the Python dependencies `grpcio` and `protobuf` for the native adapter. Use the live model endpoint at port 33197 with the alias `local-qwen`. The dedicated secondary service uses port 33198. Both bind to localhost. The records contain the exact decoding settings (greedy, seed 407, enumerated valid JSON labels). The weight and the game assets are distributed separately by their owners.

The primary engine entry points are `research/live_confirmation.py OUTPUT`, `research/isolated_service.py OUTPUT` `research/deadline_study.py OUTPUT` and `research/occupancy_study.py OUTPUT`. Use fresh output directories. `research/economy_study.py`, `research/resident_reference.py` and `research/wake_openings.py` choose their output directories under `live-llm/`; use a fresh working copy for a rerun. The full-game adapter adds only a synchronous bookkeeping step that launches or collects nonblocking inference while the native controller observes the current tick. Wall timing is specific to hardware and concurrent workload. Fit the optional scheduling constants on a different set of sessions when testing a different machine.

## Build the paper

In `paper/` run `pdflatex main`, `bibtex main`, and `pdflatex main` twice. The PDF is the anonymous main-track manuscript. The numeric tables and paired rows are in `data/`. Original mission details are in `paper/mission-supplement.pdf`.





## What happens when a teammate changes strategy during inference?

From the unpacked archive run the following three offline commands. The original restricted interpreter, the 36 final model programs and four legal observations per seed reconstruct the program comparisons. The signed-project comparator reuses archived model decisions and scores 16 new native runs. The on-line comparison uses independent GLM calls in every arm and scores openings by native seed.

```
python -B research/natural_program_probe.py score
python -B research/capital_compatibility.py score
python -B research/online_revision_gate.py score
```


The later-game authority audit, comparison of reconsultation policies on two additional maps, and four-airport March replication have independent records under the same evidence directory. Recompute each with the following commands.

```sh
python -B research/midgame-handoff.py score
python -B research/online_gate_recovery.py score
```

The reconstructed unlocked-economy games, the uninterrupted stock-opening cohorts and the historical mechanism checks each have a separate registration or source cohort. The two original native observation streams under `unlocked-gate/fixture-sources` let the verifier check the exact tick and every asset type and count used to initialize the reconstructed games. Run the following commands on the extracted evidence.

```sh
python -B research/unlocked_gate_score.py score
python -B research/unlocked_effect.py history_score
python -B research/unlocked_effect.py previous_score
python -B research/unlocked_effect.py score
python -B research/natural_unlock_cohort.py score
python -B research/unlocked_gate_score.py score --out multi-model/model-extension/minimax-unlocked-gate
python -B research/unlocked_effect.py score --suite-dir multi-model/model-extension/minimax-unlocked-gate
python -B research/natural_unlock_cohort.py score --study natural-unlock-minimax
```

If a GLM study contains `snapshot-coverage.json`, use `python -B research/partial_glm.py unlocked-gate` or `python -B research/partial_glm.py natural-unlock-gate` for its native endpoints. The cutoff ledger lists every original assignment, including starts still awaiting service. The scorer writes the observed games, all registered pairs and bounds on the full assignment. Mechanism scorers use the available native records and report their coverage. The two MiniMax studies require all registered native reports.

The full archive contains the frozen manuscript under `paper/SuperAgent-OpenRA-ICAPS.pdf`. Its builder accepts `--main-pdf` to select that source file and `--allow-pending-glm` to capture an explicitly partial GLM cohort. The compact companion contains the extended tables and accompanies the separately supplied manuscript.

For the two MiniMax cohorts, run `python -B research/unlocked_directive_targets.py score --suite-dir multi-model/model-extension/STUDY` with `minimax-unlocked-gate` or `natural-unlock-minimax`. This exploratory check compares explicit harvester and refinery instructions with changed numeric plans after a rejection. The shared protocol records examples already seen when the check was designed.

For the two reconstructed cohorts, run `python -B research/unlocked_refresh_trace.py score --suite-dir multi-model/model-extension/STUDY`, using `unlocked-gate` or `minimax-unlocked-gate`. The scorer applies the documented selection rule and links qualifying receipts to their native observation sequences and paired game endpoints.

To carry forward the previously verified native and cloud studies from an existing full archive, pass `--base-archive PREVIOUS-FULL.zip` to the full builder. Every input file is checked against that archive's manifest. The new paper, study data and independent scorers come from the current source checkout. If the two historical native scenario observations are stored separately, set `UNLOCKED_FIXTURE_SOURCE` to their parent run directory.

For each of these four cohorts, run `python -B research/unlocked_program_effect.py score --suite-dir multi-model/model-extension/STUDY`, substituting `unlocked-gate`, `natural-unlock-gate`, `minimax-unlocked-gate`, or `natural-unlock-minimax`. This exploratory audit compares the recorded source digest against installation and execution records, using one result file per cohort.

Each new cohort includes a replay-index.json identifying the native replay by relative path and SHA-256 for each start. The full archive includes the replay files. The compact companion adds both arms of the first registered seed from each cohort when both replays exist and fit its limit. To build the full archive in the source checkout, set `UNLOCKED_GATE_RAW` and `NATURAL_UNLOCK_RAW` to the two original GLM run directories. Set `MINIMAX_UNLOCKED_GATE_RAW` and `NATURAL_UNLOCK_MINIMAX_RAW` to the corresponding MiniMax run directories. Each directory contains the seed-and-arm subdirectories.

To verify all archived checksums and rescore the tables in a temporary extraction, run `python -B research/model_extension_release.py --verify ARCHIVE.zip --work-dir SCRATCH`. Choose a local directory with sufficient free space for the extraction. When building the compact companion in the source checkout, use `python -B research/review_bundle.py --full FULL.zip --prior WAKE.zip --output COMPACT.zip --work-dir SCRATCH`. The verified candidate is copied atomically to its destination.
