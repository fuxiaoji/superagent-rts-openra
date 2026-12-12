"""Measured DeepSeek calls for the read-only spreadsheet report study."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

MODEL = "deepseek-flash"
MAX_OUTPUT = 384
# This reserve covers a 12k-token input and 384 output tokens at peak price.
RESERVE = 0.028


class ReportClient:
    def __init__(self, ledger: Path, budget: float):
        self.ledger = ledger
        self.limit = min(30.0, budget)
        self.lock = threading.Lock()
        self.spent = 0.0
        self.pending = 0.0
        self.calls = 0
        self.blocked = None
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        if ledger.exists():
            raise ValueError("Use a fresh ledger for each batch")
        self.key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not self.key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")

    def _write(self, record):
        with self.ledger.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def complete(self, system, prompt, context):
        body = dict(model=MODEL, thinking={"type": "disabled"},
                    max_tokens=MAX_OUTPUT, temperature=0,
                    response_format={"type": "json_object"},
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": prompt}])
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 10000:
            raise ValueError("Report prompt too long for reserved budget")
        with self.lock:
            if self.blocked or self.spent + self.pending + RESERVE > self.limit:
                return {"error": self.blocked or "budget", "latency": 0}
            self.calls += 1
            number = self.calls
            self.pending += RESERVE
            self._write(dict(event="dispatch", call=number, context=context,
                             model=MODEL, request=body, timestamp=time.time(),
                             reserved=RESERVE))
        start = time.monotonic()
        result = {}
        cost = RESERVE
        try:
            req = urllib.request.Request("https://api.deepseek.com/chat/completions",
                                         data=encoded, method="POST",
                                         headers={"Authorization": "Bearer " + self.key,
                                                  "Content-Type": "application/json"})
            # Standard HTTPS directly to the configured service. This avoids
            # inheriting a previously observed dead localhost proxy.
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=35) as response:
                payload = json.load(response)
            usage = payload["usage"]
            cost = (usage["prompt_tokens"] * 2 + usage["completion_tokens"] * 8) / 1e6
            choice = payload["choices"][0]
            result = dict(content=choice["message"]["content"],
                          finish_reason=choice["finish_reason"], usage=usage,
                          returned_model=payload.get("model"))
        except urllib.error.HTTPError as exc:
            result = {"error": f"HTTP {exc.code}"}
            if exc.code in (401, 402, 403):
                with self.lock:
                    self.blocked = result["error"]
        except Exception as exc:
            result = {"error": type(exc).__name__}
        result.update(call=number, latency=time.monotonic()-start, cost_upper=cost)
        with self.lock:
            self.pending -= RESERVE
            self.spent += cost
            self._write(dict(event="result", timestamp=time.time(), **result))
        return result
