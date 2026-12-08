# AGENTS.md

Instructions for AI coding agents (Claude Code, Codex, etc.) working in this repository.

## Keep README.md and docs/documentation.md current: mandatory

`README.md` is the short entry point (purpose, components, installation, usage, output overview, examples). `docs/documentation.md` is the reference (every output file and column, feedback categories, definitions and methods, known limitations). Update them **in the same change** whenever you change any of the following:

| You change … | Update |
|---|---|
| a module in `layout_analyser/` (added, removed, renamed, new responsibility) | README → *Components* |
| a dependency in `pyproject.toml` | README → *Libraries* (with what it is used for) and, if needed, *Installation* |
| a CLI command, argument or default (`cli.py`, `config.py`) | README → *Usage* |
| an output file or folder | README → *Output* table, and docs/documentation.md → *Output files* |
| a CSV column or a figure | docs/documentation.md → the matching table under *Output files* |
| a diagnostics check, category or threshold (`diagnostics.py`, e.g. `OUTLIER_Z`) | docs/documentation.md → *Feedback* and, for thresholds, *Definitions and methods → Outliers* |
| a metric definition, threshold or method (e.g. `KEY_WINDOW`, `KEY_R_MIN`, `BREAK_TOLERANCE`, sign categories, duration rules, line/system, accidentals) | docs/documentation.md → *Definitions and methods* |
| example files, comparison pairs, companion scores or `BREAK_STAFF` | README → *Examples* |
| the evaluation report (`evaluation.py`: checks, renderings, files) | docs/documentation.md → *Output files → 4 · Evaluation report* |
| a fixed or newly found limitation | docs/documentation.md → *Known limitations* |

The *Review* paragraphs in `evaluation.py` are written against the results of a given run. If a change alters the numbers or findings they describe, update those paragraphs too.

Before you finish a task, check:
1. Run `python -m layout_analyser all` and then `python -m layout_analyser evaluate` (from the repository root, inside `.venv`). Both must complete without errors, and every row of the reading check in `examples/evaluation/index.html` must have status `ok`.
2. Every file name, column and option mentioned in README.md and docs/documentation.md exists, and every new one is documented (`ls examples/analyses/*/` and the CSV headers).
3. Numbers in both files (e.g. runtime, number of examples, counts of findings) are still correct.
4. Read the console warnings (`!`) and `examples/analyses/diagnostics_summary.csv`: new warnings need an explanation (in a *Review* paragraph or under *Known limitations*) or a fix.

If no documentation change is needed, say so explicitly in your summary.

## Project conventions

- **Language:** code, comments, CSV headers, figure labels, README.md and docs/documentation.md are written in concise, clear scientific English. Chat with the maintainer may be in German.
- **Comments:** brief but sufficient. Every module has a docstring stating its purpose; non-obvious rules (MEI semantics, musical conventions) get a one-line comment.
- **One CLI, shared reader:** all analyses use `mei.load()`. Do not parse MEI elsewhere, and do not use music21's MEI importer: it drops `<sb>`/`<pb>` and cannot read mensural durations.
- **Configuration** (folders, file pairs, companion scores, break-bearing staves) belongs in `config.py`, not in the analysis modules.
- **Output location:** `examples/analyses/<MEI stem>/`, with comparisons in `urtext_vs_<reference stem>/`. Every figure is written as PNG and SVG via `plots.save()`.
- **Figures:** use `plots.SERIES` in its fixed order (never cycle or invent colours), one y-scale per axis (no dual axes), and a legend for ≥ 2 series. Bars start at zero; use dot plots when a zoomed axis is needed.
- **Uncertainty and feedback:** flag it in the data (confidence columns, `outliers` columns, `harmony_gaps.csv`) and report it via `diagnostics.finding()` (missing data, encoding gaps, extreme values); never drop data silently. Do not add bass figures that are not encoded in the source.
- **Results** are generated: do not edit CSVs, figures or the report by hand. Re-run the CLI instead. The per-file folders in `examples/analyses/` are git-ignored; `layout_summary_comparison.csv`, `diagnostics_summary.csv`, `comparisons/` and `examples/evaluation/` are tracked.
- **Never modify the MEI sources** in `examples/MEI`. Annotations for renderings are made on in-memory copies.
- **Do not commit** `.venv/`, caches or large temporary files.
- **AI use:** commits produced with an AI agent carry a `Co-Authored-By` trailer (see `AI_USE.md`).
