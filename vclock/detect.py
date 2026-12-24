"""Find concurrent events: the serial baseline and the shared comparison kernel.

Every pair of events (i, j), i < j, is compared once. That is E(E-1)/2 pairs
and each comparison reads N clock entries, so the cost is O(E^2 * N).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Result:
    count: int                      # number of concurrent pairs
    per_event: np.ndarray           # per_event[i] = events concurrent with i
    pairs: np.ndarray | None = None  # (count x 2) index pairs, if asked for

    def same_as(self, other: "Result") -> bool:
        if (self.pairs is None) != (other.pairs is None):
            return False
        return (self.count == other.count
                and np.array_equal(self.per_event, other.per_event)
                and (self.pairs is None or np.array_equal(self.pairs, other.pairs)))


def compare_rows(clocks: np.ndarray, rows, per_event: np.ndarray, want_pairs: bool = False):
    """Compare each event i in `rows` with every later event j > i.

    Adds to `per_event` in place. Returns (count, list of pair arrays).
    The serial baseline and every parallel worker run exactly this function.
    """
    n, n_events = clocks.shape
    le_buf = np.empty(n_events, dtype=bool)
    ge_buf = np.empty(n_events, dtype=bool)
    tmp_buf = np.empty(n_events, dtype=bool)
    count, pairs = 0, []
    for i in rows:
        m = n_events - i - 1
        if m <= 0:
            continue
        le, ge, tmp = le_buf[:m], ge_buf[:m], tmp_buf[:m]
        le.fill(True)
        ge.fill(True)
        for k in range(n):
            mine, later = clocks[k, i], clocks[k, i + 1:]
            np.greater_equal(later, mine, out=tmp)
            np.logical_and(le, tmp, out=le)         # clock(i) <= clock(j) so far
            np.less_equal(later, mine, out=tmp)
            np.logical_and(ge, tmp, out=ge)         # clock(i) >= clock(j) so far
        np.logical_or(le, ge, out=tmp)
        np.logical_not(tmp, out=tmp)                # neither: concurrent
        c = int(np.count_nonzero(tmp))
        count += c
        per_event[i] += c
        per_event[i + 1:] += tmp
        if want_pairs and c:
            j = np.flatnonzero(tmp) + i + 1
            pairs.append(np.column_stack((np.full(c, i), j)))
    return count, pairs


def join_pairs(chunks) -> np.ndarray:
    if not chunks:
        return np.empty((0, 2), dtype=np.int64)
    a = np.concatenate(chunks).astype(np.int64)
    return a[np.lexsort((a[:, 1], a[:, 0]))]


def detect_serial(clocks: np.ndarray, want_pairs: bool = False) -> Result:
    per_event = np.zeros(clocks.shape[1], dtype=np.int64)
    count, pairs = compare_rows(clocks, range(clocks.shape[1]), per_event, want_pairs)
    return Result(count, per_event, join_pairs(pairs) if want_pairs else None)
