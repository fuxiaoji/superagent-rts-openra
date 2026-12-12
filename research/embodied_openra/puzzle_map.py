"""Flat nonviolent OpenRA checkpoint scene generated from the native map format.

The only playable entities are two stock unarmed civilian avatars. There is no
opposing player, no production, no resource generation and no attack action.
Logical checkpoints are external labels for cells on two independent boards.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import zipfile
import zlib
from pathlib import Path

from adapters.openra.runtime_lock import resolve_runtime

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "artifacts/red_alert/g0/20261111-native/source"
ENGINE = SOURCE / "OpenRA"
LOCK = ROOT / "configs/red_alert/engine.repair-v7.lock.json"
MAP_NAME = "civilian-checkpoints.oramap"
WIDTH, HEIGHT = 34, 20
PUZZLE_STARTS = {"A": [8, 8], "B": [24, 8]}
LABEL_OFFSETS = {
    "amber_circle": (-3, -3), "amber_square": (0, -3),
    "azure_circle": (3, -3), "azure_square": (-3, 3),
    "jade_circle": (0, 3), "jade_square": (3, 3),
}
PUZZLE_CHECKPOINTS = {
    role: {name: [start[0] + dx, start[1] + dy]
           for name, (dx, dy) in LABEL_OFFSETS.items()}
    for role, start in PUZZLE_STARTS.items()
}
ACTOR_TYPES = {"A": "c2", "B": "c3"}

YAML = """MapFormat: 12

RequiresMod: ra

Title: Civilian Checkpoint Puzzle

Author: Research

Tileset: TEMPERAT

MapSize: 34,20

Bounds: 1,1,32,18

Visibility: Lobby

Categories: Minigame

Players:
\tPlayerReference@Neutral:
\t\tName: Neutral
\t\tOwnsWorld: True
\t\tNonCombatant: True
\t\tFaction: allies
\tPlayerReference@Multi1:
\t\tName: Multi1
\t\tPlayable: True
\t\tFaction: allies

Actors:
\tBoardA: c2
\t\tOwner: Multi1
\t\tLocation: 8,8
\tBoardB: c3
\t\tOwner: Multi1
\t\tLocation: 24,8

Rules: puzzle-rules.yaml
"""

RULES = """World:
\t-SpawnStartingUnits:
\t-MapStartingLocations:
\tCrateSpawner:
\t\tCheckboxEnabled: False
\t\tCheckboxLocked: True
\t\tCheckboxVisible: False
Player:
\t-ConquestVictoryConditions:
\tPlayerResources:
\t\tDefaultCash: 0
\t\tDefaultCashDropdownLocked: True
\t\tDefaultCashDropdownVisible: False
C2:
\t-Wanders:
\t-ScaredyCat:
\t-AttackMove:
C3:
\t-Wanders:
\t-ScaredyCat:
\t-AttackMove:
"""


def map_binary() -> bytes:
    """OpenRA v2 tile data; clear temperate terrain and zero resources."""
    cells = WIDTH * HEIGHT
    return (struct.pack("<BHHIII", 2, WIDTH, HEIGHT, 17, 0, 17 + 3*cells)
            + struct.pack("<HB", 255, 0) * cells + b"\x00\x00" * cells)


def map_preview() -> bytes:
    # A valid PNG minimap; logical checkpoint shapes are only preview markers,
    # not game actors or rules.
    width, height = WIDTH * 4, HEIGHT * 4
    pixels = bytearray(bytes.fromhex("80a665") * width * height)
    colors = {"amber": bytes.fromhex("d9a441"), "azure": bytes.fromhex("4f8fc7"),
              "jade": bytes.fromhex("136c59")}
    for board in PUZZLE_CHECKPOINTS.values():
        for label, (x, y) in board.items():
            color, shape = label.split("_")
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    if shape == "circle" and dx*dx + dy*dy > 4:
                        continue
                    index = 3*((y*4+1+dy)*width + x*4+1+dx)
                    pixels[index:index+3] = colors[color]
    scanlines = b"".join(b"\x00" + pixels[i*width*3:(i+1)*width*3]
                         for i in range(height))
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind+data) & 0xffffffff))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))


def prepare_puzzle(workdir: Path) -> dict:
    workdir = Path(workdir).resolve()
    support = workdir / "support"
    map_path = support / "maps" / "ra" / "{DEV_VERSION}" / MAP_NAME
    map_path.parent.mkdir(parents=True, exist_ok=True)
    contents = (("map.yaml", YAML.encode("utf-8")), ("map.bin", map_binary()),
                ("map.png", map_preview()), ("puzzle-rules.yaml", RULES.encode("utf-8")))
    with zipfile.ZipFile(map_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in contents:
            info = zipfile.ZipInfo(name, date_time=(2026, 11, 20, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    engine_bin, runtime = resolve_runtime(ENGINE, lock_path=LOCK)
    metadata = {
        "map_path": str(map_path), "map_name": MAP_NAME,
        "map_uid": None, "map_sha256": hashlib.sha256(map_path.read_bytes()).hexdigest(),
        "source_root": str(SOURCE), "engine_dir": str(ENGINE),
        "engine_bin": str(engine_bin), "support_dir": str(support),
        "runtime_check": runtime,
        "launch_args": [f"Launch.Map={MAP_NAME}", "Launch.Bots=Multi1:rl-agent"],
        "roles": {r: {"actor_type": ACTOR_TYPES[r], "spawn": PUZZLE_STARTS[r],
                      "checkpoints": PUZZLE_CHECKPOINTS[r]} for r in PUZZLE_STARTS},
        "dimensions": [WIDTH, HEIGHT],
        "only_actor_types": list(ACTOR_TYPES.values()), "owner": "Multi1",
    }
    (workdir / "puzzle-map.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare_puzzle(args.out), indent=2))
