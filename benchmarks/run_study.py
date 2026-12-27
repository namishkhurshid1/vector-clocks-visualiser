"""Scalability study. Run from the project folder:

    python -m benchmarks.run_study            (5 to 10 minutes)
    python -m benchmarks.run_study --quick    (small sizes, to check that it works)

Writes CSV tables, environment.json and three charts to results/.
T_s is the serial baseline (no workers, no shared memory). T_p is measured on a
warm team and covers everything a call does: copy in, compare, collect, reduce.
Starting the processes is a one-off cost and is reported in its own column.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import time
from statistics import mean, median

import numpy as np

from vclock.detect import detect_serial
from vclock.parallel import SCHEDULES, WorkerTeam
from vclock.trace import synthetic_trace

N = 16                              # processes in the generated trace
CHUNKS = [1, 2, 4, 16, 64, 256]     # chunks per worker in the granularity test


def cpu_info():
    try:
        with open("/proc/cpuinfo") as f:
            name = next(line.split(":")[1].strip() for line in f if line.startswith("model name"))
    except (OSError, StopIteration):
        name = platform.processor() or platform.machine()
    return {"cpu": name, "logical_cpus": os.cpu_count(), "os": f"{platform.system()} {platform.release()}",
            "python": platform.python_version(), "numpy": np.__version__}


def write(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("\n" + path)
    print("  ".join(f"{k:>12}" for k in rows[0]))
    for r in rows:
        print("  ".join(f"{str(v):>12}" for v in r.values()))


def timed_serial(clocks):
    t = time.perf_counter()
    r = detect_serial(clocks)
    return time.perf_counter() - t, r


def checked(team, clocks, want, **kw):
    r = team.detect(clocks, **kw)
    if not r.same_as(want):
        raise SystemExit("parallel result differs from the serial baseline")
    return team.stats


def strong_scaling(sizes, procs, repeats):
    rows = []
    for e in sizes:
        clocks = synthetic_trace(N, e, seed=1).matrix()
        _, want = timed_serial(clocks)
        serial, stats = [], {p: [] for p in procs}
        teams = {p: WorkerTeam(p) for p in procs}       # idle teams sleep and cost no CPU
        for _ in range(repeats):                        # interleaved, so slow drift hits every p
            serial.append(timed_serial(clocks)[0])
            for p in procs:
                stats[p].append(checked(teams[p], clocks, want))
        for t in teams.values():
            t.close()
        ts = median(serial)
        for p in procs:
            tp = median(s.seconds for s in stats[p])
            s = ts / tp
            rows.append({"events": e, "p": p, "T_s": round(ts, 4), "T_p": round(tp, 4),
                         "speedup": round(s, 3), "efficiency": round(s / p, 3),
                         "karp_flatt": round((1 / s - 1 / p) / (1 - 1 / p), 4) if p > 1 else "",
                         "T_min": round(min(x.seconds for x in stats[p]), 4),
                         "T_max": round(max(x.seconds for x in stats[p]), 4),
                         "busy_total": round(median(sum(x.busy) for x in stats[p]), 4),
                         "outside_kernel": round(median(x.seconds - max(x.busy) for x in stats[p]), 4),
                         "startup": round(teams[p].startup_seconds, 4)})
    return rows


def weak_scaling(base, procs, repeats):
    """The number of pairs per worker is fixed, so events grow with the square root of p.

    Long rows cost less per pair than short ones, so equal pairs are not equal time and
    T_1 / T_p would look too good. The scaled speedup therefore uses the serial time
    measured on the same, grown input.
    """
    rows = []
    for p in procs:
        e = round(base * p ** 0.5)
        clocks = synthetic_trace(N, e, seed=1).matrix()
        _, want = timed_serial(clocks)
        ts, tp = [], []
        with WorkerTeam(p) as team:
            for _ in range(repeats):
                ts.append(timed_serial(clocks)[0])
                tp.append(checked(team, clocks, want).seconds)
        s = median(ts) / median(tp)
        rows.append({"p": p, "events": e, "pairs_per_worker": e * (e - 1) // 2 // p, "T_s": round(median(ts), 4),
                     "T_p": round(median(tp), 4), "scaled_speedup": round(s, 3), "weak_efficiency": round(s / p, 3)})
    return rows


def compare_kernels(e, p, repeats):
    """Full comparison (2N entries per pair) against the fast one (2 entries per pair)."""
    trace = synthetic_trace(N, e, seed=1)
    clocks, owner = trace.matrix(), trace.owners()
    want, rows = detect_serial(clocks), []
    with WorkerTeam(p) as team:
        for name, own in (("full", None), ("fast", owner)):
            ts, tp = [], []
            for _ in range(repeats):
                t = time.perf_counter()
                r = detect_serial(clocks, owner=own)
                ts.append(time.perf_counter() - t)
                if not r.same_as(want):
                    raise SystemExit("the two comparisons disagree")
                tp.append(checked(team, clocks, want, owner=own).seconds)
            rows.append({"kernel": name, "events": e, "p": p, "T_s": round(median(ts), 4),
                         "T_p": round(median(tp), 4), "speedup": round(median(ts) / median(tp), 3)})
    return rows


def compare(e, settings, repeats):
    """Time each (label columns, p, detect options) setting on the same trace."""
    clocks = synthetic_trace(N, e, seed=1).matrix()
    _, want = timed_serial(clocks)
    teams = {p: WorkerTeam(p) for p in {p for _, p, _ in settings}}
    got = [[] for _ in settings]
    for _ in range(repeats):
        for k, (_, p, kw) in enumerate(settings):
            got[k].append(checked(teams[p], clocks, want, **kw))
    for t in teams.values():
        t.close()
    return [{**label, "p": p, "T_p": round(median(s.seconds for s in g), 4),
             "imbalance": round(mean(s.imbalance for s in g), 3)}
            for (label, p, _), g in zip(settings, got)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--repeats", type=int, default=7)
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    cores = os.cpu_count() or 1
    procs = sorted({1, 2, 4, 8, 2 * cores})
    if procs[-1] == 8 or cores < 4:
        procs = sorted({*procs, 16})
    sizes = [500, 1000, 2000] if a.quick else [6000, 12000, 24000]
    repeats = 2 if a.quick else a.repeats
    p_main = max(2, min(cores, 8))

    env = {**cpu_info(), "processes_in_trace": N, "repeats": repeats, "date": time.strftime("%Y-%m-%d")}
    with open(os.path.join(a.out, "environment.json"), "w") as f:
        json.dump(env, f, indent=1)
    print(env)
    write(os.path.join(a.out, "scaling.csv"), strong_scaling(sizes, procs, repeats))
    write(os.path.join(a.out, "weak.csv"), weak_scaling(sizes[0], procs, repeats))
    write(os.path.join(a.out, "kernels.csv"), compare_kernels(sizes[-1], p_main, repeats))
    write(os.path.join(a.out, "schedules.csv"), compare(
        sizes[-1], [({"schedule": s}, p, {"schedule": s}) for p in sorted({p_main, 4, 8}) for s in SCHEDULES], repeats))
    write(os.path.join(a.out, "granularity.csv"), compare(
        sizes[-1], [({"chunks_per_worker": c}, p_main, {"chunks_per_worker": c}) for c in CHUNKS], repeats))
    from benchmarks.plot import plot_all
    plot_all(a.out)


if __name__ == "__main__":
    main()
