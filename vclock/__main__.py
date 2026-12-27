"""Command line: python -m vclock {run,analyse,node,web} ..."""
from __future__ import annotations

import argparse
import os
import time

from .bugs import find_overtaking, find_races
from .detect import detect_serial
from .draw import build_graph, render, render_html
from .net import parse_peers, run_node
from .parallel import SCHEDULES, WorkerTeam
from .simulate import SCENARIOS, random_actions, run_random, run_scenario, run_script
from .trace import Trace

MAX_DRAWN = 400     # a larger graph is unreadable and slow to lay out


def analyse(trace, args):
    clocks = trace.matrix()
    owner = trace.owners() if args.kernel == "fast" else None
    ev, small = trace.events, len(trace.events) <= MAX_DRAWN
    t = time.perf_counter()
    serial = detect_serial(clocks, small, owner)
    t_serial = time.perf_counter() - t
    with WorkerTeam(args.workers) as team:
        par = team.detect(clocks, args.schedule, want_pairs=small, owner=owner)
        t_par = team.stats.seconds
    total = len(ev) * (len(ev) - 1) // 2
    print(f"{trace.n} processes, {len(ev)} events, {total} pairs compared")
    print(f"concurrent pairs: {par.count}   ordered pairs: {total - par.count}")
    print(f"serial {t_serial * 1e3:.1f} ms, parallel ({args.workers} workers, {args.schedule}, "
          f"{args.kernel} comparison) {t_par * 1e3:.1f} ms")
    if not serial.same_as(par):
        raise SystemExit("ERROR: parallel and serial results differ")
    print("parallel result is identical to the serial result")
    races, overtaking = find_races(trace), find_overtaking(trace)
    name = lambda i: f"{ev[i].id} {ev[i].label}".strip()
    print(f"races: {len(races)}")
    for i, j, var in races[:args.list]:
        print(f"  {name(i)}  ||  {name(j)}   (variable {var})")
    print(f"messages delivered out of causal order: {len(overtaking)}")
    for late, early in overtaking[:args.list]:
        print(f"  {ev[late].msg} was sent before {ev[early].msg} but P{ev[late].pid} got it later")
    if not small:
        print(f"graph not drawn: more than {MAX_DRAWN} events")
        return
    if args.list and par.count:
        print(f"first concurrent pairs (up to {args.list}):")
        for i, j in par.pairs[:args.list]:
            print(f"  {name(i)} {ev[i].clock}  ||  {name(j)} {ev[j].clock}")
    base = os.path.join(args.out, args.name)
    graph = build_graph(trace, par.pairs if args.dashed else None, races, overtaking)
    for path in (render(graph, base + ".svg"), render(graph, base + ".png"),
                 render_html(trace, base + ".html", par.count, races, overtaking)):
        print("wrote", path)


def main():
    ap = argparse.ArgumentParser(prog="python -m vclock", description="Vector Clocks Visualiser")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run real processes, then analyse and draw what happened")
    run.add_argument("--processes", type=int, default=4, help="random scenario only")
    node = sub.add_parser("node", help="run one node of a TCP run (one per terminal or laptop)")
    node.add_argument("--id", type=int, required=True, help="this node's position in --peers, from 0")
    node.add_argument("--peers", required=True, help="address:port of every node, comma separated, same on all")
    ana = sub.add_parser("analyse", help="analyse a saved trace")
    ana.add_argument("trace")
    web = sub.add_parser("web", help="live dashboard in the browser")
    web.add_argument("--port", type=int, default=8055)
    web.add_argument("--no-browser", action="store_true")
    for s in (run, node):
        s.add_argument("--scenario", choices=["random", *SCENARIOS], default="random")
        s.add_argument("--causal", action="store_true", help="hold messages back until causal order is respected")
        s.add_argument("--steps", type=int, default=6, help="local/send events per process (random)")
        s.add_argument("--p-send", type=float, default=0.4, help="chance that a step is a send (random)")
        s.add_argument("--delay", type=float, default=0, metavar="MS", help="largest network delay (random)")
        s.add_argument("--vars", type=int, default=0, choices=range(7), help="shared variables to access (random)")
        s.add_argument("--seed", type=int, default=0)
    for s in (run, node, ana):
        s.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
        s.add_argument("--schedule", choices=SCHEDULES, default="dynamic")
        s.add_argument("--kernel", choices=("full", "fast"), default="full")
        s.add_argument("--dashed", action="store_true", help="join concurrent events with dashed lines")
        s.add_argument("--list", type=int, default=10, metavar="K", help="print at most K items per list")
        s.add_argument("--out", default="output")
        s.add_argument("--name", default=None, help="base name of the output files")
    args = ap.parse_args()

    if args.cmd == "web":
        from .web import serve
        return serve(args.port, not args.no_browser)
    if args.workers < 1:
        ap.error("--workers must be at least 1")
    if args.cmd == "analyse":
        args.name = args.name or os.path.splitext(os.path.basename(args.trace))[0]
        trace = Trace.load(args.trace)
    else:
        trace = run_trace(ap, args)
        if trace is None:
            print("finished; node 0 has the full result")
            return
        args.name = args.name or args.scenario
    os.makedirs(args.out, exist_ok=True)
    if args.cmd != "analyse":
        path = os.path.join(args.out, args.name + ".json")
        trace.save(path)
        print("wrote", path)
    analyse(trace, args)


def run_trace(ap, args):
    if args.steps < 1 or args.delay < 0:
        ap.error("--steps must be at least 1 and --delay cannot be negative")
    delay = args.delay / 1000
    if args.cmd == "run":
        if args.processes < 1:
            ap.error("--processes must be at least 1")
        if args.scenario == "random":
            return run_random(args.processes, args.steps, args.p_send, args.seed, delay, args.vars, causal=args.causal)
        return run_scenario(args.scenario, args.causal)
    try:
        peers = parse_peers(args.peers)
    except ValueError as e:
        ap.error(str(e))
    if not 0 <= args.id < len(peers):
        ap.error(f"--id must be between 0 and {len(peers) - 1}")
    show = lambda e: print(f"  {e.id:7} {e.kind:5} {str(e.clock):18} {e.label}", flush=True)
    print(f"node {args.id}: listening on port {peers[args.id][1]}, waiting for the others", flush=True)
    if args.scenario == "random":
        runner, params = random_actions, (args.steps, args.p_send, args.seed, delay, args.vars, 0.5)
    else:
        if len(peers) != len(SCENARIOS[args.scenario]):
            ap.error(f"scenario {args.scenario} needs {len(SCENARIOS[args.scenario])} nodes")
        runner, params = run_script, (SCENARIOS[args.scenario][args.id],)
    return run_node(args.id, peers, runner, params, args.causal, show)


if __name__ == "__main__":
    main()
