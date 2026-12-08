"""MEI reader shared by all analyses.

Reads an MEI file with lxml (not with music21's MEI importer, which drops
<sb>/<pb> and cannot read white mensural durations) and builds a flat,
document-ordered model of measures, musical events, layout breaks and
notational signs. All durations are expressed in eighth notes (an eighth
= 1; a semiminima = 2 in mensural sources) as exact Fractions.

Terminology: a *line* is one staff between two breaks; a *system* is the
set of staves (lines) printed together between two breaks.

Accidentals are read with a per-file *scope*: 'note' (a written accidental
applies to its own note only) or 'measure' (it also applies to later notes
of the same staff, step and octave up to the barline). @accid.ges always
takes precedence. The scope is set by the caller (config, CLI) or inferred
by ``infer_scope`` from the source date and the encoding.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from lxml import etree

MEI_NS = "http://www.music-encoding.org/ns/mei"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"

# Note values in eighth notes. Mensural values follow the modern
# equivalence used in the encodings (C, tempus/prolatio imperfect):
# semibrevis = whole note, minima = half note, semiminima = quarter note.
DUR_EIGHTHS = {
    "maxima": Fraction(64), "longa": Fraction(32), "long": Fraction(32),
    "brevis": Fraction(16), "breve": Fraction(16), "semibrevis": Fraction(8),
    "minima": Fraction(4), "semiminima": Fraction(2), "fusa": Fraction(1),
    "semifusa": Fraction(1, 2),
}
for _d in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048):
    DUR_EIGHTHS[str(_d)] = Fraction(8, _d)


def meter_eighths(meter: tuple[int, int] | None) -> Fraction | None:
    """Bar length of a meter (count, unit) in eighths."""
    return Fraction(8 * meter[0], meter[1]) if meter else None

ACCID_ALTER = {"s": 1, "f": -1, "ss": 2, "x": 2, "ff": -2, "n": 0,
               "xs": 3, "ts": 3, "tf": -3, "nf": -1, "ns": 1}
PITCH_CLASS = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
SHARP_ORDER = "fcgdaeb"
FLAT_ORDER = "beadgcf"

# Accidental scope (see module docstring and infer_scope).
SCOPES = ("note", "measure")
MODERN_YEAR = 1800    # sources dated 1800 or later: measure scope
MIN_REPEATS = 3       # repeated accidentals needed for note scope (fewer: possibly courtesy accidentals)
MIN_REPEATS_UNCONFIRMED = 5   # the same, when note scope cannot be confirmed (runs without prompt)

# Elements counted as notational signs, by category (see README).
SIGN_CATEGORIES = {
    "note": "noteheads", "rest": "rests", "mRest": "rests", "multiRest": "rests",
    "mSpace": None, "dynam": "dynamics", "hairpin": "dynamics",
    "artic": "articulations", "trill": "ornaments", "mordent": "ornaments",
    "turn": "ornaments", "fermata": "ornaments", "arpeg": "ornaments",
    "ornam": "ornaments", "slur": "slurs_ties", "tie": "slurs_ties",
    "phrase": "slurs_ties", "f": "figures", "tempo": "directives",
    "dir": "directives", "fing": "fingerings", "pedal": "pedal",
    "clef": "clefs", "dot": "dots", "accid": "accidentals",
}
# Containers inside a layer whose children are processed in place.
TRANSPARENT = {"beam", "tuplet", "graceGrp", "fTrem", "bTrem", "supplied",
               "ligature", "unclear", "add", "corr", "reg", "lem", "rdg"}


def local(el) -> str:
    """Local tag name without namespace."""
    return etree.QName(el).localname


def _frac_str(x: Fraction | None) -> float | None:
    return None if x is None else float(x)


@dataclass
class Pitch:
    pname: str
    octave: int
    alter: int
    accid_written: bool
    tie_continuation: bool
    xml_id: str | None

    @property
    def midi(self) -> int:
        return 12 * (self.octave + 1) + PITCH_CLASS[self.pname] + self.alter

    @property
    def name(self) -> str:
        """music21-style spelled name, e.g. 'F#4', 'B-3'."""
        acc = "#" * self.alter if self.alter > 0 else "-" * (-self.alter)
        return f"{self.pname.upper()}{acc}{self.octave}"


@dataclass
class Event:
    kind: str                  # note | chord | rest | mrest | multirest | space
    xml_id: str | None
    mdiv: str
    measure_idx: int
    staff: str
    layer: str
    onset: Fraction            # offset within the measure (eighths)
    dur: Fraction              # performed duration (eighths); 0 for grace
    grace: bool = False
    pitches: list[Pitch] = field(default_factory=list)
    n_measures: int = 1        # >1 only for multiRest
    system: int = 0            # system index (document order)
    page: int = 0

    @property
    def is_sounding(self) -> bool:
        return self.kind in ("note", "chord")

    @property
    def tie_continuation(self) -> bool:
        """True if every notehead continues a tie (no new attack)."""
        return bool(self.pitches) and all(p.tie_continuation for p in self.pitches)


@dataclass
class Measure:
    idx: int
    n: str | None
    mdiv: str
    page: int
    system: int                  # system index (document order)
    dur: Fraction
    meter: tuple[int, int] | None
    n_expanded: int = 1          # measures represented (multiRest)
    split_offset: Fraction | None = None   # mid-measure <sb>
    section_end: bool = False    # final/double barline or end of <mdiv>


@dataclass
class Break:
    kind: str                    # sb | pb (pb implies a system break)
    xml_id: str | None
    after_measure_idx: int | None
    offset: Fraction | None = None   # set for breaks inside a measure
    merged: str = ""             # e.g. 'sb+pb' when both coincide


@dataclass
class Sign:
    category: str
    element: str
    measure_idx: int
    staff: str | None


@dataclass
class Figure:
    measure_idx: int
    staff: str | None
    tstamp: float | None
    text: str


@dataclass
class AccidentalScope:
    """Scope of written accidentals in one file and the evidence behind it."""
    scope: str | None        # 'note' | 'measure'; None while undecided
    basis: str               # why this scope applies
    year: int | None         # earliest source date in the header
    repeated: int            # written accidentals repeating an earlier one (same staff, step, octave, measure)
    affected: int            # notes whose pitch depends on the scope
    inferred: str            # scope the automatic rule gives
    doubtful: bool = False   # to be confirmed or decided before the analysis
    reason: str = ""         # why it is asked: 'threshold' (note scope inferred) | 'undated'
    unconfirmed: bool = False  # set by the rule without the confirmation it needs (run without prompt)


class ScopeUndecided(Exception):
    """Raised by load() when the scope must be asked for and no one can be asked."""

    def __init__(self, name: str, decision: AccidentalScope):
        super().__init__(f"{name}: accidental scope undecided ({decision.basis})")
        self.name, self.decision = name, decision


@dataclass
class MeiDocument:
    path: Path
    title: str
    dims_cm: tuple[float, float] | None     # (height, width)
    dims_note: str
    staff_labels: dict[str, str]
    measures: list[Measure]
    events: list[Event]
    breaks: list[Break]
    signs: list[Sign]
    figures: list[Figure]
    page_labels: dict[int, str]
    tie_starts: set[str] = field(default_factory=set)
    mensural: bool = False        # any staffDef with @notationtype="mensural*"
    issues: list[dict] = field(default_factory=list)   # reader findings (diagnostics)
    accidental_scope: AccidentalScope | None = None

    @property
    def name(self) -> str:
        return self.path.stem

    @property
    def staves(self) -> list[str]:
        return sorted({e.staff for e in self.events}, key=lambda s: int(s) if s.isdigit() else 999)


# --------------------------------------------------------------------------
# Header
# --------------------------------------------------------------------------
def read_dimensions(root) -> tuple[tuple[float, float] | None, str]:
    """Return (height, width) in cm from the first <dimensions> in meiHead.

    Only the first <dimensions> is used: in composite files later ones
    describe other sources. Non-numeric content (e.g. 'TODO') yields None.
    """
    dims = root.find(f".//{{{MEI_NS}}}meiHead//{{{MEI_NS}}}dimensions")
    if dims is None:
        return None, "no <dimensions> in header"
    factor = {"cm": 1.0, "mm": 0.1, "in": 2.54}.get(dims.get("unit", "cm"), 1.0)
    h, w = dims.find(f"{{{MEI_NS}}}height"), dims.find(f"{{{MEI_NS}}}width")
    try:
        return (float(h.text) * factor, float(w.text) * factor), "header <dimensions>"
    except (AttributeError, TypeError, ValueError):
        text = " ".join("".join(dims.itertext()).split())
        return None, f"header <dimensions> not numeric: '{text[:60]}'"


def source_year(root) -> int | None:
    """Earliest year in a @isodate, @notbefore or @notafter of the header.

    Dates of the encoding (encodingDesc, revisionDesc, appInfo) are skipped;
    composite files (e.g. a part with a later score) yield the oldest source.
    """
    head = root.find(f"{{{MEI_NS}}}meiHead")
    if head is None:
        return None
    skip = {"encodingDesc", "revisionDesc", "appInfo"}
    years = []
    for d in head.iter(f"{{{MEI_NS}}}date"):
        if any(local(a) in skip for a in d.iterancestors()):
            continue
        for att in ("isodate", "notbefore", "notafter"):
            m = re.match(r"\s*(\d{4})", d.get(att) or "")
            if m:
                years.append(int(m.group(1)))
    return min(years, default=None)


def infer_scope(year: int | None, repeated: int, affected: int,
                threshold: int = MIN_REPEATS) -> AccidentalScope:
    """Automatic rule for the accidental scope.

    Sources from MODERN_YEAR on: measure. Older or undated sources: note if
    at least ``threshold`` written accidentals repeat an earlier one within a
    measure (redundant under measure scope), otherwise measure (fewer
    repetitions may be courtesy accidentals). Note scope inferred from the
    threshold is always asked to be confirmed; for undated sources the scope
    is asked for if a pitch depends on it.
    """
    when = f"source dated {year}" if year is not None else "no source date in the header"
    if year is not None and year >= MODERN_YEAR:
        return AccidentalScope("measure", f"{when} (≥ {MODERN_YEAR})", year, repeated, affected, "measure")
    scope = "note" if repeated >= threshold else "measure"
    basis = f"{when}, {repeated} repeated accidental(s) in a measure ({'≥' if scope == 'note' else '<'} {threshold})"
    reason = "threshold" if scope == "note" else "undated" if year is None and affected > 0 else ""
    return AccidentalScope(scope, basis, year, repeated, affected, scope,
                           doubtful=bool(reason), reason=reason)


def parse_keysig(sig: str | None) -> dict[str, int]:
    """'3f' -> {'b': -1, 'e': -1, 'a': -1}; '0' or None -> {}."""
    if not sig or sig in ("0", "mixed"):
        return {}
    m = re.match(r"(\d+)([sf])", sig)
    if not m:
        return {}
    n, kind = int(m.group(1)), m.group(2)
    order = SHARP_ORDER if kind == "s" else FLAT_ORDER
    return {p: (1 if kind == "s" else -1) for p in order[:n]}


# --------------------------------------------------------------------------
# Reader
# --------------------------------------------------------------------------
class _Reader:
    """Single document-order pass over <music>."""

    def __init__(self, root, scope: str = "note"):
        self.root = root
        self.scope = scope
        self.repeated = 0                         # see AccidentalScope
        self.scope_notes: list[dict] = []         # notes whose pitch depends on the scope
        self.measures: list[Measure] = []
        self.events: list[Event] = []
        self.breaks: list[Break] = []
        self.signs: list[Sign] = []
        self.figures: list[Figure] = []
        self.staff_labels: dict[str, str] = {}
        self.page_labels: dict[int, str] = {}
        # running state
        self.mdiv = ""
        self.meter: tuple[int, int] | None = None
        self.keysig: dict[str, dict[str, int]] = {}   # staff -> pname -> alter
        self.default_keysig: dict[str, int] = {}
        self.page, self.system = 0, 0
        self.issues: list[dict] = []
        self.pending: str | None = None
        self.pending_page_label: str | None = None
        self.measures_on_line = 0
        self.measures_on_page = 0
        self._tie_index()

    # ---- ties -----------------------------------------------------------
    def _tie_index(self):
        """Map tie end ids to start ids (from <tie> and @tie)."""
        self.tie_end_to_start: dict[str, str] = {}
        for t in self.root.iter(f"{{{MEI_NS}}}tie"):
            s, e = (t.get("startid") or "").lstrip("#"), (t.get("endid") or "").lstrip("#")
            if s and e:
                self.tie_end_to_start[e] = s
        self.pitch_by_id: dict[str, Pitch] = {}

    # ---- definitions ------------------------------------------------------
    def _read_meter(self, el):
        count, unit, sym = el.get("meter.count"), el.get("meter.unit"), el.get("meter.sym")
        if count and unit:
            try:
                # additive meters such as '3+2' are summed
                self.meter = (sum(int(c) for c in count.split("+")), int(unit))
            except ValueError:
                pass
        elif sym == "common":
            self.meter = (4, 4)
        elif sym == "cut":
            self.meter = (2, 2)
        for ms in el.iter(f"{{{MEI_NS}}}meterSig"):
            if ms.get("count") and ms.get("unit"):
                self.meter = (int(ms.get("count").split("+")[0]), int(ms.get("unit")))

    def _read_scoredef(self, el):
        self._read_meter(el)
        sig = el.get("keysig") or el.get("key.sig")
        ks = el.find(f"{{{MEI_NS}}}keySig")
        if ks is not None and ks.get("sig"):
            sig = ks.get("sig")
        if sig is not None:
            self.default_keysig = parse_keysig(sig)
            for staff in self.keysig:
                self.keysig[staff] = dict(self.default_keysig)
        for sd in el.iter(f"{{{MEI_NS}}}staffDef"):
            self._read_staffdef(sd)

    def _read_staffdef(self, sd):
        n = sd.get("n")
        if not n:
            return
        sig = sd.get("keysig") or sd.get("key.sig")
        ks = sd.find(f"{{{MEI_NS}}}keySig")
        if ks is not None and ks.get("sig"):
            sig = ks.get("sig")
        self.keysig[n] = parse_keysig(sig) if sig is not None else dict(
            self.keysig.get(n, self.default_keysig))
        lab = sd.find(f"{{{MEI_NS}}}label")
        if lab is not None and n not in self.staff_labels:
            self.staff_labels[n] = " ".join("".join(lab.itertext()).split())
        if sd.get("meter.count") or sd.get("meter.sym"):
            self._read_meter(sd)

    # ---- breaks -----------------------------------------------------------
    def _register_break(self, el, offset: Fraction | None = None):
        kind = local(el)
        after = self.measures[-1].idx if self.measures else None
        prev = self.breaks[-1] if self.breaks else None
        # A <pb> directly after an <sb> (no measure between) is one break.
        if prev and prev.after_measure_idx == after and prev.offset == offset:
            if kind == "pb" and prev.kind == "sb":
                prev.kind, prev.merged = "pb", "sb+pb"
            elif kind == "sb" and prev.kind == "pb":
                prev.merged = "sb+pb"
        else:
            self.breaks.append(Break(kind, el.get(XML_ID), after, offset))
        if kind == "pb":
            self.pending = "pb"
            self.pending_page_label = el.get("n")
        elif self.pending != "pb":
            self.pending = "sb"

    def _apply_pending(self):
        """Open a new system/page before a measure if a break is pending."""
        if self.pending == "pb" and self.measures_on_page > 0:
            self.page += 1
            self.system += 1
            self.measures_on_page = self.measures_on_line = 0
        elif self.pending in ("sb", "pb") and self.measures_on_line > 0:
            self.system += 1
            self.measures_on_line = 0
        if self.pending == "pb" and self.pending_page_label:
            self.page_labels[self.page] = self.pending_page_label
        self.pending, self.pending_page_label = None, None

    # ---- walking ------------------------------------------------------------
    def walk(self, el):
        for child in el:
            if not isinstance(child.tag, str):
                continue
            tag = local(child)
            if tag in ("sb", "pb"):
                self._register_break(child)
            elif tag == "scoreDef":
                self._read_scoredef(child)
            elif tag == "staffDef":
                self._read_staffdef(child)
            elif tag == "measure":
                self._apply_pending()
                self._measure(child)
            elif tag == "mdiv":
                self.mdiv = child.get("label") or child.get(XML_ID) or ""
                self.walk(child)
                if self.measures:
                    self.measures[-1].section_end = True
            elif tag in ("expansion", "annot", "pgHead", "pgFoot"):
                continue
            elif tag in ("app", "choice"):
                # follow the first reading (lem/reg/corr/first child)
                first = next((c for c in child if isinstance(c.tag, str)), None)
                if first is not None:
                    self.walk(first)
            else:
                self.walk(child)

    def _measure(self, m):
        idx = len(self.measures)
        self._cur_n = m.get("n") or f"#{idx + 1}"
        meas = Measure(idx, m.get("n"), self.mdiv, self.page, self.system,
                       Fraction(0), self.meter,
                       section_end=m.get("right") in ("end", "dbl"))
        self.measures.append(meas)
        self.measures_on_line += 1
        self.measures_on_page += 1
        meter_len = meter_eighths(self.meter)
        accid_state: dict[str, dict[tuple[str, int], int]] = {}
        layer_events: list[list[Event]] = []
        split: Fraction | None = None

        for staff in m.iterfind(f"{{{MEI_NS}}}staff"):
            sn = staff.get("n") or "1"
            for layer in staff.iterfind(f"{{{MEI_NS}}}layer"):
                ln = layer.get("n") or "1"
                evs: list[Event] = []
                cursor = [Fraction(0)]
                state = accid_state.setdefault(sn, {})
                split_here = self._layer(layer, sn, ln, idx, evs, cursor, Fraction(1),
                                         False, state)
                if split_here is not None:
                    split = split_here if split is None else min(split, split_here)
                layer_events.append(evs)
            # staff-level signs inside layers
            for el in staff.iter():
                if isinstance(el.tag, str):
                    self._sign(el, idx, sn)

        # measure length: longest layer, fallback meter; fill mRest/multiRest
        sums = [sum((e.dur for e in evs if e.kind not in ("mrest", "multirest")), Fraction(0))
                for evs in layer_events]
        filled = max(sums, default=Fraction(0))
        unit_len = meter_len if meter_len else filled
        for evs in layer_events:
            for e in evs:
                if e.kind == "mrest":
                    e.dur = unit_len
                elif e.kind == "multirest":
                    e.dur = unit_len * e.n_measures
                    meas.n_expanded = max(meas.n_expanded, e.n_measures)
        meas.dur = max((sum((e.dur for e in evs), Fraction(0)) for evs in layer_events),
                       default=Fraction(0))

        # control events and bass figures (direct children of <measure>)
        for ctrl in m:
            if not isinstance(ctrl.tag, str) or local(ctrl) == "staff":
                continue
            staff_attr = (ctrl.get("staff") or "").split(" ")[0] or None
            for el in ctrl.iter():
                if isinstance(el.tag, str):
                    self._sign(el, idx, staff_attr)
            if local(ctrl) == "harm":
                for fb in ctrl.iter(f"{{{MEI_NS}}}fb"):
                    figs = ["".join(f.itertext()).strip() for f in fb.iter(f"{{{MEI_NS}}}f")]
                    ts = ctrl.get("tstamp")
                    self.figures.append(Figure(idx, staff_attr, float(ts) if ts else None,
                                               "/".join(figs)))
            elif local(ctrl) in ("sb", "pb"):
                self._register_break(ctrl, None)

        # assign layout position; events after a mid-measure <sb> go to the next system
        for evs in layer_events:
            for e in evs:
                e.page = self.page
                e.system = self.system
                if split is not None and e.onset >= split:
                    e.system = self.system + 1
            self.events.extend(evs)
        if split is not None:
            meas.split_offset = split
            self.system += 1
            self.measures_on_line = 1
            self.pending = None

    def _layer(self, el, sn, ln, idx, evs, cursor, factor, grace, state):
        """Collect events of a layer (recursively through beams/tuplets).

        Returns the offset of a mid-measure <sb>, if any.
        """
        split = None
        children = [c for c in el if isinstance(c.tag, str)]
        for i, c in enumerate(children):
            tag = local(c)
            nxt = children[i + 1] if i + 1 < len(children) else None
            if tag == "note":
                ev = self._note_event(c, sn, ln, idx, cursor[0], factor, grace, state, nxt)
                evs.append(ev)
                cursor[0] += ev.dur
            elif tag == "chord":
                ev = self._chord_event(c, sn, ln, idx, cursor[0], factor, grace, state)
                evs.append(ev)
                cursor[0] += ev.dur
            elif tag in ("rest", "space"):
                d = self._duration(c, factor, nxt)
                ev = Event(tag, c.get(XML_ID), self.mdiv, idx, sn, ln, cursor[0], d)
                evs.append(ev)
                cursor[0] += d
            elif tag == "mRest":
                evs.append(Event("mrest", c.get(XML_ID), self.mdiv, idx, sn, ln,
                                 cursor[0], Fraction(0)))
            elif tag == "multiRest":
                evs.append(Event("multirest", c.get(XML_ID), self.mdiv, idx, sn, ln,
                                 cursor[0], Fraction(0), n_measures=int(c.get("num", "1"))))
            elif tag == "sb":
                self._register_break(c, cursor[0])
                split = cursor[0]
            elif tag in TRANSPARENT:
                f = factor
                if tag == "tuplet" and c.get("num") and c.get("numbase"):
                    f = factor * Fraction(int(c.get("numbase")), int(c.get("num")))
                s = self._layer(c, sn, ln, idx, evs, cursor, f, grace or tag == "graceGrp", state)
                split = s if split is None else split
            elif tag in ("app", "choice"):
                first = next((x for x in c if isinstance(x.tag, str)), None)
                if first is not None:
                    s = self._layer(first, sn, ln, idx, evs, cursor, factor, grace, state)
                    split = s if split is None else split
        return split

    # ---- durations & pitches ------------------------------------------------
    def _duration(self, el, factor, nxt=None, inherit=None) -> Fraction:
        """Performed duration in eighths, including dots and ratios."""
        ges = el.get("dur.ges")
        dur = el.get("dur") or (inherit.get("dur") if inherit is not None else None)
        if ges in DUR_EIGHTHS:
            base = DUR_EIGHTHS[ges]
        elif dur in DUR_EIGHTHS:
            base = DUR_EIGHTHS[dur]
        else:
            return Fraction(0)
        dots = el.get("dots") or (inherit.get("dots") if inherit is not None else None)
        if dots and dots.isdigit():
            n = int(dots)
            base *= Fraction(2) - Fraction(1, 2 ** n)
        num, numbase = el.get("num"), el.get("numbase")
        if num and numbase:
            # duration given as a ratio (mensural proportions, single-note tuplets)
            base *= Fraction(int(numbase), int(num))
        elif not dots and nxt is not None and local(nxt) == "dot" and nxt.get("form", "aug") == "aug":
            # mensural dot of augmentation encoded as a sibling element
            base *= Fraction(3, 2)
        return base * factor

    def _pitch(self, n, sn, state) -> Pitch | None:
        """Pitch of this note under the reader's accidental scope.

        Precedence: tie continuation (the encoded tie fixes the pitch of its
        start), @accid.ges, written @accid, then (measure scope only) an
        earlier written accidental of the same staff, step and octave in the
        measure, then the key signature. Notes whose pitch depends on the
        scope are collected in ``scope_notes``.
        """
        pname, octv = n.get("pname"), n.get("oct")
        if not pname or octv is None:
            return None
        octv = int(octv)
        acc_el = n.find(f"{{{MEI_NS}}}accid")
        written = n.get("accid") or (acc_el.get("accid") if acc_el is not None else None)
        gestural = n.get("accid.ges") or (acc_el.get("accid.ges") if acc_el is not None else None)
        xid = n.get(XML_ID)
        tie_cont = xid in self.tie_end_to_start or n.get("tie") in ("m", "t")
        key = (pname, octv)
        start = self.pitch_by_id.get(self.tie_end_to_start.get(xid, ""))
        sig_alter = self.keysig.get(sn, self.default_keysig).get(pname, 0)
        if tie_cont and start is not None and start.pname == pname and written is None \
                and gestural is None:
            alter = start.alter
        elif gestural in ACCID_ALTER:
            alter = ACCID_ALTER[gestural]
        elif written in ACCID_ALTER:
            alter = ACCID_ALTER[written]
            if not tie_cont and state.get(key) == alter:
                self.repeated += 1      # redundant under measure scope
        else:
            alter = sig_alter
            if key in state and state[key] != sig_alter:
                # earlier written accidental, neither repeated nor given as @accid.ges
                self.scope_notes.append(dict(pname=pname, octave=octv, carried=state[key],
                                             sig=sig_alter, staff=sn, n=self._cur_n, xml_id=xid or ""))
                if self.scope == "measure":
                    alter = state[key]
        if written in ACCID_ALTER:
            state[key] = ACCID_ALTER[written]
        p = Pitch(pname, octv, alter, written is not None, tie_cont, xid)
        if xid:
            self.pitch_by_id[xid] = p
        return p

    def _note_event(self, c, sn, ln, idx, onset, factor, grace, state, nxt):
        is_grace = grace or c.get("grace") is not None
        d = Fraction(0) if is_grace else self._duration(c, factor, nxt)
        p = self._pitch(c, sn, state)
        return Event("note", c.get(XML_ID), self.mdiv, idx, sn, ln, onset, d,
                     grace=is_grace, pitches=[p] if p else [])

    def _chord_event(self, c, sn, ln, idx, onset, factor, grace, state):
        is_grace = grace or c.get("grace") is not None
        d = Fraction(0) if is_grace else self._duration(c, factor)
        ps = [p for n in c.iterfind(f"{{{MEI_NS}}}note") if (p := self._pitch(n, sn, state))]
        return Event("chord", c.get(XML_ID), self.mdiv, idx, sn, ln, onset, d,
                     grace=is_grace, pitches=ps)

    # ---- signs ------------------------------------------------------------
    def _sign(self, el, idx, staff):
        tag = local(el)
        cat = SIGN_CATEGORIES.get(tag)
        if tag == "accid" and not el.get("accid"):
            cat = None                                  # purely gestural
        if tag == "clef" and local(el.getparent()) in ("staffDef", "scoreDef"):
            cat = None
        if cat:
            self.signs.append(Sign(cat, tag, idx, staff))
        # attribute-encoded signs
        if tag in ("note", "chord", "rest"):
            if el.get("accid"):
                self.signs.append(Sign("accidentals", "@accid", idx, staff))
            if (el.get("dots") or "").isdigit():
                for _ in range(int(el.get("dots"))):
                    self.signs.append(Sign("dots", "@dots", idx, staff))
            for _ in (el.get("artic") or "").split():
                self.signs.append(Sign("articulations", "@artic", idx, staff))

def tstamp_unit(doc: MeiDocument, m: Measure) -> Fraction:
    """Length of one @tstamp unit in eighths.

    The meter unit if a meter is defined; in white mensural notation without
    meter the encodings count in minimae (checked against the bass figures
    of the Mutij score, m. 1); otherwise a quarter.
    """
    if m.meter:
        return Fraction(8, m.meter[1])
    return Fraction(4) if doc.mensural else Fraction(2)


def measure_key(doc: MeiDocument) -> list[tuple]:
    """Identifier (n, occurrence) of the *last* bar each measure represents."""
    seen, out = Counter(), []
    for m in doc.measures:
        n = m.n
        if n and n.isdigit() and m.n_expanded > 1:
            n = str(int(n) + m.n_expanded - 1)
        seen[n] += 1
        out.append((n, seen[n]))
    return out


def _alter_name(a: int) -> str:
    return {0: "natural", 1: "sharp", -1: "flat", 2: "double sharp", -2: "double flat"}.get(a, f"alter {a}")


def _scope_issues(reader: _Reader, d: AccidentalScope) -> list[dict]:
    """Diagnostics: the scope applied and every note that depends on it."""
    other = "" if d.inferred == d.scope else f"; the automatic rule gives '{d.inferred}'"
    out = [dict(level="warning" if d.unconfirmed else "info", category="accidental scope", location="", xml_id="",
                message=f"Written accidentals valid per {d.scope} ({d.basis}){other}. "
                        f"{d.affected} note(s) depend on the scope; @accid.ges takes precedence.")]
    for s in reader.scope_notes:
        name = f"{s['pname'].upper()}{s['octave']}"
        if d.scope == "measure":
            cat, msg = "accidental carried", (f"{name}: no @accid/@accid.ges; the written "
                                              f"{_alter_name(s['carried'])} earlier in the measure applies")
        else:
            cat, msg = "accidental not carried", (f"{name}: no @accid/@accid.ges; the written "
                                                  f"{_alter_name(s['carried'])} earlier in the measure does not "
                                                  f"apply, read as {'natural' if s['sig'] == 0 else 'key signature'}")
        out.append(dict(level="info", category=cat, location=f"m. {s['n']}, staff {s['staff']}",
                        xml_id=s["xml_id"], message=msg))
    return out


def load(path: str | Path, scope: str | None = None, scope_basis: str = "set by the user",
         ask=None, unattended: bool = False) -> MeiDocument:
    """Parse an MEI file into a MeiDocument.

    ``scope`` ('note' | 'measure') fixes the accidental scope; otherwise it is
    inferred (``infer_scope``). If it must be confirmed or decided, ``ask(name, decision)``
    must return the scope. With ``unattended`` the rule decides instead, with
    the stricter threshold MIN_REPEATS_UNCONFIRMED, and the scope is reported
    as a warning. Otherwise, without ``ask``, ScopeUndecided is raised.
    """
    path = Path(path)
    root = etree.parse(str(path)).getroot()
    dims, note = read_dimensions(root)
    title_el = root.find(f".//{{{MEI_NS}}}meiHead//{{{MEI_NS}}}title")
    title = " ".join("".join(title_el.itertext()).split()) if title_el is not None else path.stem
    music = root.find(f".//{{{MEI_NS}}}music")
    reader = _Reader(root, "note")
    reader.walk(music if music is not None else root)
    decision = infer_scope(source_year(root), reader.repeated, len(reader.scope_notes))
    if scope is not None:
        if scope not in SCOPES:
            raise ValueError(f"accidental scope must be one of {SCOPES}, not '{scope}'")
        decision.scope, decision.basis, decision.doubtful = scope, scope_basis, False
    elif decision.doubtful and unattended:
        decision = infer_scope(decision.year, decision.repeated, decision.affected, MIN_REPEATS_UNCONFIRMED)
        decision.basis = f"set by the rule without confirmation (run without prompt): {decision.basis}"
        decision.doubtful, decision.unconfirmed = False, True
    elif decision.doubtful:
        if ask is None:
            raise ScopeUndecided(path.stem, decision)
        decision.scope = ask(path.stem, decision)
        how = "confirmed" if decision.scope == decision.inferred else "changed"
        decision.basis, decision.doubtful = f"{how} at the prompt; rule: {decision.basis}", False
    if decision.scope == "measure" and reader.scope_notes:
        reader = _Reader(root, "measure")   # read again: carried accidentals change pitches and ties
        reader.walk(music if music is not None else root)
    reader.issues += _scope_issues(reader, decision)
    # label of the first page: one before the first numbered <pb>, else '1'
    labels = dict(reader.page_labels)
    if 0 not in labels:
        first = next((b for b in root.iter(f"{{{MEI_NS}}}pb") if (b.get("n") or "").isdigit()), None)
        labels[0] = str(int(first.get("n")) - 1) if first is not None and int(first.get("n")) > 1 else "1"
    for i in range(max((m.page for m in reader.measures), default=0) + 1):
        labels.setdefault(i, str(i + 1))
    return MeiDocument(path, title, dims, note, reader.staff_labels, reader.measures,
                       reader.events, reader.breaks, reader.signs, reader.figures, labels,
                       set(reader.tie_end_to_start.values()),
                       any((sd.get("notationtype") or "").startswith("mensural")
                           for sd in root.iter(f"{{{MEI_NS}}}staffDef")), reader.issues, decision)
