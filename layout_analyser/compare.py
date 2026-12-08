"""Analysis 3 - "Urtext" correlation.

Compares a source (``cmp``) with a reference score (``ref``):
* event sequence per voice (staff n), exact and with normalisations
  (enharmonic, pitch only, rhythm only) - no transposition, no ornament
  cleaning;
* counts of notational signs per voice and category;
* layout medians (Layout Basics) side by side;
* concordance of break positions (measure numbers).
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pandas as pd

from . import diagnostics, layout, plots
from .mei import MeiDocument

MODES = {
    "exact": "spelled pitch + duration",
    "enharmonic": "MIDI pitch + duration",
    "pitch_only": "spelled pitch, durations ignored",
    "rhythm_only": "durations, pitches ignored",
}


def _dur(x) -> str:
    return f"{float(x):g}"


def tokens(doc: MeiDocument, staff: str) -> list[tuple]:
    """Event tokens of one staff: (measure n, {mode: token}, xml:id, measure idx).

    Multi-measure rests are expanded into one rest per measure so that
    parts and scores encode rests comparably.
    """
    out = []
    for e in doc.events:
        if e.staff != staff or e.grace or e.kind == "space":
            continue
        m = doc.measures[e.measure_idx].n
        if e.is_sounding:
            ps = sorted(e.pitches, key=lambda p: p.midi)
            names = "+".join(p.name for p in ps)
            midis = "+".join(str(p.midi) for p in ps)
            tok = {"exact": f"{names}:{_dur(e.dur)}", "enharmonic": f"{midis}:{_dur(e.dur)}",
                   "pitch_only": names, "rhythm_only": _dur(e.dur)}
            out.append((m, tok, e.xml_id, e.measure_idx))
        else:
            n = e.n_measures if e.kind == "multirest" else 1
            for _ in range(n):
                d = _dur(e.dur / n)
                out.append((m, {"exact": f"r:{d}", "enharmonic": f"r:{d}",
                                "pitch_only": "r", "rhythm_only": f"r:{d}"}, e.xml_id,
                            e.measure_idx))
    return out


def voice_table(ref: MeiDocument, cmp: MeiDocument) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Similarity per voice and mode, plus the exact-mode alignment."""
    rows, align = [], []
    for staff in sorted(set(ref.staves) & set(cmp.staves), key=int):
        tr, tc = tokens(ref, staff), tokens(cmp, staff)
        label = cmp.staff_labels.get(staff) or ref.staff_labels.get(staff) or ""
        for mode in MODES:
            a = [t[1][mode] for t in tr]
            b = [t[1][mode] for t in tc]
            sm = SequenceMatcher(None, a, b, autojunk=False)
            ops = Counter()
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                ops[tag] += max(i2 - i1, j2 - j1) if tag == "replace" else (i2 - i1 or j2 - j1)
                if mode == "exact" and tag != "equal":
                    ra = [t[1]["enharmonic"] for t in tr[i1:i2]]
                    rb = [t[1]["enharmonic"] for t in tc[j1:j2]]
                    align.append(dict(
                        staff=staff, operation=tag,
                        ref_measures=_span(tr[i1:i2]), cmp_measures=_span(tc[j1:j2]),
                        ref_events=" ".join(a[i1:i2]), cmp_events=" ".join(b[j1:j2]),
                        enharmonically_equal=bool(ra) and ra == rb,
                        ref_ids=" ".join(t[2] or "" for t in tr[i1:i2]),
                        cmp_ids=" ".join(t[2] or "" for t in tc[j1:j2])))
            rows.append(dict(staff=staff, label=label, mode=mode, definition=MODES[mode],
                             n_events_ref=len(a), n_events_cmp=len(b),
                             similarity=sm.ratio(), matched=ops["equal"],
                             replaced=ops["replace"], inserted_in_cmp=ops["insert"],
                             deleted_from_ref=ops["delete"]))
    return pd.DataFrame(rows), pd.DataFrame(align)


def _span(toks) -> str:
    if not toks:
        return ""
    a, b = toks[0][0] or "?", toks[-1][0] or "?"
    return a if a == b else f"{a}-{b}"


def sign_table(ref: MeiDocument, cmp: MeiDocument) -> pd.DataFrame:
    """Notational signs per voice and category (ref vs cmp)."""
    cr = Counter((s.staff or "-", s.category) for s in ref.signs)
    cc = Counter((s.staff or "-", s.category) for s in cmp.signs)
    rows = []
    for staff, cat in sorted(set(cr) | set(cc)):
        r, c = cr[(staff, cat)], cc[(staff, cat)]
        rows.append(dict(staff=staff, category=cat, ref=r, cmp=c, diff=c - r,
                         ratio=c / r if r else np.nan))
    return pd.DataFrame(rows)


