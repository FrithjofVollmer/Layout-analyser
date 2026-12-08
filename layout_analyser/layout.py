"""Analysis 1 - Layout Basics.

Counts per line (one staff of a system), per system and per page, the
musical content preceding system/page breaks, and file-level medians.
Durations are given in eighth notes.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

from . import diagnostics, plots
from .mei import Break, Event, MeiDocument

SIGN_GROUPS = {  # folding for the per-page chart (CSV keeps all categories)
    "noteheads": "Noteheads", "rests": "Rests", "accidentals": "Accidentals & dots",
    "dots": "Accidentals & dots", "slurs_ties": "Slurs & ties",
}


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------
LINE_OUTLIER_COLS = ["noteheads", "noteheads_per_measure"]
SYSTEM_OUTLIER_COLS = ["measures_expanded", "eighths"]
PAGE_OUTLIER_COLS = ["systems", "signs_total", "signs_per_line"]


def system_table(doc: MeiDocument) -> pd.DataFrame:
    """One row per system; a mid-measure <sb> splits its measure's time."""
    def new(s, page):
        return dict(system=s + 1, page=page, page_label=doc.page_labels[page], measures=0,
                    measures_expanded=0, eighths=Fraction(0), split_measures=0)
    rows: dict[int, dict] = {}
    for m in doc.measures:
        r = rows.setdefault(m.system, new(m.system, m.page))
        r["measures"] += 1
        r["measures_expanded"] += m.n_expanded
        if m.split_offset is not None:
            r["split_measures"] += 1
            r["eighths"] += m.split_offset
            rows.setdefault(m.system + 1, new(m.system + 1, m.page))["eighths"] += m.dur - m.split_offset
        else:
            r["eighths"] += m.dur
    staves = defaultdict(set)
    for e in doc.events:
        staves[e.system].add(e.staff)
    df = pd.DataFrame([rows[k] for k in sorted(rows)])
    df["staves"] = [len(staves[k]) for k in sorted(rows)]
    df["eighths"] = df["eighths"].astype(float)
    df["page"] = df["page"] + 1
    # systems without a starting measure (e.g. a grace-note cadenza after a
    # mid-measure <sb>) get NaN instead of infinite ratios
    df["eighths_per_measure"] = df["eighths"] / df["measures_expanded"].replace(0, np.nan)
    if doc.dims_cm:
        df["measures_per_cm_width"] = df["measures_expanded"] / doc.dims_cm[1]
    df["outliers"] = diagnostics.flag_column(df, SYSTEM_OUTLIER_COLS)
    return df


def line_table(doc: MeiDocument, systems: pd.DataFrame) -> pd.DataFrame:
    """One row per line, i.e. per staff within a system."""
    heads, attacks, grace, rests = Counter(), Counter(), Counter(), Counter()
    present = defaultdict(set)
    for e in doc.events:
        k = (e.system, e.staff)
        present[e.system].add(e.staff)
        heads[k] += len(e.pitches)
        if e.kind in ("rest", "mrest", "multirest"):
            rests[k] += 1
        if e.grace:
            grace[k] += len(e.pitches)
        else:
            # tied continuations are printed heads but not new attacks
            attacks[k] += sum(not p.tie_continuation for p in e.pitches)
    order = {s: i for i, s in enumerate(doc.staves)}
    rows = []
    for s in systems.itertuples():
        for staff in sorted(present[s.system - 1], key=order.get):
            k = (s.system - 1, staff)
            rows.append(dict(system=s.system, staff=staff, staff_label=doc.staff_labels.get(staff, ""),
                             page=s.page, page_label=s.page_label, measures=s.measures,
                             measures_expanded=s.measures_expanded, eighths=s.eighths,
                             noteheads=heads[k], noteheads_grace=grace[k], attacks=attacks[k],
                             rests=rests[k]))
    df = pd.DataFrame(rows)
    df.insert(0, "line", np.arange(1, len(df) + 1))
    per = df["measures_expanded"].replace(0, np.nan)
    df["noteheads_per_measure"] = df["noteheads"] / per
    df["eighths_per_measure"] = df["eighths"] / per
    if doc.dims_cm:
        df["measures_per_cm_width"] = df["measures_expanded"] / doc.dims_cm[1]
    # relative ratios: value / file median (used when no physical size is known)
    for col in ("measures_expanded", "noteheads", "eighths"):
        med = df[col].median()
        df[f"{col}_rel"] = df[col] / med if med else np.nan
    df["outliers"] = diagnostics.flag_column(df, LINE_OUTLIER_COLS)
    return df


