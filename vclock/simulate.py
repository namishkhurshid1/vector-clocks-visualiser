"""Run real operating-system processes that exchange messages.

Each simulated node is a separate process with private memory. The only way
one node learns about another is a message in its inbox (a multiprocessing
queue, i.e. an OS pipe), and every message carries the sender's vector clock.
"""
from __future__ import annotations

import heapq
import multiprocessing as mp
import random
import time
import traceback
from queue import Empty

from .clock import VectorClock
from .trace import Event, Trace

TIMEOUT = 60  # seconds without progress before a run is declared stuck

# Scripted runs. Steps:
#   ("local", label)   ("send", to, label[, delay in seconds])
#   ("recv", from, label)   ("recv_any",) takes whatever can be delivered next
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
    # Alice (P0) asks the group, Bob (P1) answers. Alice's message to Carol (P2) is
    # slow, so Carol sees the answer before the question, unless delivery is causal.
    "overtake": [
        [("local", "write question"), ("send", 2, "question", 0.4), ("send", 1, "question")],
        [("recv_any",), ("local", "write answer"), ("send", 2, "answer")],
        [("recv_any",), ("recv_any",), ("local", "read chat")],
    ],
}


class Mailbox:
    """Holds what has arrived at one process and decides what may be delivered.

    A message passes two gates: its artificial network delay must be over, and in
    causal mode every message sent causally before it must have been delivered.
    """

    def __init__(self, me: int, n: int, queue, causal: bool):
        self.me, self.queue, self.causal = me, queue, causal
        self.delayed = []               # heap of (release time, arrival number, message)
        self.arrived = []               # messages whose delay is over
        self.delivered = [0] * n        # messages delivered here, by sender
        self.peers_running = n - 1      # peers that have not sent DONE
        self.logs = []                  # event logs of other nodes (TCP mode)
        self.count = 0

    def _accept(self, item):
        if item["type"] == "done":
            self.peers_running -= 1
        elif item["type"] == "log":
            self.logs.append(item)
        else:
            self.count += 1
            heapq.heappush(self.delayed, (time.monotonic() + item["delay"], self.count, item))

    def _deliverable(self, m) -> bool:
        # m["sent"][k][me] = messages from k to me that the sender of m knew about.
        return not self.causal or all(self.delivered[k] >= row[self.me] for k, row in enumerate(m["sent"]))

    def take(self, wait: bool, src: int | None = None):
        """Next deliverable message, or None if there is none (wait=False) or no more will come."""
        deadline = time.monotonic() + TIMEOUT
        while True:
            try:
                while True:
                    self._accept(self.queue.get_nowait())
            except Empty:
                pass
            while self.delayed and self.delayed[0][0] <= time.monotonic():
                self.arrived.append(heapq.heappop(self.delayed)[2])
            for m in self.arrived:
                if (src is None or m["src"] == src) and self._deliverable(m):
                    self.arrived.remove(m)
                    self.delivered[m["src"]] += 1
                    return m
            if not wait or not (self.peers_running or self.delayed or self.arrived):
                return None
            now = time.monotonic()
            if now > deadline:
                raise TimeoutError(f"P{self.me} waited {TIMEOUT} s for a message")
            until = min(deadline, self.delayed[0][0]) if self.delayed else deadline
            try:
                self._accept(self.queue.get(timeout=max(0.001, until - now)))
            except Empty:
                pass

    def wait_for_logs(self, how_many: int):
        while len(self.logs) < how_many:
            self._accept(self.queue.get(timeout=TIMEOUT))
        return self.logs


