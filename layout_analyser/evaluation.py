"""Evaluation report: step-by-step review of the analyses.

Reads the results in ``examples/analyses`` (run ``all`` first), re-checks
them against the MEI sources and writes ``examples/evaluation/``:

* ``index.html`` - the report (automatic checks + review notes);
* ``scores/<file>/page_NN.png`` - Verovio renderings of the multi-voice
  sources with the harmonic analysis as an extra line under each system
  (encoded system and page breaks are kept);
* ``scores/<file>/index.html`` - page-by-page viewer;
* ``figures/<file>_harmony_layout_map.{png,svg}`` - page/line/measure map.
"""
from __future__ import annotations

import html
import json
from collections import Counter, defaultdict
from datetime import date
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
from lxml import etree

from . import __version__, config, plots
from .compare import tokens
from .mei import MEI_NS, XML_ID, MeiDocument, tstamp_unit

# Certainty of the harmonic labels: colour + secondary encoding
# (high upright, medium italic, low italic in brackets), dark steps for text contrast.
LABEL_COLOURS = {"high": "#0b7a57", "medium": "#b35300", "low": "#b02a6b"}
LABEL_STYLE = {"high": "normal", "medium": "italic", "low": "italic"}
KEY_COLOUR = "#1757ac"


# --------------------------------------------------------------------------
# Annotated MEI + Verovio rendering
# --------------------------------------------------------------------------
def harmony_labels(slices: pd.DataFrame) -> pd.DataFrame:
    """Select the labels shown in the score.

    A label is shown at every harmonic change (new root or quality, as in
    ``harmony_slices.csv``), at the first labelled beat of each system and
    where the local key changes; inversion changes alone are not labelled.
    Low-confidence labels are bracketed.
    """
    rows, prev_ident, prev_key, prev_line = [], None, None, None
    for r in slices.itertuples():
        rn = r.roman if isinstance(r.roman, str) and r.roman else None
        if rn is None or r.confidence == "none":
            continue
        ident = (r.root, r.quality)
        new_line = r.system != prev_line
        key_change = r.local_key != prev_key
        if ident == prev_ident and not new_line and not key_change:
            continue
        key = r.local_key if (key_change or new_line) else ""
        text = f"({rn})" if r.confidence == "low" else rn
        rows.append(dict(measure_idx=r.measure_idx, onset=r.onset_eighths, key=key,
                         text=text, confidence=r.confidence))
        prev_ident, prev_key, prev_line = ident, r.local_key, r.system
    return pd.DataFrame(rows)


def annotate_mei(doc: MeiDocument, labels: pd.DataFrame) -> bytes:
    """Copy of the MEI with one <harm> per label under the lowest staff."""
    tree = etree.parse(str(doc.path))
    measures = list(tree.getroot().iter(f"{{{MEI_NS}}}measure"))
    if len(measures) != len(doc.measures):
        raise RuntimeError(f"{doc.name}: measure count differs from the reader")
    lowest = doc.staves[-1]
    # events starting at an onset, preferring the lowest staff (anchor for @startid)
    anchors: dict[tuple[int, Fraction], str] = {}
    for e in sorted(doc.events, key=lambda e: -int(e.staff)):
        if e.xml_id and not e.grace and e.kind in ("note", "chord", "rest"):
            anchors.setdefault((e.measure_idx, e.onset), e.xml_id)
    # measures that already carry encoded bass figures: shift the analysis below them
    has_fb = {i for i, el in enumerate(measures) if el.find(f".//{{{MEI_NS}}}fb") is not None}
    for i, r in enumerate(labels.itertuples()):
        m = doc.measures[r.measure_idx]
        onset = Fraction(r.onset).limit_denominator(96)
        h = etree.SubElement(measures[r.measure_idx], f"{{{MEI_NS}}}harm",
                             {XML_ID: f"eval_harm_{i}", "staff": lowest, "place": "below",
                              "type": "analysis"})
        if r.measure_idx in has_fb:
            h.set("vo", "-9")
        anchor = anchors.get((r.measure_idx, onset))
        if anchor:
            h.set("startid", f"#{anchor}")
        else:  # nothing starts on this beat: fall back to a time stamp
            h.set("tstamp", f"{float(onset / tstamp_unit(doc, m) + 1):g}")
        if r.key:
            k = etree.SubElement(h, f"{{{MEI_NS}}}rend", color=KEY_COLOUR, fontweight="bold",
                                 fontsize="small")
            k.text = f"{r.key}: "
        t = etree.SubElement(h, f"{{{MEI_NS}}}rend", color=LABEL_COLOURS[r.confidence],
                             fontsize="small", fontstyle=LABEL_STYLE[r.confidence])
        if r.confidence == "high":
            t.set("fontweight", "bold")
        t.text = r.text
    return etree.tostring(tree, xml_declaration=True, encoding="UTF-8")


WIDTHS = (2400, 3000, 3600, 4200, 5000, 6000, 7200)   # candidate Verovio page widths
LABEL_ROOM = 1.2        # extra width for the analysis line
PNG_PX_PER_UNIT = 1.5   # PNG pixels per Verovio page unit (min. 4000 px)
PNG_MIN_PX = 4000
PNG_COLOURS = 96        # palette size of the optimised PNG (keeps the label colours)


def _compressed_systems(mei: str, width: int) -> int:
    """Number of systems Verovio has to compress at ``width`` (from its log)."""
    import os
    import tempfile
    import verovio
    with tempfile.TemporaryFile(mode="w+") as tmp:
        saved = os.dup(2)                      # Verovio logs to the C stderr
        os.dup2(tmp.fileno(), 2)
        try:
            tk = _toolkit(width)
            tk.loadData(mei)
            for p in range(1, tk.getPageCount() + 1):
                tk.renderToSVG(p)
        finally:
            os.dup2(saved, 2)
            os.close(saved)
        tmp.seek(0)
        return tmp.read().count("highly compressed")