def page_table(doc: MeiDocument, systems: pd.DataFrame, lines: pd.DataFrame) -> pd.DataFrame:
    """One row per page: systems, lines and notational-sign density by category."""
    page_of = {m.idx: m.page for m in doc.measures}
    cats = sorted({s.category for s in doc.signs})
    counts = defaultdict(Counter)
    for s in doc.signs:
        counts[page_of[s.measure_idx]][s.category] += 1
    rows = []
    for p in sorted({m.page for m in doc.measures}):
        sub = systems[systems["page"] == p + 1]
        row = dict(page=p + 1, page_label=doc.page_labels[p], systems=len(sub),
                   lines=int((lines["page"] == p + 1).sum()),
                   measures_expanded=int(sub["measures_expanded"].sum()))
        row.update({f"signs_{c}": counts[p][c] for c in cats})
        row["signs_total"] = sum(counts[p].values())
        rows.append(row)
    df = pd.DataFrame(rows)
    df["signs_per_line"] = df["signs_total"] / df["lines"]
    df["signs_per_system"] = df["signs_total"] / df["systems"]
    df["signs_per_measure"] = df["signs_total"] / df["measures_expanded"]
    if doc.dims_cm:
        h, w = doc.dims_cm
        df["lines_per_cm_height"] = df["lines"] / h
        df["systems_per_cm_height"] = df["systems"] / h
        df["signs_per_cm2"] = df["signs_total"] / (h * w)
    df["outliers"] = diagnostics.flag_column(df, PAGE_OUTLIER_COLS)
    return df


CLASSES = ("notes", "rests", "mixed")   # mixed: notes and rests (measure) / staves disagree (event)


def _measure_content(doc: MeiDocument, by_measure: dict, b: Break, staff: str):
    """Complete content of the last measure before a break with visible events in ``staff``.

    Returns (measure, events); in a measure split by the break only the
    part before the break counts. Measures where the staff has only
    <space> are skipped (not visible).
    """
    idx = b.after_measure_idx
    while idx is not None and idx >= 0:
        evs = [e for e in by_measure.get(idx, []) if e.staff == staff and e.kind != "space"
               and (b.offset is None or idx != b.after_measure_idx or e.onset < b.offset)]
        if evs:
            return doc.measures[idx], evs
        idx -= 1
    return None, []


def _classify(evs: list[Event]) -> tuple[str, str]:
    """(content of the whole measure, last event of each layer)."""
    if not evs:
        return "none", "none"
    notes = any(e.is_sounding for e in evs)
    rests = any(not e.is_sounding for e in evs)
    content = "mixed" if notes and rests else ("notes" if notes else "rests")
    layers = defaultdict(list)
    for e in evs:
        if not e.grace:
            layers[e.layer].append(e)
    last = [max(v, key=lambda e: e.onset) for v in layers.values()]
    return content, "notes" if any(e.is_sounding for e in last) else "rests"


def break_table(doc: MeiDocument) -> pd.DataFrame:
    """One row per break and scope (system + each staff)."""
    by_measure = defaultdict(list)
    for e in doc.events:
        by_measure[e.measure_idx].append(e)
    last_idx = len(doc.measures) - 1
    rows = []
    for i, b in enumerate(doc.breaks, 1):
        if b.after_measure_idx is None or (b.after_measure_idx == last_idx and b.offset is None):
            continue  # leading or final break: no music on one side
        m = doc.measures[b.after_measure_idx]
        base = dict(break_no=i, kind=b.kind, merged=b.merged, xml_id=b.xml_id, after_measure=m.n,
                    mid_measure=b.offset is not None, page=m.page + 1, system=m.system + 1)
        contents, lasts = [], []
        for staff in doc.staves:
            lm, evs = _measure_content(doc, by_measure, b, staff)
            content, last = _classify(evs)
            if content != "none":
                contents.append(content)
                lasts.append(last)
            dur = lambda f: float(sum((e.dur for e in evs if f(e)), Fraction(0)))
            total = dur(lambda e: True)
            rows.append(dict(**base, scope=f"staff {staff}",
                             last_measure=lm.n if lm else "",
                             last_measure_notes=sum(len(e.pitches) for e in evs),
                             last_measure_rests=sum(not e.is_sounding for e in evs),
                             last_measure_rest_share=dur(lambda e: not e.is_sounding) / total if total else np.nan,
                             last_measure_content=content, last_event=last,
                             tie_across=any(p.xml_id in doc.tie_starts for e in evs for p in e.pitches),
                             last_measure_ids=" ".join(e.xml_id or "" for e in evs)))
        # system: notes/rests only if every staff agrees, otherwise mixed
        sys_c = contents[0] if len(set(contents)) == 1 else "mixed"
        sys_l = lasts[0] if len(set(lasts)) == 1 else "mixed"
        rows.append(dict(**base, scope="system", last_measure="", last_measure_notes=None,
                         last_measure_rests=None, last_measure_rest_share=np.nan,
                         last_measure_content=sys_c, last_event=sys_l, tie_across=None,
                         last_measure_ids=""))
    return pd.DataFrame(rows)


