"""Shared matplotlib styling and export (PNG + SVG duplicates)."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless rendering
import matplotlib.pyplot as plt  # noqa: E402

# Validated categorical palette (fixed order, never cycled) and text inks.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
NEUTRAL = "#9c9c9c"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.edgecolor": GRID,
    "axes.labelcolor": TEXT_2,
    "axes.titlesize": 10,
    "axes.titlecolor": TEXT,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "axes.axisbelow": True,
    "grid.color": GRID,
    "grid.linewidth": 0.6,
    "xtick.color": TEXT_2,
    "ytick.color": TEXT_2,
    "legend.frameon": False,
    "legend.fontsize": 8,
    "svg.fonttype": "none",       # keep text editable in SVG
})


def save(fig, folder: Path, stem: str) -> list[Path]:
    """Write a figure as PNG and SVG and close it."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for ext in ("png", "svg"):
        p = folder / f"{stem}.{ext}"
        fig.savefig(p, dpi=200, bbox_inches="tight", facecolor="white")
        out.append(p)
    plt.close(fig)
    return out


def caption(fig, text: str):
    """Small source/method note under a figure."""
    fig.text(0.0, -0.02, text, ha="left", va="top", fontsize=7, color=TEXT_2, wrap=True)
