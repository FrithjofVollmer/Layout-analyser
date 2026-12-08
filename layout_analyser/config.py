"""Project defaults: folders, comparison pairs and companion scores.

Edit this file to register new sources. Names are MEI file stems
(file names without '.mei').
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEI_DIR = ROOT / "examples" / "MEI"
OUT_DIR = ROOT / "examples" / "analyses"
EVAL_DIR = ROOT / "examples" / "evaluation"

MUTIJ_PART = "Corelli_op1_no2_1681_Mutij_Vln2"
MUTIJ_SCORE = "Corelli_op1_no2_1681_Mutij_score_w-system-breaks-Vln2"
WALSH_PART = "Corelli_op1_no2_1735_Walsh_Vln2"
WALSH_SCORE = "Corelli_op1_no2_1735_Walsh_score_w-system-breaks-Vln2"
SHERARD_PART = "Corelli_op1_no2_1700_Sherard_Vln2"
SHERARD_SCORE = "Corelli_op1_no2_1700_Sherard_Vln2_w-score-1735Walsh_w-system-breaks-Vln2"

# "Urtext" correlation: compared file -> reference file
COMPARE_PAIRS = {
    WALSH_PART: MUTIJ_PART,
    SHERARD_PART: MUTIJ_PART,
    WALSH_SCORE: MUTIJ_SCORE,
    SHERARD_SCORE: MUTIJ_SCORE,
}

# Harmonic context for single-voice parts: part -> score of the same source
COMPANION_SCORES = {
    MUTIJ_PART: MUTIJ_SCORE,
    WALSH_PART: WALSH_SCORE,
    SHERARD_PART: SHERARD_SCORE,   # Vln 2 by Sherard; Vln 1 and Vc from Walsh
}

# Staff carrying the layout breaks (used to align break positions);
# the Corelli scores take their breaks from the Vln 2 part.
BREAK_STAFF = {MUTIJ_SCORE: "2", WALSH_SCORE: "2", SHERARD_SCORE: "2"}

# Group comparisons (examples/analyses/comparisons); reference first,
# then chronological. Only Vln 2 differs between the Walsh and Sherard
# scores (Vln 1 and Vc are Walsh's in both).
GROUPS = {
    "parts": [MUTIJ_PART, SHERARD_PART, WALSH_PART],
    "scores": [MUTIJ_SCORE, SHERARD_SCORE, WALSH_SCORE],
}

# Sign categories left out of group comparisons because their encoding is
# incomplete (bass figures: only m. 1 of the Mutij score is encoded so far).
GROUP_EXCLUDE_SIGNS = {"figures"}
