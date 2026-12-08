"""Command-line interface: layout | harmony | compare | all | evaluate.

Examples:
    python -m layout_analyser all
    python -m layout_analyser layout examples/MEI/Beethoven_op35_1922Forberg.mei --page-size 31x24
    python -m layout_analyser compare --pair A.mei B.mei
    python -m layout_analyser harmony new.mei --accidentals new=note
    python -m layout_analyser evaluate      # report in examples/evaluation (after 'all')
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

from . import compare, config, diagnostics, evaluation, groups, harmony, layout, mei


def parse_page_sizes(values: list[str]) -> tuple[tuple | None, dict[str, tuple]]:
    """'HxW' applies to files without header size; 'STEM=HxW' to one file."""
    default, per_file = None, {}
    for v in values or []:
        stem, _, size = v.rpartition("=")
        m = re.fullmatch(r"\s*([\d.]+)\s*[x×]\s*([\d.]+)\s*", size)
        if not m:
            sys.exit(f"--page-size: cannot parse '{v}' (use HxW in cm, e.g. 31x24)")
        dims = (float(m.group(1)), float(m.group(2)))
        if stem:
            per_file[stem] = dims
        else:
            default = dims
    return default, per_file


def parse_scopes(values: list[str]) -> tuple[str | None, dict[str, str]]:
    """'note|measure' applies to every file; 'STEM=note|measure' to one file."""
    default, per_file = None, {}
    for v in values or []:
        stem, _, scope = v.rpartition("=")
        if scope not in mei.SCOPES:
            sys.exit(f"--accidentals: cannot parse '{v}' (use note, measure or STEM=note|measure)")
        if stem:
            per_file[stem] = scope
        else:
            default = scope
    return default, per_file


def ask_scope(name: str, d: mei.AccidentalScope) -> str:
    """Ask for (or to confirm) the accidental scope of a file before the analysis."""
    if d.reason == "threshold":
        found = (f"{name}: {d.basis}. This suggests that written accidentals apply to their own note only "
                 "(per note); please confirm.")
    else:
        found = f"{name}: {d.basis}; the source date is needed to choose the scope."
    why = (f"Why it matters: after a written accidental, a later note of the same step and octave in the measure "
           f"without its own accidental is read from the key signature (note) or with that accidental (measure). "
           f"In this file {d.affected} note(s) are affected, and with them the chord labels, the local key and the "
           f"comparison of the musical text. Repeated accidentals can also be courtesy accidentals of a "
           f"measure-scope source. @accid.ges always takes precedence.")
    hint = f"Set it with --accidentals {name}=note|measure or in config.ACCIDENTAL_SCOPE."
    print(f"\nAccidental scope needs your decision.\n{found}\n{why}\n"
          "  note    = a written accidental applies to its own note only\n"
          "  measure = it also applies to later notes of the same staff, step and octave up to the barline\n"
          f"{hint}")
    while True:
        a = input(f"Scope for {name} [note/measure] (Enter = {d.inferred}): ").strip().lower() or d.inferred
        if a in mei.SCOPES:
            return a


class Loader:
    """Loads MEI files once and applies page-size and accidental-scope settings."""

    def __init__(self, mei_dir: Path, sizes, scopes=(None, {}), prompt: bool = True):
        self.mei_dir, self.cache = mei_dir, {}
        self.prompt = prompt          # False: the rule decides doubtful scopes (reported as warnings)
        self.default_size, self.per_file = sizes
        self.default_scope, self.scopes = scopes

    def scope(self, name: str) -> tuple[str | None, str]:
        """Scope fixed by CLI or config (precedence in that order), with its basis."""
        if name in self.scopes:
            return self.scopes[name], "CLI --accidentals (file)"
        if self.default_scope:
            return self.default_scope, "CLI --accidentals"
        if name in config.ACCIDENTAL_SCOPE:
            return config.ACCIDENTAL_SCOPE[name], "config.ACCIDENTAL_SCOPE"
        return None, ""

    def path(self, name_or_path: str) -> Path:
        p = Path(name_or_path)
        if p.suffix != ".mei":
            p = self.mei_dir / f"{name_or_path}.mei"
        return p

    def __call__(self, name_or_path: str) -> mei.MeiDocument:
        p = self.path(name_or_path).resolve()
        if p not in self.cache:
            doc = mei.load(p, *self.scope(p.stem), ask=ask_scope, unattended=not self.prompt)
            if doc.name in self.per_file:
                doc.dims_cm, doc.dims_note = self.per_file[doc.name], "CLI --page-size (file)"
            elif doc.dims_cm is None and self.default_size:
                doc.dims_cm = self.default_size
                doc.dims_note = f"CLI --page-size (header: {doc.dims_note})"
            self.cache[p] = doc
        return self.cache[p]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="layout_analyser", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["layout", "harmony", "compare", "all", "evaluate"])
    ap.add_argument("files", nargs="*", help="MEI files (default: all in --mei-dir)")
    ap.add_argument("--mei-dir", type=Path, default=config.MEI_DIR)
    ap.add_argument("--out-dir", type=Path, default=config.OUT_DIR)
    ap.add_argument("--eval-dir", type=Path, default=config.EVAL_DIR)
    ap.add_argument("--page-size", action="append", metavar="[STEM=]HxW",
                    help="page size in cm for files without header dimensions; repeatable")
    ap.add_argument("--accidentals", action="append", metavar="[STEM=]note|measure",
                    help="scope of written accidentals (overrides config.ACCIDENTAL_SCOPE); repeatable")
    ap.add_argument("--no-prompt", action="store_true",
                    help="never ask for the accidental scope; the rule decides (note scope only from "
                         f"{mei.MIN_REPEATS_UNCONFIRMED} repeated accidentals) and the result is a warning. "
                         "Implied when the run is not interactive.")
    ap.add_argument("--pair", nargs=2, action="append", metavar=("COMPARED", "REFERENCE"),
                    help="ad-hoc comparison pair (overrides config.COMPARE_PAIRS)")
    args = ap.parse_args(argv)

    load = Loader(args.mei_dir, parse_page_sizes(args.page_size), parse_scopes(args.accidentals),
                  prompt=sys.stdin.isatty() and not args.no_prompt)
    files = [load.path(f) for f in args.files] or sorted(args.mei_dir.glob("*.mei"))
    stems = [f.stem for f in files]

    # read every file first, so that doubtful accidental scopes are asked before any analysis
    needed = [str(f) for f in files]
    needed += [config.COMPANION_SCORES[s] for s in stems if s in config.COMPANION_SCORES]
    needed += [x for p in args.pair or [] for x in p]
    needed += [x for c, r in config.COMPARE_PAIRS.items() if c in stems for x in (c, r)]
    for name in needed:
        if load.path(name).exists():
            load(name)

    if args.command in ("layout", "all"):
        for f in files:
            doc = load(str(f))
            layout.run(doc, args.out_dir / doc.name)
            print(f"layout   {doc.name}")
        print(f"layout   {layout.write_comparison(args.out_dir).name}")

    if args.command in ("harmony", "all"):
        for f in files:
            doc = load(str(f))
            ctx_name = config.COMPANION_SCORES.get(doc.name) if len(doc.staves) < 2 else None
            ctx = load(ctx_name) if ctx_name and load.path(ctx_name).exists() else None
            harmony.run(doc, args.out_dir / doc.name, context=ctx)
            print(f"harmony  {doc.name}" + (f"  (context: {ctx.name})" if ctx else ""))

    if args.command in ("compare", "all"):
        pairs = [tuple(p) for p in args.pair] if args.pair else \
            [(c, r) for c, r in config.COMPARE_PAIRS.items() if c in stems]
        for c, r in pairs:
            cdoc, rdoc = load(c), load(r)
            compare.run(cdoc, rdoc, args.out_dir / cdoc.name / f"urtext_vs_{rdoc.name}")
            print(f"compare  {cdoc.name}  vs  {rdoc.name}")
        if not args.pair:
            print(f"compare  {groups.run(args.out_dir)}  (group comparisons)")

    if args.command != "evaluate":
        path = diagnostics.write_summary(args.out_dir)
        d = pd.read_csv(path, dtype=str, keep_default_na=False)
        n_w = int((d["level"] == "warning").sum()) if not d.empty else 0
        print(f"diagnostics  {n_w} warnings, {len(d) - n_w} notes -> {path.name}")

    if args.command == "evaluate":
        path = evaluation.run(load, stems, args.out_dir, args.eval_dir)
        print(f"report   {path}")


if __name__ == "__main__":
    main()
