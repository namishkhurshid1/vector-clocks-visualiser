"""Correctness tests. Run with: python -m pytest"""

import numpy as np
import pytest

from vclock.clock import VectorClock, concurrent, happens_before
from vclock.detect import detect_serial
from vclock.draw import build_graph, columns
from vclock.parallel import SCHEDULES, WorkerTeam, equal_work_chunks
from vclock.simulate import run_random, run_scenario
from vclock.trace import Trace, synthetic_trace


def reachable_pairs(trace):
    """Ground truth that never looks at a clock: follow the graph's edges."""
    n = len(trace.events)
    after = [[] for _ in range(n)]
    for i, j, _ in trace.edges():
        after[i].append(j)
    reach = np.zeros((n, n), dtype=bool)
    for s in range(n):
        stack = [s]
        while stack:
            for j in after[stack.pop()]:
                if not reach[s, j]:
                    reach[s, j] = True
                    stack.append(j)
    return reach


def concurrent_from_graph(trace):
    r = reachable_pairs(trace)
    n = len(r)
    return {(i, j) for i in range(n) for j in range(i + 1, n) if not r[i, j] and not r[j, i]}


# ---- the clock ----
def test_clock_rules():
    a, b = VectorClock(0, 2), VectorClock(1, 2)
    stamp = a.tick()
    b.tick()
    assert stamp == (1, 0)
    assert b.receive(stamp) == (1, 2)


def test_comparison():
    assert happens_before((1, 0), (1, 1))
    assert not happens_before((1, 1), (1, 1))
    assert concurrent((1, 0), (0, 1))


# ---- real processes ----
def test_textbook_clocks_match_hand_calculation():
    got = {e.label: e.clock for e in run_scenario("textbook").events}
    assert got == {"a": (1, 0, 0), "b": (2, 0, 0), "c": (3, 0, 0),
                   "d": (2, 1, 0), "e": (2, 2, 0), "f": (2, 3, 0),
                   "g": (0, 0, 1), "h": (2, 3, 2), "i": (2, 3, 3)}


def test_conflicting_writes_are_concurrent():
    ev = {e.label: e.clock for e in run_scenario("conflict").events}
    assert concurrent(ev["write x=1"], ev["write x=2"])
    assert happens_before(ev["write x=1"], ev["detect conflict"])


@pytest.mark.parametrize("n", [1, 2, 5])
def test_real_run_delivers_every_message_and_clocks_match_graph(n):
    t = run_random(n, steps=12, seed=n)
    sent = sorted(e.msg for e in t.events if e.kind == "send")
    assert sent == sorted(e.msg for e in t.events if e.kind == "recv")
    assert sum(e.kind != "recv" for e in t.events) == 12 * n
    assert {tuple(p) for p in detect_serial(t.matrix(), True).pairs} == concurrent_from_graph(t)


# ---- serial baseline against graph reachability ----
@pytest.mark.parametrize("seed", range(5))
def test_serial_matches_graph_reachability(seed):
    t = synthetic_trace(2 + seed, 150, seed)
    assert {tuple(p) for p in detect_serial(t.matrix(), True).pairs} == concurrent_from_graph(t)


# ---- parallel result must be identical to serial ----
@pytest.mark.parametrize("p", [1, 2, 4, 8])
def test_parallel_identical_to_serial(p):
    with WorkerTeam(p) as team:
        for n, e, seed in [(2, 2, 0), (3, 5, 1), (4, 101, 2), (8, 1000, 3), (16, 2000, 4)]:
            clocks = synthetic_trace(n, e, seed).matrix()
            want = detect_serial(clocks, want_pairs=True)
            for schedule in SCHEDULES:
                got = team.detect(clocks, schedule, want_pairs=True)
                assert got.same_as(want), (p, n, e, schedule)
                assert sum(team.stats.compared) == e * (e - 1) // 2


@pytest.mark.parametrize("e", [0, 1])
def test_tiny_inputs(e):
    clocks = np.zeros((3, e), dtype=np.int32)
    with WorkerTeam(2) as team:
        assert team.detect(clocks, want_pairs=True).same_as(detect_serial(clocks, want_pairs=True))


def test_unknown_schedule_is_rejected():
    with WorkerTeam(2) as team:
        with pytest.raises(ValueError):
            team.detect(np.zeros((2, 5), dtype=np.int32), "nonsense")


@pytest.mark.parametrize("e,k", [(1, 4), (10, 3), (10, 50), (5000, 64)])
def test_chunks_cover_every_row_once(e, k):
    rows = [i for a, b in equal_work_chunks(e, k) for i in range(a, b)]
    assert rows == list(range(e))


# ---- trace files and drawing ----
def test_save_and_load(tmp_path):
    t = synthetic_trace(3, 40, 1)
    t.save(tmp_path / "t.json")
    assert Trace.load(tmp_path / "t.json") == t


def test_every_edge_points_right():
    t = synthetic_trace(5, 120, 7)
    col = columns(t)
    assert all(col[i] < col[j] for i, j, _ in t.edges())


def test_graph_has_every_event_and_edge():
    t = synthetic_trace(3, 30, 2)
    src = build_graph(t).source
    assert src.count("->") == len(t.edges())
    assert all(f"id=e{i} " in src for i in range(30))
