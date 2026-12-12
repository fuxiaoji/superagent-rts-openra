"""Compact gzip JSONL traces of policy-visible observations.

Only the sanitized view supplied by the caller is recorded. Sequence gaps mean
the controller did not record those sequence numbers; they say nothing about
hidden engine observations or hidden game state.
"""
from __future__ import annotations

import copy
import gzip
import json
import math
from pathlib import Path
from typing import Mapping


class GzipObservationTrace:
    """Write a single fresh-file, gzip-compressed JSONL observation trace."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents accidental overwrite of earlier evidence.
        self._raw = self.path.open("xb")
        try:
            self._gzip = gzip.GzipFile(fileobj=self._raw, mode="wb", compresslevel=3)
        except Exception:
            self._raw.close()
            self.path.unlink(missing_ok=True)
            raise
        self._closed = False
        self._count = 0
        self._first_tick = self._last_tick = None
        self._first_sequence = self._last_sequence = None
        self._skipped_sequences = 0
        self._episode_ids = set()

    def record(self, view: Mapping, wall_s: float, sequence: int) -> None:
        """Append a copied sanitized view and its controller-side metadata."""
        if self._closed:
            raise ValueError("trace is closed")
        if not isinstance(view, Mapping):
            raise ValueError("view must be a sanitized mapping")
        episode_id = view.get("episode_id")
        tick = view.get("tick")
        if not isinstance(episode_id, str) or not episode_id:
            raise ValueError("view episode_id must be a nonempty string")
        if type(tick) is not int or tick < 0:
            raise ValueError("view tick must be a nonnegative integer")
        if type(sequence) is not int or sequence < 0:
            raise ValueError("sequence must be a nonnegative integer")
        if self._last_sequence is not None and sequence <= self._last_sequence:
            raise ValueError("sequence must increase strictly")
        if isinstance(wall_s, bool) or not isinstance(wall_s, (int, float)) or not math.isfinite(wall_s) or wall_s < 0:
            raise ValueError("wall_s must be a finite nonnegative number")

        record = {
            "episode_id": episode_id,
            "tick": tick,
            "sequence": sequence,
            "wall_s": float(wall_s),
            "view": copy.deepcopy(dict(view)),
        }
        line = (json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        self._gzip.write(line)
        if self._first_tick is None:
            self._first_tick = tick
            self._first_sequence = sequence
        if self._last_sequence is not None:
            self._skipped_sequences += sequence - self._last_sequence - 1
        self._last_tick = tick
        self._last_sequence = sequence
        self._episode_ids.add(episode_id)
        self._count += 1

    def summary(self) -> dict:
        return {
            "path": str(self.path),
            "records": self._count,
            "first_tick": self._first_tick,
            "last_tick": self._last_tick,
            "first_sequence": self._first_sequence,
            "last_sequence": self._last_sequence,
            "skipped_sequences": self._skipped_sequences,
            "skipped_sequence_meaning": "not_observed_by_controller; not evidence of hidden engine state",
            "episode_ids": sorted(self._episode_ids),
            "compression": "gzip",
            "compression_level": 3,
            "closed": self._closed,
        }

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._gzip.close()
        finally:
            self._raw.close()
            self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False
