"""Correctness tests. Run with: python -m pytest"""

import json
import socket
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import pytest

from vclock.bugs import find_overtaking, find_races
from vclock.clock import VectorClock, concurrent, happens_before
from vclock.detect import detect_serial
from vclock.draw import build_graph, columns
from vclock.parallel import SCHEDULES, WorkerTeam, equal_work_chunks
from vclock.simulate import run_random, run_scenario
from vclock.trace import Trace, synthetic_trace
from vclock.web import make_server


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


# ---- faster comparison ----
def test_fast_comparison_identical_to_full():
    with WorkerTeam(3) as team:
        for n, e, seed in [(1, 30, 0), (2, 2, 1), (5, 700, 2), (16, 1500, 3)]:
            t = synthetic_trace(n, e, seed)
            clocks, owner = t.matrix(), t.owners()
            want = detect_serial(clocks, want_pairs=True)
            assert detect_serial(clocks, True, owner).same_as(want)
            for schedule in SCHEDULES:
                assert team.detect(clocks, schedule, want_pairs=True, owner=owner).same_as(want)


# ---- bug detection and causal delivery ----
def test_answer_overtakes_question_unless_delivery_is_causal():
    plain, causal = run_scenario("overtake"), run_scenario("overtake", causal=True)
    order = lambda t: [e.label for e in t.events if e.pid == 2]
    assert order(plain) == ["got answer", "got question", "read chat"]
    assert len(find_overtaking(plain)) == 1
    assert order(causal) == ["got question", "got answer", "read chat"]
    assert find_overtaking(causal) == []


@pytest.mark.parametrize("seed", range(4))
def test_causal_delivery_never_reorders_and_never_loses(seed):
    t = run_random(5, 25, p_send=0.6, seed=seed, max_delay=0.03, causal=True)
    assert find_overtaking(t) == []
    assert sum(e.kind == "send" for e in t.events) == sum(e.kind == "recv" for e in t.events)


def test_random_delays_do_reorder_without_causal_delivery():
    assert any(find_overtaking(run_random(5, 25, 0.6, s, max_delay=0.03)) for s in range(3))


def test_races_in_conflict_scenario():
    t = run_scenario("conflict")
    found = {frozenset((t.events[i].label + str(t.events[i].pid), t.events[j].label + str(t.events[j].pid)))
             for i, j, _ in find_races(t)}
    assert found == {frozenset(("write x=10", "write x=21")), frozenset(("read x0", "write x=21")),
                     frozenset(("write x=10", "read x1"))}


# ---- TCP nodes, each in its own process ----
@pytest.mark.parametrize("late", [0, 1, 2])
def test_tcp_nodes_even_if_one_starts_late(tmp_path, late):
    socks = [socket.create_server(("127.0.0.1", 0)) for _ in range(3)]
    peers = ",".join(f"127.0.0.1:{s.getsockname()[1]}" for s in socks)
    for s in socks:
        s.close()
    procs = []
    for i in sorted(range(3), key=lambda i: i == late):
        time.sleep(1.0 if i == late else 0)
        procs.append(subprocess.Popen([sys.executable, "-m", "vclock", "node", "--id", str(i), "--peers", peers,
                                       "--scenario", "textbook", "--out", str(tmp_path)], stdout=subprocess.DEVNULL))
    assert [p.wait(timeout=60) for p in procs] == [0, 0, 0]
    assert Trace.load(tmp_path / "textbook.json") == run_scenario("textbook")


# ---- dashboard ----
@pytest.mark.filterwarnings("ignore:.*multi-threaded.*:DeprecationWarning")
def test_dashboard_run():
    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(options):
        return urlopen(Request(base + "/api/run", json.dumps(options).encode(), {"Content-Type": "application/json"}))
    try:
        assert b"Vector Clocks" in urlopen(base).read()
        with pytest.raises(HTTPError):
            post({"processes": 1000})
        post({"scenario": "conflict"})
        for _ in range(200):
            state = json.load(urlopen(base + "/api/state?run=1&since=0"))
            if state["status"] != "running":
                break
            time.sleep(0.1)
        assert state["status"] == "done", state["error"]
        assert len(state["events"]) == 13 and state["report"]["concurrent"] == 14
        assert len(state["report"]["races"]) == 3
        assert b"<svg" in urlopen(base + "/api/graph.svg").read()
    finally:
        server.shutdown()
        server.server_close()