def break_ratios(breaks: pd.DataFrame) -> pd.DataFrame:
    """Shares of breaks by preceding content (numerator, denominator, share).

    basis 'last measure': complete content of the last visible measure
    (notes only / rests only / mixed); basis 'last event': the last event
    of each layer (mixed only at system level, if staves disagree).
    """
    rows = []
    if breaks.empty:
        return pd.DataFrame()
    for scope in breaks["scope"].unique():
        for basis, col in (("last measure", "last_measure_content"), ("last event", "last_event")):
            for kind in ("sb", "pb", "all"):
                sub = breaks[(breaks["scope"] == scope) & ((breaks["kind"] == kind) | (kind == "all"))]
                n = len(sub)
                row = dict(scope=scope, basis=basis, break_kind=kind, n_breaks=n)
                for cls in CLASSES:
                    k = int((sub[col] == cls).sum())
                    row[f"n_{cls}"] = k
                    row[f"share_{cls}"] = k / n if n else np.nan
                rows.append(row)
    return pd.DataFrame(rows)


def summary(doc: MeiDocument, systems, lines, pages, ratios) -> tuple[pd.DataFrame, pd.DataFrame]:
    """File-level medians (wide: one column per metric) and a long version."""
    no_size = "no physical page size available"
    metrics = {
        "lines_per_page": (pages["lines"], "lines (staves)"),
        "systems_per_page": (pages["systems"], "systems"),
        "lines_per_cm_page_height": (pages.get("lines_per_cm_height"), "lines/cm"),
        "systems_per_cm_page_height": (pages.get("systems_per_cm_height"), "systems/cm"),
        "measures_per_line": (lines["measures_expanded"], "measures"),
        "measures_per_cm_page_width": (lines.get("measures_per_cm_width"), "measures/cm"),
        "noteheads_per_line": (lines["noteheads"], "noteheads"),
        "noteheads_per_measure": (lines["noteheads_per_measure"], "noteheads/measure"),
        "attacks_per_line": (lines["attacks"], "attacks"),
        "eighths_per_line": (lines["eighths"], "eighth notes"),
        "eighths_per_measure": (lines["eighths_per_measure"], "eighth notes/measure"),
        "signs_per_page": (pages["signs_total"], "signs"),
        "signs_per_cm2": (pages.get("signs_per_cm2"), "signs/cm²"),
        "signs_per_line": (pages["signs_per_line"], "signs/line"),
    }
    long_rows = []
    for name, (s, unit) in metrics.items():
        if s is None:
            long_rows.append(dict(metric=name, unit=unit, n=0, median=np.nan, mean=np.nan,
                                  sd=np.nan, min=np.nan, max=np.nan, note=no_size))
            continue
        long_rows.append(dict(metric=name, unit=unit, n=int(s.count()), median=s.median(),
                              mean=s.mean(), sd=s.std(), min=s.min(), max=s.max(), note=""))
    # break shares at system level
    names = {("last measure", "notes"): "after_notes_only", ("last measure", "rests"): "after_rests_only",
             ("last measure", "mixed"): "after_notes_and_rests",
             ("last event", "notes"): "last_event_note", ("last event", "rests"): "last_event_rest"}
    if not ratios.empty:
        for kind in ("sb", "pb", "all"):
            for (basis, cls), label in names.items():
                r = ratios[(ratios["scope"] == "system") & (ratios["basis"] == basis)
                           & (ratios["break_kind"] == kind)].iloc[0]
                long_rows.append(dict(metric=f"{kind}_{label}_share", unit="share",
                                      n=int(r["n_breaks"]), median=r[f"share_{cls}"],
                                      mean=np.nan, sd=np.nan, min=np.nan, max=np.nan,
                                      note=f"{int(r[f'n_{cls}'])}/{int(r['n_breaks'])}"))
    long = pd.DataFrame(long_rows)
    wide = dict(file=doc.name, pages=len(pages), systems=len(systems), lines=len(lines),
                staves_per_system=systems["staves"].median(),
                measures_encoded=len(doc.measures),
                measures_expanded=int(systems["measures_expanded"].sum()),
                page_height_cm=doc.dims_cm[0] if doc.dims_cm else np.nan,
                page_width_cm=doc.dims_cm[1] if doc.dims_cm else np.nan,
                page_size_source=doc.dims_note,
                outlier_systems=int((systems["outliers"] != "").sum()),
                outlier_lines=int((lines["outliers"] != "").sum()),
                outlier_pages=int((pages["outliers"] != "").sum()))
    wide.update({f"median_{r.metric}": r.median for r in long.itertuples()})
    return pd.DataFrame([wide]), long


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def _mark_outliers(ax, x, y, mask):
    """Ring marker above values flagged as extreme outliers."""
    if mask.any():
        top = ax.get_ylim()[1]
        ax.scatter(np.asarray(x)[mask], np.asarray(y)[mask] + 0.04 * top, s=26, facecolors="none",
                   edgecolors=plots.TEXT, linewidths=1.2, zorder=4, label="extreme outlier")


