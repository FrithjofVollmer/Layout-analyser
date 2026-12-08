# Layout-analyser: documentation

Reference for the output files, the definitions and methods behind every metric, the feedback system and the known limitations. Installation and usage are described in the [README](../README.md).

## Contents

- [Output files](#output-files)
- [Feedback: warnings and notes](#feedback-warnings-and-notes-diagnosticscsv)
- [Definitions and methods](#definitions-and-methods)
- [Known limitations](#known-limitations)

## Output files

Results go to **`examples/analyses/<MEI file name>/`**. Comparisons go to a subfolder **`urtext_vs_<reference file name>/`** of the compared file's folder. Every figure is written twice, as `.png` (200 dpi) and `.svg` (editable text). Re-running a command overwrites earlier results.

`examples/analyses/layout_summary_comparison.csv` collects the `layout_summary.csv` of every analysed file: one row per file, all medians side by side. It is rewritten by every `layout`/`all` run.

### 1 · Layout Basics (`layout_*`)

| File | Content |
|---|---|
| `layout_summary.csv` | One row per file: pages, systems, lines, staves per system, page size and its source, number of outlier systems/lines/pages, and one column per median (`median_lines_per_page`, `median_systems_per_page`, `median_measures_per_line`, `median_eighths_per_line`, break shares, …). |
| `layout_summary_long.csv` | Every metric with median, mean, SD, min, max and n; break shares also given as numerator/denominator. |
| `layout_systems.csv` | Per system: page, measures (encoded and expanded multi-rests), duration in eighths, eighths per measure, measures per cm of page width, number of staves, `outliers`. |
| `layout_lines.csv` | Per line (one staff of a system): system, staff and label, measures, duration in eighths, noteheads (grace heads separately), attacks, rests, ratios per measure, per cm of page width and relative to the file median (`*_rel`), `outliers`. |
| `layout_pages.csv` | Per page: systems, lines, lines and systems per cm of page height, signs by category, signs per line, per system, per measure and per cm², `outliers`. |
| `layout_breaks.csv` | Per break and scope (each staff + whole system): the last visible measure before the break (`last_measure`), its notes and rests, the rest share of its duration, its content class (`notes` / `rests` / `mixed`), the last event of each layer (`last_event`), tie across the break, xml:ids of the measure content. |
| `layout_break_ratios.csv` | Shares of `<sb>`, `<pb>` and all breaks per content class, for both bases (`last measure`, `last event`), with numerators and denominators. |
| `layout_per_line`, `layout_signs_per_page`, `layout_breaks` | Figures: measures and duration per system, noteheads per line (one bar per staff, rings = extreme outliers); signs per page; content before the breaks (both bases). |

### 2 · Harmonic correlation (`harmony_*`)

| File | Content |
|---|---|
| `harmony_slices.csv` | Per beat: local key (r, margin, uncertainty flag), sounding pitches, bass, chord, Roman numeral, **derived** intervals above the bass (`figures_derived`, `figures_derived_abbrev`), **source** figures from `<harm>/<fb>` (`figures_source`), confidence, harmonic change. |
| `harmony_measures.csv` | Per measure: number of harmonic changes, `multiple_changes` flag, chords, break after the measure. |
| `harmony_boundaries.csv` | Per barline: break kind, harmonic/key change across it, cadence before it (authentic/half/plagal), V→I across it. |
| `harmony_break_correlation.csv` | Rates of these features at break vs. non-break barlines, with rate ratio, odds ratio and Fisher's exact p. Given for internal barlines (section ends excluded) and for all barlines. |
| `harmony_gaps.csv` | Breaks that could not be analysed, with the reason. |
| `harmony_timeline`, `harmony_break_correlation` | Figures. |

### 3 · "Urtext" correlation (`urtext_vs_*/compare_*`)

| File | Content |
|---|---|
| `compare_overview.csv` | Key figures in one row. |
| `compare_voices.csv` | Per voice and mode: number of events, similarity (2·matches / all events), matched, replaced, inserted and deleted events. |
| `compare_alignment.csv` | Every difference in the exact event sequence, with measures, events, xml:ids and whether it is enharmonically equal. |
| `compare_signs.csv` | Signs per voice and category, compared vs. reference. |
| `compare_layout.csv` | Layout Basics medians side by side (difference, ratio). |
| `compare_breaks.csv` | Break positions after aligning the break-bearing voice: identical positions and distance to the nearest break of the other file. |
| `compare_similarity`, `compare_layout`, `compare_breaks` | Figures. |

### Group comparisons (`examples/analyses/comparisons/`)

Written by `compare` and `all` for each group in `config.GROUPS`: `parts` (Vln 2 of Mutij, Sherard and Walsh) and `scores` (the three scores with the Vln 2 breaks). Each metric's spread across the sources is measured as (max − min) / mean. Metrics whose largest value rests on fewer than 3 cases (e.g. one cadence) are kept in the table but not ranked. Sign categories with incomplete encoding (`config.GROUP_EXCLUDE_SIGNS`, currently bass figures) are left out.

| File | Content |
|---|---|
| `<group>_metrics.csv` | Every comparable metric per source: layout medians, signs per 100 noteheads, harmony at breaks. Includes spread, max/min, number of cases behind the largest value, `low_evidence` flag and rank. |
| `<group>_overview` | The 16 highest-ranked metrics, each source relative to the largest value. |
| `<group>_distributions` | Per-line and per-page distributions of the 4 most divergent layout metrics. |
| `<group>_sign_profile` | Sign categories per 100 noteheads with the largest differences. |
| `<group>_break_positions` | The breaks of all sources on the reference's measure axis, aligned via the event sequence. |
| `<group>_harmony_at_breaks` | Harmonic features at break barlines, per source. |

This folder is tracked in git (exception in `.gitignore`).

### 4 · Evaluation report (`examples/evaluation/`)

| File | Content |
|---|---|
| `index.html` | Step-by-step review. (1) Reading: MEI element counts vs. the reader's model, the accidental scope per file (with its basis, the automatic rule, repeated accidentals and the notes depending on it), and all diagnostics warnings. (2) Layout: medians, and a consistency check of parts vs. the scores carrying their breaks. (3) Harmony: confidence of the labels, encoded vs. derived figures, breaks vs. harmony. (4) Comparison: similarity, break concordance, differences. (5) Assessment. *Check* tables are recomputed on every run; *Review* paragraphs record the reviewer's reading of a given run. |
| `scores/<file>/index.html`, `page_NN.png` | Verovio rendering of each multi-voice MEI with its encoded system and page breaks. The harmonic analysis is an extra row under the lowest staff: Roman numerals at harmonic changes and at each system start, and the local key where it changes (blue, bold). The certainty of each label is shown by colour and style: high = green, bold; medium = orange, italic; low = magenta, italic, in brackets (legend on every viewer page). The page width is chosen per file as the narrowest width at which Verovio compresses no system, plus 20 % room for the analysis row. Pages are written as PNG at 1.5 px per Verovio unit (at least 4000 px wide); click a page in the viewer for full resolution. The MEI files themselves are not changed. |
| `figures/<file>_harmony_layout_map.{png,svg}` | Harmonic changes by page (panel), system (row) and measure (cell), with the local key. |
| `evaluation_summary.json` | The check tables and diagnostics counts in machine-readable form. |

Single-voice parts take their harmonic context from the companion score. That score carries the part's breaks, so its rendering also shows the part's layout.

## Feedback: warnings and notes (`diagnostics.csv`)

Every command prints warnings (`!`) to the console while it runs and writes them to `<file>/diagnostics.csv`. `examples/analyses/diagnostics_summary.csv` collects all files. Columns: `file`, `stage` (`reading`, `layout`, `harmony`, `compare vs …`), `level` (`warning`: a result is missing, partial or doubtful; `info`: an assumption was applied), `category`, `location`, `message`, `value`, `reference`, `xml_id`.

| Category | Raised when |
|---|---|
| `overfull measure` | a measure lasts longer than its meter allows (e.g. a multi-measure rest and notes in one `<measure>`); the duration of its system is then too long |
| `missing data` | no usable `<dimensions>` (cm ratios stay empty), no `<sb>`/`<pb>`, measures without duration, systems without a measure start, breaks that cannot be analysed harmonically, single-voice files without a companion score, staves present in only one compared file |
| `accidental scope` (info; warning if set without the confirmation it needs, see *Accidentals*) | once per file: the accidental scope applied (`note` or `measure`), its basis, the scope the automatic rule gives if it differs, and the number of notes that depend on it (see *Accidentals*) |
| `accidental carried`, `accidental not carried` (info) | a note follows a written accidental of the same staff, step and octave in the measure but has neither `@accid` nor `@accid.ges`; under measure scope it takes that accidental, under note scope it is read from the key signature |
| `extreme outlier` | a per-system, per-line or per-page value with robust z > 3.5 (see *Outliers*) |
| `low confidence` | more than 50 % of the beats have a `low` or no harmonic label, or the key is uncertain in more than 50 % of the measures |
| `extreme value` | exact event similarity of a voice < 0.5 in a comparison |
| `few cases`, `partial encoding`, `assumption` (info) | ≤ 3 pages or < 5 breaks; bass figures in less than half of the measures; page size from `--page-size`; `@tstamp` in minimae; no `<pb>` |

Flagged values are never removed: outliers are also marked in the `outliers` column of `layout_systems.csv`, `layout_lines.csv` and `layout_pages.csv`, and as rings in the layout figures.

The per-file folders in `examples/analyses/` are excluded from git (`.gitignore`). Regenerate them with `layout-analyser all`. The two summary CSVs are tracked.

## Definitions and methods

**Line, system, page.** A *line* is one `<staff>` between two breaks: `<sb>` and `<pb>` end the line, and the staff continues on a new line. A *system* is the set of staves printed together between two breaks, so it consists of as many lines as it has staves: one in the solo parts (Vln 2), two in the piano example (joined by a brace), three in the Corelli scores. *Lines per page* counts staff lines, *systems per page* counts systems. Measures and duration are properties of the system and are the same for each of its lines; noteheads, attacks and rests are counted per line. A staff belongs to a system if it has at least one event there. A `<pb>` marks the *beginning* of a page. Music before the first `<pb n="k">` is therefore page *k − 1*. A `<pb>` directly after an `<sb>` counts as one break (`merged = sb+pb`). A `<sb>` inside a layer splits its measure: events after it belong to the next system. Breaks before the first or after the last measure are not counted.

**Ossia.** `<ossia>` staves are alternative readings. They are left out of the event model (line metrics, harmony, comparison) but counted as printed signs in the sign density.

**Durations.** Durations are given in eighth notes (♪ = 1; ♩ = 2, 𝅗𝅥 = 4, 𝅝 = 8, 𝅘𝅥𝅯 = ½). They take `@dots`, `<tuplet>` and `@num/@numbase` (as numbase/num) into account. Mensural values follow the encodings' modern equivalence (semibrevis = 8, minima = 4, semiminima = 2, fusa = 1). A separate `<dot form="aug">` adds half the value, unless `@num/@numbase` already encodes the duration. Grace notes have zero duration. `mRest` and `multiRest` fill the bar as defined by the current meter (e.g. 3/4 = 6 eighths). Duration per line is the time span of the system's measures. Event tokens in the comparison (`C5:2`, `r:6`) also count in eighths.

**Noteheads vs. attacks.** Noteheads are all printed heads, including chord notes. Grace heads are also given separately. Attacks exclude tied continuations, so a tied note counts only once, at its beginning.

**Ratios.** Physical ratios (lines per cm of page height, measures per cm of page width, signs per cm²) use the first `<physDesc>/<dimensions>` in the header, or `--page-size`. Without a physical size the cm ratios are empty, and per-line values are also given relative to the file median (`*_rel`).

**Sign density.** Musical signs only, by category: noteheads, rests, written accidentals (not `@accid.ges`), dots, articulations, dynamics and hairpins, ornaments and fermatas, slurs and ties, bass figures, tempo and directions, fingerings, pedal marks, and clef changes inside layers. Beams, layout and text containers, and the header are not counted.

**Break context.** For each break and staff, the complete content of the last visible measure before the break is used: the last measure in which the staff has a note, chord or rest (measures with `<space>` only are skipped; in a measure split by the break, only the part before it). All layers count. The measure is classified as `notes` (notes or chords only), `rests` (rests only) or `mixed` (both); its notes, rests and the rest share of its duration are also given. At system level a break is `notes` or `rests` only if all staves agree, otherwise `mixed`. As a second basis (`last event`), the last event of each layer in that measure is given (`notes` if any of them sounds). The summary shares (`*_after_notes_only_share`, `*_after_rests_only_share`, `*_after_notes_and_rests_share`, `*_last_event_note_share`, `*_last_event_rest_share`) refer to the system level.

**Accidentals.** Each file has an accidental *scope*: `note` (a written accidental applies to its own note only) or `measure` (it also applies to later notes of the same staff, step and octave up to the barline). Precedence for each note: a tie continuation takes the pitch of its start (the `<tie>`/`@tie` is encoded per note); then `@accid.ges`, which always wins; then the written `@accid`; then, under measure scope only, an earlier written accidental of the same staff, step and octave in the measure; then the key signature. The scope is taken from `--accidentals`, then from `config.ACCIDENTAL_SCOPE`, and otherwise from an automatic rule (`mei.infer_scope`):
- The source date is the earliest `@isodate`, `@notbefore` or `@notafter` of a `<date>` in the header, ignoring dates of the encoding (`encodingDesc`, `revisionDesc`, `appInfo`). Sources dated 1800 or later (`mei.MODERN_YEAR`) are read per measure.
- Older or undated sources are read per note if at least 3 written accidentals (`mei.MIN_REPEATS`) repeat an earlier one of the same staff, step and octave in a measure (redundant under measure scope), and per measure otherwise (fewer repetitions may be courtesy accidentals).
- Before any analysis the CLI asks the user (a) to confirm note scope whenever it results from the threshold, and (b) to choose the scope of an undated source if at least one pitch depends on it. The prompt reports what was found (source date, number of repeated accidentals) and why the choice matters (the pitch of the dependent notes, and with them chord labels, local key and comparison; repetitions may also be courtesy accidentals). The answer is recorded as the basis in `diagnostics.csv` (`confirmed` or `changed at the prompt`). Files listed in `config.ACCIDENTAL_SCOPE` or set with `--accidentals` are not asked.
- Runs without prompt (`--no-prompt`, or any non-interactive run, e.g. from a script or CI) never ask. The rule then decides with a stricter threshold: note scope only from 5 repeated accidentals (`mei.MIN_REPEATS_UNCONFIRMED`), otherwise measure scope, also for undated sources. Such a scope is reported as a warning (`accidental scope`).

Defaults for the examples (`config.ACCIDENTAL_SCOPE`): Mutij 1681 per note; Sherard c. 1700, Walsh c. 1735 and Beethoven (Forberg 1922) per measure. The Corelli encodings give every carried accidental as `@accid.ges`, so no Corelli pitch depends on the scope (the automatic rule would give `note` for Sherard and the Walsh score, with 3–4 repeated accidentals, and `measure` for the Walsh part, with 2). In the Beethoven encoding 113 notes take a carried accidental (110 naturals, 3 sharps). The applied scope and every dependent note are reported in `diagnostics.csv`.

**Outliers.** Extreme values are detected per file with a robust z-score, z = 0.6745 (x − median) / MAD, and flagged if |z| > 3.5 (`diagnostics.OUTLIER_Z`). If the MAD is 0, values more than 3 × or less than ⅓ of the median are flagged. Fewer than 5 values are not tested. Tested: measures and duration per system, noteheads per line and per measure, systems, signs and signs per line per page. Partial first or last pages and cadenzas are typical, legitimate outliers.

**Harmony.** The method is rule-based and transparent:
- **Local key:** Krumhansl–Kessler profile correlation over ±2 measures within an `<mdiv>`. The key is flagged as uncertain if r < 0.6 or if the margin to the second-best key is < 0.03.
- **Chord per beat:** pitches sounding at the beat onset or filling more than half the beat. A beat is 4/meter.unit, or a dotted unit in compound meters.
- **Labels:** Roman numerals from music21. Confidence is `high` (complete triad or seventh chord, certain key), `medium`, `low` or `none` (unison or single voice).
- **Harmonic change:** a new root or quality compared with the previous labelled beat. Measures with more than one change are flagged.
- **Figures:** intervals above the bass are *derived* analytical information. Figures encoded in the source are reported separately and never supplemented.
- **Single-voice parts:** these are analysed in the harmonic context of the score of the same source (`config.COMPANION_SCORES`). The part's breaks are mapped onto it via measure numbers; unmapped breaks are listed in `harmony_gaps.csv`.

**Comparison.** The comparison uses exact event sequences per voice, matched by staff number. A token consists of spelled pitch and duration; multi-measure rests are expanded to one rest per bar. Additional modes: enharmonic (MIDI pitch), pitch only and rhythm only. There is no transposition and no ornament normalisation. Break positions are compared as positions in the aligned event sequence of the break-bearing voice (`config.BREAK_STAFF`), not by measure numbers, because sources may bar the music differently (e.g. Mutij 1681 vs. Walsh 1735 in the closing Allegro).

## Known limitations

- In white mensural notation without a meter, `@tstamp` is read in minimae (this matches the encoded bass figures of the Mutij score).
- In very dense systems, labels in the annotated scores can still collide. The CSV contains every beat.
- Group spreads of rare events (cadences, ornaments) rest on few cases. Check `max_cases` in `<group>_metrics.csv`.
- The accidental scope is one setting per file (see *Accidentals*). Sources that change practice within the file, or courtesy accidentals in an older source, are not distinguished; `@accid.ges` in the encoding overrides the scope for single notes. Measure scope does not carry accidentals across barlines (ties excepted) or between octaves.
- The automatic scope rule relies on dates in the header; for composite files it uses the oldest source.
- In the Mutij part, three systems (14, 17, 22) are longer than in the Mutij score because the part's multi-measure rests cover more bars than the score encodes there (`systems with different duration` in the report).
- The harmonic reduction is beat-based. Passing notes on strong beats and arpeggiated textures can yield `low`-confidence labels. Cadence detection only looks at the last two labelled beats of a measure.
- Multi-measure rests in parts and missing `@n` values can prevent a part's break from being mapped onto its companion score. Such breaks are listed in `harmony_gaps.csv`.
- With few breaks per file (e.g. 1–2 `<pb>`), the p-values carry little information.
