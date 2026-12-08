# Layout-analyser

A set of scripts that analyse sheet music layouts.

The tool reads MEI files and analyses their layout statistically: how systems and pages are filled, how breaks relate to the harmony, and how a source differs from a reference edition. Results are written as CSV tables plus figures (PNG and SVG).

See script documentation in [docs/documentation.md](docs/documentation.md).

## Components

One Python package (`layout_analyser/`) with a single command-line interface and three analyses that share one MEI reader:

| Module | Purpose |
|---|---|
| `mei.py` | MEI reader (lxml). Builds a document-ordered model of measures, events, `<sb>`/`<pb>` breaks, notational signs and encoded bass figures. Converts all durations to eighth notes, covering CMN (`@dur`, `@dots`, `<tuplet>`) and white mensural notation (`semibrevis`, `minima`, `@num`/`@numbase`, `<dot>`). Reads accidentals per note or per measure (scope from the source date and the encoding, or set by config/CLI; `@accid.ges` wins) and reports encoding gaps. |
| `layout.py` | **1 · Layout Basics.** Counts per line (one staff of a system), per system and per page, the content of the last measure before each break, and file-level medians. |
| `harmony.py` | **2 · Harmonic correlation.** Local key, beat-wise chord reduction, Roman numerals, intervals above the bass, and how these relate to `<sb>`/`<pb>`. |
| `compare.py` | **3 · "Urtext" correlation.** Compares a source with a reference score: event sequences per voice, sign counts, layout medians and break positions. |
| `groups.py` | **Group comparison.** Puts several sources of one work side by side (the three Vln 2 parts; the three scores) and visualises the results that differ most. |
| `evaluation.py` | **Evaluation report.** Re-checks the results against the MEI, renders the scores with the harmonic analysis under each system (Verovio), and writes a step-by-step review report. |
| `diagnostics.py` | **Feedback.** Collects warnings and notes of every step (missing header data, accidental scope and carried accidentals, unanalysable breaks, low-confidence harmony, extreme outliers), prints them and writes `diagnostics.csv`. |
| `plots.py` | Shared figure style (validated colour palette) and PNG + SVG export. |
| `config.py` | Folders, comparison pairs, companion scores, break-bearing staves and accidental scopes. **Edit this file to register new sources.** |
| `cli.py` | Command-line entry point: `layout`, `harmony`, `compare`, `all`, `evaluate`. |

### Libraries

