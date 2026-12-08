"""Group comparison: several sources of the same work side by side.

For each group in ``config.GROUPS`` (e.g. the three Violino II parts, the
three scores) all comparable results are collected into one table, and
each metric's spread across the sources is measured as the relative range
(max - min) / mean. The figures show the metrics where the sources differ
most:

* ``<group>_overview``          - all metrics, ranked by spread;
* ``<group>_distributions``     - per-line/per-page distributions of the
                                  most divergent layout metrics;
* ``<group>_sign_profile``      - notational signs per 100 noteheads;
* ``<group>_break_positions``   - breaks of all sources on the reference's
                                  measure axis (via event alignment);
* ``<group>_harmony_at_breaks`` - harmonic features at break barlines.
Output: ``examples/analyses/comparisons/``.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, plots

LINE_METRICS = {  # per-line / per-page columns behind the layout medians
    "measures_per_line": ("layout_lines", "measures_expanded", "Measures per line"),
    "noteheads_per_line": ("layout_lines", "noteheads", "Noteheads per line"),
    "attacks_per_line": ("layout_lines", "attacks", "Attacks per line"),
    "eighths_per_line": ("layout_lines", "eighths", "Duration per line (eighths)"),
    "noteheads_per_measure": ("layout_lines", "noteheads_per_measure", "Noteheads per measure"),
    "eighths_per_measure": ("layout_lines", "eighths_per_measure", "Eighths per measure"),
    "lines_per_page": ("layout_pages", "lines", "Lines (staves) per page"),
    "systems_per_page": ("layout_pages", "systems", "Systems per page"),
    "signs_per_page": ("layout_pages", "signs_total", "Signs per page"),
    "signs_per_line": ("layout_pages", "signs_per_line", "Signs per line (page median)"),
}
TOP_N = 4
MIN_EVIDENCE = 3     # rank a metric only if its largest value rests on >= 3 cases


def short(name: str) -> str:
    """'Corelli_op1_no2_1700_Sherard_Vln2...' -> 'Sherard 1700'."""
    m = re.search(r"_(\d{4})_([A-Za-z]+)", name)
    return f"{m.group(2)} {m.group(1)}" if m else name


def collect(names: list[str], A: Path) -> pd.DataFrame:
    """One row per metric, one column per source, plus spread and family."""
    rows: dict[tuple[str, str], dict] = {}
    evidence: dict[tuple[str, str], int] = {}

    def put(family, metric, src, val, count=None):
        """Store a value; ``count`` = number of cases behind it (if countable)."""
        rows.setdefault((family, metric), {})[src] = val
        if count is not None:
            evidence[(family, metric)] = max(evidence.get((family, metric), 0), int(count))

    for n in names:
        d = A / n
        long = pd.read_csv(d / "layout_summary_long.csv")
        for r in long.itertuples():
            k = re.match(r"(\d+)/\d+", str(r.note))      # break shares carry 'k/n'
            put("layout", r.metric, n, r.median, int(k.group(1)) if k else None)
        wide = pd.read_csv(d / "layout_summary.csv").iloc[0]
        put("layout", "pages", n, wide["pages"])
        put("layout", "systems", n, wide["systems"])
        put("layout", "lines", n, wide["lines"])
        pages = pd.read_csv(d / "layout_pages.csv")
        heads = pages["signs_noteheads"].sum()
        for c in pages.columns:
            if c.startswith("signs_") and c not in ("signs_total", "signs_per_line", "signs_per_system", "signs_per_measure",
                                                    "signs_per_cm2", "signs_noteheads") \
                    and c[6:] not in config.GROUP_EXCLUDE_SIGNS:
                put("signs per 100 noteheads", c[6:], n, 100 * pages[c].sum() / heads, pages[c].sum())
        corr = d / "harmony_break_correlation.csv"
        if corr.exists():
            c = pd.read_csv(corr)
            c = c[(c.scope == "internal barlines") & (c.break_group == "sb or pb")]
            for r in c.itertuples():
                put("harmony at breaks", r.feature, n, r.rate_break, r.k_break)
    df = pd.DataFrame([dict(family=f, metric=m, max_cases=evidence.get((f, m)), **v)
                       for (f, m), v in rows.items()])
    for n in names:                       # categories absent in a source = 0 signs
        if n not in df:
            df[n] = np.nan
        df.loc[df.family == "signs per 100 noteheads", n] = df.loc[
            df.family == "signs per 100 noteheads", n].fillna(0)
    vals = df[names].astype(float)
    complete = vals.notna().all(axis=1) & (vals.mean(axis=1) > 0)
    df["spread"] = np.where(complete, (vals.max(axis=1) - vals.min(axis=1)) / vals.mean(axis=1), np.nan)
    df["max_over_min"] = np.where(complete & (vals.min(axis=1) > 0),
                                  vals.max(axis=1) / vals.min(axis=1), np.nan)
    df["low_evidence"] = df["max_cases"].notna() & (df["max_cases"] < MIN_EVIDENCE)
    rankable = df["spread"].notna() & ~df["low_evidence"]
    df["_key"] = np.where(rankable, df["spread"], -1)
    df = df.sort_values("_key", ascending=False).drop(columns="_key").reset_index(drop=True)
    df["rank"] = np.nan
    ok = df["spread"].notna() & ~df["low_evidence"]
    df.loc[ok, "rank"] = np.arange(1, int(ok.sum()) + 1)
    return df


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def _legend_sources(ax, names, **kw):
    ax.legend(handles=[plots.plt.Line2D([], [], marker="o", ls="", color=plots.SERIES[i],
                                        ms=7, label=short(n)) for i, n in enumerate(names)], **kw)


def plot_overview(group, df, names, folder, k=16):
    sub = df.dropna(subset=["rank"]).head(k)
    vals = sub[names].astype(float)
    norm = vals.div(vals.max(axis=1), axis=0)
    fig, ax = plots.plt.subplots(figsize=(9, 0.34 * len(sub) + 1.6))
    y = np.arange(len(sub))
    ax.hlines(y, norm.min(axis=1), norm.max(axis=1), color=plots.GRID, lw=3, zorder=1)
    for i, n in enumerate(names):
        ax.plot(norm[n], y, "o", color=plots.SERIES[i], ms=7, mec="white", mew=1, zorder=3)
    for yi, (_, row) in zip(y, vals.iterrows()):
        txt = " / ".join(f"{row[n]:.3g}" for n in names)
        ax.text(1.03, yi, txt, va="center", fontsize=7, color=plots.TEXT_2,
                transform=ax.get_yaxis_transform())
    ax.set_yticks(y, [f"{r.family}: {r.metric.replace('_', ' ')}" for r in sub.itertuples()])
    ax.invert_yaxis()
    ax.set_xlim(0, 1.02)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Value relative to the largest of the three sources (1 = largest)")
    ax.set_title(f"{group.capitalize()}: the {len(sub)} most divergent results\n"
                 f"ranked by (max − min) / mean; metrics resting on < {MIN_EVIDENCE} cases excluded; "
                 f"values right: {' / '.join(short(n) for n in names)}", fontsize=9)
    _legend_sources(ax, names, loc="upper left", bbox_to_anchor=(0, -0.08 if len(sub) > 10 else -0.15),
                    ncols=len(names))
    return plots.save(fig, folder, f"{group}_overview")


def plot_distributions(group, df, names, A, folder):
    layout = df[(df.family == "layout") & df.metric.isin(LINE_METRICS)].dropna(subset=["rank"])
    top = layout.head(TOP_N)
    fig, axes = plots.plt.subplots(1, len(top), figsize=(3.2 * len(top), 3.6), squeeze=False)
    for ax, r in zip(axes[0], top.itertuples()):
        table, col, title = LINE_METRICS[r.metric]
        data = [pd.read_csv(A / n / f"{table}.csv")[col].dropna().to_numpy() for n in names]
        rng = np.random.default_rng(0)
        for i, v in enumerate(data):
            ax.scatter(i + rng.uniform(-0.18, 0.18, len(v)), v, s=12, color=plots.SERIES[i],
                       alpha=0.55, lw=0)
            if len(v):
                ax.hlines(np.median(v), i - 0.3, i + 0.3, color=plots.TEXT, lw=2)
        ax.set_xticks(range(len(names)), [short(n) for n in names], rotation=0, fontsize=8)
        ax.set_ylim(bottom=0)
        ax.set_title(f"{title}\nspread {r.spread:.2f}", fontsize=9)
    fig.suptitle(f"{group.capitalize()}: distributions of the most divergent layout metrics "
                 f"(dots = lines or pages, bar = median)", x=0.0, ha="left", fontsize=10, color=plots.TEXT)
    fig.tight_layout()
    plots.caption(fig, "Measures-based metrics depend on how a source bars the music (Mutij bars the closing "
                       "Allegro in double-length measures); duration per line is independent of barring.")
    return plots.save(fig, folder, f"{group}_distributions")


def plot_signs(group, df, names, folder, k=8):
    sub = df[df.family == "signs per 100 noteheads"].dropna(subset=["rank"]).head(k)
    fig, ax = plots.plt.subplots(figsize=(8, 0.42 * len(sub) + 1.5))
    y = np.arange(len(sub))
    for i, n in enumerate(names):
        ax.plot(sub[n], y + (i - 1) * 0.18, "o", color=plots.SERIES[i], ms=7, mec="white", mew=1,
                label=short(n))
        for yi, v in zip(y, sub[n]):
            ax.text(v, yi + (i - 1) * 0.18, f"  {v:.1f}", va="center", fontsize=7, color=plots.TEXT_2)
    ax.set_yticks(y, [m.replace("_", " ") for m in sub["metric"]])
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Signs per 100 noteheads (whole file)")
    ax.set_title(f"{group.capitalize()}: sign categories with the largest differences")
    ax.legend(loc="lower right")
    return plots.save(fig, folder, f"{group}_sign_profile")


def plot_break_positions(group, names, A, folder):
    ref = names[0]
    rows = []
    for n in names[1:]:
        f = A / n / f"urtext_vs_{ref}" / "compare_breaks.csv"
        if f.exists():
            b = pd.read_csv(f)
            if not rows:
                rows.append((ref, b[b["ref"].fillna("") != ""]["ref_measure_idx"].to_numpy()))
            rows.append((n, b[b["cmp"].fillna("") != ""]["ref_measure_idx"].to_numpy()))
    if not rows:
        return []
    fig, ax = plots.plt.subplots(figsize=(10, 0.55 * len(rows) + 1.3))
    for i, (n, xs) in enumerate(rows):
        ax.scatter(xs + 1, [i] * len(xs), marker="|", s=260, lw=2, color=plots.SERIES[names.index(n)])
    ax.set_yticks(range(len(rows)), [f"{short(n)} ({len(xs)})" for n, xs in rows])
    ax.set_ylim(len(rows) - 0.5, -0.5)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x")
    ax.set_xlabel(f"Measure of the reference {short(ref)} (document order); other sources mapped "
                  "via event alignment")
    ax.set_title(f"{group.capitalize()}: system and page breaks of all sources (count in brackets)")
    return plots.save(fig, folder, f"{group}_break_positions")


def plot_harmony(group, df, names, folder):
    sub = df[df.family == "harmony at breaks"]
    if sub.empty:
        return []
    sub = sub.sort_values("spread", ascending=False, na_position="last")
    fig, ax = plots.plt.subplots(figsize=(8, 0.42 * len(sub) + 1.5))
    y = np.arange(len(sub))
    h = 0.8 / len(names)
    for i, n in enumerate(names):
        ax.barh(y + (i - (len(names) - 1) / 2) * h, sub[n], height=h * 0.9, color=plots.SERIES[i],
                label=short(n))
    ax.set_yticks(y, [m.replace("_", " ") for m in sub["metric"]])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Share of break barlines with the feature (internal barlines)")
    ax.set_title(f"{group.capitalize()}: harmony at break barlines "
                 f"(13–21 breaks per source; see harmony_break_correlation.csv for p-values)", fontsize=9)
    ax.legend(loc="lower right")
    return plots.save(fig, folder, f"{group}_harmony_at_breaks")


def run(A: Path, groups: dict[str, list[str]] | None = None) -> Path:
    """Write group tables and figures to ``A / 'comparisons'``."""
    folder = A / "comparisons"
    folder.mkdir(parents=True, exist_ok=True)
    for group, names in (groups or config.GROUPS).items():
        names = [n for n in names if (A / n / "layout_summary.csv").exists()]
        if len(names) < 2:
            continue
        df = collect(names, A)
        out = df.rename(columns={n: short(n) for n in names})
        out.to_csv(folder / f"{group}_metrics.csv", index=False, float_format="%.4g")
        plot_overview(group, df, names, folder)
        plot_distributions(group, df, names, A, folder)
        plot_signs(group, df, names, folder)
        plot_break_positions(group, names, A, folder)
        plot_harmony(group, df, names, folder)
    return folder
