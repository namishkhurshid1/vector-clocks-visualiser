"""Draw speedup.png and efficiency.png from results/scaling.csv."""
from __future__ import annotations

import csv
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLOURS, MARKERS = ["#2a78d6", "#eb6834", "#1baf7a"], ["o", "s", "^"]
INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e1e0d9"


def load(folder):
    with open(os.path.join(folder, "scaling.csv")) as f:
        rows = [{k: float(v) if v else None for k, v in r.items()} for r in csv.DictReader(f)]
    with open(os.path.join(folder, "environment.json")) as f:
        return rows, json.load(f)


def _chart(rows, env, column, title, ylabel, ideal, path):
    fig, ax = plt.subplots(figsize=(6.8, 4.1), dpi=170)
    procs = sorted({int(r["p"]) for r in rows})
    ax.plot(procs, [ideal(p) for p in procs], "--", color=MUTED, lw=1.3, label="ideal")
    for k, e in enumerate(sorted({int(r["events"]) for r in rows})):
        line = [r for r in rows if r["events"] == e]
        ax.plot([r["p"] for r in line], [r[column] for r in line], color=COLOURS[k], marker=MARKERS[k],
                lw=2, ms=7, mec="white", mew=1, label=f"{e:,} events")
    cores = env["logical_cpus"]
    top = 1.25 * max(r[column] for r in rows)
    ax.set_ylim(0, top)
    ax.axvline(cores, color=MUTED, lw=1, ls=":")
    ax.text(cores * 1.04, top * 0.03, f"{cores} logical CPUs", color=MUTED, fontsize=9)
    ax.set_xscale("log", base=2)
    ax.set_xticks(procs, [str(p) for p in procs])
    ax.set_xlabel("worker processes p", color=INK)
    ax.set_ylabel(ylabel, color=INK)
    ax.set_title(title, loc="left", fontsize=12, color=INK)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(colors=MUTED)
    ax.legend(frameon=False, fontsize=9, loc="upper left", bbox_to_anchor=(1.0, 1.0))
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    print("wrote", path)


def plot_all(folder="results"):
    rows, env = load(folder)
    _chart(rows, env, "speedup", "Speedup against number of workers", "speedup S = T_s / T_p",
           lambda p: p, os.path.join(folder, "speedup.png"))
    _chart(rows, env, "efficiency", "Efficiency against number of workers", "efficiency E = S / p",
           lambda p: 1, os.path.join(folder, "efficiency.png"))


if __name__ == "__main__":
    plot_all(*sys.argv[1:])
