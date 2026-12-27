"""Parallel detection of concurrent events with a team of worker processes.

  Partition      one task per row i of the upper triangle (i against all j > i)
  Communicate    clocks are read-only in shared memory; workers only send back totals
  Agglomerate    rows are grouped into chunks (`block`, `cyclic` or `dynamic`)
  Map            one worker process per rank; `dynamic` chunks go to whoever is free

Processes are used instead of threads because of Python's global interpreter lock.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import time
import traceback
from dataclasses import dataclass, field
from multiprocessing import resource_tracker, shared_memory

import numpy as np

from .detect import Result, compare_rows, compare_rows_fast, join_pairs

SCHEDULES = ("block", "cyclic", "dynamic")


@dataclass
class Stats:
    """What each worker did in the last run."""
    seconds: float = 0.0
    busy: list = field(default_factory=list)     # seconds in the kernel, per worker
    compared: list = field(default_factory=list)  # pairs compared, per worker

    @property
    def imbalance(self) -> float:
        """lambda = largest share of pairs / mean share. 1.0 is perfect."""
        mean = sum(self.compared) / len(self.compared)
        return max(self.compared) / mean if mean else 1.0


def equal_work_chunks(n_events: int, n_chunks: int) -> list:
    """Cut rows 0..E into contiguous ranges holding about the same number of pairs.

    Row i costs E-1-i comparisons, so early ranges get few rows and late ones many.
    """
    done = np.cumsum(np.arange(n_events - 1, -1, -1, dtype=np.int64))
    total = int(done[-1]) if n_events else 0
    targets = [total * k / n_chunks for k in range(1, n_chunks)]
    cuts = [0] + [int(np.searchsorted(done, t)) + 1 for t in targets] + [n_events]
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


def _my_rows(rank, size, n_events, schedule, chunks, counter):
    """Yield the row ranges that this worker has to compare."""
    if schedule == "block":
        yield range(rank * n_events // size, (rank + 1) * n_events // size)
    elif schedule == "cyclic":
        yield range(rank, n_events, size)
    else:
        while True:
            with counter.get_lock():        # the only lock: take the next chunk number
                k = counter.value
                counter.value += 1
            if k >= len(chunks):
                return
            yield range(*chunks[k])


def _run_job(rank, size, counter, job):
    name, shape, fast, schedule, chunks, want_pairs = job
    shm = shared_memory.SharedMemory(name=name)
    block = np.ndarray(shape, dtype=np.int32, buffer=shm.buf)
    clocks, owner = (block[:-1], block[-1]) if fast else (block, None)
    try:
        n_events = shape[1]
        per_event = np.zeros(n_events, dtype=np.int64)   # private, so no locking
        count, compared, busy, pairs = 0, 0, 0.0, []
        for rows in _my_rows(rank, size, n_events, schedule, chunks, counter):
            t = time.perf_counter()
            if fast:
                c, found = compare_rows_fast(clocks, owner, rows, per_event, want_pairs)
            else:
                c, found = compare_rows(clocks, rows, per_event, want_pairs)
            busy += time.perf_counter() - t
            count += c
            pairs += found
            compared += len(rows) * (n_events - 1) - sum(rows)
        return count, per_event, join_pairs(pairs) if want_pairs else None, busy, compared
    finally:
        del block, clocks, owner        # shared memory cannot close while arrays use it
        shm.close()


def _worker_main(rank, size, conn, counter):
    conn.send("ready")
    while True:
        job = conn.recv()
        if job is None:
            return
        try:
            conn.send(("ok", _run_job(rank, size, counter, job)))
        except Exception:
            conn.send(("error", traceback.format_exc()))


class WorkerTeam:
    """`p` worker processes that stay alive between runs. Use as a context manager."""

    def __init__(self, p: int):
        if p < 1:
            raise ValueError("p must be at least 1")
        self.p, self.stats = p, Stats()
        t = time.perf_counter()
        if os.name == "posix":
            # Start Python's shared-memory tracker first so that all workers share
            # it. Otherwise each worker starts its own, which frees memory twice.
            resource_tracker.ensure_running()
        self._counter = mp.Value("q", 0)
        self._conns, self._procs = [], []
        for rank in range(p):
            ours, theirs = mp.Pipe()
            proc = mp.Process(target=_worker_main, args=(rank, p, theirs, self._counter), daemon=True)
            proc.start()
            theirs.close()
            self._conns.append(ours)
            self._procs.append(proc)
        for c in self._conns:
            c.recv()
        self.startup_seconds = time.perf_counter() - t

    def detect(self, clocks: np.ndarray, schedule: str = "dynamic", want_pairs: bool = False,
               chunks_per_worker: int = 16, owner: np.ndarray | None = None) -> Result:
        """Full comparison, or the fast one if `owner` (process of each event) is given."""
        if schedule not in SCHEDULES:
            raise ValueError(f"schedule must be one of {SCHEDULES}")
        n_events = clocks.shape[1]
        if n_events < 2:
            empty = np.empty((0, 2), dtype=np.int64) if want_pairs else None
            return Result(0, np.zeros(n_events, dtype=np.int64), empty)
        start = time.perf_counter()
        fast = owner is not None
        shape = (clocks.shape[0] + fast, n_events)          # the fast version adds a row of owners
        shm = shared_memory.SharedMemory(create=True, size=shape[0] * n_events * 4)
        try:
            shared = np.ndarray(shape, dtype=np.int32, buffer=shm.buf)
            shared[:clocks.shape[0]] = clocks
            if fast:
                shared[-1] = owner
            del shared
            chunks = equal_work_chunks(n_events, chunks_per_worker * self.p) if schedule == "dynamic" else []
            self._counter.value = 0
            for c in self._conns:
                c.send((shm.name, shape, fast, schedule, chunks, want_pairs))
            replies = [c.recv() for c in self._conns]
        finally:
            shm.close()
            shm.unlink()
        for status, value in replies:
            if status == "error":
                raise RuntimeError(f"worker failed:\n{value}")
        parts = [value for _, value in replies]
        result = Result(                                    # the reduction step
            count=sum(x[0] for x in parts),
            per_event=np.sum([x[1] for x in parts], axis=0),
            pairs=join_pairs([x[2] for x in parts]) if want_pairs else None)
        self.stats = Stats(time.perf_counter() - start, [x[3] for x in parts], [x[4] for x in parts])
        return result

    def close(self):
        for c in self._conns:
            try:
                c.send(None)
            except OSError:
                pass
        for p in self._procs:
            p.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
