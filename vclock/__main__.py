"""Command line: python -m vclock {run,analyse} ..."""
from __future__ import annotations

import argparse
import os
import time

from .detect import detect_serial
from .draw import build_graph, render, render_html
from .parallel import SCHEDULES, WorkerTeam
from .simulate import SCENARIOS, run_random, run_scenario
from .trace import Trace

MAX_DRAWN = 400     # a larger graph is unreadable and slow to lay out


def analyse(trace, args):
    clocks = trace.matrix()
    small = len(trace.events) <= MAX_DRAWN
    t = time.perf_counter()
    serial = detect_serial(clocks, want_pairs=small)
    t_serial = time.perf_counter() - t
    with WorkerTeam(args.workers) as team:
        par = team.detect(clocks, args.schedule, want_pairs=small)
        t_par = team.stats.seconds
    total = len(trace.events) * (len(trace.events) - 1) // 2
    print(f"{trace.n} processes, {len(trace.events)} events, {total} pairs compared")
    print(f"concurrent pairs: {par.count}   ordered pairs: {total - par.count}")
    print(f"serial {t_serial * 1e3:.1f} ms, parallel ({args.workers} workers, {args.schedule}) {t_par * 1e3:.1f} ms")
    if not serial.same_as(par):
        raise SystemExit("ERROR: parallel and serial results differ")
    print("parallel result is identical to the serial result")
    if not small:
        print(f"graph not drawn: more than {MAX_DRAWN} events")
        return
    ev = trace.events
    if args.list:
        for i, j in par.pairs[:args.list]:
            print(f"  {ev[i].id} {ev[i].label} {ev[i].clock}  ||  {ev[j].id} {ev[j].label} {ev[j].clock}")
    base = os.path.join(args.out, args.name)
    graph = build_graph(trace, par.pairs if args.dashed else None)
    for path in (render(graph, base + ".svg"), render(graph, base + ".png"),
                 render_html(trace, base + ".html", par.count)):
        print("wrote", path)


def main():
    ap = argparse.ArgumentParser(prog="python -m vclock", description="Vector Clocks Visualiser")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run real processes, then analyse and draw what happened")
    run.add_argument("--scenario", choices=["random", *SCENARIOS], default="random")
    run.add_argument("--processes", type=int, default=4, help="random scenario only")
    run.add_argument("--steps", type=int, default=6, help="local/send events per process, random only")
    run.add_argument("--p-send", type=float, default=0.4, help="chance that a step is a send, random only")
    run.add_argument("--seed", type=int, default=0)
    ana = sub.add_parser("analyse", help="analyse a saved trace")
    ana.add_argument("trace")
    for s in (run, ana):
        s.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
        s.add_argument("--schedule", choices=SCHEDULES, default="dynamic")
        s.add_argument("--dashed", action="store_true", help="join concurrent events with dashed lines")
        s.add_argument("--list", type=int, default=10, metavar="K", help="print the first K concurrent pairs")
        s.add_argument("--out", default="output")
        s.add_argument("--name", default=None, help="base name of the output files")
    args = ap.parse_args()
    if args.workers < 1:
        ap.error("--workers must be at least 1")
    if args.cmd == "run" and (args.processes < 1 or args.steps < 1):
        ap.error("--processes and --steps must be at least 1")
    os.makedirs(args.out, exist_ok=True)
    if args.cmd == "run":
        args.name = args.name or args.scenario
        trace = (run_random(args.processes, args.steps, args.p_send, args.seed)
                 if args.scenario == "random" else run_scenario(args.scenario))
        path = os.path.join(args.out, args.name + ".json")
        trace.save(path)
        print("wrote", path)
    else:
        args.name = args.name or os.path.splitext(os.path.basename(args.trace))[0]
        trace = Trace.load(args.trace)
    analyse(trace, args)


if __name__ == "__main__":
    main()
