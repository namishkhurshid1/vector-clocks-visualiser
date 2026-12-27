"""Events, traces, and a deterministic trace generator for tests and benchmarks."""
from __future__ import annotations

import json
import random
from collections import deque
from dataclasses import asdict, dataclass

import numpy as np

from .clock import VectorClock


@dataclass
class Event:
    pid: int            # process where the event happened
    seq: int            # 1, 2, 3, ... inside that process
    kind: str           # "local", "send" or "recv"
    clock: tuple        # vector timestamp
    label: str = ""     # text shown in the graph
    msg: str = ""       # message id shared by a send and its receive
    peer: int = -1      # the other process, for send / recv

    @property
    def id(self) -> str:
        return f"P{self.pid}.{self.seq}"


@dataclass
class Trace:
    n: int              # number of processes
    events: list        # sorted by (pid, seq)

    def __post_init__(self):
        self.events.sort(key=lambda e: (e.pid, e.seq))

    def matrix(self) -> np.ndarray:
        """Clocks as an (n processes x E events) int32 matrix.

        One row per clock entry keeps the values that are compared together
        next to each other in memory.
        """
        return np.array([e.clock for e in self.events], dtype=np.int32).reshape(-1, self.n).T.copy()

    def owners(self) -> np.ndarray:
        """Process number of each event, in the same order as the columns of matrix()."""
        return np.array([e.pid for e in self.events], dtype=np.int32)

    def edges(self):
        """Direct happens-before edges as (i, j, kind): program order and messages."""
        sends = {e.msg: i for i, e in enumerate(self.events) if e.kind == "send"}
        out = []
        for i, e in enumerate(self.events):
            if i and self.events[i - 1].pid == e.pid:
                out.append((i - 1, i, "order"))
            if e.kind == "recv":
                out.append((sends[e.msg], i, "message"))
        return out

    def as_dict(self) -> dict:
        return {"n": self.n, "events": [asdict(e) for e in self.events]}

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.as_dict(), f, indent=1)

    @classmethod
    def load(cls, path) -> "Trace":
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d["n"], [Event(**{**e, "clock": tuple(e["clock"])}) for e in d["events"]])


def synthetic_trace(n: int, n_events: int, seed: int = 0, p_message: float = 0.5) -> Trace:
    """Build a valid trace of exactly `n_events` events in one process.

    The same seed always gives the same trace, which real processes cannot
    promise, so tests and benchmarks use this one.
    """
    rng = random.Random(seed)
    clocks = [VectorClock(i, n) for i in range(n)]
    inbox = [deque() for _ in range(n)]
    seq = [0] * n
    events = []
    for k in range(n_events):
        pid = rng.randrange(n)
        seq[pid] += 1
        r = rng.random()
        if inbox[pid] and r < p_message:
            src, msg, stamp = inbox[pid].popleft()
            events.append(Event(pid, seq[pid], "recv", clocks[pid].receive(stamp), msg=msg, peer=src))
        elif n > 1 and r < p_message + (1 - p_message) / 2:
            dst = rng.choice([q for q in range(n) if q != pid])
            stamp, msg = clocks[pid].tick(), f"m{k}"
            inbox[dst].append((pid, msg, stamp))
            events.append(Event(pid, seq[pid], "send", stamp, msg=msg, peer=dst))
        else:
            events.append(Event(pid, seq[pid], "local", clocks[pid].tick()))
    return Trace(n, events)
