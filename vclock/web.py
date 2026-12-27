"""Live dashboard: a small web server on this computer, standard library only.

The browser asks for new events several times a second. Runs use the same real
processes as the command line; this file only starts them and passes events on.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import threading
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .bugs import find_overtaking, find_races
from .detect import detect_serial
from .draw import build_graph, to_bytes
from .simulate import SCENARIOS, run_random, run_scenario

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")

# name: (type, smallest, largest, default)
LIMITS = {"processes": (int, 2, 8, 4), "steps": (int, 1, 40, 8), "p_send": (float, 0, 1, 0.4),
          "delay": (float, 0, 2000, 0), "vars": (int, 0, 6, 0), "pace": (float, 0, 2000, 400), "seed": (int, 0, 10**9, 0)}


def read_options(raw: dict) -> dict:
    out = {"scenario": raw.get("scenario", "random"), "causal": bool(raw.get("causal"))}
    if out["scenario"] not in ("random", *SCENARIOS):
        raise ValueError("unknown scenario")
    for name, (kind, low, high, default) in LIMITS.items():
        try:
            out[name] = kind(raw.get(name, default))
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{name} must be a number") from None
        if not low <= out[name] <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
    return out


class Session:
    """The current run. The lock protects it: one thread runs, others answer the browser."""

    def __init__(self):
        self.lock = threading.Lock()
        self.run_id, self.status, self.error = 0, "idle", ""
        self.n, self.events, self.trace, self.report = 0, [], None, None

    def start(self, o: dict) -> bool:
        with self.lock:
            if self.status == "running":
                return False
            self.run_id += 1
            self.status, self.error, self.events, self.trace, self.report = "running", "", [], None, None
            self.n = o["processes"] if o["scenario"] == "random" else len(SCENARIOS[o["scenario"]])
        threading.Thread(target=self._run, args=(o,), daemon=True).start()
        return True

    def _on_event(self, e):
        with self.lock:
            self.events.append({**asdict(e), "id": e.id})

    def _run(self, o):
        try:
            if o["scenario"] == "random":
                trace = run_random(o["processes"], o["steps"], o["p_send"], o["seed"], o["delay"] / 1000,
                                   o["vars"], o["pace"] / 1000, o["causal"], self._on_event)
            else:
                trace = run_scenario(o["scenario"], o["causal"], self._on_event)
            ids = [e.id for e in trace.events]
            report = {
                "concurrent": detect_serial(trace.matrix(), owner=trace.owners()).count,
                "races": [{"a": ids[i], "b": ids[j], "var": var} for i, j, var in find_races(trace)],
                "overtaking": [{"late": ids[i], "early": ids[j]} for i, j in find_overtaking(trace)]}
            with self.lock:
                self.trace, self.report, self.status = trace, report, "done"
        except Exception as e:
            with self.lock:
                self.status, self.error = "failed", str(e)

    def state(self, run_id: int, since: int) -> dict:
        with self.lock:
            since = since if run_id == self.run_id else 0
            return {"run": self.run_id, "status": self.status, "error": self.error, "n": self.n,
                    "since": since, "events": self.events[since:], "report": self.report}


def make_server(port: int) -> ThreadingHTTPServer:
    session = Session()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, kind="application/json", code=200, download=None):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path == "/":
                with open(PAGE, "rb") as f:
                    return self.reply(f.read(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                try:
                    run, since = (max(0, int(query.get(k, ["0"])[0])) for k in ("run", "since"))
                except ValueError:
                    return self.reply({"error": "bad number"}, code=400)
                return self.reply(session.state(run, since))
            trace = session.trace
            if url.path in ("/api/graph.svg", "/api/trace.json") and trace:
                if url.path.endswith("json"):
                    return self.reply(trace.as_dict(), download="trace.json")
                graph = build_graph(trace, None, find_races(trace), find_overtaking(trace))
                try:
                    return self.reply(to_bytes(graph, "svg"), "image/svg+xml", download="graph.svg")
                except SystemExit as e:         # Graphviz is missing
                    return self.reply({"error": str(e)}, code=500)
            self.reply({"error": "not found"}, code=404)

        def do_POST(self):
            # Asking for JSON stops other web sites from starting runs with a plain form.
            if self.path != "/api/run" or self.headers.get("Content-Type") != "application/json":
                return self.reply({"error": "not found"}, code=404)
            try:
                size = min(int(self.headers.get("Content-Length", 0)), 10_000)
                options = read_options(json.loads(self.rfile.read(size)))
            except (ValueError, AttributeError) as e:
                return self.reply({"error": str(e)}, code=400)
            if not session.start(options):
                return self.reply({"error": "a run is already in progress"}, code=409)
            self.reply({"ok": True})

        def log_message(self, *args):
            pass                                # keep the terminal quiet

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)     # this computer only


def serve(port: int, open_browser: bool = True):
    mp.set_start_method("spawn", force=True)    # forking is unsafe in a program with threads
    try:
        server = make_server(port)
    except OSError as e:
        raise SystemExit(f"cannot use port {port} ({e}). Try --port {port + 1}") from None
    url = f"http://127.0.0.1:{port}"
    print(f"dashboard: {url}   (Ctrl+C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