class Node:
    """State of one process: its clock, its mailbox and its event log.

    `inboxes[q].put(item)` must send an item to process q, in order. In local runs
    these are queues; in TCP runs they are sockets (see net.py).
    """

    def __init__(self, pid, inboxes, queue, causal=False, on_event=None):
        n = len(inboxes)
        self.pid, self.inboxes, self.on_event = pid, inboxes, on_event
        self.clock = VectorClock(pid, n)
        self.mail = Mailbox(pid, n, queue, causal)
        self.log, self.n_sent = [], 0
        self.sent = [[0] * n for _ in range(n)]     # sent[a][b]: messages a -> b known here

    def _record(self, kind, clock, label, msg="", peer=-1):
        e = Event(self.pid, len(self.log) + 1, kind, clock, label, msg, peer)
        self.log.append(e)
        if self.on_event:
            self.on_event(e)

    def local(self, label=""):
        self._record("local", self.clock.tick(), label)

    def send(self, dst, label="", delay=0.0):
        stamp = self.clock.tick()
        self.n_sent += 1
        msg = f"P{self.pid}#{self.n_sent}"
        self._record("send", stamp, label, msg, dst)
        self.inboxes[dst].put({"type": "msg", "src": self.pid, "id": msg, "clock": stamp, "label": label,
                               "delay": delay, "sent": [row[:] for row in self.sent]})
        self.sent[self.pid][dst] += 1

    def deliver(self, m, label=None):
        if label is None:
            label = f"got {m['label']}" if m["label"] else ""
        self._record("recv", self.clock.receive(m["clock"]), label, m["id"], m["src"])
        for mine, theirs in zip(self.sent, m["sent"]):
            mine[:] = map(max, mine, theirs)
        k, me = m["src"], self.pid
        self.sent[k][me] = max(self.sent[k][me], m["sent"][k][me] + 1)

    def recv(self, src, label=""):
        self.deliver(self.mail.take(wait=True, src=src), label)

    def recv_any(self):
        self.deliver(self.mail.take(wait=True))

    def finish(self):
        """Tell the others that no more messages will come, then receive what is left."""
        for q, inbox in enumerate(self.inboxes):
            if q != self.pid:
                inbox.put({"type": "done"})
        while True:
            m = self.mail.take(wait=True)
            if m is None:
                return
            self.deliver(m)


def run_script(node, script):
    for op, *args in script:
        {"local": node.local, "send": node.send, "recv": node.recv, "recv_any": node.recv_any}[op](*args)


def random_actions(node, steps, p_send=0.4, seed=0, max_delay=0.0, n_vars=0, pace=0.01):
    """`steps` local/send events. With n_vars > 0, local events read or write shared variables."""
    rng = random.Random(f"{seed}-{node.pid}")
    others = [q for q in range(len(node.inboxes)) if q != node.pid]
    for _ in range(steps):
        time.sleep(rng.random() * pace)     # lets the processes interleave
        while True:
            m = node.mail.take(wait=False)
            if m is None:
                break
            node.deliver(m)
        if others and rng.random() < p_send:
            node.send(rng.choice(others), delay=rng.random() * max_delay)
        elif n_vars:
            node.local(f"{rng.choice(['read', 'write'])} {rng.choice('xyzuvw'[:n_vars])}")
        else:
            node.local()
    node.finish()


def _process_main(pid, inboxes, results, runner, args, causal):
    try:
        runner(Node(pid, inboxes, inboxes[pid], causal, on_event=results.put), *args)
        results.put((pid, None))
    except Exception:
        results.put((pid, traceback.format_exc()))


def _launch(n, runner, args_per_process, causal, on_event) -> Trace:
    inboxes, results = [mp.Queue() for _ in range(n)], mp.Queue()
    procs = [mp.Process(target=_process_main, args=(i, inboxes, results, runner, args_per_process[i], causal))
             for i in range(n)]
    for p in procs:
        p.start()
    events, running = [], n
    try:
        while running:
            item = results.get(timeout=2 * TIMEOUT)
            if isinstance(item, Event):
                events.append(item)
                if on_event:
                    on_event(item)
            else:
                pid, error = item
                if error:
                    raise RuntimeError(f"process P{pid} failed:\n{error}")
                running -= 1
    except BaseException:
        for p in procs:
            p.terminate()
        raise
    for p in procs:
        p.join()
    return Trace(n, events)


def run_scenario(name: str, causal: bool = False, on_event=None) -> Trace:
    scripts = SCENARIOS[name]
    return _launch(len(scripts), run_script, [(s,) for s in scripts], causal, on_event)


def run_random(n: int, steps: int, p_send: float = 0.4, seed: int = 0, max_delay: float = 0.0,
               n_vars: int = 0, pace: float = 0.01, causal: bool = False, on_event=None) -> Trace:
    """The seed fixes what each process does, but not when messages arrive:
    that is up to the operating system, as in a real distributed system.
    """
    return _launch(n, random_actions, [(steps, p_send, seed, max_delay, n_vars, pace)] * n, causal, on_event)
