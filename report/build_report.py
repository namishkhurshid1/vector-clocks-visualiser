"""Build report/Report.docx from the files in results/. Overwrites the old report.

    python -m report.build_report --member "Name, ID" --member "Name, ID"
"""
from __future__ import annotations

import argparse
import csv
import json
import os

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.join(ROOT, "results")


def read(name):
    def num(v):
        try:
            return float(v)
        except ValueError:
            return v
    with open(os.path.join(RESULTS, name)) as f:
        return [{k: num(v) for k, v in r.items()} for r in csv.DictReader(f)]


def new_document():
    d = Document()
    s = d.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Cm(2.4)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    st.paragraph_format.space_after, st.paragraph_format.line_spacing = Pt(7), 1.12
    for name, size, before in (("Title", 22, 0), ("Heading 1", 15, 14), ("Heading 2", 12, 9)):
        h = d.styles[name]
        h.font.name, h.font.size, h.font.bold, h.font.color.rgb = "Calibri", Pt(size), True, RGBColor(0x1F, 0x3A, 0x5F)
        fonts = h.element.rPr.rFonts
        for a in list(fonts.attrib):
            if a.endswith("Theme"):
                del fonts.attrib[a]
        h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(before), Pt(4)
        h.paragraph_format.keep_with_next = True
    p = s.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        r = p.add_run()._r
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        if kind:
            el.set(qn("w:fldCharType"), kind)
        else:
            el.text = text
        r.append(el)
    return d


class Writer:
    def __init__(self, d):
        self.d, self.tables, self.figures = d, 0, 0

    def h(self, text, level=1):
        self.d.add_heading(text, level)

    def p(self, text):
        self.d.add_paragraph(text)

    def bullets(self, items):
        for i in items:
            self.d.add_paragraph(i, style="List Bullet").paragraph_format.space_after = Pt(3)

    def caption(self, text, before=False):
        p = self.d.add_paragraph()
        r = p.add_run(text)
        r.italic, r.font.size = True, Pt(10)
        p.paragraph_format.keep_with_next = before
        p.paragraph_format.space_after = Pt(3 if before else 10)

    def table(self, caption, header, rows, widths=None):
        self.tables += 1
        self.caption(f"Table {self.tables}. {caption}", before=True)
        t = self.d.add_table(rows=0, cols=len(header), style="Light Grid Accent 1")
        if widths:
            t.autofit = False
            for col, width in zip(t.columns, widths):
                col.width = Cm(width)
        for n, row in enumerate([header, *rows]):
            cells = t.add_row().cells
            for k, v in enumerate(row):
                para = cells[k].paragraphs[0]
                run = para.add_run(str(v))
                run.font.size, run.bold = Pt(10), n == 0
                para.paragraph_format.space_after = Pt(1)
                para.paragraph_format.keep_with_next = n < len(rows)
                if widths:
                    cells[k].width = Cm(widths[k])
            trpr = t.rows[-1]._tr.get_or_add_trPr()
            trpr.append(OxmlElement("w:cantSplit"))
            if n == 0:
                trpr.append(OxmlElement("w:tblHeader"))
        self.d.add_paragraph().paragraph_format.space_after = Pt(2)

    def figure(self, path, caption, width, alt):
        self.figures += 1
        p = self.d.add_paragraph()
        p.alignment, p.paragraph_format.keep_with_next = WD_ALIGN_PARAGRAPH.CENTER, True
        pic = p.add_run().add_picture(path, width=Cm(width))
        pic._inline.docPr.set("descr", alt)
        self.caption(f"Figure {self.figures}. {caption}")