def _toolkit(width: int):
    import verovio
    tk = verovio.toolkit()
    tk.setOptions({"breaks": "encoded", "mdivAll": True, "adjustPageHeight": True,
                   "pageHeight": 60000, "pageWidth": width, "scale": 40,
                   "footer": "none", "svgViewBox": False, "justifyVertically": False,
                   "spacingSystem": 18})
    return tk


def render(doc: MeiDocument, mei_bytes: bytes, folder: Path) -> tuple[list[Path], int]:
    """Render all pages with Verovio (encoded breaks kept) to PNG.

    The page width is the smallest candidate at which Verovio compresses no
    system (the encoded breaks fix the measures per system), plus room for
    the analysis line. SVG is converted with resvg and stored as an
    optimised palette PNG.
    """
    import io
    import resvg_py
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None          # own renderings: large pages are expected
    mei = mei_bytes.decode("utf-8")
    base = next((w for w in WIDTHS if _compressed_systems(mei, w) == 0), WIDTHS[-1])
    width = int(base * LABEL_ROOM)
    tk = _toolkit(width)
    tk.loadData(mei)
    folder.mkdir(parents=True, exist_ok=True)
    for old in list(folder.glob("page_*.svg")) + list(folder.glob("page_*.png")):
        old.unlink()
    out = []
    for p in range(1, tk.getPageCount() + 1):
        png = bytes(resvg_py.svg_to_bytes(svg_string=tk.renderToSVG(p),
                                          width=max(PNG_MIN_PX, int(width * PNG_PX_PER_UNIT)),
                                          background="white"))
        im = Image.open(io.BytesIO(png)).convert("RGB").quantize(colors=PNG_COLOURS)
        path = folder / f"page_{p:02d}.png"
        im.save(path, optimize=True)
        out.append(path)
    return out, width


def legend_html() -> str:
    """Colour legend of the analysis row (shared by viewer and report)."""
    lab = {"high": "high confidence: complete triad/seventh chord, certain key",
           "medium": "medium: incomplete or uncertain key",
           "low": "(low): non-tertian sonority and/or uncertain key"}
    items = [f'<span><b style="color:{KEY_COLOUR}">key:</b> local key where it changes</span>']
    for c in ("high", "medium", "low"):
        txt = "(V)" if c == "low" else "V"
        w = "bold" if c == "high" else "normal"
        items.append(f'<span><b style="color:{LABEL_COLOURS[c]};font-style:{LABEL_STYLE[c]};'
                     f'font-weight:{w}">{txt}</b> {lab[c]}</span>')
    return f'<p class="legend">Analysis row: {" ".join(items)}</p>'


