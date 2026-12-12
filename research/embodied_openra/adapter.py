"""Real-clock, movement-only adapter for the isolated two-courier puzzle.

The public interface accepts only the role and checkpoint names defined by
the nonviolent puzzle map. A visit receipt records submission, while arrival
is determined exclusively from subsequent engine observations.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path

from .puzzle_map import PUZZLE_CHECKPOINTS, PUZZLE_STARTS, prepare_puzzle


def puzzle_layout():
    """Return a detached copy of the public, registered puzzle geometry."""
    return json.loads(json.dumps({
        "starts": PUZZLE_STARTS,
        "checkpoints": PUZZLE_CHECKPOINTS,
    }))


def _honor_engine_timer(process):
    """Honor this child's existing timer request, without changing simulation speed."""
    if os.name != "nt":
        return {"applied": False, "reason": "non_windows"}
    import ctypes
    from ctypes import wintypes

    class PowerState(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG),
                    ("StateMask", wintypes.ULONG)]

    api = ctypes.WinDLL("kernel32", use_last_error=True).SetProcessInformation
    api.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.restype = wintypes.BOOL
    # ProcessPowerThrottling: disallow IGNORE_TIMER_RESOLUTION for our own child.
    state = PowerState(1, 4, 0)
    ok = bool(api(wintypes.HANDLE(int(process._handle)), 4,
                  ctypes.byref(state), ctypes.sizeof(state)))
    return {"applied": ok, "control_mask": 4, "state_mask": 0,
            "error": None if ok else ctypes.get_last_error(),
            "scope": "own_engine_child_only"}