def layout_table(ref_long: pd.DataFrame, cmp_long: pd.DataFrame) -> pd.DataFrame:
    """Layout Basics medians side by side."""
    df = ref_long[["metric", "unit", "median"]].merge(
        cmp_long[["metric", "median"]], on="metric", suffixes=("_ref", "_cmp"))
    df["diff"] = df["median_cmp"] - df["median_ref"]
    df["ratio"] = df["median_cmp"] / df["median_ref"].replace(0, np.nan)
    return df


BREAK_TOLERANCE = 2   # events; "near" concordance window


def break_staff(doc: MeiDocument, ref: MeiDocument) -> str:
    """Staff that carries the breaks (config), else the first common staff."""
    from . import config
    s = config.BREAK_STAFF.get(doc.name) or config.BREAK_STAFF.get(ref.name)
    common = sorted(set(doc.staves) & set(ref.staves), key=int)
    return s if s in common else common[0]


def break_positions(doc: MeiDocument, toks) -> dict[int, tuple[str, str]]:
    """Barline breaks as boundaries in a staff's token sequence.

    Position p means 'break after the first p events of that staff'.
    Using event positions instead of measure numbers keeps the comparison
    valid when editions bar the music differently.
    """
    out = {}
    last = len(doc.measures) - 1
    for b in doc.breaks:
        if b.after_measure_idx is None or b.offset is not None or b.after_measure_idx == last:
            continue
        pos = sum(1 for t in toks if t[3] <= b.after_measure_idx)
        out[pos] = (b.kind, doc.measures[b.after_measure_idx].n or "")
    return out


def _map_positions(ref_toks, cmp_toks) -> callable:
    """Return f(cmp boundary) -> ref boundary from an exact-token alignment."""
    sm = SequenceMatcher(None, [t[1]["exact"] for t in ref_toks],
                         [t[1]["exact"] for t in cmp_toks], autojunk=False)
    ops = sm.get_opcodes()

    def f(j):
        for tag, i1, i2, j1, j2 in ops:
            if j1 <= j <= j2:
                if j2 == j1:
                    return i1
                return i1 + round((j - j1) * (i2 - i1) / (j2 - j1))
        return len(ref_toks)
    return f


def break_table(ref: MeiDocument, cmp: MeiDocument) -> tuple[pd.DataFrame, dict]:
    """Concordance of break positions after aligning the break-bearing voice."""
    staff = break_staff(cmp, ref)
    tr, tc = tokens(ref, staff), tokens(cmp, staff)
    pr, pc = break_positions(ref, tr), break_positions(cmp, tc)
    f = _map_positions(tr, tc)
    mapped = {f(j): (j, kind, n) for j, (kind, n) in pc.items()}
    ref_meas = lambda i: tr[min(i, len(tr)) - 1][0] if i > 0 and tr else ""
    ref_idx = lambda i: tr[min(i, len(tr)) - 1][3] if i > 0 and tr else 0
    rows = []
    for pos in sorted(set(pr) | set(mapped)):
        near = min((abs(pos - q) for q in (pr if pos in mapped else mapped)), default=None)
        rows.append(dict(
            staff=staff, ref_event_pos=pos, ref_after_measure=ref_meas(pos),
            ref_measure_idx=ref_idx(pos), ref=pr.get(pos, ("",))[0],
            cmp=mapped.get(pos, (None, ""))[1], cmp_after_measure=mapped.get(pos, (None, "", ""))[2],
            exact_match=pos in pr and pos in mapped,
            distance_to_nearest_other=near))
    df = pd.DataFrame(rows)
    shared = len(set(pr) & set(mapped))
    near = sum(1 for p in mapped if any(abs(p - q) <= BREAK_TOLERANCE for q in pr))
    union = len(set(pr) | set(mapped))
    stats = dict(break_staff=staff, n_breaks_ref=len(pr), n_breaks_cmp=len(pc),
                 shared_positions=shared, jaccard=shared / union if union else np.nan,
                 cmp_breaks_within_tolerance=near, tolerance_events=BREAK_TOLERANCE)
    return df, stats


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def plot_similarity(title, voices, folder):
    """Dot plot: one row per voice, one marker per mode (zoomed x axis)."""
    staves = list(dict.fromkeys(voices["staff"]))
    fig, ax = plots.plt.subplots(figsize=(7, 1.3 + 0.55 * len(staves)))
    markers = ["o", "s", "D", "^"]
    for i, mode in enumerate(MODES):
        sub = voices[voices["mode"] == mode].set_index("staff").loc[staves]
        y = np.arange(len(staves)) + (i - 1.5) * 0.12
        ax.plot(sub["similarity"], y, markers[i], color=plots.SERIES[i], ms=7, mec="white",
                mew=1, label=f"{mode.replace('_', ' ')} ({MODES[mode]})")
    lo = max(0.0, np.floor(voices["similarity"].min() * 50) / 50 - 0.02)
    ax.set_xlim(lo, 1.002)
    ax.set_yticks(np.arange(len(staves)), [f"Staff {s}" for s in staves])
    ax.set_ylim(len(staves) - 0.5, -0.5)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Sequence similarity (2·matched events / all events; axis zoomed)")
    ax.set_title(title)
    ax.legend(loc="upper left", bbox_to_anchor=(0, -0.35 if len(staves) == 1 else -0.18))
    return plots.save(fig, folder, "compare_similarity")


