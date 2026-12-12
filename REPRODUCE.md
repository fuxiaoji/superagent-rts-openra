# Reproduce the experiments

## Offline checks

Use Python 3.10 or later. The following auditors operate on archived observations and model receipts, without OpenRA or an inference endpoint.

```shell
cd consultation
python -B verify_cache_scope.py
python -B verify_native.py
python -B consultation.py --smoke
cd ..
python -B research/dispatch_sensitivity.py
```

- `verify_cache_scope.py` checks request provenance, cache scope, validity at commit, timing and native dwell. Compare with [`consultation/paired-inference.json`](consultation/paired-inference.json).
- `verify_native.py` checks the separate native comparison between rollout and budget reservation.
- `consultation.py --smoke` runs 12 engineering seeds of the scheduling simulation. The full command can write results in place, so run it in a scratch copy when retaining the frozen results.
- `dispatch_sensitivity.py` recounts calls during the matched portions of the 72 full games. Some historical scorers generate derived files. Use a working copy if you want to keep the checkout unchanged.

See the [archived study guide](docs/archived-reproduction.md) for historical experiment names, provenance and more commands. Run its archive-root commands from this repository root. Its paper compilation, binary, and full-archive references describe the original study bundle.

## Collect new native game runs

Use the pinned OpenRA and OpenRA-RL revisions in [`native-project/configs/red_alert/`](native-project/configs/red_alert/). The V6 lock corresponds to full games and the V7 lock to the civilian checkpoint tasks. Fetch the upstream repositories, apply the matching patch and build the pinned assemblies. Install the OpenRA Red Alert assets separately through OpenRA. Place the assemblies and source checkout in the locations described by the lock. The included runtime validation checks the engine revision, patch and expected assemblies.

Set `OPENRA_RESEARCH_ROOT` to the absolute `native-project/` directory and put the same path on `PYTHONPATH`; set `EVC_NATIVE_ROOT` to the compatible native adapter checkout when using the consultation acquisition scripts. The archived adapter uses `grpcio==1.75.1` and `protobuf==6.31.1`. Run the simulator and inference service with separate endpoints as specified by each study. New live model calls require a backend and its local credentials. The repository includes the archived replies for the offline checks.

The native entry point is [`native-project/scripts/red_alert/run_research_game.py`](native-project/scripts/red_alert/run_research_game.py). The [consultation study notes](consultation/README.md) describe replay of archived replies against the engine and the corresponding physical goal checks.
