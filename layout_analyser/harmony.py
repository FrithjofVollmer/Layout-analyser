"""Analysis 2 - Harmonic correlation.

Beat-wise harmonic reduction of a (multi-voice) MEI document and its
relation to system (<sb>) and page (<pb>) breaks.

Method (rule-based, transparent):
* local key: Krumhansl-Kessler profile correlation over a window of
  +/- KEY_WINDOW measures (within one <mdiv>), weighted by duration;
* chord per beat: pitches sounding at the beat onset or filling more than
  half of the beat; Roman numeral (scale-degree) label via music21;
* thoroughbass: generic intervals above the lowest sounding pitch are
  *derived* from the notes (column ``figures_derived``); figures encoded in
  the source (<harm>/<fb>) are reported separately (``figures_source``) and
  are never supplemented.
Uncertain keys/chords are flagged, not hidden.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from music21 import chord as m21chord
from music21 import key as m21key
from music21 import roman
from scipy.stats import fisher_exact

from . import diagnostics, plots
from .mei import MeiDocument, Pitch, measure_key, tstamp_unit

KEY_WINDOW = 2                     # measures on either side
KEY_R_MIN, KEY_MARGIN_MIN = 0.6, 0.03
# Krumhansl & Kessler (1982) key profiles, tonic first
KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
MAJOR_NAMES = ["C", "D-", "D", "E-", "E", "F", "F#", "G", "A-", "A", "B-", "B"]
MINOR_NAMES = ["c", "c#", "d", "e-", "e", "f", "f#", "g", "g#", "a", "b-", "b"]
LETTERS = "cdefgab"
FIGURE_ABBREV = {"5/3": "5/3", "6/3": "6", "6/4": "6/4", "7/5/3": "7", "6/5/3": "6/5",
                 "6/4/3": "4/3", "6/4/2": "4/2", "7/3": "7", "7/5": "7", "6/5": "6/5"}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def beat_length(meter) -> Fraction:
    """Beat in eighths: 8/unit; compound meters (6/8, 9/8 ...) group by three."""
    if not meter:
        return Fraction(2)               # no meter: one quarter (semiminima)
    count, unit = meter
    base = Fraction(8, unit)
    if unit >= 8 and count % 3 == 0 and count > 3:
        return base * 3
    return base


def local_keys(hists: np.ndarray, groups: list[str]) -> list[tuple[str, float, float]]:
    """Windowed Krumhansl-Kessler key per measure -> (key, r, margin)."""
    profiles = [(MAJOR_NAMES[t], np.roll(KK_MAJOR, t)) for t in range(12)] + \
               [(MINOR_NAMES[t], np.roll(KK_MINOR, t)) for t in range(12)]
    out = []
    for i in range(len(hists)):
        lo, hi = i, i
        while lo > 0 and i - lo < KEY_WINDOW and groups[lo - 1] == groups[i]:
            lo -= 1
        while hi < len(hists) - 1 and hi - i < KEY_WINDOW and groups[hi + 1] == groups[i]:
            hi += 1
        h = hists[lo:hi + 1].sum(axis=0)
        if h.sum() == 0 or np.std(h) == 0:
            out.append(("", np.nan, np.nan))
            continue
        rs = sorted(((np.corrcoef(h, p)[0, 1], k) for k, p in profiles), reverse=True)
        out.append((rs[0][1], rs[0][0], rs[0][0] - rs[1][0]))
    return out


def derived_figures(pitches: list[Pitch]) -> tuple[str, str]:
    """Generic intervals above the bass, e.g. '6/4/3', and the usual abbreviation."""
    if len(pitches) < 2:
        return "", ""
    bass = min(pitches, key=lambda p: p.midi)
    b = bass.octave * 7 + LETTERS.index(bass.pname)
    ivs = set()
    for p in pitches:
        steps = p.octave * 7 + LETTERS.index(p.pname) - b
        n = steps % 7 + 1
        if n != 1:                       # octaves/unisons are not figured
            ivs.add(n)
    full = "/".join(str(n) for n in sorted(ivs, reverse=True))
    return full, FIGURE_ABBREV.get(full, full)


@lru_cache(maxsize=20000)
def _roman(names: tuple[str, ...], key_name: str) -> tuple[str, int | None, str, str]:
    """(figure, scale degree, quality, root) via music21; cached."""
    c = m21chord.Chord(list(names))
    try:
        rn = roman.romanNumeralFromChord(c, m21key.Key(key_name))
        return rn.figure, rn.scaleDegree, c.quality, c.root().name
    except Exception:          # music21 cannot label some sonorities
        return "", None, c.quality, c.root().name


def _is_tertian(names: tuple[str, ...]) -> bool:
    c = m21chord.Chord(list(names))
    return c.isTriad() or c.isSeventh()


# --------------------------------------------------------------------------
# Beat slices
# --------------------------------------------------------------------------
def slice_table(doc: MeiDocument) -> pd.DataFrame:
    """One row per beat with local key, chord, Roman numeral and figures."""
    by_measure = defaultdict(list)
    for e in doc.events:
        if e.is_sounding and not e.grace and e.dur > 0:
            by_measure[e.measure_idx].append(e)
    # pitch-class histograms per measure for the key finder
    hists = np.zeros((len(doc.measures), 12))
    for idx, evs in by_measure.items():
        for e in evs:
            for p in e.pitches:
                hists[idx, p.midi % 12] += float(e.dur)
    keys = local_keys(hists, [m.mdiv for m in doc.measures])
    figs_src = defaultdict(list)
    for f in doc.figures:
        m = doc.measures[f.measure_idx]
        unit_q = tstamp_unit(doc, m)
        off = Fraction(f.tstamp - 1).limit_denominator(64) * unit_q if f.tstamp else Fraction(0)
        figs_src[(f.measure_idx, int(off // beat_length(m.meter)))].append(f.text)

    rows = []
    for m in doc.measures:
        bl = beat_length(m.meter)
        k, r, margin = keys[m.idx]
        key_uncertain = not k or r < KEY_R_MIN or margin < KEY_MARGIN_MIN
        n_beats = max(1, int(np.ceil(m.dur / bl))) if m.dur > 0 else 0
        for b in range(n_beats):
            s, t = b * bl, min((b + 1) * bl, m.dur)
            weight: dict[str, list] = {}
            for e in by_measure.get(m.idx, []):
                ov = min(t, e.onset + e.dur) - max(s, e.onset)
                if ov <= 0:
                    continue
                at_start = e.onset <= s < e.onset + e.dur
                for p in e.pitches:
                    w = weight.setdefault(p.name, [p, Fraction(0), False])
                    w[1] += ov
                    w[2] = w[2] or at_start
            kept = [w[0] for w in weight.values() if w[2] or w[1] > (t - s) / 2]
            names = tuple(sorted({p.name for p in kept}, key=lambda n: next(
                q.midi for q in kept if q.name == n)))
            pcs = {p.midi % 12 for p in kept}
            row = dict(measure_idx=m.idx, measure=m.n, mdiv=m.mdiv, page=m.page + 1,
                       system=m.system + 1, beat=b + 1, onset_eighths=float(s), local_key=k,
                       key_r=r, key_margin=margin, key_uncertain=key_uncertain,
                       pitches=" ".join(names), bass=min(kept, key=lambda p: p.midi).name if kept else "",
                       n_pitch_classes=len(pcs), chord="", root="", quality="",
                       roman="", scale_degree=None, figures_derived="", figures_derived_abbrev="",
                       figures_source=" | ".join(figs_src.get((m.idx, b), [])))
            if len(pcs) >= 2 and k:
                fig, deg, qual, root = _roman(names, k)
                row.update(roman=fig, scale_degree=deg, quality=qual, root=root,
                           chord=m21chord.Chord(list(names)).pitchedCommonName)
            row["figures_derived"], row["figures_derived_abbrev"] = derived_figures(kept)
            tertian = len(pcs) >= 3 and _is_tertian(names)
            if len(pcs) < 2:
                conf = "none"          # unison/monophony: no chord label
            elif tertian and not key_uncertain:
                conf = "high"
            elif tertian or (len(pcs) == 2 and not key_uncertain):
                conf = "medium"
            else:
                conf = "low"
            row["confidence"] = conf
            rows.append(row)
    df = pd.DataFrame(rows)
    # harmonic change = new (root, quality) compared with the last labelled slice
    prev, prev_mdiv, changes = None, None, []
    for r in df.itertuples():
        ident = (r.root, r.quality) if r.root else None
        if r.mdiv != prev_mdiv:
            prev = None
        changes.append(bool(ident and prev and ident != prev))
        if ident:
            prev = ident
        prev_mdiv = r.mdiv
    df["harmonic_change"] = changes
    return df


# --------------------------------------------------------------------------
# Measures, breaks, boundaries
# --------------------------------------------------------------------------
def map_breaks(break_doc: MeiDocument, harm_doc: MeiDocument) -> tuple[dict[int, str], list[dict]]:
    """Map barline breaks of ``break_doc`` onto measures of ``harm_doc``."""
    target = {k: i for i, k in enumerate(measure_key(harm_doc))}
    src = measure_key(break_doc)
    mapped, gaps = {}, []
    for b in break_doc.breaks:
        if b.after_measure_idx is None or b.after_measure_idx == len(break_doc.measures) - 1:
            continue
        k = src[b.after_measure_idx]
        if b.offset is not None or k not in target:
            gaps.append(dict(break_kind=b.kind, xml_id=b.xml_id, after_measure=k[0],
                             reason="mid-measure break" if b.offset is not None
                             else "measure not found in harmonic context"))
            continue
        i = target[k]
        mapped[i] = "pb" if b.kind == "pb" or mapped.get(i) == "pb" else "sb"
    return mapped, gaps


def _cadence(last2) -> str:
    """Classify the end of a measure from its last two labelled slices."""
    if not last2:
        return ""
    fin = last2[-1]
    pen = last2[-2] if len(last2) > 1 else None
    dom = lambda r: r is not None and ((r.scale_degree == 5 and r.quality in ("major", "dominant-seventh"))
                                       or (r.scale_degree == 7 and "diminished" in str(r.quality)))
    ton = lambda r: r is not None and r.scale_degree == 1 and r.quality in ("major", "minor")
    if ton(fin) and dom(pen):
        return "authentic"
    if ton(fin) and pen is not None and pen.scale_degree == 4:
        return "plagal"
    if dom(fin):
        return "half"
    return ""


def boundary_table(doc: MeiDocument, slices: pd.DataFrame, breaks: dict[int, str]) -> pd.DataFrame:
    """One row per barline: break kind and harmonic features across it."""
    labelled = slices[slices["root"] != ""]
    by_m = {i: g for i, g in labelled.groupby("measure_idx")}
    keys = slices.groupby("measure_idx")["local_key"].first().to_dict()
    rows = []
    for m, nxt in zip(doc.measures[:-1], doc.measures[1:]):
        a, b = by_m.get(m.idx), by_m.get(nxt.idx)
        last2 = list(a.tail(2).itertuples()) if a is not None else []
        first = next(b.itertuples()) if b is not None else None
        fin = last2[-1] if last2 else None
        rows.append(dict(
            after_measure=m.n, measure_idx=m.idx, page=m.page + 1, system=m.system + 1,
            break_kind=breaks.get(m.idx, "none"),
            section_end=m.section_end or m.mdiv != nxt.mdiv,
            last_chord=fin.roman if fin else "", next_chord=first.roman if first else "",
            last_confidence=fin.confidence if fin else "",
            harmonic_change_across=bool(fin and first and (fin.root, fin.quality) != (first.root, first.quality)),
            key_change_across=bool(keys.get(m.idx) and keys.get(nxt.idx) and keys[m.idx] != keys[nxt.idx]),
            cadence_before=_cadence(last2),
            dominant_to_tonic_across=bool(fin and first and _cadence([fin, first]) == "authentic"),
        ))
    df = pd.DataFrame(rows)
    df["any_cadence_before"] = df["cadence_before"] != ""
    df["authentic_cadence_before"] = df["cadence_before"] == "authentic"
    df["half_cadence_before"] = df["cadence_before"] == "half"
    return df


FEATURES = ["harmonic_change_across", "key_change_across", "any_cadence_before",
            "authentic_cadence_before", "half_cadence_before", "dominant_to_tonic_across"]


def correlation_table(bounds: pd.DataFrame) -> pd.DataFrame:
    """Rates of harmonic features at break vs. non-break barlines (Fisher exact)."""
    rows = []
    for scope, sub in [("internal barlines", bounds[~bounds["section_end"]]),
                       ("all barlines", bounds)]:
        for group in ("sb or pb", "sb", "pb"):
            is_b = sub["break_kind"].isin(["sb", "pb"] if group == "sb or pb" else [group])
            non = sub[sub["break_kind"] == "none"]
            brk = sub[is_b]
            if brk.empty:
                continue
            for f in FEATURES:
                a, b_ = int(brk[f].sum()), len(brk) - int(brk[f].sum())
                c, d = int(non[f].sum()), len(non) - int(non[f].sum())
                odds, p = fisher_exact([[a, b_], [c, d]]) if len(non) else (np.nan, np.nan)
                r_b, r_n = a / len(brk), (c / len(non) if len(non) else np.nan)
                rows.append(dict(scope=scope, break_group=group, feature=f,
                                 n_break=len(brk), k_break=a, rate_break=r_b,
                                 n_no_break=len(non), k_no_break=c, rate_no_break=r_n,
                                 rate_ratio=r_b / r_n if r_n else np.nan,
                                 odds_ratio=odds, p_fisher=p))
    return pd.DataFrame(rows)


def measure_table(doc, slices, breaks: dict[int, str]) -> pd.DataFrame:
    """Harmonic changes per measure; >1 change is flagged."""
    g = slices.groupby("measure_idx")
    df = pd.DataFrame(dict(
        measure=g["measure"].first(), page=g["page"].first(), system=g["system"].first(),
        local_key=g["local_key"].first(), key_uncertain=g["key_uncertain"].first(),
        n_beats=g.size(), n_harmonic_changes=g["harmonic_change"].sum(),
        chords=g["roman"].agg(lambda s: " ".join(x or "·" for x in s)),
        low_confidence_beats=g["confidence"].agg(lambda s: int(s.isin(["low", "none"]).sum())),
    )).reset_index()
    df["multiple_changes"] = df["n_harmonic_changes"] > 1
    df["break_after"] = df["measure_idx"].map(breaks).fillna("")
    return df


# --------------------------------------------------------------------------
# Figures
# --------------------------------------------------------------------------
def plot_timeline(name, measures, folder: Path, context_note: str):
    fig, (a1, a2) = plots.plt.subplots(2, 1, figsize=(min(16, 4 + len(measures) * 0.03), 4.6),
                                       sharex=True, gridspec_kw=dict(height_ratios=[2, 1]))
    x = measures["measure_idx"] + 1
    a1.bar(x, measures["n_harmonic_changes"], color=plots.SERIES[0], width=0.8)
    for ax in (a1, a2):
        for xi, k in zip(x, measures["break_after"]):
            if k:
                ax.axvline(xi + 0.5, color=plots.TEXT if k == "pb" else plots.NEUTRAL,
                           lw=1.4 if k == "pb" else 0.7, zorder=0)
    a1.set_title(f"{name}: harmonic changes per measure (grey = system break, black = page break)")
    a1.set_ylabel("Changes")
    a1.yaxis.set_major_locator(plots.plt.MaxNLocator(integer=True))
    a2.plot(x, measures["key_r"], color=plots.SERIES[1], lw=1.2)
    a2.set_ylabel("Key r")
    a2.set_ylim(0, 1)
    a2.axhline(KEY_R_MIN, color=plots.TEXT_2, lw=0.8, ls="--")
    a2.text(1.0, KEY_R_MIN, f" uncertain below {KEY_R_MIN}", transform=a2.get_yaxis_transform(),
            fontsize=7, color=plots.TEXT_2, va="center")
    a2.set_xlabel("Measure (document order)")
    fig.tight_layout()
    if context_note:
        plots.caption(fig, context_note)
    return plots.save(fig, folder, "harmony_timeline")


def plot_correlation(name, corr, folder: Path):
    sub = corr[(corr["scope"] == "internal barlines") & (corr["break_group"] == "sb or pb")]
    if sub.empty:
        return []
    y = np.arange(len(sub))
    fig, ax = plots.plt.subplots(figsize=(7.5, 3.6))
    ax.barh(y - 0.2, sub["rate_break"], height=0.38, color=plots.SERIES[0], label="at break barlines")
    ax.barh(y + 0.2, sub["rate_no_break"], height=0.38, color=plots.SERIES[1], label="at other barlines")
    for yi, r in zip(y, sub.itertuples()):
        ax.text(max(r.rate_break, r.rate_no_break) + 0.02, yi,
                f"{r.k_break}/{r.n_break} vs {r.k_no_break}/{r.n_no_break}, p={r.p_fisher:.2g}",
                va="center", fontsize=7, color=plots.TEXT_2)
    ax.set_yticks(y, [f.replace("_", " ") for f in sub["feature"]])
    ax.invert_yaxis()
    ax.set_xlim(0, 1.35)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Share of barlines (internal barlines, section ends excluded)")
    ax.set_title(f"{name}: harmony at system/page breaks")
    ax.legend(loc="lower right")
    return plots.save(fig, folder, "harmony_break_correlation")


# --------------------------------------------------------------------------
def run(doc: MeiDocument, folder: Path, context: MeiDocument | None = None) -> dict:
    """Analyse harmony of ``context`` (or ``doc``) against the breaks of ``doc``.

    ``context`` is used for single-voice parts: the harmonic context is the
    companion score of the same source; the part's own breaks are mapped onto
    it via measure numbers, and unmapped breaks are listed as gaps.
    """
    folder.mkdir(parents=True, exist_ok=True)
    harm_doc = context or doc
    note = f"Harmonic context: {harm_doc.name}" + (f"; breaks from {doc.name}" if context else "")
    if len(harm_doc.staves) < 2:
        pd.DataFrame([dict(file=doc.name, status="not analysed",
                           reason="single voice and no companion score")]).to_csv(
            folder / "harmony_gaps.csv", index=False)
        diagnostics.write(folder, doc.name, "harmony", diagnostics.harmony_checks(
            doc, pd.DataFrame(), [], None, True))
        return {}
    slices = slice_table(harm_doc)
    # barline breaks only; mid-measure breaks are listed in harmony_gaps.csv
    breaks, gaps = map_breaks(doc, harm_doc)
    bounds = boundary_table(harm_doc, slices, breaks)
    corr = correlation_table(bounds)
    measures = measure_table(harm_doc, slices, breaks)
    measures = measures.merge(slices.groupby("measure_idx")["key_r"].first().reset_index(),
                              on="measure_idx")
    slices.insert(0, "harmonic_context", harm_doc.name)
    for name, df in [("harmony_slices", slices), ("harmony_measures", measures),
                     ("harmony_boundaries", bounds), ("harmony_break_correlation", corr)]:
        df.to_csv(folder / f"{name}.csv", index=False, float_format="%.4g")
    pd.DataFrame(gaps, columns=["break_kind", "xml_id", "after_measure", "reason"]).to_csv(
        folder / "harmony_gaps.csv", index=False)
    plot_timeline(doc.name, measures, folder, note)
    plot_correlation(doc.name, corr, folder)
    diagnostics.write(folder, doc.name, "harmony",
                      diagnostics.harmony_checks(doc, slices, gaps, harm_doc.name, False))
    return dict(slices=slices, measures=measures, boundaries=bounds, correlation=corr, gaps=gaps)
