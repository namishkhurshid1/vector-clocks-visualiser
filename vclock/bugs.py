"""Use vector clocks to find two kinds of bug in a finished run.

Race        two accesses to the same variable, at least one a write, that are concurrent.
Overtaking  two messages to the same process, where the first was sent causally before
            the second but was delivered after it.
"""
from __future__ import annotations

import re
from itertools import combinations

from .clock import concurrent, happens_before
from .trace import Trace

ACCESS = re.compile(r"(read|write) (\w+)")      # labels such as "read x" and "write x=1"


def find_races(trace: Trace) -> list:
    """List of (i, j, variable) with event indexes i < j."""
    by_var = {}
    for i, e in enumerate(trace.events):
        m = ACCESS.match(e.label) if e.kind == "local" else None
        if m:
            by_var.setdefault(m[2], []).append((i, m[1]))
    return [(i, j, var) for var, uses in by_var.items() for (i, a), (j, b) in combinations(uses, 2)
            if "write" in (a, b) and concurrent(trace.events[i].clock, trace.events[j].clock)]


def find_overtaking(trace: Trace) -> list:
    """List of (late, early): receive indexes where `early` overtook `late`."""
    ev = trace.events
    sent = {e.msg: e.clock for e in ev if e.kind == "send"}
    out = []
    for p in range(trace.n):
        receives = [i for i, e in enumerate(ev) if e.pid == p and e.kind == "recv"]
        for early, late in combinations(receives, 2):       # early was delivered first
            if happens_before(sent[ev[late].msg], sent[ev[early].msg]):
                out.append((late, early))
    return out
