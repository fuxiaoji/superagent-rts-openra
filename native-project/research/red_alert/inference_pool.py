"""Bounded asynchronous provider calls; no token or monetary budget accounting."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock
from time import monotonic


class InferencePool:
    def __init__(self, provider, max_inflight, max_calls):
        if not callable(provider):
            raise TypeError('provider must be callable')
        if (type(max_inflight) is not int or type(max_calls) is not int
                or max_inflight < 1 or max_calls < 0):
            raise ValueError('limits must be integers in range')
        self.provider = provider
        self.max_inflight = max_inflight
        self.max_calls = max_calls
        self._executor = ThreadPoolExecutor(max_workers=max_inflight)
        self._lock = Lock()
        self._records = {}
        self._completed = []
        self._inflight = 0
        self._calls = 0
        self._closed = False

    def submit(self, request_id, task_id, task_version, payload):
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError('request_id must be a nonempty string')
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError('task_id must be a nonempty string')
        if type(task_version) is not int or task_version < 0:
            raise ValueError('task_version must be a nonnegative integer')
        with self._lock:
            if self._closed:
                raise RuntimeError('pool closed')
            if request_id in self._records:
                raise ValueError('duplicate request_id')
            if self._inflight >= self.max_inflight:
                return False
            if self._calls >= self.max_calls:
                return False
            request = deepcopy(payload)
            record = dict(request_id=request_id, task_id=task_id, task_version=task_version,
                          submitted_monotonic=monotonic(), started_monotonic=None,
                          finished_monotonic=None, discarded=False)
            self._records[request_id] = record
            self._inflight += 1
            self._calls += 1
            try:
                self._executor.submit(self._run, request_id, request)
            except Exception:
                self._inflight -= 1
                self._calls -= 1
                del self._records[request_id]
                raise
            return True

    def _run(self, request_id, payload):
        with self._lock:
            self._records[request_id]['started_monotonic'] = monotonic()
        try:
            response = self.provider(payload)
            outcome = {'response': response, 'exception': None}
        except Exception as exc:
            outcome = {'response': None, 'exception': exc}
        with self._lock:
            record = self._records[request_id]
            record.update(outcome, finished_monotonic=monotonic())
            self._inflight -= 1
            self._completed.append(request_id)

    def discard(self, request_id):
        with self._lock:
            if request_id not in self._records:
                return False
            self._records[request_id]['discarded'] = True
            return True

    def poll(self):
        with self._lock:
            results = []
            for key in self._completed:
                result = dict(self._records[key])
                if result['exception'] is None:
                    result['response'] = deepcopy(result['response'])
                results.append(result)
            self._completed.clear()
            return results

    def close(self, wait=False):
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=False)