def plot_layout(title, lay, folder):
    sub = lay.dropna(subset=["ratio"])
    sub = sub[~sub["metric"].str.contains("share")]
    fig, ax = plots.plt.subplots(figsize=(7, 0.32 * len(sub) + 1.2))
    y = np.arange(len(sub))
    ax.axvline(1, color=plots.NEUTRAL, lw=1)
    ax.hlines(y, 1, sub["ratio"], color=plots.SERIES[0], lw=2)
    ax.plot(sub["ratio"], y, "o", color=plots.SERIES[0], ms=6, mec="white", mew=1.5)
    for yi, r in zip(y, sub.itertuples()):
        ax.text(max(r.ratio, 1) * 1.03, yi, f"{r.median_cmp:.3g} vs {r.median_ref:.3g}",
                va="center", fontsize=7, color=plots.TEXT_2)
    ax.set_yticks(y, [m.replace("_", " ") for m in sub["metric"]])
    ax.invert_yaxis()
    ax.set_xscale("log")
    ticks = [t for t in (0.25, 0.5, 0.67, 1, 1.5, 2, 4)
             if sub["ratio"].min() / 1.3 <= t <= sub["ratio"].max() * 1.3]
    ax.set_xticks(ticks, [f"{t:g}" for t in ticks])
    ax.xaxis.set_minor_locator(plots.plt.NullLocator())
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Median ratio compared / reference (log scale; 1 = equal)")
    ax.set_title(title)
    return plots.save(fig, folder, "compare_layout")


def plot_breaks(title, brk, ref, folder):
    fig, ax = plots.plt.subplots(figsize=(10, 1.8))
    for row, (col, label) in enumerate([("ref", "reference"), ("cmp", "compared")]):
        sub = brk[brk[col].fillna("") != ""]
        ax.scatter(sub["ref_measure_idx"] + 1, [row] * len(sub), marker="|", s=220,
                   lw=1.5 if col == "ref" else 2, color=plots.SERIES[row], label=label)
    ax.set_yticks([0, 1], ["reference", "compared"])
    ax.set_ylim(-0.6, 1.6)
    ax.invert_yaxis()
    ax.set_xlim(0, len(ref.measures) + 1)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x")
    ax.set_xlabel("Measure of the reference (document order); compared breaks mapped via event alignment")
    ax.set_title(title)
    return plots.save(fig, folder, "compare_breaks")


# --------------------------------------------------------------------------
def run(cmp: MeiDocument, ref: MeiDocument, folder: Path) -> dict:
    """Compare ``cmp`` against reference ``ref``; write CSVs and figures."""
    folder.mkdir(parents=True, exist_ok=True)
    voices, align = voice_table(ref, cmp)
    signs = sign_table(ref, cmp)
    lay = layout_table(layout.compute(ref)["long"], layout.compute(cmp)["long"])
    brk, bstats = break_table(ref, cmp)
    overview = pd.DataFrame([dict(compared=cmp.name, reference=ref.name, **bstats,
                                  **{f"similarity_{r.mode}_staff{r.staff}": r.similarity
                                     for r in voices.itertuples()})])
    for name, df in [("compare_overview", overview), ("compare_voices", voices),
                     ("compare_alignment", align), ("compare_signs", signs),
                     ("compare_layout", lay), ("compare_breaks", brk)]:
        df.to_csv(folder / f"{name}.csv", index=False, float_format="%.4g")
    t = f"{cmp.name}\nvs {ref.name}"
    plot_similarity(f"Event-sequence similarity per voice\n{t}", voices, folder)
    plot_layout(f"Layout medians\n{t}", lay, folder)
    plot_breaks(f"Break positions, staff {bstats['break_staff']} "
                f"({bstats['shared_positions']} identical, {bstats['cmp_breaks_within_tolerance']} within "
                f"±{BREAK_TOLERANCE} events)\n{t}", brk, ref, folder)
    diagnostics.write(folder.parent, cmp.name, f"compare vs {ref.name}",
                      diagnostics.compare_checks(voices, ref, cmp))
    return dict(voices=voices, alignment=align, signs=signs, layout=lay, breaks=brk,
                overview=overview)