| Library | Used for |
|---|---|
| [lxml](https://lxml.de) | Parsing MEI. music21's MEI importer is not used because it drops `<sb>`/`<pb>` and cannot read white mensural durations. |
| [music21](https://web.mit.edu/music21/) | Chord labels and Roman numerals (`roman.romanNumeralFromChord`). |
| [NumPy](https://numpy.org) | Key-profile correlation. |
| [pandas](https://pandas.pydata.org) | Tables and CSV output. |
| [SciPy](https://scipy.org) | Fisher's exact test (break vs. non-break barlines). |
| [Matplotlib](https://matplotlib.org) | Figures (PNG + SVG). |
| [Verovio](https://www.verovio.org) | Engraving the annotated scores of the evaluation report (keeps the encoded `<sb>`/`<pb>`; also renders white mensural notation). |
| [resvg-py](https://pypi.org/project/resvg-py/), [Pillow](https://python-pillow.org) | Converting Verovio's SVG pages to compact PNG files (no system libraries needed). |

Python ≥ 3.10 is required; the package was developed with Python 3.13.

## Installation

```bash
git clone <repository-url> Layout-analyser
cd Layout-analyser
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
```

## Usage

```bash
# all three analyses for every MEI file in examples/MEI
layout-analyser all                # or: python -m layout_analyser all

# single analyses, optionally for selected files
layout-analyser layout  examples/MEI/Beethoven_op35_1922Forberg.mei
layout-analyser harmony examples/MEI/Corelli_op1_no2_1735_Walsh_Vln2.mei
layout-analyser compare            # pairs in config.COMPARE_PAIRS + groups in config.GROUPS

# page size in cm for files without <dimensions> in the header
layout-analyser layout --page-size 31x24                                  # all such files
layout-analyser layout --page-size Beethoven_op35_1922Forberg=31x24      # one file

# scope of written accidentals: per note or per measure (default: config.ACCIDENTAL_SCOPE,
# otherwise inferred; per-note results and undated files are asked for before the analysis)
layout-analyser harmony new.mei --accidentals new=measure                # one file
layout-analyser all --accidentals note                                    # all files
layout-analyser all --no-prompt     # never ask: the rule decides (per note only from 5 repetitions), reported as a warning

# ad-hoc comparison (compared file, then reference)
layout-analyser compare --pair A.mei B.mei

# evaluation report with annotated scores (run 'all' first)
layout-analyser evaluate
```

Further options: `--mei-dir` (input folder, default `examples/MEI`), `--out-dir` (output folder, default `examples/analyses`) and `--eval-dir` (report folder, default `examples/evaluation`). A complete run (`all`) over the seven examples takes about 20 s; `evaluate` takes about 2 min more (Verovio renders each score several times to find a page width without compression).

## Output

Results go to **`examples/analyses/<MEI file name>/`**; comparisons of a source with its reference go to the subfolder **`urtext_vs_<reference file name>/`**. Every figure is written as PNG (200 dpi) and SVG.

| Location | Content |
|---|---|
| `examples/analyses/<file>/layout_*` | 1 · Layout Basics: per line, system and page; content before breaks; medians |
| `examples/analyses/<file>/harmony_*` | 2 · Harmonic correlation: per beat, measure and barline; breaks vs. harmony |
| `examples/analyses/<file>/urtext_vs_<ref>/compare_*` | 3 · "Urtext" correlation with the reference |
| `examples/analyses/<file>/diagnostics.csv` | Warnings and notes (missing data, encoding gaps, extreme outliers); also printed while the command runs |
| `examples/analyses/layout_summary_comparison.csv`, `diagnostics_summary.csv` | All files side by side |
| `examples/analyses/comparisons/` | Group comparisons (the three Vln 2 parts; the three scores) |
| `examples/evaluation/index.html` | 4 · Evaluation report with annotated score renderings |

The per-file folders are git-ignored (regenerate them with `layout-analyser all`); the summary CSVs, `comparisons/` and `examples/evaluation/` are tracked.

**Every file and column, the definitions (line, system, durations in eighths, break context, accidentals, outliers, harmony, comparison) and the known limitations are documented in [docs/documentation.md](docs/documentation.md).** In brief: a *line* is one staff between two breaks, a *system* the staves printed together; durations are counted in eighth notes.

## Examples

`examples/MEI` contains:
- Beethoven, op. 35, Forberg 1922: piano, two staves per system, 22 pages, no page size in the header.
- Corelli, op. 1 no. 2, Violino II parts: Mutij 1681 (white mensural notation), Sherard c. 1700 (manuscript) and Walsh 1735.
- Three Corelli scores carrying the system and page breaks of the respective Violino II part. The Sherard score takes Violino I and Violoncello from Walsh.

Configured comparisons:
- Walsh part and Sherard part → Mutij part.
- Walsh score and Sherard score → Mutij score.

Accidental scopes (`config.ACCIDENTAL_SCOPE`): Mutij per note; Sherard, Walsh and Beethoven per measure.

## Troubleshooting

If `layout-analyser` reports `ModuleNotFoundError` after installation (on macOS, Python ≥ 3.13 may ignore a `.pth` file that has the "hidden" flag), run `pip install -e .` again, or use `python -m layout_analyser …` from the repository root.

## Licence

Creative Commons CC-BY-NC 4.0. On the use of AI, see [AI_USE.md](AI_USE.md).