def plot_lines(doc, systems, lines, folder: Path):
    fig, axes = plots.plt.subplots(3, 1, figsize=(9, 7), sharex=True)
    page_starts = systems.index[systems["page"].diff().fillna(0) != 0]
    staves = list(dict.fromkeys(lines["staff"]))
    for ax, (col, title) in zip(axes[:2], [("measures_expanded", "Measures per system (= per line)"),
                                           ("eighths", "Duration per system (eighth notes)")]):
        ax.bar(systems["system"], systems[col], color=plots.SERIES[0], width=0.8)
        _mark_outliers(ax, systems["system"], systems[col],
                       systems["outliers"].str.contains(col, regex=False).to_numpy())
        ax.set_title(title)
    w = 0.8 / len(staves)
    ax = axes[2]
    for i, st in enumerate(staves):
        sub = lines[lines["staff"] == st]
        x = sub["system"] + (i - (len(staves) - 1) / 2) * w
        lab = doc.staff_labels.get(st) or f"staff {st}"
        ax.bar(x, sub["noteheads"], width=w, color=plots.SERIES[i % len(plots.SERIES)],
               label=f"staff {st}" + (f" ({lab})" if lab and not lab.startswith("staff") else ""))
        _mark_outliers(ax, x, sub["noteheads"],
                       sub["outliers"].str.contains("noteheads", regex=False).to_numpy())
    ax.set_title("Noteheads per line (one line = one staff of a system)")
    for ax in axes:
        for i in page_starts:
            ax.axvline(systems.loc[i, "system"] - 0.5, color=plots.NEUTRAL, lw=0.8, zorder=0)
    for ax, col in zip(axes[:2], ["measures_expanded", "eighths"]):
        med = systems[col].median()
        ax.axhline(med, color=plots.TEXT, lw=1, ls="--")
        ax.text(1.0, med, f" median {med:g}", transform=ax.get_yaxis_transform(),
                va="center", ha="left", fontsize=8, color=plots.TEXT)
    handles, labels = axes[2].get_legend_handles_labels()
    for a in axes[:2]:
        h, l_ = a.get_legend_handles_labels()
        if h and "extreme outlier" not in labels:
            handles, labels = handles + h, labels + l_
    by = dict(zip(labels, handles))
    if len(by) >= 2:
        axes[2].legend(by.values(), by.keys(), ncols=4, loc="upper left", bbox_to_anchor=(0, -0.3))
    axes[-1].set_xlabel("System in document order; grey rules = page breaks")
    fig.suptitle(f"{doc.name}: layout per system and line", x=0.0, ha="left", fontsize=11, color=plots.TEXT)
    fig.tight_layout()
    return plots.save(fig, folder, "layout_per_line")


