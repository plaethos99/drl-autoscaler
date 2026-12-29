"""Figures for the model-v0.5 in-place-resize AWS results (docs/aws-results-k8s-resize-v0.5/figures/).

    python docs/aws-results-k8s-resize-v0.5/make_figures.py

Reads summary.csv (this test) and docs/sim-results-v0.5/sim_eval_results.csv (simulator). Needs matplotlib.
"""
from __future__ import annotations

import csv
import statistics as st
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = HERE / "figures"
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
# id, label, colour, hatched, (simulator method, seed)
METHODS = [("rl", "RL (PPO v0.5)", "#2a78d6", False, ("PPO", "3")),
           ("threshold50", "Threshold, 50 % CPU target", "#eb6834", False, ("HPA-50", "-1")),
           ("static5", "Fixed 5 units", "#1baf7a", True, ("Static-5", "-1")),
           ("static6", "Fixed 6 units", "#1baf7a", False, ("Static-6", "-1"))]
SCEN = [("paper5min", "Generated pattern\n(paper5min)"), ("azure_typical", "Real traffic, held out\n(azure_typical)")]

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
    "text.color": INK, "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold",
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.grid.axis": "y",
    "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True, "legend.frameon": False,
})


def swatch(col, hatched):
    return dict(facecolor=SURFACE, edgecolor=col, hatch="////", linewidth=1.2) if hatched else dict(color=col, linewidth=0)


def legend(fig, extra=(), ncol=4):
    handles = [plt.Rectangle((0, 0), 1, 1, **swatch(c, h)) for _, _, c, h, _ in METHODS] + [h for h, _ in extra]
    fig.legend(handles, [m[1] for m in METHODS] + [t for _, t in extra], loc="upper center", ncol=ncol,
               bbox_to_anchor=(0.5, 1.0))


def bars(ax, x0, values, fmt, dots=True):
    """One group of bars: mean per method, dots = single runs."""
    step = 0.21
    for i, ((_, _, col, hatched, _), v) in enumerate(zip(METHODS, values)):
        x, m = x0 + (i - 1.5) * step, st.mean(v)
        ax.bar(x, m, step - 0.02, **swatch(col, hatched))
        if dots:
            ax.scatter([x + (k - (len(v) - 1) / 2) * 0.026 for k in range(len(v))], v, s=7, color=INK,
                       edgecolors=SURFACE, linewidths=0.5, zorder=3)
        ax.annotate(fmt.format(m), (x, max(v) if dots else m), textcoords="offset points", xytext=(0, 3),
                    ha="center", fontsize=8, color=INK2)


def main():
    OUT.mkdir(exist_ok=True)
    rows = list(csv.DictReader(open(HERE / "summary.csv")))
    sim = list(csv.DictReader(open(HERE.parent / "sim-results-v0.5" / "sim_eval_results.csv")))

    def aws(sc, metric):
        return [[float(r[metric]) for r in rows if r["run_id"].split("-")[1:3] == [m[0], sc]] for m in METHODS]

    def simulated(pattern):
        return [[float(r["sla_violation_pct"]) for r in sim if r["pattern"] == pattern
                 and (r["method"], r["train_seed"]) == m[4]] for m in METHODS]

    panels = [("sla_violation_pct", "SLA violations (% of 5 s steps)", "{:.1f}"),
              ("max_p95_ms", "Worst p95 latency (ms)", "{:.0f}"),
              ("avg_units", "CPU units (average; 1 unit = 0.1 vCPU)", "{:.2f}")]
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    for ax, (metric, title, fmt) in zip(axes, panels):
        for si, (sc, _) in enumerate(SCEN):
            bars(ax, si, aws(sc, metric), fmt)
        ax.set_title(title, loc="left")
        ax.set_xticks(range(2), [lab for _, lab in SCEN])
        ax.margins(y=0.1)
    legend(fig, [(plt.Line2D([], [], marker="o", color=INK, linestyle="", markersize=3.5), "one 5-min run")], ncol=5)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(OUT / "aws_resize_metrics.png", dpi=200)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(10, 3.9), sharey=True)
    for ax, simp, sc, title, lab in (
            (axes[0], "paper5min", "paper5min", "Generated pattern (paper5min)", "Simulator\n(20 episodes)"),
            (axes[1], "azure_trace_test", "azure_typical", "Real traffic, held out",
             "Simulator\n(20 random test windows)")):
        bars(ax, 0, simulated(simp), "{:.1f}", dots=False)
        bars(ax, 1, aws(sc, "sla_violation_pct"), "{:.1f}", dots=False)
        ax.set_xticks([0, 1], [lab, f"AWS\n(5 runs, {sc})"])
        ax.set_title(title, loc="left")
    axes[0].set_ylabel("SLA violations (% of 5 s steps)")
    axes[0].margins(y=0.1)
    legend(fig)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(OUT / "sim_vs_aws.png", dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    main()