class PuzzleEnvironment:
    def __init__(self, workdir, port, *, seed=20261120, startup_timeout=150.0):
        self.workdir = Path(workdir).resolve()
        self.port = int(port)
        self.seed = int(seed)
        self.startup_timeout = float(startup_timeout)
        self.process = None
        self.bridge = None
        self.streams = []
        self.metadata = None
        self.actor_ids = {}
        self.roles = tuple(PUZZLE_STARTS)
        self.checkpoints = PUZZLE_CHECKPOINTS
        self.sequence = 0
        self.initial_tick = None
        self.episode_id = None
        self.last = None
        self.closed = False
        self.reset_count = 0

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()

    def start(self):
        """Launch only this puzzle world and bind the declared civilian actors."""
        if self.bridge is not None or self.closed:
            raise RuntimeError("puzzle environment cannot be started twice")
        # Delay the grpc dependency until an actual engine is launched.
        from adapters.openra.stream_bridge import StreamBridge

        startup_begin = time.monotonic()
        last_rpc_error = None
        phase = "preparing"
        timer_policy = None
        try:
            self.workdir.mkdir(parents=True, exist_ok=True)
            self.metadata = prepare_puzzle(self.workdir)
            self.roles = tuple(self.metadata["roles"])
            self.checkpoints = {role: data["checkpoints"] for role, data
                                in self.metadata["roles"].items()}
            actual_starts = {role: data["spawn"] for role, data
                             in self.metadata["roles"].items()}
            if (json.dumps(actual_starts, sort_keys=True) !=
                    json.dumps(PUZZLE_STARTS, sort_keys=True) or
                    json.dumps(self.checkpoints, sort_keys=True) !=
                    json.dumps(PUZZLE_CHECKPOINTS, sort_keys=True)):
                raise ValueError("prepared scenario geometry differs from registered puzzle")

            support = Path(self.metadata.get("support_dir", self.workdir / "support"))
            support.mkdir(parents=True, exist_ok=True)
            engine = Path(self.metadata["engine_dir"])
            dll = Path(self.metadata["engine_bin"]) / "OpenRA.dll"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", self.port))
            command = [
                "dotnet", str(dll), f"Engine.EngineDir={engine}",
                f"Engine.SupportDir={support}", "Game.Mod=ra", "Game.Platform=Null",
                f"Launch.Map={self.metadata['map_path']}", "Launch.Bots=Multi1:rl-agent",
                "Server.RecordReplays=True",
            ]
            if "launch_args" in self.metadata:
                command = [
                    "dotnet", str(dll), f"Engine.EngineDir={engine}",
                    f"Engine.SupportDir={support}", "Game.Mod=ra", "Game.Platform=Null",
                    *self.metadata["launch_args"], "Server.RecordReplays=True",
                ]
            env = os.environ.copy()
            env.update(
                RL_GRPC_PORT=str(self.port),
                DOTNET_ROLL_FORWARD="LatestMajor",
                DOTNET_CLI_TELEMETRY_OPTOUT="1",
                OPENRA_RESEARCH_SEED=str(self.seed),
                OPENRA_RESEARCH_TIMER_RESOLUTION_MS="1",
            )
            for name in ("engine.stdout.log", "engine.stderr.log"):
                self.streams.append((self.workdir / name).open("xb"))
            self.process = subprocess.Popen(
                command, cwd=engine, env=env, stdout=self.streams[0], stderr=self.streams[1],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            timer_policy = _honor_engine_timer(self.process)
            phase = "waiting_for_playing"
            self.bridge = StreamBridge(f"127.0.0.1:{self.port}", self.metadata["source_root"])
            deadline = time.monotonic() + self.startup_timeout
            while True:
                if self.process.poll() is not None:
                    raise RuntimeError(f"puzzle engine exited: {self.process.returncode}")
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"puzzle engine did not become ready within {self.startup_timeout:g}s; "
                                       f"last RPC error: {last_rpc_error}")
                try:
                    if self.bridge.get_state(timeout=1.0).phase == "playing":
                        break
                except Exception as exc:
                    last_rpc_error = f"{type(exc).__name__}: {exc}"
                time.sleep(0.1)
            phase = "waiting_for_observation"
            self.bridge.start()
            self.sequence, obs, received = self.bridge.wait_for_observation(timeout=10)
            phase = "binding_roles"
            self._bind_roles(obs)
            self.initial_tick = int(obs.tick)
            self.episode_id = obs.episode_id
            self.last = self._snapshot(obs, received)
            (self.workdir / "adapter-runtime.json").write_text(json.dumps({
                "map_uid": self.metadata.get("map_uid"),
                "seed": self.seed,
                "port": self.port,
                "engine_pid": self.process.pid,
                "engine_command": command,
                "role_actor_ids": self.actor_ids,
                "initial_observation": self.last,
                "only_action": "MOVE to declared checkpoint",
                "startup_wall_seconds": time.monotonic() - startup_begin,
                "timer_policy": timer_policy,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            return self
        except BaseException as exc:
            if self.workdir.is_dir():
                (self.workdir / "adapter-startup-failure.json").write_text(json.dumps({
                    "phase": phase, "port": self.port,
                    "startup_wall_seconds": time.monotonic() - startup_begin,
                    "timeout_seconds": self.startup_timeout,
                    "last_rpc_error": last_rpc_error,
                    "error": f"{type(exc).__name__}: {exc}",
                    "timer_policy": timer_policy,
                }, indent=2), encoding="utf-8")
            self.close()
            raise

    def _bind_roles(self, obs):
        """Resolve stable role identities from the map-declared civilian spawns."""
        for role, data in self.metadata["roles"].items():
            spawn = tuple(data["spawn"])
            matches = [u for u in obs.units if u.type.lower() == data["actor_type"].lower()
                       and (u.cell_x, u.cell_y) == spawn and not u.is_building
                       and not u.can_attack and u.speed > 0]
            if len(matches) != 1:
                raise RuntimeError(f"expected exactly one declared civilian for role {role}")
            self.actor_ids[role] = matches[0].actor_id
        if len(set(self.actor_ids.values())) != len(self.actor_ids):
            raise RuntimeError("scenario roles resolved to duplicate actors")

    def _snapshot(self, obs, received):
        if obs.done:
            raise RuntimeError("puzzle world ended before its measured episode horizon")
        if obs.episode_id != self.episode_id:
            raise RuntimeError("unexpected puzzle episode transition")
        if any(u.can_attack for u in obs.units):
            raise RuntimeError("unexpected armed unit in civilian puzzle")
        if obs.visible_enemies or obs.visible_enemy_buildings:
            raise RuntimeError("unexpected opposing actor in civilian puzzle")
        by_id = {u.actor_id: u for u in obs.units}
        positions = {}
        for role, actor_id in self.actor_ids.items():
            unit = by_id.get(actor_id)
            expected = self.metadata["roles"][role]["actor_type"]
            if unit is None or unit.type.lower() != expected.lower() or unit.can_attack:
                raise RuntimeError(f"declared civilian for role {role} disappeared or changed")
            positions[role] = [int(unit.cell_x), int(unit.cell_y)]
        tick = int(obs.tick) - self.initial_tick
        if tick < 0 or (self.last is not None and tick < self.last["tick"]):
            raise RuntimeError("non-monotonic puzzle game clock")
        return {
            "tick": tick,
            "engine_tick": int(obs.tick),
            "positions": positions,
            "received_monotonic": received,
        }

    def observe(self, timeout=2.0):
        """Return a new engine observation; typical cadence is five game ticks."""
        if self.closed or self.bridge is None:
            raise RuntimeError("puzzle environment not running")
        self.sequence, obs, received = self.bridge.wait_for_observation(
            after_sequence=self.sequence, timeout=timeout
        )
        self.last = self._snapshot(obs, received)
        return self.last

    def visit(self, role, checkpoint_id):
        """Queue one movement order for a declared civilian and named checkpoint."""
        if self.closed or self.bridge is None or self.last is None:
            raise RuntimeError("puzzle environment not running")
        if (not isinstance(role, str) or not isinstance(checkpoint_id, str) or
                role not in self.actor_ids or checkpoint_id not in self.checkpoints.get(role, {})):
            raise ValueError("unknown role or checkpoint")
        x, y = self.checkpoints[role][checkpoint_id]
        # No arbitrary coordinates, target actors, additional action types or
        # externally supplied actor identifiers can reach this command.
        pb = self.bridge.pb
        self.bridge.send([pb.Command(
            action=pb.MOVE, actor_id=self.actor_ids[role],
            target_x=int(x), target_y=int(y),
        )])
        return {"queued": True, "tick": self.last["tick"], "role": role,
                "checkpoint": checkpoint_id}

    def reset_episode(self, timeout=25.0):
        """Return both couriers to their declared spawns before re-basing the clock."""
        if self.closed or self.bridge is None or self.last is None:
            raise RuntimeError("puzzle environment not running")
        before = dict(self.last)
        spawns = {role: list(self.metadata["roles"][role]["spawn"]) for role in self.roles}
        pb = self.bridge.pb
        self.bridge.send([pb.Command(action=pb.MOVE, actor_id=self.actor_ids[role],
                                     target_x=spawns[role][0], target_y=spawns[role][1])
                          for role in self.roles])
        deadline = time.monotonic() + timeout
        settled_since = None
        while time.monotonic() < deadline:
            current = self.observe(timeout=min(2.0, max(0.01, deadline - time.monotonic())))
            if current["positions"] == spawns:
                if settled_since is None:
                    settled_since = current["engine_tick"]
                elif current["engine_tick"] - settled_since >= 20:
                    break
            else:
                settled_since = None
        else:
            raise TimeoutError("couriers did not settle at their registered spawns")
        self.initial_tick = self.last["engine_tick"]
        self.last = dict(self.last, tick=0)
        self.reset_count += 1
        with (self.workdir / "adapter-resets.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"reset_index": self.reset_count,
                                     "before": before, "after": self.last,
                                     "settled_since_engine_tick": settled_since}) + "\n")
        return self.last

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.bridge is not None:
                self.bridge.close()
        finally:
            try:
                if self.process is not None and self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=5)
            finally:
                for stream in self.streams:
                    stream.close()
