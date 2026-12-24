"""The vector clock itself and the happens-before comparison."""
from __future__ import annotations


class VectorClock:
    """Clock owned by process `pid` in a system of `n` processes.

    Rules (Fidge / Mattern, 1988):
      1. before every event a process adds 1 to its own entry;
      2. every message carries a copy of the sender's clock;
      3. on receive, take the element-wise maximum, then apply rule 1.
    """

    def __init__(self, pid: int, n: int):
        self.pid = pid
        self.v = [0] * n

    def tick(self) -> tuple[int, ...]:
        """Local or send event. Returns the timestamp of the event."""
        self.v[self.pid] += 1
        return tuple(self.v)

    def receive(self, stamp) -> tuple[int, ...]:
        """Receive event: merge the message's timestamp, then tick."""
        self.v = [max(a, b) for a, b in zip(self.v, stamp)]
        return self.tick()


def happens_before(a, b) -> bool:
    """a -> b: every entry of a is <= the entry in b, and they differ."""
    return all(x <= y for x, y in zip(a, b)) and tuple(a) != tuple(b)


def concurrent(a, b) -> bool:
    """a || b: neither event could have influenced the other."""
    return not happens_before(a, b) and not happens_before(b, a)