def build(members):
    env = json.load(open(os.path.join(RESULTS, "environment.json")))
    scaling, sched, grain = read("scaling.csv"), read("schedules.csv"), read("granularity.csv")
    weak, kern = read("weak.csv"), {x["kernel"]: x for x in read("kernels.csv")}
    cores = int(env["logical_cpus"])
    sizes = sorted({int(r["events"]) for r in scaling})
    big = [r for r in scaling if r["events"] == sizes[-1]]
    at = {(int(r["events"]), int(r["p"])): r for r in scaling}
    knee = max(big, key=lambda r: r["speedup"] * r["efficiency"])      # largest S x E
    k = int(knee["p"])
    best = max(big, key=lambda r: r["speedup"])
    last = big[-1]
    n = int(env["processes_in_trace"])
    pct = lambda x: f"{100 * x:.1f}%"

    d = new_document()
    w = Writer(d)
    d.add_paragraph("Vector Clocks Visualiser", style="Title")
    w.p("CSC 4106 Parallel and Distributed Computing, BS (AI) Semester VII, Section B, Project 55\n"
        "SZABIST Karachi\n" + "\n".join(members))

    w.h("1. Problem")
    w.p("The computers in a distributed system have no common clock, so wall-clock time cannot say which of "
        "two events came first. Lamport's happens-before relation gives an order that can be trusted. "
        "Event a happens before event b (a → b) if both are in the same process and a is earlier, if a sends "
        "a message that b receives, or if a chain of such steps leads from a to b. If neither a → b nor b → a "
        "holds, the events are concurrent (a ∥ b): neither could have influenced the other.")
    w.p("A vector clock records this relation. Each of N processes keeps a list of N counters. A process adds 1 "
        "to its own counter before every event, attaches a copy of the list to every message, and on receipt "
        "takes the larger value in each position. Then a → b exactly when every counter of a is less than or "
        "equal to the matching counter of b and the two lists differ.")
    w.p("The program runs real processes that exchange messages and keep vector clocks, finds all concurrent pairs of "
        "events, draws the happens-before graph, and uses the clocks to find races and messages that arrive out of "
        "causal order. Finding the concurrent pairs is the expensive step. For E events there are E(E−1)/2 pairs and each comparison reads N counters, so the "
        "work is O(E²N). That step is parallelised and measured here.")

    w.h("2. The system")
    w.h("2.1 Processes and messages", 2)
    w.p("Every node is a separate operating-system process with its own memory. Each has one inbox, a "
        "multiprocessing queue built on an operating-system pipe. A message holds the sender's number, a "
        "message id and the sender's clock. In a random run a process does not know how many messages to expect, "
        "so each process sends DONE to all others after its last step. A queue keeps one sender's messages in "
        "order, so when a process has received DONE from everyone, nothing addressed to it is still in transit.")
    w.p("The nodes can also run on different laptops. The same code then sends its messages over TCP, each as a 4-byte "
        "length followed by JSON. Node 0 collects all event logs at the end. No node starts "
        "before every other node has connected to it. No clock synchronisation between the laptops is needed, because the order comes from the vector clocks alone.")
    w.h("2.2 Drawing the graph", 2)
    w.p("Each process is a horizontal line. An event is placed in the column given by the longest chain of events "
        "before it, so every arrow points to the right. Grey arrows are the order inside a process and blue "
        "arrows are messages. A dashboard in the browser shows a run live, replays it step by step, and colours the "
        "past, the future and the concurrent events of whichever event is clicked (Figure 2).")
    w.figure(os.path.join(ROOT, "examples", "textbook.png"),
             "Textbook scenario: 9 events and 11 concurrent pairs (red dashed lines).", 16,
             "Space-time diagram of three processes with vector timestamps")
    w.p("Event c with clock (3,0,0) and event d with clock (2,1,0) are concurrent: c is larger in the first "
        "position and d in the second. Event b with (2,0,0) happens before d because b sent the message that d received.")

    w.figure(os.path.join(ROOT, "examples", "dashboard.png"),
             "Live dashboard. The selected event is yellow, its past blue, its future green, and concurrent events red.",
             13.5, "Screenshot of the dashboard with one event selected")
    w.h("2.3 Finding bugs with vector clocks", 2)
    w.p("Race: two accesses to the same variable, at least one of them a write, that are concurrent. Nothing fixes their "
        "order, so the result depends on timing. In the “conflict” scenario two clients write x without seeing each other, "
        "and the program reports the two writes and both read–write pairs.")
    w.p("Overtaking: message m1 was sent causally before m2 to the same process but was delivered after it. In the "
        "“overtake” scenario P0 asks a question and P1 answers it, but P2 receives the answer first because the network "
        "delayed the question. Causal delivery prevents this (Raynal, Schiper and Toueg, 1991). Every message carries an N × N table "
        "of how many messages each process is known to have sent to each other process. The receiver holds a "
        "message back until it has delivered all earlier messages that the table lists for it. The price is N² numbers per message and some waiting.")

    w.h("3. Decomposition with PCAM")
    w.p("The pairs form the upper triangle of an E × E table. Row i compares event i with every later event j > i.")
    w.table("PCAM design of the concurrency detector.", ["Step", "Decision"], [
        ["Partitioning", "Domain decomposition: one task per row i. Rows are independent because clocks are never changed. "
                         "Row i holds E−1−i comparisons, so tasks are unequal."],
        ["Communication", "Workers read the clocks from one shared-memory block. They exchange nothing while computing. "
                          "Each returns its count and its totals per event once, at the end."],
        ["Agglomeration", "Rows are grouped into chunks with about the same number of pairs, 16 chunks per worker by default. "
                          "This keeps scheduling cost small next to the work in a chunk."],
        ["Mapping", "One worker process per rank. In the dynamic schedule a free worker takes the next chunk; "
                    "block and cyclic are fixed assignments for comparison."]], [3.2, 13])

    w.h("4. Parallel design")
    w.p("Workers are processes, not threads, because Python's global interpreter lock would make threads take turns "
        "on the interpreter work in every row. The serial baseline and all workers call the same comparison function, so the "
        "measured speedup comes from parallelism and not from different code.")
    w.h("4.1 Granularity and load balance", 2)
    w.p("Load imbalance is λ = (pairs compared by the busiest worker) / (mean pairs per worker), so 1.0 is perfect. Three "
        "schedules are implemented:")
    w.bullets([
        "Block: worker r gets the r-th group of E/p consecutive rows. The first worker gets all the longest rows. "
        "Its share works out to λ = 2 − 1/p, which is 1.5 for p = 2 and approaches 2.",
        "Cyclic: worker r gets rows r, r+p, r+2p and so on. Long and short rows are mixed, so λ is almost exactly 1.",
        "Dynamic: rows are cut into chunks of equal work, and a shared counter hands them out. A worker that is "
        "slowed down by other programs simply takes fewer chunks."])
    w.h("4.2 Synchronisation", 2)
    w.p("There is one lock. It protects the chunk counter and is held only to read and add 1, so it is taken "
        "about 17 times per worker in a run. The clocks need no lock because they are read-only. Totals per event would be a race "
        "condition if shared, since two workers can add to the same event. Each worker therefore has a private "
        "array, and the parent adds the arrays at the end (privatisation and reduction).")

    w.h("5. Correctness")
    w.bullets([
        "Parallel against serial: for p = 1, 2, 4, 8, all three schedules and both comparison methods (Section 7.3), the count, the "
        "totals per event and the full sorted list of pairs are identical.",
        "Serial against an independent method: the concurrent pairs are also found by following graph edges, without "
        "looking at any clock. Both methods agree on generated traces and on runs of real processes.",
        "Causal delivery: with random network delays, no message is overtaken and none is lost. Without it, overtaking occurs.",
        "TCP: three nodes in separate processes produce exactly the trace of the local version.",
        "Hand calculation: the clocks of the textbook scenario match values worked out on paper.",
        "During the study itself, every timed parallel run is compared with the serial result."])

    w.h("6. Scalability study")
    w.h("6.1 Method", 2)
    w.p(f"Machine: {env['cpu']}, {cores} logical CPUs, {env['os']}, Python {env['python']}, NumPy {env['numpy']}. "
        f"Input: generated traces of {n} processes with {', '.join(f'{s:,}' for s in sizes)} events. "
        f"Each time is the median of {env['repeats']} runs, with the values of p interleaved. T_s is the serial "
        "program. T_p covers copying the clocks to shared memory, comparing, collecting and reducing. Starting "
        f"the workers is a one-off cost, {last['startup'] * 1e3:.0f} ms for p = {int(last['p'])}, and is not in T_p.")
    w.p("Speedup is S = T_s / T_p, efficiency is E = S / p, and the Karp–Flatt metric is e = (1/S − 1/p) / (1 − 1/p). "
        "Karp–Flatt is undefined for p = 1.")
    w.h("6.2 Results", 2)
    w.table("Strong scaling with the dynamic schedule.",
            ["Events", "p", "T_s (s)", "T_p (s)", "Speedup S", "Efficiency E", "Karp–Flatt e"],
            [[f"{int(r['events']):,}", int(r["p"]), f"{r['T_s']:.3f}", f"{r['T_p']:.3f}", f"{r['speedup']:.2f}",
              f"{r['efficiency']:.2f}", f"{r['karp_flatt']:.3f}" if r["p"] > 1 else "–"] for r in scaling])
    w.figure(os.path.join(RESULTS, "speedup.png"), "Speedup against p.", 14, "Line chart of speedup against workers")
    w.figure(os.path.join(RESULTS, "efficiency.png"), "Efficiency against p.", 14, "Line chart of efficiency against workers")
    w.h("6.3 The knee of the curve", 2)
    why = (f"This is the number of logical CPUs. Up to this point each extra worker gets a CPU of its own. Beyond it, workers "
           "share CPUs, so p grows while the computing power does not." if k == cores else
           f"The machine has {cores} logical CPUs. Logical CPUs can share a physical core, and all cores share cache, memory "
           "bandwidth and a power budget, so the later workers add less than the first ones." if k < cores else
           f"The machine has {cores} logical CPUs, so differences beyond that point are measurement noise.")
    w.p(f"The knee is taken as the p with the largest product S × E, the best trade between speed and cost. For "
        f"{sizes[-1]:,} events it lies at p = {k}, with S = {knee['speedup']:.2f} and E = {knee['efficiency']:.2f}. {why} "
        f"The highest speedup measured was {best['speedup']:.2f} at p = {int(best['p'])}, and at p = {int(last['p'])} "
        f"efficiency has fallen to {last['efficiency']:.2f}.")

    w.h("6.4 Weak scaling", 2)
    w.p("Here the number of pairs per worker stays fixed, so the number of events grows with the square root of p. The scaled "
        "speedup is T_s / T_p with T_s measured on the same, larger input.")
    w.table("Weak scaling.", ["p", "Events", "T_s (s)", "T_p (s)", "Scaled speedup", "Efficiency"],
            [[int(r["p"]), f"{int(r['events']):,}", f"{r['T_s']:.3f}", f"{r['T_p']:.3f}", f"{r['scaled_speedup']:.2f}",
              f"{r['weak_efficiency']:.2f}"] for r in weak])
    w.figure(os.path.join(RESULTS, "weak.png"), "Efficiency with a fixed problem and with fixed work per worker.", 12,
             "Line chart of strong and weak scaling efficiency")
    small = {int(r["p"]): r for r in scaling if r["events"] == sizes[0]}
    wk = {int(r["p"]): r for r in weak}
    w.p(f"At p = {k}, weak efficiency is {wk[k]['weak_efficiency']:.2f} and strong efficiency on {sizes[0]:,} events is "
        f"{small[k]['efficiency']:.2f}. Gustafson's law predicts that growing the problem hides fixed overhead. "
        + (f"Beyond {cores} workers both curves fall together: no problem size can make up for CPUs that are not there."
           if last["p"] > cores else "It cannot hide limits of the hardware."))

    w.h("7. Bottleneck analysis")
    lost = knee["busy_total"] / knee["T_s"] - 1
    w.p(f"Where does the lost speedup go at the knee (p = {k}, {sizes[-1]:,} events)? Three causes were measured.")
    first = [at[(s, k)] for s in sizes]
    w.bullets([
        f"Serial work. T_p minus the time of the busiest worker is {knee['outside_kernel'] * 1e3:.1f} ms, or "
        f"{pct(knee['outside_kernel'] / knee['T_p'])} of T_p. This covers the copy, the messages and the reduction.",
        f"Slower workers. The compute times of all workers add up to {knee['busy_total']:.3f} s, against {knee['T_s']:.3f} s for the "
        f"serial program: {pct(abs(lost))} {'more' if lost >= 0 else 'less'} for the same comparisons. "
        + ("The CPUs slow each other down when all are busy, through shared cache, memory and clock speed, "
           "and through other programs on the machine." if lost > 0.02 else "The workers hardly slow each other down."),
        f"Waiting. A worker computes for {knee['busy_total'] / k:.3f} s on average, so it spends about "
        f"{(knee['T_p'] - knee['outside_kernel'] - knee['busy_total'] / k) * 1e3:.0f} ms waiting for the slowest one. "
        f"The dynamic schedule limits this to about one chunk, here {knee['busy_total'] / (16 * k) * 1e3:.0f} ms of work."])
    if k > 1:
        kf = [r["karp_flatt"] for r in first]
        trend = ("It falls as the input grows. A truly serial fraction would stay the same, so the loss is mostly "
                 "overhead that matters less for larger inputs." if kf[-1] < kf[0] * 0.8 else
                 "It does not fall clearly as the input grows, so the loss is roughly proportional to the work, as "
                 "expected when busy CPUs slow each other down.")
        w.p(f"The Karp–Flatt metric at p = {k} is {', '.join(f'{x:.3f}' for x in kf)} for "
            f"{', '.join(f'{s:,}' for s in sizes)} events. {trend}")
    if last["p"] > cores:
        w.p(f"For p > {cores} the metric rises to {last['karp_flatt']:.3f}. This does not mean that the program became more serial. "
            "The formula assumes p CPUs, and here several workers share each one.")
    w.h("7.1 Effect of the schedule", 2)
    w.table(f"Schedules on {sizes[-1]:,} events.", ["p", "Schedule", "T_p (s)", "Imbalance λ"],
            [[int(r["p"]), r["schedule"], f"{r['T_p']:.3f}", f"{r['imbalance']:.2f}"] for r in sched])
    pm = int(min(sched, key=lambda r: abs(r["p"] - cores))["p"])
    s_at = {r["schedule"]: r for r in sched if int(r["p"]) == pm}
    w.p(f"At p = {pm}, the block schedule takes {s_at['block']['T_p'] / s_at['dynamic']['T_p']:.2f} times as long as the dynamic one, because "
        f"everyone waits for the first worker (λ = {s_at['block']['imbalance']:.2f}). Cyclic takes {s_at['cyclic']['T_p']:.3f} s and dynamic "
        f"{s_at['dynamic']['T_p']:.3f} s. Cyclic divides this problem evenly without any lock. Dynamic adapts when the CPUs run "
        "at different speeds." + (f" With more workers than CPUs the gap closes, because CPUs left by early "
        "finishers go to the workers still running." if max(r["p"] for r in sched) > cores else ""))
    w.h("7.2 Effect of the chunk size", 2)
    w.table(f"Granularity of the dynamic schedule, p = {int(grain[0]['p'])}, {sizes[-1]:,} events.",
            ["Chunks per worker", "T_p (s)", "Imbalance λ"],
            [[int(r["chunks_per_worker"]), f"{r['T_p']:.3f}", f"{r['imbalance']:.2f}"] for r in grain])
    lo, hi = min(r["T_p"] for r in grain), max(r["T_p"] for r in grain)
    w.p(f"The slowest setting takes {pct(hi / lo - 1)} longer than the fastest. "
        "Chunks hold equal work, so even one chunk per worker is balanced on paper. Many small chunks cost little because "
        "each needs only one short lock. Here λ counts pairs, so a value above 1 means that a faster worker took more chunks, "
        "which is what the dynamic schedule is meant to do.")

    w.h("7.3 A better algorithm", 2)
    f, g = kern["fast"], kern["full"]
    w.p("The full comparison reads all N counters of both events. One counter per direction is enough. A process's own counter numbers its "
        "events, so a → b holds exactly when b's counter for a's process has reached a's own counter: b has “heard of” a. "
        "This lowers the work from O(E²N) to O(E²).")
    w.table(f"Full and single-counter comparison, {int(f['events']):,} events, N = {n}.",
            ["Comparison", "T_s (s)", f"T_p (s), p = {int(f['p'])}", "Speedup"],
            [[x["kernel"], f"{x['T_s']:.3f}", f"{x['T_p']:.3f}", f"{x['speedup']:.2f}"] for x in (g, f)])
    w.p(f"The better algorithm is {g['T_s'] / f['T_s']:.1f} times faster on one CPU, while {int(g['p'])} workers speed the full "
        f"comparison up {g['speedup']:.1f} times. Together they give {g['T_s'] / f['T_p']:.1f} times. "
        "The gain is below N because the count of concurrent events per row costs the same in both. The speedups in Section 6 "
        "are therefore relative to the serial version of the same algorithm, not to the best serial program.")

    w.h("8. Conclusion")
    w.p(f"The program runs real communicating processes, timestamps their events with vector clocks, finds all concurrent pairs "
        f"and draws the happens-before graph. The parallel detector gives exactly the serial result and reaches a speedup of "
        f"{knee['speedup']:.2f} on {k} workers, an efficiency of {pct(knee['efficiency'])}. The triangular shape of the work makes a plain "
        "block split a poor choice, and equal-work chunks or a cyclic split solve it.")
    w.p("The main limits are that the graph is readable only for small runs (the program stops drawing above 400 events), and that "
        "comparing all pairs grows with E². For small inputs the serial program is the better choice, since copying and messages cost "
        "more than the comparisons. Since the events of one process are already in order, binary search could count the concurrent events without "
        "comparing every pair. The TCP mode has no encryption or password and does not survive the crash of a node.")

    w.h("References")
    w.bullets([
        "L. Lamport, “Time, Clocks, and the Ordering of Events in a Distributed System”, Communications of the ACM, 21(7), 1978.",
        "C. J. Fidge, “Timestamps in Message-Passing Systems That Preserve the Partial Ordering”, 11th Australian Computer Science Conference, 1988.",
        "F. Mattern, “Virtual Time and Global States of Distributed Systems”, Parallel and Distributed Algorithms, 1989.",
        "A. H. Karp and H. P. Flatt, “Measuring Parallel Processor Performance”, Communications of the ACM, 33(5), 1990.",
        "M. Raynal, A. Schiper and S. Toueg, “The Causal Ordering Abstraction and a Simple Way to Implement It”, Information Processing Letters, 39(6), 1991.",
        "J. L. Gustafson, “Reevaluating Amdahl's Law”, Communications of the ACM, 31(5), 1988.",
        "I. Foster, Designing and Building Parallel Programs, Addison-Wesley, 1995 (PCAM)."])
    path = os.path.join(HERE, "Report.docx")
    d.save(path)
    print("wrote", path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--member", action="append", help='"Name, ID", give it twice')
    build(ap.parse_args().member or ["Muhammad Haris Hussain, [student ID]", "[Second member, student ID]"])
