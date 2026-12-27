"""Find concurrent events: the serial baseline and the shared comparison kernel.

Every pair of events (i, j), i < j, is compared once. That is E(E-1)/2 pairs
and the full comparison reads N clock entries, so the cost is O(E^2 * N).
The fast comparison needs only one entry per direction: O(E^2).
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


def compare_rows_fast(clocks: np.ndarray, owner: np.ndarray, rows, per_event: np.ndarray, want_pairs: bool = False):
    """Same result as compare_rows, reading 2 clock entries per pair instead of 2N.

    A process's own entry counts its events. So a -> b exactly when b's entry for
    a's process has reached a's own entry: b has "heard of" event a.
    `owner[j]` is the process of event j.
    """
    n_events = clocks.shape[1]
    own = clocks[owner, np.arange(n_events)]        # own[j] = event j's number in its process
    buf_a = np.empty(n_events, dtype=bool)
    buf_b = np.empty(n_events, dtype=bool)
    buf_k = np.empty(n_events, dtype=np.int32)
    count, pairs = 0, []
    for i in rows:
        m = n_events - i - 1
        if m <= 0:
            continue
        conc, before, known = buf_a[:m], buf_b[:m], buf_k[:m]
        np.less(clocks[owner[i], i + 1:], own[i], out=conc)                     # not i -> j
        np.take(clocks[:, i], owner[i + 1:], out=known, mode="clip")
        np.less(known, own[i + 1:], out=before)                                 # not j -> i
        np.logical_and(conc, before, out=conc)
        c = int(np.count_nonzero(conc))
        count += c
        per_event[i] += c
        per_event[i + 1:] += conc
        if want_pairs and c:
            pairs.append(np.column_stack((np.full(c, i), np.flatnonzero(conc) + i + 1)))
    return count, pairs


def join_pairs(chunks) -> np.ndarray:
    if not chunks:
        return np.empty((0, 2), dtype=np.int64)
    a = np.concatenate(chunks).astype(np.int64)
    return a[np.lexsort((a[:, 1], a[:, 0]))]


def detect_serial(clocks: np.ndarray, want_pairs: bool = False, owner: np.ndarray | None = None) -> Result:
    """Full comparison, or the fast one if `owner` is given."""
    per_event = np.zeros(clocks.shape[1], dtype=np.int64)
    rows = range(clocks.shape[1])
    if owner is None:
        count, pairs = compare_rows(clocks, rows, per_event, want_pairs)
    else:
        count, pairs = compare_rows_fast(clocks, owner, rows, per_event, want_pairs)
    return Result(count, per_event, join_pairs(pairs) if want_pairs else None)