def viewer_html(doc: MeiDocument, pages: list[Path], n_labels: int) -> str:
    """Page-by-page viewer for the rendered score."""
    match = len(pages) == len(doc.page_labels)
    items = []
    for i, p in enumerate(pages):
        lab = doc.page_labels.get(i, "?") if match else str(i + 1)
        items.append(f'<section id="p{i + 1}"><h2>Page {html.escape(lab)}'
                     f'<span class="sub"> · rendering page {i + 1} of {len(pages)}</span></h2>'
                     f'<a href="{p.name}" title="Open at full resolution"><img src="{p.name}" '
                     f'alt="Page {lab} of {html.escape(doc.name)} with harmonic analysis"></a></section>')
    nav = " ".join(f'<a href="#p{i + 1}">{html.escape(doc.page_labels.get(i, str(i + 1)) if match else str(i + 1))}</a>'
                   for i in range(len(pages)))
    note = "" if match else (f'<p class="warn">Verovio produced {len(pages)} pages, the MEI '
                             f'encodes {len(doc.page_labels)}; page numbers refer to the rendering.</p>')
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>{html.escape(doc.name)} – harmonic analysis</title>
<style>{CSS}
main{{max-width:1500px}}
img{{width:100%;border:1px solid #e6e6e6;background:#fff;margin:8px 0 28px}}
.legend span{{margin-right:14px;white-space:nowrap}}
nav{{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #e6e6e6}}
nav a{{margin-right:8px}}</style></head><body><main>
<p><a href="../../index.html">← Evaluation report</a></p>
<h1>{html.escape(doc.name)}</h1>
<p>Rendering of the MEI with Verovio (PNG; click a page for full resolution), encoded system and page breaks
kept; the page is wide enough that no system has to be compressed. The extra row under the lowest
staff shows the harmonic analysis ({n_labels} labels): Roman numerals at each harmonic change (new root
or chord quality; inversions within one harmony are not repeated) and at the start of every system.
Figures printed directly under the bass are figures <i>encoded in the source</i>, not analysis results.</p>
{legend_html()}
{note}<nav>Pages: {nav}</nav>{''.join(items)}</main></body></html>"""


# --------------------------------------------------------------------------
# Page / line / measure map
# --------------------------------------------------------------------------
def layout_map(doc: MeiDocument, measures: pd.DataFrame, folder: Path) -> list[Path]:
    """Small multiples (one panel per page): systems x measures, colour = changes."""
    pages = sorted({m.page for m in doc.measures})
    cols = min(4, len(pages))
    rows = int(np.ceil(len(pages) / cols))
    max_len = max(Counter(m.system for m in doc.measures).values())
    max_lines = max(
        len({m.system for m in doc.measures if m.page == p}) for p in pages)
    cell = 0.3                                   # inches per measure cell
    fig, axes = plots.plt.subplots(
        rows, cols, figsize=(max(3.6, cell * max_len + 0.5) * cols,
                             (cell * 1.15 * max_lines + 0.6) * rows + 0.9), squeeze=False)
    ramp = plots.matplotlib.colors.ListedColormap(
        ["#f2f2f2", "#b6d5f8", "#6aabf1", "#257de0", "#1757ac", "#0e3d7e"])
    changes = measures.set_index("measure_idx")["n_harmonic_changes"].to_dict()
    low = measures.set_index("measure_idx").eval("low_confidence_beats / n_beats").to_dict()
    keyed = measures.set_index("measure_idx")["local_key"].to_dict()
    for ax in axes.flat:
        ax.axis("off")
    for k, p in enumerate(pages):
        ax = axes.flat[k]
        ax.axis("on")
        ax.grid(False)
        lines = sorted({m.system for m in doc.measures if m.page == p})
        for y, ln in enumerate(lines):
            ms = [m for m in doc.measures if m.system == ln]
            prev_key = None
            for x, m in enumerate(ms):
                c = int(min(changes.get(m.idx, 0), 5))
                ax.add_patch(plots.plt.Rectangle((x, -y - 1), 0.92, 0.85, color=ramp(c), lw=0))
                if low.get(m.idx, 0) >= 0.5:      # mostly low-confidence beats
                    ax.add_patch(plots.plt.Rectangle((x, -y - 1), 0.92, 0.85, fill=False,
                                                     hatch="////", edgecolor="#9c9c9c", lw=0))
                ax.text(x + 0.46, -y - 0.58, m.n or "", ha="center", va="center", fontsize=5.5,
                        color="white" if c >= 3 else plots.TEXT_2)
                if keyed.get(m.idx) != prev_key:
                    ax.text(x + 0.05, -y - 0.12, keyed.get(m.idx) or "", fontsize=5,
                            color=KEY_COLOUR, va="bottom")
                prev_key = keyed.get(m.idx)
        ax.set_xlim(0, max_len)
        ax.set_ylim(-len(lines) - 0.2, 0.35)
        ax.set_xticks([])
        ax.set_yticks([-y - 0.58 for y in range(len(lines))], [str(i + 1) for i in range(len(lines))])
        ax.tick_params(length=0, labelsize=6)
        for s in ax.spines.values():
            s.set_visible(False)
        ax.set_title(f"Page {doc.page_labels[p]}", fontsize=8)
    handles = [plots.plt.Rectangle((0, 0), 1, 1, color=ramp(i)) for i in range(6)]
    handles.append(plots.matplotlib.patches.Patch(facecolor="white", hatch="////", edgecolor="#9c9c9c"))
    fig.legend(handles, ["0", "1", "2", "3", "4", "≥5", "≥50 % beats low-confidence or unlabelled"],
               title="Harmonic changes per measure", ncols=7, loc="lower left",
               bbox_to_anchor=(0, -0.02), fontsize=7, title_fontsize=7)
    fig.suptitle(f"{doc.name}: harmonic changes by page, system (rows) and measure (cells; number = @n, "
                 f"blue = local key)", x=0.0, ha="left", fontsize=9, color=plots.TEXT)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    return plots.save(fig, folder, f"{doc.name}_harmony_layout_map")


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------
def raw_counts(doc: MeiDocument) -> tuple[Counter, Counter]:
    """Element counts in <music>: all, and those inside <ossia>."""
    root = etree.parse(str(doc.path)).getroot()
    music = root.find(f".//{{{MEI_NS}}}music")
    allc, ossia = Counter(), Counter()
    for e in music.iter():
        if not isinstance(e.tag, str):
            continue
        name = etree.QName(e).localname
        allc[name] += 1
        if any(etree.QName(a).localname == "ossia" for a in e.iterancestors()):
            ossia[name] += 1
    return allc, ossia


def check_reading(docs: dict[str, MeiDocument]) -> pd.DataFrame:
    """MEI element counts vs. the reader's model (ossia staves are alternatives
    and excluded from the event model, but counted as printed signs)."""
    rows = []
    for name, d in docs.items():
        raw, oss = raw_counts(d)
        heads = sum(len(e.pitches) for e in d.events)
        rests = sum(1 for e in d.events if e.kind in ("rest", "mrest", "multirest"))
        n_rest = lambda c: c["rest"] + c["mRest"] + c["multiRest"]
        sums = defaultdict(Fraction)
        for e in d.events:
            sums[(e.measure_idx, e.staff, e.layer)] += e.dur
        off = sum(1 for (mi, _, _), v in sums.items() if d.measures[mi].meter and v != Fraction(
            8 * d.measures[mi].meter[0], d.measures[mi].meter[1]) * d.measures[mi].n_expanded)
        ok = raw["note"] - oss["note"] == heads and n_rest(raw) - n_rest(oss) == rests \
            and raw["sb"] + raw["pb"] == len(d.breaks) + sum(1 for b in d.breaks if b.merged)
        rows.append({
            "file": name, "measures": len(d.measures),
            "notes MEI (in ossia) / read": f"{raw['note']} ({oss['note']}) / {heads}",
            "rests MEI (in ossia) / read": f"{n_rest(raw)} ({n_rest(oss)}) / {rests}",
            "sb+pb MEI / read": f"{raw['sb'] + raw['pb']} / {len(d.breaks)}",
            "pages": len(d.page_labels),
            "page size": f"{d.dims_cm[0]:g} × {d.dims_cm[1]:g} cm" if d.dims_cm else "—",
            "notation": "white mensural" if d.mensural else "CMN",
            "layers ≠ meter": f"{off} / {len(sums)}",
            "accidental scope (basis)": f"{d.accidental_scope.scope} ({d.accidental_scope.basis})",
            "rule": d.accidental_scope.inferred,
            "repeated accidentals": d.accidental_scope.repeated,
            "notes depending on scope": d.accidental_scope.affected,
            "status": "ok" if ok else "CHECK",
        })
    return pd.DataFrame(rows)


def part_score_consistency(docs, A: Path) -> pd.DataFrame:
    """Parts vs. the scores that carry their breaks (should agree)."""
    rows = []
    for part, score in config.COMPANION_SCORES.items():
        if part not in docs or score not in docs:
            continue
        p, s = docs[part], docs[score]
        staff = config.BREAK_STAFF.get(score, "1")
        tp, ts = tokens(p, "1"), tokens(s, staff)
        sim = SequenceMatcher(None, [t[1]["exact"] for t in tp], [t[1]["exact"] for t in ts],
                              autojunk=False).ratio()
        rp = pd.read_csv(A / part / "layout_break_ratios.csv")
        rs = pd.read_csv(A / score / "layout_break_ratios.csv")
        sh = lambda df, sc, basis: df[(df.scope == sc) & (df.break_kind == "all")
                                      & (df.basis == basis)].iloc[0]
        a, b = sh(rp, "staff 1", "last measure"), sh(rs, f"staff {staff}", "last measure")
        ae, be = sh(rp, "staff 1", "last event"), sh(rs, f"staff {staff}", "last event")
        sp = pd.read_csv(A / part / "layout_systems.csv")
        ss = pd.read_csv(A / score / "layout_systems.csv")
        dif = [str(x) for x, y, z in zip(sp["system"], sp["eighths"], ss["eighths"]) if y != z] \
            if len(sp) == len(ss) else ["system count differs"]
        rows.append({
            "part": part, "score (staff)": f"{score} ({staff})",
            "systems part / score": f"{len(sp)} / {len(ss)}",
            "breaks part / score": f"{len(p.breaks)} / {len(s.breaks)}",
            "last measure notes only, part / score": f"{a.n_notes}/{a.n_breaks} / {b.n_notes}/{b.n_breaks}",
            "last event note, part / score": f"{ae.n_notes}/{ae.n_breaks} / {be.n_notes}/{be.n_breaks}",
            "systems with different duration": ", ".join(dif) or "none",
            "Vln 2 event similarity (exact)": round(sim, 3),
        })
    return pd.DataFrame(rows)


def harmony_overview(A: Path, names) -> pd.DataFrame:
    rows = []
    for n in names:
        f = A / n / "harmony_slices.csv"
        if not f.exists():
            continue
        s = pd.read_csv(f)
        m = pd.read_csv(A / n / "harmony_measures.csv")
        g = pd.read_csv(A / n / "harmony_gaps.csv")
        conf = s["confidence"].value_counts(normalize=True)
        rows.append({
            "file": n, "context": s["harmonic_context"].iloc[0] if s["harmonic_context"].iloc[0] != n else "own",
            "beats": len(s),
            **{f"{c} %": round(100 * conf.get(c, 0), 1) for c in ("high", "medium", "low", "none")},
            "key uncertain %": round(100 * s.groupby("measure_idx")["key_uncertain"].first().mean(), 1),
            "measures >1 change %": round(100 * m["multiple_changes"].mean(), 1),
            "unanalysed breaks": len(g) if "reason" in g else 0,
        })
    return pd.DataFrame(rows)


def correlation_overview(A: Path, names) -> pd.DataFrame:
    rows = []
    for n in names:
        f = A / n / "harmony_break_correlation.csv"
        if not f.exists():
            continue
        c = pd.read_csv(f)
        c = c[(c.scope == "internal barlines") & (c.break_group == "sb or pb")]
        row = {"file": n, "n breaks / other": f"{c.n_break.iloc[0]} / {c.n_no_break.iloc[0]}"}
        for r in c.itertuples():
            row[r.feature.replace("_", " ")] = f"{r.rate_break:.2f} vs {r.rate_no_break:.2f} (p={r.p_fisher:.2g})"
        rows.append(row)
    return pd.DataFrame(rows)


def figures_check(A: Path, name: str) -> pd.DataFrame:
    s = pd.read_csv(A / name / "harmony_slices.csv")
    s = s[s["figures_source"].notna()]
    return s[["measure", "beat", "pitches", "figures_source", "figures_derived",
              "figures_derived_abbrev", "roman", "confidence"]]


def diagnostics_overview(A: Path, names) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Counts of findings per file and category, and the warnings themselves."""
    f = A / "diagnostics_summary.csv"
    if not f.exists():
        return pd.DataFrame(), pd.DataFrame()
    d = pd.read_csv(f, dtype=str, keep_default_na=False)
    d = d[d["file"].isin(names)]
    counts = (d.assign(n=1).pivot_table(index="file", columns=["level", "category"], values="n",
                                        aggfunc="sum", fill_value=0))
    counts.columns = [f"{lv}: {cat}" for lv, cat in counts.columns]
    counts = counts.reset_index()
    warn = d[d["level"] == "warning"]
    return counts, warn[["file", "stage", "category", "location", "message"]]


def compare_overview(A: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, diffs = [], []
    for cmp, ref in config.COMPARE_PAIRS.items():
        d = A / cmp / f"urtext_vs_{ref}"
        if not d.exists():
            continue
        v = pd.read_csv(d / "compare_voices.csv")
        o = pd.read_csv(d / "compare_overview.csv").iloc[0]
        for r in v[v["mode"] == "exact"].itertuples():
            e = v[(v.staff == r.staff) & (v["mode"] == "enharmonic")].iloc[0]
            po = v[(v.staff == r.staff) & (v["mode"] == "pitch_only")].iloc[0]
            ro = v[(v.staff == r.staff) & (v["mode"] == "rhythm_only")].iloc[0]
            rows.append({"compared": cmp, "reference": ref, "staff": r.staff,
                         "events ref / cmp": f"{r.n_events_ref} / {r.n_events_cmp}",
                         "exact": round(r.similarity, 3), "enharmonic": round(e.similarity, 3),
                         "pitch only": round(po.similarity, 3), "rhythm only": round(ro.similarity, 3),
                         "differences (exact)": r.replaced + r.inserted_in_cmp + r.deleted_from_ref,
                         "breaks identical / within ±2": f"{int(o.shared_positions)} / {int(o.cmp_breaks_within_tolerance)} of {int(o.n_breaks_cmp)}"
                         if r.staff == int(o.break_staff) else ""})
        a = pd.read_csv(d / "compare_alignment.csv")
        a.insert(0, "compared", cmp)
        diffs.append(a)
    return pd.DataFrame(rows), (pd.concat(diffs) if diffs else pd.DataFrame())


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------
CSS = """body{font:15px/1.55 -apple-system,'Segoe UI',Helvetica,Arial,sans-serif;color:#191919;margin:0;background:#fafafa}
main{max-width:1180px;margin:0 auto;padding:24px 28px 80px;background:#fff}
h1{font-size:26px;margin:.2em 0}h2{font-size:20px;margin-top:2em;border-bottom:1px solid #e6e6e6;padding-bottom:4px}
h3{font-size:16px;margin-top:1.6em}.sub{color:#666;font-weight:normal;font-size:.8em}
table{border-collapse:collapse;font-size:12.5px;margin:10px 0 16px;display:block;overflow-x:auto}
th,td{border-bottom:1px solid #e6e6e6;padding:4px 8px;text-align:left;vertical-align:top}
th{color:#666;font-weight:600;background:#f6f6f6}code{font-size:12.5px;background:#f2f2f2;padding:1px 4px;border-radius:3px}
.note{background:#f3f8fe;border-left:3px solid #257de0;padding:8px 12px;margin:12px 0}
.warn{background:#fff6ee;border-left:3px solid #f47230;padding:8px 12px;margin:12px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:14px}
.grid img,.fig{width:100%;border:1px solid #eee;background:#fff}
details{margin:8px 0}summary{cursor:pointer;color:#1757ac}a{color:#1757ac}"""


def table(df: pd.DataFrame, max_rows: int | None = None) -> str:
    if df is None or df.empty:
        return "<p><i>No data.</i></p>"
    d = df.head(max_rows) if max_rows else df
    return d.to_html(index=False, border=0, na_rep="—", escape=True, float_format=lambda x: f"{x:.3g}")


def img(src: str, alt: str) -> str:
    return f'<a href="{src}"><img class="fig" src="{src}" alt="{html.escape(alt)}" loading="lazy"></a>'


def report_html(ctx: dict) -> str:
    A = "../analyses"
    layout_figs = "".join(
        f"<details><summary>{html.escape(n)}</summary><div class='grid'>"
        + img(f"{A}/{n}/layout_per_line.svg", f"{n} layout per line")
        + img(f"{A}/{n}/layout_signs_per_page.svg", f"{n} signs per page")
        + img(f"{A}/{n}/layout_breaks.svg", f"{n} breaks") + "</div></details>"
        for n in ctx["names"])
    harmony_figs = "".join(
        f"<details><summary>{html.escape(n)}</summary><div class='grid'>"
        + img(f"{A}/{n}/harmony_timeline.svg", f"{n} harmony timeline")
        + img(f"{A}/{n}/harmony_break_correlation.svg", f"{n} harmony at breaks") + "</div></details>"
        for n in ctx["names"] if (ctx["A"] / n / "harmony_timeline.svg").exists())
    scores = "".join(
        f"<h3>{html.escape(n)}</h3><p><a href='scores/{n}/index.html'><b>Open the annotated score "
        f"({info['pages']} page{'s' if info['pages'] != 1 else ''}, {info['labels']} labels)</b></a>"
        f"{' · <span class=sub>covers the harmonic context of ' + html.escape(', '.join(info['parts'])) + '</span>' if info['parts'] else ''}</p>"
        f"<div class='grid'>{img(f'scores/{n}/page_01.png', n + ' page 1')}"
        f"{img(f'figures/{n}_harmony_layout_map.svg', n + ' layout map')}</div>"
        for n, info in ctx["scores"].items())
    compare_figs = "".join(
        f"<details><summary>{html.escape(c)} vs {html.escape(r)}</summary><div class='grid'>"
        + img(f"{A}/{c}/urtext_vs_{r}/compare_similarity.svg", "similarity")
        + img(f"{A}/{c}/urtext_vs_{r}/compare_layout.svg", "layout")
        + img(f"{A}/{c}/urtext_vs_{r}/compare_breaks.svg", "breaks") + "</div></details>"
        for c, r in config.COMPARE_PAIRS.items() if (ctx["A"] / c / f"urtext_vs_{r}").exists())
    sel = ctx["diffs"]
    if not sel.empty:
        sel = sel[sel["compared"] == config.WALSH_PART][
            ["staff", "operation", "ref_measures", "cmp_measures", "ref_events", "cmp_events"]]
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Layout-analyser – evaluation report</title><style>{CSS}</style></head><body><main>
<h1>Layout-analyser: evaluation report</h1>
<p class="sub">Generated {ctx['date']} · layout_analyser {__version__} · music21 {ctx['m21']} · Verovio {ctx['vrv']} ·
{len(ctx['names'])} MEI files · regenerate with <code>python -m layout_analyser evaluate</code></p>

<div class="note"><b>Purpose.</b> This report reviews the three analyses step by step: (1) is the MEI read
completely and correctly, (2) are the layout metrics consistent, (3) how reliable is the harmonic analysis and what
does it say about breaks, (4) how do the sources compare with Mutij 1681. Tables marked <i>check</i> are recomputed from
the MEI and the CSV results; paragraphs headed <i>Review</i> are the reviewer's reading of the run of {ctx['date']}.</div>

<h2>Contents</h2><ol><li><a href="#s1">Reading the MEI</a> (incl. <a href="#diag">feedback and outliers</a>)</li><li><a href="#s2">Layout Basics</a></li>
<li><a href="#s3">Harmonic correlation</a> (incl. <a href="#scores">annotated scores</a>)</li>
<li><a href="#s4">"Urtext" correlation</a></li><li><a href="#s5">Assessment and next steps</a></li></ol>

<h2 id="s1">1 · Reading the MEI</h2>
<p><b>Check.</b> Every <code>&lt;note&gt;</code>, rest and break of the MEI must be present in the reader's model.
Layer durations are recomputed in eighth notes and compared with the time signature. <i>Accidental scope</i>: whether a
written accidental applies to its own note only or to the rest of the measure, with the basis of that setting; <i>rule</i> is the
scope the automatic rule gives (source date, repeated accidentals); <i>repeated accidentals</i>: written accidentals that repeat
an earlier one of the same staff, step and octave in the measure; <i>notes depending on scope</i>: notes after a written
accidental that encode neither <code>@accid</code> nor <code>@accid.ges</code>. <code>@accid.ges</code> always takes precedence.</p>
{table(ctx['reading'])}
<p><b>Review.</b> All notes and rests of the main text are read. The only exception is by design: the 88 notes and 6 rests
in Beethoven's four <code>&lt;ossia&gt;</code> staves (mm. 8, 12, 31) are alternative readings. They are not part of the
event model (line metrics, harmony, comparison) but are counted as printed signs in the sign density. Breaks match the encoding: <code>&lt;sb&gt;</code> + <code>&lt;pb&gt;</code>
without a measure between them count as one page break, and breaks before the first measure (e.g. the opening
<code>&lt;pb&gt;</code> of the Walsh and Sherard scores) do not start an empty page. Layers that do not fill the
time signature are encoding features, not reading errors: upbeats and split repeat bars (<code>@metcon="false"</code>, Beethoven), and
multi-measure rests followed by notes in the same bar (Corelli parts). Mensural durations of the Mutij print
(<code>@num/@numbase</code>, <code>&lt;dot form="aug"&gt;</code>) add up to the bar lengths of the modern-equivalent meters.
Accidentals: the scopes are set in <code>config.ACCIDENTAL_SCOPE</code> (Mutij per note; Sherard, Walsh and Beethoven per
measure). The Corelli encodings give every carried accidental as <code>@accid.ges</code>, so no Corelli pitch depends on the
scope; that the automatic rule would read Sherard and the Walsh score per note (3–4 repeated accidentals, mm. 8, 52, 54, 182) is therefore
without consequence. The Beethoven encoding relies on the measure-wide validity of 113 written accidentals (110 naturals, 3 sharps)
without <code>@accid.ges</code>; read per measure, these notes take the earlier accidental (e.g. E instead of E♭). They are listed
as <i>accidental carried</i> in <code>diagnostics.csv</code>.</p>
<h3 id="diag">Check: feedback on missing data, encoding gaps and outliers</h3>
<p>Findings of all stages per file and category (<code>examples/analyses/diagnostics_summary.csv</code>). Warnings mean that a
result is missing, partial or doubtful; <i>info</i> marks an applied assumption. Extreme outliers: robust z &gt; 3.5 (median/MAD).</p>
{table(ctx['diag'][0])}
<details><summary>All warnings ({len(ctx['diag'][1])})</summary>{table(ctx['diag'][1])}</details>
<p><b>Review.</b> The missing page sizes (Beethoven, Sherard: TODO in the header) leave the cm-based ratios empty. The extreme
outliers are mostly legitimate: the grace-note cadenza after m. 12 in Beethoven (88 noteheads on one line, system 20 without a
measure start), the dense variation pages 13 ff., and partial lines at the ends of movements. <b>Overfull measures</b> in the
three Vln 2 parts are encoding artefacts: a multi-measure rest and the following entry are encoded in one
<code>&lt;measure&gt;</code> (e.g. Walsh and Sherard m. 20: one-bar rest + 6 eighths of notes, 14 eighths in a bar of 8; Mutij mm. 84, 104, 127). They lengthen the
duration of the affected systems and explain why the part and score durations differ in the consistency check below.</p>

<h2 id="s2">2 · Layout Basics</h2>
<h3>Medians per file</h3>{table(ctx['layout'])}
<h3>Check: parts vs. the scores that carry their breaks</h3>
<p>The three Corelli scores carry the system and page breaks of the respective Violino II part, so systems, breaks and
the content of the last measure before each break must agree with the part. (A part has one line per system, a score three.)</p>{table(ctx['consistency'])}
<p><b>Review.</b> Systems and the content of the last measure before each break agree for all three sources. System durations
differ only where the part combines a multi-measure rest and notes in one <code>&lt;measure&gt;</code> (overfull measures, see
above), or where the part's multi-measure rests span more bars than the score encodes (Mutij systems 14, 17, 22). This validates the break handling
across two encodings of the same layout. The break counts differ only by the opening <code>&lt;pb&gt;</code> before
m. 1 in the Walsh and Sherard scores, which is not counted as a break. The Vln 2 events of the Walsh and Sherard parts are
identical in part and score. <b>Mutij part and Mutij score differ</b> in four places: m. 5 (part C5 C5, score
C♯5 C♯5), m. 114 (part D4, score D♯4), and mm. 104 and 127 (rests written r:6 in the part, 3 × r:3 in the score; durations in eighths).
The pitch differences are encoding inconsistencies that should be checked against the print. They also
propagate to section 4. Medians per page are affected by partial first and last pages (title page, end of
the work), which matters most for files with only 1–3 pages. Without a physical page size (Beethoven, Sherard: header contains a
TODO), cm-based ratios stay empty by design.</p>
<p><b>Review (Beethoven).</b> System 20 contains no measure start: after a <code>&lt;sb&gt;</code> inside m. 12 the
encoding has a cadenza of 88 grace notes on its own system (one line in the upper staff). It is counted with 0 measures and 0 eighths
of duration; per-measure ratios are left empty, and the line is flagged as an extreme outlier.</p>
{layout_figs}

<h2 id="s3">3 · Harmonic correlation</h2>
<h3>Check: reliability of the beat-wise labels</h3>{table(ctx['harmony'])}
<p><b>Review.</b> Single-voice parts are analysed in the context of their source's score, so their figures equal
those of the score; only the break mapping differs. The share of <i>low</i> labels (incomplete or non-tertian
sonorities) and of measures with more than one change shows that the beat-wise reduction is sensitive to passing
notes and suspensions. The labels are useful for locating harmonic events at breaks, not as a finished
Roman-numeral analysis. The windowed key finder tends to read applied dominants as short key changes (e.g. E major in
mm. 2–3 of the e-minor Grave), which inflates <i>key change across</i>.</p>
<h3>Check: encoded vs. derived thoroughbass figures (Mutij score, m. 1)</h3>
<p>The only encoded figures (<code>&lt;harm&gt;/&lt;fb&gt;</code>) are those under the first bar of the Mutij score.
They are compared with the intervals derived from the notes. Derived figures are never added to the source.</p>
{table(ctx['figures'])}
<p><b>Review.</b> All four encoded figures (5 – 6/4 – 4/2 – 6) agree exactly with the intervals derived from the
notes. This is a good check of the chord reduction. It also showed that in the white mensural notation of the Mutij score
(no meter, tempus imperfectum) <code>@tstamp</code> counts in minimae. This rule is now applied to the figures and to the
label placement. Before this review, the figures had been assigned to the wrong beats.</p>
<h3>Check: harmony at break barlines vs. other barlines (internal barlines, sb or pb)</h3>
<p>Rate at break barlines vs. rate at other barlines (Fisher's exact p).</p>{table(ctx['correlation'])}
<p><b>Review.</b> No file shows a significant association between breaks and harmonic events (all p &gt; 0.05).
In Mutij and Sherard, breaks follow a half cadence, or split a V–I progression, about twice as often as other barlines.
Walsh shows the opposite. With 13–21 internal breaks per Corelli file, the tests have little power. Beethoven (109 breaks) shows only
small differences (all p ≥ 0.33). Pooling
the sources, or using phrase ends from a dedicated analysis, would be needed for firm conclusions.</p>
{harmony_figs}
<h3 id="scores">Annotated scores (Verovio)</h3>
<p>Each score is rendered with its encoded system and page breaks. The harmonic analysis appears as an extra row
under the lowest staff of every system, at the event that begins the beat. Colour and style show the certainty of each
label. The cell maps summarise the same results by page (panel), system (row) and measure (cell).</p>
{legend_html()}
{scores}
<div class="warn">The renderings are evaluation copies: the MEI files in <code>examples/MEI</code> are not
changed. In the Mutij score the encoded figures of m. 1 appear directly above the analysis line.</div>

<h2 id="s4">4 · "Urtext" correlation (reference: Mutij 1681)</h2>
<h3>Similarity of event sequences and break positions</h3>{table(ctx['compare'])}
<p><b>Review.</b> Walsh and Sherard agree with Mutij in 97–99 % of the events per voice. Exact and enharmonic
similarity are identical, so there are no enharmonic respellings. Spot check: the first difference, m. 5
(C5 in the Mutij part vs. C♯5 in Walsh), is encoded exactly so (<code>pname="c"</code> without accidental vs.
<code>accid="s"</code>). However, the Mutij <i>score</i> has C♯5 here (see section 2), so the part comparison and the
score comparison disagree at this point, and likewise at m. 114 (D/D♯). Many differences are re-barrings and re-notations rather than different music: Mutij
bars the closing Allegro in double-length measures (Mutij m. 104 = Walsh m. 124), writes rests as
r:6 where Walsh has three r:3 (eighths), and splits or merges tied notes. These appear as <i>replace</i> operations in the
exact mode but not in <i>pitch only</i>. Break positions are therefore compared in the aligned event sequence, not
by measure number. Only 1 (Walsh) and 5 (Sherard) of the breaks fall on exactly the same event as in Mutij. This is
consistent with the different page formats (Mutij 23.7 × 17.5 cm vs. Walsh 33 × 24 cm): the copies did not take over
the layout of the first print.</p>
<h3>Group comparisons: where the three sources differ most</h3>
<p>From <code>examples/analyses/comparisons/</code>; full tables in <code>parts_metrics.csv</code> and
<code>scores_metrics.csv</code>.</p>
<div class="grid">{img(f"{A}/comparisons/parts_overview.svg", "parts overview")}
{img(f"{A}/comparisons/parts_sign_profile.svg", "parts sign profile")}
{img(f"{A}/comparisons/parts_break_positions.svg", "parts break positions")}
{img(f"{A}/comparisons/scores_distributions.svg", "scores distributions")}</div>
<p><b>Review.</b> The largest well-documented differences between the parts concern the notation, not the notes.
Sherard's manuscript has almost no slurs and ties (1.2 vs. 16.5–16.9 per 100 noteheads) and no ornament signs. Walsh
fits the part on one page with the densest lines (761 signs per page vs. 242 in Mutij; 70 vs. 40 eighths per line).
Breaks after a last measure containing rests are most frequent in Sherard (35 % of the system breaks vs. 24 % in Mutij and
7 % in Walsh). The harmony-at-break rates differ widely but rest on 4–6 cases each.</p>
<h3>Differences: Walsh Vln 2 vs. Mutij Vln 2 (first 15, exact mode)</h3>{table(sel, 15)}
{compare_figs}

<h2 id="s5">5 · Assessment and next steps</h2>
<ul>
<li><b>Reading and layout:</b> reliable. All notes, rests and breaks are recovered, including the mensural Mutij print,
and parts and scores with the same layout give identical line and break statistics.</li>
<li><b>Harmony:</b> usable as a positional indicator; the beat-wise labels need musicological review before
interpretation (see the annotated scores). Options: a minimum duration for chord tones, suppressing labels on beats without new
attacks, a longer key window, or AugmentedNet for the Beethoven variations.</li>
<li><b>Break–harmony relation:</b> no significant effect in single files; pool sources or add more sources.</li>
<li><b>Comparison:</b> robust for the musical text; for layout, the aligned break positions are the meaningful measure.
Measure-based medians (measures per line) are not comparable between editions that bar differently.</li>
<li><b>Encoding to check:</b> Mutij part vs. Mutij score, mm. 5 (C/C♯) and 114 (D/D♯).</li>
<li><b>Annotated scores:</b> labels can still collide in very dense systems (e.g. Mutij Vivace, mm. 43–48). The
CSV <code>harmony_slices.csv</code> has every beat.</li>
<li><b>Data gaps:</b> page sizes for Beethoven (Forberg 1922) and Sherard (Bodleian) are missing. Two breaks could not be
analysed harmonically (Mutij part after m. 106: measure numbering differs from the score; Beethoven m. 12: break
inside the measure). See <code>harmony_gaps.csv</code>.</li>
</ul>
</main></body></html>"""


# --------------------------------------------------------------------------
def run(load, names: list[str], analyses: Path, out: Path) -> Path:
    """Build the evaluation folder; ``load`` is the CLI's cached MEI loader."""
    import music21
    import verovio
    missing = [n for n in names if not (analyses / n / "layout_summary.csv").exists()]
    if missing:
        raise SystemExit(f"Run 'all' first; no results for: {', '.join(missing)}")
    out.mkdir(parents=True, exist_ok=True)
    docs = {n: load(n) for n in names}
    scores = {}
    for n, d in docs.items():
        if len(d.staves) < 2:
            continue
        slices = pd.read_csv(analyses / n / "harmony_slices.csv")
        measures = pd.read_csv(analyses / n / "harmony_measures.csv")
        labels = harmony_labels(slices)
        pages, width = render(d, annotate_mei(d, labels), out / "scores" / n)
        (out / "scores" / n / "index.html").write_text(viewer_html(d, pages, len(labels)), encoding="utf-8")
        layout_map(d, measures, out / "figures")
        scores[n] = dict(pages=len(pages), labels=len(labels),
                         parts=[p for p, s in config.COMPANION_SCORES.items() if s == n and p in docs])
        print(f"evaluate {n}: {len(pages)} pages, {len(labels)} labels, page width {width}")
    layout_tab = pd.concat(pd.read_csv(analyses / n / "layout_summary.csv") for n in names)
    keep = ["file", "pages", "systems", "lines", "measures_expanded"] + [c for c in layout_tab.columns if c.startswith("median_")
                                                             and not c.endswith("_share")]
    layout_tab = layout_tab[keep].rename(columns=lambda c: c.replace("median_", "").replace("_", " "))
    comp, diffs = compare_overview(analyses)
    ctx = dict(
        date=date.today().isoformat(), m21=music21.__version__, vrv=verovio.toolkit().getVersion(),
        names=names, A=analyses, reading=check_reading(docs), layout=layout_tab,
        consistency=part_score_consistency(docs, analyses),
        harmony=harmony_overview(analyses, names), correlation=correlation_overview(analyses, names),
        figures=figures_check(analyses, config.MUTIJ_SCORE) if config.MUTIJ_SCORE in names else pd.DataFrame(),
        compare=comp, diffs=diffs, scores=scores, diag=diagnostics_overview(analyses, names))
    path = out / "index.html"
    path.write_text(report_html(ctx), encoding="utf-8")
    (out / "evaluation_summary.json").write_text(json.dumps(
        {**{k: ctx[k].to_dict(orient="records") for k in ("reading", "consistency", "harmony", "compare")},
         "diagnostics": ctx["diag"][0].to_dict(orient="records")},
        indent=1, default=str), encoding="utf-8")
    return path
