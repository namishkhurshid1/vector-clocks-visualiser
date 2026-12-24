"""Run real operating-system processes that exchange messages.

Each simulated node is a separate process with private memory. The only way
one node learns about another is a message in its inbox (a multiprocessing
queue, i.e. an OS pipe), and every message carries the sender's vector clock.
"""
from __future__ import annotations

import multiprocessing as mp
import random
import time
import traceback
from collections import defaultdict, deque

from .clock import VectorClock
from .trace import Event, Trace

TIMEOUT = 60  # seconds without progress before a run is declared stuck
DONE = "__done__"

# Scripted runs. Steps: ("local", label), ("send", to, label), ("recv", from, label)
SCENARIOS = {
    # Small enough to check every clock by hand on the board.
    "textbook": [
        [("local", "a"), ("send", 1, "b"), ("local", "c")],
        [("recv", 0, "d"), ("local", "e"), ("send", 2, "f")],
        [("local", "g"), ("recv", 1, "h"), ("local", "i")],
    ],
    # Two clients update the same key without seeing each other's write.
    # The replica can tell this is a conflict because the writes are concurrent.
    "conflict": [
        [("local", "read x"), ("local", "write x=1"), ("send", 2, "put x=1"), ("recv", 2, "told of conflict")],
        [("local", "read x"), ("local", "write x=2"), ("send", 2, "put x=2"), ("recv", 2, "told of conflict")],
        [("recv", 0, "store x=1"), ("recv", 1, "store x=2"), ("local", "detect conflict"),
         ("send", 0, "notify"), ("send", 1, "notify")],
    ],
}


class _Node:
    """State of one process: its clock, its inbox and its event log."""

    def __init__(self, pid, inboxes):
        self.pid, self.inboxes = pid, inboxes
        self.clock = VectorClock(pid, len(inboxes))
        self.log, self.sent = [], 0
        self.pending = defaultdict(deque)   # messages that arrived early, by sender

    def _record(self, kind, clock, label, msg="", peer=-1):
        self.log.append(Event(self.pid, len(self.log) + 1, kind, clock, label, msg, peer))

    def local(self, label=""):
        self._record("local", self.clock.tick(), label)

    def send(self, dst, label=""):
        stamp = self.clock.tick()
        self.sent += 1
        msg = f"P{self.pid}#{self.sent}"
        self.inboxes[dst].put((self.pid, msg, stamp))
        self._record("send", stamp, label, msg, dst)

    def deliver(self, src, msg, stamp, label=""):
        self._record("recv", self.clock.receive(stamp), label, msg, src)

    def recv_from(self, src, label=""):
        while not self.pending[src]:
            s, msg, stamp = self.inboxes[self.pid].get(timeout=TIMEOUT)
            self.pending[s].append((msg, stamp))
        self.deliver(src, *self.pending[src].popleft(), label)


def _run_script(node, script):
    for op, *args in script:
        {"local": node.local, "send": node.send, "recv": node.recv_from}[op](*args)


def _run_random(node, steps, p_send, seed):
    rng = random.Random(f"{seed}-{node.pid}")
    others = [q for q in range(len(node.inboxes)) if q != node.pid]
    inbox = node.inboxes[node.pid]
    waiting = len(others)               # peers that have not said DONE yet

    def handle(item):
        nonlocal waiting
        if item[1] == DONE:
            waiting -= 1
        else:
            node.deliver(*item)

    for _ in range(steps):
        time.sleep(rng.random() * 0.01)  # lets the processes interleave
        while not inbox.empty():
            handle(inbox.get(timeout=TIMEOUT))
        if others and rng.random() < p_send:
            node.send(rng.choice(others))
        else:
            node.local()
    # A queue keeps each sender's messages in order, so once DONE has arrived
    # from every peer no message can still be in flight to this process.
    for q in others:
        node.inboxes[q].put((node.pid, DONE, None))
    while waiting:
        handle(inbox.get(timeout=TIMEOUT))


def _process_main(pid, inboxes, results, runner, args):
    try:
        node = _Node(pid, inboxes)
        runner(node, *args)
        results.put((pid, node.log, None))
    except Exception:
        results.put((pid, None, traceback.format_exc()))


def _launch(n, runner, args_per_process) -> Trace:
    inboxes, results = [mp.Queue() for _ in range(n)], mp.Queue()
    procs = [mp.Process(target=_process_main, args=(i, inboxes, results, runner, args_per_process[i]))
             for i in range(n)]
    for p in procs:
        p.start()
    events = []
    try:
        for _ in range(n):
            pid, log, error = results.get(timeout=2 * TIMEOUT)
            if error:
                raise RuntimeError(f"process P{pid} failed:\n{error}")
            events += log
    except BaseException:
        for p in procs:
            p.terminate()
        raise
    for p in procs:
        p.join()
    return Trace(n, events)


def run_scenario(name: str) -> Trace:
    scripts = SCENARIOS[name]
    return _launch(len(scripts), _run_script, [(s,) for s in scripts])


def run_random(n: int, steps: int, p_send: float = 0.4, seed: int = 0) -> Trace:
    """`steps` local/send events per process, plus one receive per message.

    The seed fixes what each process does, but not when messages arrive:
    that is up to the operating system, as in a real distributed system.
    """
    return _launch(n, _run_random, [(steps, p_send, seed)] * n)
