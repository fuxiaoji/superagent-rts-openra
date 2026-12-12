"""Continuous gRPC stream adapter; never invokes FastAdvance."""
import importlib.util
import queue
import threading
import time
from pathlib import Path
import grpc


def load_protocol(source_root):
    path = Path(source_root) / "openra_env/generated/rl_bridge_pb2.py"
    spec = importlib.util.spec_from_file_location("openra_rl_bridge_pb2", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StreamBridge:
    def __init__(self, address, source_root):
        self.pb = load_protocol(source_root)
        self.channel = grpc.insecure_channel(address, options=[
            ("grpc.max_receive_message_length", 64 * 1024 * 1024)])
        self._stream = self.channel.stream_stream(
            "/openra.rl.RLBridge/GameSession", request_serializer=self.pb.AgentAction.SerializeToString,
            response_deserializer=self.pb.GameObservation.FromString)
        self._get_state = self.channel.unary_unary(
            "/openra.rl.RLBridge/GetState", request_serializer=self.pb.StateRequest.SerializeToString,
            response_deserializer=self.pb.GameState.FromString)
        self._queue = queue.Queue(maxsize=32)
        self._condition = threading.Condition()
        self._rpc = None
        self.thread = None
        self.closed = False
        self.error = None
        self.sequence = 0
        self.last_observation = None
        self.received_monotonic = None

    def _requests(self):
        while True:
            item = self._queue.get()
            if item is None or self.closed:
                return
            yield item

    def start(self):
        with self._condition:
            if self.closed or self.thread is not None:
                raise RuntimeError("bridge closed or already started")
            self._queue.put(self.pb.AgentAction())
            self._rpc = self._stream(self._requests())
            self.thread = threading.Thread(target=self._receive, daemon=True)
            self.thread.start()
        return self

    def _receive(self):
        try:
            for observation in self._rpc:
                with self._condition:
                    self.sequence += 1
                    self.last_observation = observation
                    self.received_monotonic = time.monotonic()
                    self._condition.notify_all()
            with self._condition:
                if not self.closed:
                    self.error = EOFError("observation stream ended")
                self._condition.notify_all()
        except Exception as exc:
            with self._condition:
                if not self.closed:
                    self.error = exc
                self._condition.notify_all()

    def wait_for_observation(self, after_sequence=0, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while self.sequence <= after_sequence:
                if self.error:
                    raise self.error
                if self.closed:
                    raise RuntimeError("bridge closed")
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise TimeoutError("observation timed out")
                self._condition.wait(remaining)
            return self.sequence, self.last_observation, self.received_monotonic

    def send(self, commands):
        commands = list(commands)
        valid = set(self.pb.ActionType.values()) - {self.pb.FAST_ADVANCE}
        if any(command.action not in valid for command in commands):
            raise ValueError("unknown or FAST_ADVANCE action")
        with self._condition:
            if self.closed or self.thread is None:
                raise RuntimeError("bridge not running")
            if self.error:
                raise self.error
            observation = self.last_observation
            if observation is None:
                raise RuntimeError("no observation available for command validation")
            own = {actor.actor_id for actor in (*observation.units, *observation.buildings)}
            visible = own | {actor.actor_id for actor in
                             (*observation.visible_enemies, *observation.visible_enemy_buildings)}
            for command in commands:
                if command.actor_id and command.actor_id not in own:
                    raise ValueError("actor_id is not owned in latest observation")
                if command.target_actor_id and command.target_actor_id not in visible:
                    raise ValueError("target_actor_id is not visible in latest observation")
            self._queue.put_nowait(self.pb.AgentAction(commands=commands))

    def get_state(self, session_id="", timeout=5.0):
        return self._get_state(self.pb.StateRequest(session_id=session_id), timeout=timeout)

    def close(self):
        with self._condition:
            if self.closed:
                return
            self.closed = True
            # Discard unsent commands when closing; never drain them into a new game.
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            self._queue.put_nowait(None)
            if self._rpc is not None:
                self._rpc.cancel()
            self._condition.notify_all()
        self.channel.close()
        if self.thread is not None:
            self.thread.join(timeout=5.0)
            if self.thread.is_alive():
                raise RuntimeError("stream receiver failed to stop")
