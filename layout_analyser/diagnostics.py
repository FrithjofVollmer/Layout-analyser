"""Feedback on missing data, encoding gaps and extreme values.

Every analysis step reports findings with a level (``warning`` = a result is
missing, partial or doubtful; ``info`` = an assumption was applied). They are
printed to the console, written to ``<file>/diagnostics.csv`` (one block per
stage, replaced when that stage runs again) and collected for all files in
``examples/analyses/diagnostics_summary.csv``.

Extreme outliers are found with a robust z-score, z = 0.6745 (x - median) / MAD,
and flagged if |z| > OUTLIER_Z. If the MAD is 0 (most values equal), a value
is flagged if it is more than OUTLIER_FACTOR times, or less than
1/OUTLIER_FACTOR of, the median. Fewer than OUTLIER_MIN_N values are not
tested. Flagged values are kept in all tables.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

OUTLIER_Z = 3.5
OUTLIER_FACTOR = 3.0
OUTLIER_MIN_N = 5
COLUMNS = ["file", "stage", "level", "category", "location", "message", "value",
           "reference", "xml_id"]


def finding(stage: str, level: str, category: str, message: str, location: str = "",
            value=None, reference=None, xml_id: str = "") -> dict:
    return dict(stage=stage, level=level, category=category, location=location,
                message=message, value=value, reference=reference, xml_id=xml_id)


def robust_z(s: pd.Series) -> pd.Series:
    """0.6745 (x - median) / MAD; NaN where undefined."""
    x = pd.to_numeric(s, errors="coerce").astype(float)
    med = x.median()
    mad = (x - med).abs().median()
    if not mad or np.isnan(mad):
        return pd.Series(np.nan, index=s.index)
    return 0.6745 * (x - med) / mad


def outliers(s: pd.Series) -> pd.Series:
    """Boolean mask of extreme outliers (see module docstring)."""
    x = pd.to_numeric(s, errors="coerce").astype(float)
    if x.count() < OUTLIER_MIN_N:
        return pd.Series(False, index=s.index)
    z = robust_z(x)
    if z.notna().any():
        return (z.abs() > OUTLIER_Z).fillna(False)
    med = x.median()
    if not med or np.isnan(med):
        return pd.Series(False, index=s.index)
    return ((x > OUTLIER_FACTOR * med) | (x < med / OUTLIER_FACTOR)).fillna(False)


def outlier_findings(stage: str, df: pd.DataFrame, cols: dict[str, str], where) -> list[dict]:
    """Findings for every flagged value; ``where(row)`` gives the location."""
    out = []
    for col, label in cols.items():
        if col not in df:
            continue
        mask = outliers(df[col])
        med = df[col].median()
        z = robust_z(df[col])
        for i in df.index[mask]:
            v = df.at[i, col]
            zt = f"robust z = {z[i]:.1f}" if pd.notna(z[i]) else f"{v / med:.2g} × median" if med else ""
            out.append(finding(stage, "warning", "extreme outlier",
                               f"{label} = {v:g} vs. file median {med:g} ({zt}); check the encoding "
                               f"or a partial page/line", where(df.loc[i]), v, med))
    return out


def flag_column(df: pd.DataFrame, cols) -> pd.Series:
    """Per row, the names of the columns whose value is an extreme outlier."""
    flags = pd.Series("", index=df.index)
    for c in cols:
        if c in df:
            m = outliers(df[c])
            flags[m] = flags[m].where(flags[m] == "", flags[m] + ";") + c
    return flags


def write(folder: Path, name: str, stage: str, rows: list[dict], echo: bool = True) -> None:
    """Replace the findings of ``stage`` in ``folder/diagnostics.csv``."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "diagnostics.csv"
    old = pd.read_csv(path, dtype=str, keep_default_na=False) if path.exists() else pd.DataFrame(columns=COLUMNS)
    old = old[old["stage"] != stage]
    new = pd.DataFrame([dict(file=name, **r) for r in rows], columns=COLUMNS)
    df = pd.concat([old, new.astype(str).replace({"None": "", "nan": ""})], ignore_index=True)
    df.to_csv(path, index=False)
    if echo:
        warn = [r for r in rows if r["level"] == "warning"]
        for r in warn[:8]:
            loc = f" [{r['location']}]" if r["location"] else ""
            print(f"         ! {r['category']}{loc}: {r['message']}")
        if len(warn) > 8:
            print(f"         ! … {len(warn) - 8} more warnings in {path.name}")


def write_summary(out_dir: Path) -> Path:
    """Collect every ``diagnostics.csv`` under ``out_dir`` into one table."""
    files = sorted(out_dir.glob("*/diagnostics.csv"))
    frames = [pd.read_csv(f, dtype=str, keep_default_na=False) for f in files]
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
    path = out_dir / "diagnostics_summary.csv"
    df.to_csv(path, index=False)
    return path


