"""Probe a real OpenRA stream without FastAdvance or any model calls.

Only a completed report with real observations can validate the game clock.
Synthetic transport/unit tests are separate from this command.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from adapters.openra.stream_bridge import StreamBridge
from adapters.openra.runtime_lock import resolve_runtime
from research.red_alert.g0_clock import analyze_clock_samples


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head(path):
    if not path.is_dir():
        return None
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path,
                            capture_output=True, text=True, timeout=10)
    return result.stdout.strip() if result.returncode == 0 else None


def record_window(bridge, duration_s, event_file, name):
    samples = []
    started = time.monotonic()
    seq = 0
    with event_file.open("a", encoding="utf-8") as log:
        while time.monotonic() - started < duration_s or len(samples) < 2:
            seq, obs, received = bridge.wait_for_observation(seq, timeout=5.0)
            sample = {"monotonic_s": received, "tick": obs.tick,
                      "episode_id": obs.episode_id,
                      "phase": "game_over" if obs.done else "playing"}
            samples.append(sample)
            log.write(json.dumps({"window": name, "sequence": seq, **sample}) + "\n")
            if obs.done:
                break
            time.sleep(0.1)
    return samples


def wait_for_engine(bridge, process, timeout_s):
    deadline = time.monotonic() + timeout_s
    last_error = None
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"engine exited: {process.returncode}; inspect engine logs")
        try:
            state = bridge.get_state(timeout=1.0)
            if state.phase == "playing":
                return state
        except Exception as exc:
            last_error = str(exc)
        time.sleep(0.2)
    raise TimeoutError(f"engine not playing: {last_error}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="pinned OpenRA-RL checkout")
    parser.add_argument("--engine-dir", type=Path, help="spawn native headless engine from this directory")
    parser.add_argument('--engine-bin', type=Path, help='directory containing the engine assemblies')
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=19999)
    parser.add_argument("--map", default="singles.oramap")
    parser.add_argument("--opponent", default="beginner")
    parser.add_argument("--seed", type=int, default=73001, help="local-game deterministic seed (int32)")
    parser.add_argument("--timer-resolution-ms", type=int, choices=(0, 1), default=1,
                        help="opt into Windows 1ms timer resolution; does not change game speed")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expected-tps", type=float, default=25.0)
    parser.add_argument("--tolerance", type=float, default=0.2)
    parser.add_argument("--window-seconds", type=float, default=3.0)
    parser.add_argument("--windows", type=int, default=3)
    parser.add_argument("--fake-think-seconds", type=float, default=6.0)
    parser.add_argument("--startup-timeout", type=float, default=45.0)
    parser.add_argument("--surrender", action="store_true", help="test terminal signal on our spawned engine only")
    parser.add_argument("--check-movement", action="store_true", help="issue one MOVE during fake planning on our engine")
    args = parser.parse_args()
    if not -(2**31) <= args.seed < 2**31:
        parser.error("seed must fit int32")
    if (not all(math.isfinite(x) for x in (args.expected_tps, args.tolerance, args.window_seconds,
                                         args.fake_think_seconds, args.startup_timeout))
            or args.expected_tps <= 0 or not 0 <= args.tolerance < 1
            or args.startup_timeout <= 0 or args.windows < 1
            or args.window_seconds < 2 or args.fake_think_seconds < 2):
        parser.error("use at least one window and at least two seconds per window/fake task")
    if args.engine_bin and not args.engine_dir:
        parser.error("--engine-bin requires --engine-dir")
    if (args.surrender or args.check_movement) and args.engine_dir is None:
        parser.error("action probes require an engine spawned by this probe")
    out = args.out.resolve()
    if not out.is_relative_to((ROOT / "artifacts/red_alert").resolve()):
        parser.error("output must be a new directory below research artifacts/red_alert")
    out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve()
    protocol = source / "openra_env/generated/rl_bridge_pb2.py"
    report = {"status": "started", "clock_passed": False, "g0_complete": False,
              "experimental_model_calls": 0, "fast_advance_calls": 0,
              "probe_version_sha256": sha(Path(__file__)),
              "source_root": str(source), "source_commit": git_head(source),
              "protocol_sha256": sha(protocol) if protocol.is_file() else None,
              "packages": {p: importlib.metadata.version(p) for p in ("grpcio", "protobuf")},
              "expected_tps": args.expected_tps, "tolerance": args.tolerance,
              "seed_requested": args.seed, "timer_resolution_ms": args.timer_resolution_ms,
              "evaluator_audit_enabled": True,
              "map": args.map, "opponent": args.opponent, "windows": []}
    lock_path = ROOT / "configs/red_alert/engine.g0.lock.json"
    if lock_path.is_file():
        report["engine_lock_at_start"] = json.loads(lock_path.read_text(encoding="utf-8"))
        report["engine_lock_sha256_at_start"] = sha(lock_path)
    process = None
    bridge = None
    streams = []
    try:
        if args.engine_dir:
            engine = args.engine_dir.resolve()
            engine_bin, runtime_check = resolve_runtime(engine, args.engine_bin)
            dll = engine_bin / "OpenRA.dll"
            if not dll.is_file():
                dll = None
            if dll is None:
                raise FileNotFoundError(f"no built OpenRA.dll under {engine}")
            with socket.socket() as port_check:
                port_check.bind((args.host, args.port))
            (out / "support").mkdir()
            command = ["dotnet", str(dll), f"Engine.EngineDir={engine}",
                       f"Engine.SupportDir={out / 'support'}", "Game.Mod=ra", "Game.Platform=Null",
                       f"Launch.Map={args.map}", f"Launch.Bots=Multi1:rl-agent,Multi0:{args.opponent}",
                       "Server.RecordReplays=True"]
            env = os.environ.copy()
            env.update(RL_GRPC_PORT=str(args.port), DOTNET_ROLL_FORWARD="LatestMajor",
                       DOTNET_CLI_TELEMETRY_OPTOUT="1", OPENRA_RESEARCH_SEED=str(args.seed),
                       OPENRA_RESEARCH_AUDIT="1",
                       OPENRA_RESEARCH_TIMER_RESOLUTION_MS=str(args.timer_resolution_ms))
            streams = [(out / name).open("wb") for name in ("engine.stdout.log", "engine.stderr.log")]
            process = subprocess.Popen(command, cwd=engine, env=env, stdout=streams[0], stderr=streams[1],
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            report.update(runtime_check=runtime_check, engine_dir=str(engine), engine_bin=str(engine_bin), engine_commit=git_head(engine),
                          engine_dll_sha256=sha(dll), engine_pid=process.pid, engine_command=command)
        bridge = StreamBridge(f"{args.host}:{args.port}", source)
        wait_for_engine(bridge, process, args.startup_timeout)
        bridge.start()
        bridge.wait_for_observation(timeout=10.0)
        for index in range(args.windows):
            samples = record_window(bridge, args.window_seconds, out / "clock.jsonl", f"idle-{index}")
            result = analyze_clock_samples(samples, args.expected_tps, args.tolerance)
            result["window"] = f"idle-{index}"
            report["windows"].append(result)
        movement = {"requested": args.check_movement, "observed": False}
        if args.check_movement:
            _, latest, _ = bridge.wait_for_observation(timeout=5)
            unit = next((u for u in latest.units if not u.is_building and u.speed > 0), None)
            if unit is not None:
                before = (unit.cell_x, unit.cell_y)
                target = (min(latest.map_info.width - 1, max(0, before[0] + 6)), before[1])
                bridge.send([bridge.pb.Command(action=bridge.pb.MOVE, actor_id=unit.actor_id,
                                                target_x=target[0], target_y=target[1])])
                movement.update(actor_id=unit.actor_id, before=list(before), target=list(target))
            else:
                movement["reason"] = "no mobile own unit in observation"
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(threading.Event().wait, args.fake_think_seconds) for _ in range(2)]
            samples = record_window(bridge, args.fake_think_seconds, out / "clock.jsonl", "fake-planners")
            result = analyze_clock_samples(samples, args.expected_tps, args.tolerance)
            result["window"] = "fake-planners"
            report["windows"].append(result)
            for task in tasks:
                task.result()
        if movement.get("actor_id"):
            _, latest, _ = bridge.wait_for_observation(timeout=5)
            moved = next((u for u in latest.units if u.actor_id == movement["actor_id"]), None)
            if moved is not None:
                movement["after"] = [moved.cell_x, moved.cell_y]
                movement["observed"] = movement["after"] != movement["before"]
        report["movement_during_fake_planning"] = movement
        report["clock_passed"] = all(row["passed"] for row in report["windows"])
        report["surrender_terminal_checked"] = False
        if args.surrender:
            terminal_seq = bridge.sequence
            bridge.send([bridge.pb.Command(action=bridge.pb.SURRENDER)])
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    terminal_seq, terminal_obs, _ = bridge.wait_for_observation(terminal_seq, timeout=0.3)
                    if terminal_obs.done:
                        report.update(surrender_terminal_checked=True, terminal_result=terminal_obs.result,
                                      terminal_tick=terminal_obs.tick, terminal_source="observation")
                        break
                except (TimeoutError, EOFError):
                    pass
                # GetState is evaluator-only. It can race with world disposal at terminal.
                try:
                    state = bridge.get_state(timeout=0.5)
                    if state.phase == "game_over":
                        report.update(surrender_terminal_checked=True, terminal_winner=state.winner,
                                      terminal_tick=state.tick, terminal_source="evaluator_state")
                        break
                except Exception as exc:
                    report["terminal_state_query_error"] = str(exc)
        report["status"] = "passed_clock_probe" if report["clock_passed"] else "failed_clock_probe"
        if args.surrender and not report["surrender_terminal_checked"]:
            report["status"] = "failed_terminal_probe"
        if args.check_movement and not movement["observed"]:
            report["status"] = "failed_movement_probe"
        report["limitations"] = ["not a model-performance experiment", "seed/visibility require separate audit comparison",
                                 "surrender, if enabled, is not a completed competitive match",
                                 "fake planners simulate waiting, not measured LLM computation"]
    except Exception as exc:
        report.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        if bridge is not None:
            try:
                state = bridge.get_state(timeout=1)
                report["state_at_failure"] = {"tick": state.tick, "phase": state.phase,
                                              "episode_id": state.episode_id}
            except Exception:
                pass
    finally:
        if bridge is not None:
            try:
                bridge.close()
            except Exception as exc:
                report.update(status="failed_cleanup", cleanup_error=str(exc))
        if process is not None:
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                    report["engine_shutdown"] = "natural_after_stream_close"
                except subprocess.TimeoutExpired:
                    process.terminate()
                    report["engine_shutdown"] = "terminated_after_close_timeout"
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                        report["engine_shutdown"] = "killed_after_terminate_timeout"
            report["engine_exit_code"] = process.returncode
        for stream in streams:
            stream.close()
        report["replay_files"] = [{"path": str(p.relative_to(out)), "bytes": p.stat().st_size,
                                   "sha256": sha(p)} for p in sorted((out / "support").rglob("*.orarep"))]
        write_json(out / "report.json", report)
    print(json.dumps({"status": report["status"], "clock_passed": report["clock_passed"],
                      "report": str(out / "report.json"), "error": report.get("error")}, ensure_ascii=True))
    return 0 if report["status"] == "passed_clock_probe" else 1


if __name__ == "__main__":
    raise SystemExit(main())
