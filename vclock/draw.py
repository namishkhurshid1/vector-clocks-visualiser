"""Draw the happens-before graph with Graphviz (space-time diagram layout)."""
from __future__ import annotations

import html
import json
import os
import re
import shutil

import graphviz

from .trace import Trace

FILL = {"local": "#ffffff", "send": "#dbe9f9", "recv": "#dff2e1"}
X_GAP, Y_GAP = 125, 120     # points between columns / process lines


def columns(trace: Trace) -> list:
    """Column of each event = longest chain of events before it.

    Every edge therefore points to the right, whatever order events ran in.
    """
    n = len(trace.events)
    before, after = [0] * n, [[] for _ in range(n)]
    for i, j, _ in trace.edges():
        after[i].append(j)
        before[j] += 1
    col, ready = [0] * n, [i for i in range(n) if before[i] == 0]
    seen = 0
    while ready:
        i = ready.pop()
        seen += 1
        for j in after[i]:
            col[j] = max(col[j], col[i] + 1)
            before[j] -= 1
            if before[j] == 0:
                ready.append(j)
    if seen != n:
        raise ValueError("trace has a causal cycle, so it cannot be a real execution")
    return col


def build_graph(trace: Trace, pairs=None, races=(), overtaking=()) -> graphviz.Digraph:
    """`pairs`: concurrent (i, j) index pairs to join with dashed lines, or None.

    `races` and `overtaking` come from bugs.py: races become thick purple lines and
    messages that were overtaken become orange arrows.
    """
    late = {i for i, _ in overtaking}
    g = graphviz.Digraph("happens_before", engine="neato")
    g.attr(splines="line", outputorder="edgesfirst", pad="0.3", bgcolor="white")
    g.attr("node", shape="box", style="rounded,filled", fontname="Helvetica", fontsize="11",
           color="#33475b", margin="0.08,0.05")
    g.attr("edge", fontname="Helvetica", fontsize="9", arrowsize="0.7")
    col = columns(trace)
    for p in range(trace.n):
        g.node(f"proc{p}", f"P{p}", shape="plaintext", style="", fontsize="16",
               pos=f"0,{-p * Y_GAP}!")
    for i, e in enumerate(trace.events):
        text = f"{e.label or e.id}\n({','.join(map(str, e.clock))})"
        g.node(e.id, graphviz.escape(text).replace("\n", "\\n"), id=f"e{i}", fillcolor=FILL[e.kind],
               pos=f"{(col[i] + 1) * X_GAP},{-e.pid * Y_GAP}!")
    for i, j, kind in trace.edges():
        a, b = trace.events[i], trace.events[j]
        if kind == "order":
            g.edge(a.id, b.id, color="#8795a5")
        else:
            g.edge(a.id, b.id, color="#d97706" if j in late else "#1f5fae",
                   penwidth="3" if j in late else "1.6")
    for i, j in ([] if pairs is None else pairs):
        g.edge(trace.events[i].id, trace.events[j].id, dir="none", style="dashed",
               color="#d9534f", constraint="false")
    for i, j, var in races:
        g.edge(trace.events[i].id, trace.events[j].id, dir="none", color="#7e3fb5", penwidth="2.5",
               label=f"race on {var}", fontcolor="#7e3fb5")
    return g


def render(graph: graphviz.Digraph, path: str) -> str:
    """Write `path` (.svg, .png or .pdf). Positions are fixed, so neato runs with -n."""
    fmt = os.path.splitext(path)[1].lstrip(".").lower() or "svg"
    data = to_bytes(graph, fmt)
    with open(path, "wb") as f:
        f.write(data)
    return path


def to_bytes(graph, fmt) -> bytes:
    if os.name == "nt" and not shutil.which("neato"):
        # The Windows installer does not always add Graphviz to PATH.
        os.environ["PATH"] += os.pathsep + r"C:\Program Files\Graphviz\bin"
    try:
        return graph.pipe(format=fmt, neato_no_op=2)
    except graphviz.ExecutableNotFound:
        raise SystemExit("Graphviz is not installed or not on PATH. See 'Install' in README.md.") from None


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Happens-before graph</title><style>
body{font:15px/1.5 system-ui,sans-serif;margin:24px;color:#1d2733;background:#fff}
h1{font-size:20px;margin:0 0 4px}#info{min-height:48px;margin:8px 0}
#wrap{overflow-x:auto;border:1px solid #d5dbe1;border-radius:6px}
.node{cursor:pointer}.node:focus{outline:2px solid #1d2733}
.key span{display:inline-block;margin-right:16px}.key i{display:inline-block;width:14px;height:14px;
border:1px solid #33475b;border-radius:3px;vertical-align:-2px;margin-right:5px}
</style></head><body><h1>Happens-before graph</h1>
<div>Click an event to see what it could have been influenced by. Click it again to clear.</div>
<div class="key"><span><i style="background:#ffd966"></i>selected</span>
<span><i style="background:#a9c8ee"></i>past (happened before)</span>
<span><i style="background:#a8dcae"></i>future (happens after)</span>
<span><i style="background:#f4a9a4"></i>concurrent</span></div>
<div id="info" aria-live="polite">__SUMMARY__</div><div id="wrap">__SVG__</div><script>
const E=__DATA__, home=document.getElementById("info").textContent; let picked=-1;
const shape=i=>document.querySelector("#e"+i+" path, #e"+i+" polygon");
const le=(a,b)=>a.every((x,k)=>x<=b[k]);
E.forEach((e,i)=>{const g=document.getElementById("e"+i), s=shape(i); e.fill=s.getAttribute("fill");
 g.setAttribute("tabindex","0"); g.setAttribute("role","button");
 g.onclick=()=>pick(i); g.onkeydown=v=>{if(v.key==="Enter"||v.key===" "){v.preventDefault();pick(i)}}});
function pick(i){picked=picked===i?-1:i; const out={past:[],future:[],conc:[]};
 E.forEach((e,j)=>{let c=e.fill; if(picked>=0){ if(j===picked)c="#ffd966";
  else if(le(e.clock,E[picked].clock)){c="#a9c8ee";out.past.push(e.name)}
  else if(le(E[picked].clock,e.clock)){c="#a8dcae";out.future.push(e.name)}
  else{c="#f4a9a4";out.conc.push(e.name)}} shape(j).setAttribute("fill",c)});
 document.getElementById("info").textContent=picked<0?home:
  `${E[picked].name} (${E[picked].clock}): ${out.past.length} before, ${out.future.length} after, `+
  `${out.conc.length} concurrent`+(out.conc.length?": "+out.conc.slice(0,30).join(", ")+(out.conc.length>30?", ...":""):"");}
</script></body></html>"""


def render_html(trace: Trace, path: str, concurrent_count: int, races=(), overtaking=()) -> str:
    """One self-contained page where clicking an event colours its past, future and concurrent set."""
    svg = to_bytes(build_graph(trace, None, races, overtaking), "svg").decode("utf-8")
    svg = re.sub(r"^.*?(?=<svg)", "", svg, flags=re.S)
    data = json.dumps([{"name": f"{e.id} {e.label}".strip(), "clock": e.clock} for e in trace.events])
    summary = (f"{trace.n} processes, {len(trace.events)} events, {concurrent_count} concurrent pairs, "
               f"{len(races)} races, {len(overtaking)} overtaken messages.")
    page = (PAGE.replace("__SUMMARY__", html.escape(summary))
            .replace("__DATA__", data.replace("</", "<\\/")).replace("__SVG__", svg))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path