# --------------------------------------------------------------------------
# Checks per stage
# --------------------------------------------------------------------------
def reading_checks(doc) -> list[dict]:
    """Header data and encoding findings of the MEI reader."""
    rows = []
    if doc.dims_cm is None:
        rows.append(finding("reading", "warning", "missing data",
                            f"No usable page size ({doc.dims_note}). cm-based ratios stay empty; "
                            "give one with --page-size HxW.", "meiHead"))
    elif doc.dims_note.startswith("CLI"):
        rows.append(finding("reading", "info", "assumption", f"Page size from {doc.dims_note}.", "meiHead"))
    if not doc.breaks:
        rows.append(finding("reading", "warning", "missing data",
                            "No <sb>/<pb> encoded: the whole file is one system; layout metrics "
                            "per line and page are not meaningful."))
    elif not any(b.kind == "pb" for b in doc.breaks):
        rows.append(finding("reading", "info", "assumption",
                            "No <pb> encoded: all systems are read as one page."))
    if doc.mensural and any(m.meter is None for m in doc.measures):
        rows.append(finding("reading", "info", "assumption",
                            "White mensural notation without meter: @tstamp is read in minimae."))
    zero = [m for m in doc.measures if m.dur == 0]
    if zero:
        rows.append(finding("reading", "warning", "missing data",
                            f"{len(zero)} measure(s) without measurable duration.",
                            "mm. " + ", ".join(str(m.n) for m in zero[:10])))
    from .mei import meter_eighths
    over = [m for m in doc.measures if m.meter and m.dur > meter_eighths(m.meter) * m.n_expanded]
    for m in over:
        rows.append(finding("reading", "warning", "overfull measure",
                            f"Measure lasts {float(m.dur):g} eighths, the meter allows "
                            f"{float(meter_eighths(m.meter) * m.n_expanded):g} (e.g. mRest/multiRest and notes in "
                            "one <measure>); its system duration is too long.", f"m. {m.n}",
                            float(m.dur), float(meter_eighths(m.meter) * m.n_expanded)))
    if doc.figures:
        with_f = {f.measure_idx for f in doc.figures}
        if len(with_f) < 0.5 * len(doc.measures):
            rows.append(finding("reading", "info", "partial encoding",
                                f"Bass figures are encoded in only {len(with_f)} of {len(doc.measures)} "
                                "measures; figure-based results cover these measures only."))
    rows += [finding("reading", i["level"], i["category"], i["message"], i["location"],
                     xml_id=i.get("xml_id", "")) for i in doc.issues]
    return rows


def layout_checks(doc, r: dict) -> list[dict]:
    """Missing values and extreme outliers in the layout tables."""
    lines, pages, systems = r["lines"], r["pages"], r["systems"]
    rows = []
    empty = systems[systems["measures_expanded"] == 0]
    for s in empty.itertuples():
        rows.append(finding("layout", "warning", "missing data",
                            "System without a measure start (e.g. a cadenza after a mid-measure "
                            "<sb>); per-measure ratios are empty.", f"system {s.system}, page {s.page_label}"))
    rows += outlier_findings("layout", systems, {
        "measures_expanded": "measures per system", "eighths": "duration per system (eighths)"},
        lambda x: f"system {x['system']}, page {x['page_label']}")
    rows += outlier_findings("layout", lines, {
        "noteheads": "noteheads per line", "noteheads_per_measure": "noteheads per measure"},
        lambda x: f"line {x['line']} (system {x['system']}, staff {x['staff']}), page {x['page_label']}")
    rows += outlier_findings("layout", pages, {
        "systems": "systems per page", "signs_total": "signs per page", "signs_per_line": "signs per line"},
        lambda x: f"page {x['page_label']}")
    if len(pages) <= 3:
        rows.append(finding("layout", "info", "few cases",
                            f"Only {len(pages)} page(s): per-page medians include partial first/last pages."))
    br = r["breaks"]
    if not br.empty and (br["scope"] == "system").sum() < 5:
        rows.append(finding("layout", "info", "few cases",
                            f"Only {(br['scope'] == 'system').sum()} internal break(s): break shares rest on few cases."))
    return rows


def harmony_checks(doc, slices: pd.DataFrame, gaps: list[dict], ctx_name: str | None,
                   ctx_missing: bool) -> list[dict]:
    rows = []
    if ctx_missing:
        rows.append(finding("harmony", "warning", "missing data",
                            f"Single-voice file without companion score ({ctx_name or 'none configured'}); "
                            "the harmony is that of one voice only (mostly confidence 'none')."))
    for g in gaps:
        rows.append(finding("harmony", "warning", "missing data",
                            f"{g['break_kind']} not analysed: {g['reason']}.",
                            f"after m. {g['after_measure']}", xml_id=g.get("xml_id") or ""))
    if not slices.empty:
        weak = slices["confidence"].isin(["low", "none"]).mean()
        if weak > 0.5:
            rows.append(finding("harmony", "warning", "low confidence",
                                f"{100 * weak:.0f} % of the beats have a low-confidence or no label.", value=round(weak, 3)))
        unc = slices.groupby("measure_idx")["key_uncertain"].first().mean()
        if unc > 0.5:
            rows.append(finding("harmony", "warning", "low confidence",
                                f"The local key is uncertain in {100 * unc:.0f} % of the measures.", value=round(unc, 3)))
    return rows


def compare_checks(voices: pd.DataFrame, ref, cmp) -> list[dict]:
    stage = f"compare vs {ref.name}"
    rows = []
    only = sorted(set(ref.staves) ^ set(cmp.staves))
    if only:
        rows.append(finding(stage, "warning", "missing data",
                            f"Staves present in only one file are not compared: {', '.join(only)}."))
    for r in voices[voices["mode"] == "exact"].itertuples():
        if r.similarity < 0.5:
            rows.append(finding(stage, "warning", "extreme value",
                                f"Exact similarity of staff {r.staff} is only {r.similarity:.2f}: check that "
                                "both files encode the same music and voice order.", f"staff {r.staff}",
                                round(r.similarity, 3)))
    return rows
