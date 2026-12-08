"""Command-line interface: layout | harmony | compare | all | evaluate.

Examples:
    python -m layout_analyser all
    python -m layout_analyser layout examples/MEI/Beethoven_op35_1922Forberg.mei --page-size 31x24
    python -m layout_analyser compare --pair A.mei B.mei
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


class Loader:
    """Loads MEI files once and applies page-size overrides."""

    def __init__(self, mei_dir: Path, sizes):
        self.mei_dir, self.cache = mei_dir, {}
        self.default_size, self.per_file = sizes

    def path(self, name_or_path: str) -> Path:
        p = Path(name_or_path)
        if p.suffix != ".mei":
            p = self.mei_dir / f"{name_or_path}.mei"
        return p

    def __call__(self, name_or_path: str) -> mei.MeiDocument:
        p = self.path(name_or_path).resolve()
        if p not in self.cache:
            doc = mei.load(p)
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
    ap.add_argument("--pair", nargs=2, action="append", metavar=("COMPARED", "REFERENCE"),
                    help="ad-hoc comparison pair (overrides config.COMPARE_PAIRS)")
    args = ap.parse_args(argv)

    load = Loader(args.mei_dir, parse_page_sizes(args.page_size))
    files = [load.path(f) for f in args.files] or sorted(args.mei_dir.glob("*.mei"))
    stems = [f.stem for f in files]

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