def plot_pages(doc, pages, folder: Path):
    groups = defaultdict(lambda: np.zeros(len(pages)))
    for col in pages.columns:
        if col.startswith("signs_") and col not in ("signs_total", "signs_per_line", "signs_per_system",
                                                    "signs_per_measure", "signs_per_cm2"):
            groups[SIGN_GROUPS.get(col[6:], "Other signs")] += pages[col].to_numpy()
    order = ["Noteheads", "Rests", "Accidentals & dots", "Slurs & ties", "Other signs"]
    fig, ax = plots.plt.subplots(figsize=(max(5, 0.45 * len(pages) + 2), 3.8))
    bottom = np.zeros(len(pages))
    x = np.arange(len(pages))
    for i, g in enumerate([g for g in order if g in groups]):
        ax.bar(x, groups[g], bottom=bottom, color=plots.SERIES[i], width=0.75,
               edgecolor="white", linewidth=1, label=g)
        bottom += groups[g]
    _mark_outliers(ax, x, pages["signs_total"],
                   pages["outliers"].str.contains("signs_total", regex=False).to_numpy())
    ax.set_xticks(x, pages["page_label"])
    ax.set_xlabel("Page (source numbering)")
    ax.set_ylabel("Notational signs")
    ax.set_title(f"{doc.name}: sign density per page")
    ax.legend(ncols=3, loc="upper left", bbox_to_anchor=(0, -0.18))
    return plots.save(fig, folder, "layout_signs_per_page")


def plot_breaks(doc, ratios, folder: Path):
    sub = ratios[ratios["break_kind"].isin(["sb", "pb"]) & (ratios["n_breaks"] > 0)]
    if sub.empty:
        return []
    bases = [("last measure", {"notes": "notes only", "rests": "rests only", "mixed": "notes and rests"}),
             ("last event", {"notes": "note", "rests": "rest", "mixed": "staves differ"})]
    n = len(sub[sub["basis"] == "last measure"])
    fig, axes = plots.plt.subplots(1, 2, figsize=(11, 0.4 * n + 1.9), sharey=True)
    for ax, (basis, names) in zip(axes, bases):
        b = sub[sub["basis"] == basis]
        labels = [f"{r.scope} · {r.break_kind} (n={r.n_breaks})" for r in b.itertuples()]
        left = np.zeros(len(b))
        for i, cls in enumerate(CLASSES):
            vals = b[f"share_{cls}"].fillna(0).to_numpy()
            ax.barh(labels, vals, left=left, color=plots.SERIES[i], edgecolor="white",
                    linewidth=1, label=names[cls])
            left += vals
        ax.set_xlim(0, 1)
        ax.grid(axis="x")
        ax.grid(axis="y", visible=False)
        ax.set_xlabel("Share of breaks")
        ax.set_title(f"Content of the {basis} before the break")
        ax.legend(ncols=3, loc="upper left", bbox_to_anchor=(0, -0.5 if n < 4 else -0.2), fontsize=8)
    axes[0].invert_yaxis()
    fig.suptitle(f"{doc.name}: music preceding system (sb) and page (pb) breaks", x=0.0, ha="left",
                 fontsize=11, color=plots.TEXT)
    fig.tight_layout()
    return plots.save(fig, folder, "layout_breaks")


def compute(doc: MeiDocument) -> dict[str, pd.DataFrame]:
    """Compute all layout tables without writing anything."""
    systems = system_table(doc)
    lines = line_table(doc, systems)
    pages = page_table(doc, systems, lines)
    breaks = break_table(doc)
    ratios = break_ratios(breaks)
    wide, long = summary(doc, systems, lines, pages, ratios)
    return dict(systems=systems, lines=lines, pages=pages, breaks=breaks, ratios=ratios,
                summary=wide, long=long)


def run(doc: MeiDocument, folder: Path) -> dict[str, pd.DataFrame]:
    """Compute all layout tables, write CSVs, figures and diagnostics to ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    r = compute(doc)
    for name, key in [("layout_systems", "systems"), ("layout_lines", "lines"), ("layout_pages", "pages"),
                      ("layout_breaks", "breaks"), ("layout_break_ratios", "ratios"),
                      ("layout_summary", "summary"), ("layout_summary_long", "long")]:
        r[key].to_csv(folder / f"{name}.csv", index=False, float_format="%.4g")
    plot_lines(doc, r["systems"], r["lines"], folder)
    plot_pages(doc, r["pages"], folder)
    plot_breaks(doc, r["ratios"], folder)
    diagnostics.write(folder, doc.name, "reading", diagnostics.reading_checks(doc))
    diagnostics.write(folder, doc.name, "layout", diagnostics.layout_checks(doc, r))
    return r


def write_comparison(out_dir: Path) -> Path:
    """Collect every ``layout_summary.csv`` under ``out_dir`` into one table.

    One row per MEI file (all files analysed so far, not only the current
    run), so the medians of all sources can be compared side by side.
    """
    files = sorted(out_dir.glob("*/layout_summary.csv"))
    df = pd.concat((pd.read_csv(f) for f in files), ignore_index=True).sort_values("file")
    path = out_dir / "layout_summary_comparison.csv"
    df.to_csv(path, index=False, float_format="%.4g")
    return path
