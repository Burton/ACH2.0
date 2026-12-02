"""ACH arithmetic, kept free of Django so it is easy to read and test.

The ratings for a project are passed around as a dict keyed by
(user_id, evidence_id, hypothesis_id) -> rating code ("CC", "C", "N", "NA", "I", "II"),
and credibility weights as (user_id, evidence_id) -> float (missing means 1.0).
"""

from dataclasses import dataclass
from statistics import fmean, pstdev

# Inconsistency Score: only evidence that argues *against* a hypothesis counts.
INCONSISTENCY = {"II": 2, "I": 1, "N": 0, "NA": 0, "C": 0, "CC": 0}

# Used only to measure agreement between analysts in the group matrix.
AGREEMENT_POSITION = {"II": -2, "I": -1.5, "N": 0, "NA": 0, "C": 1.5, "CC": 2}

# Standard-deviation cut-offs for the group matrix, carried over from version 1.
CONSENSUS = "consensus"
MILD = "mild"
LARGE = "large"
EXTREME = "extreme"
DISAGREEMENT_LABELS = {
    CONSENSUS: "Consensus",
    MILD: "Mild dispute",
    LARGE: "Large dispute",
    EXTREME: "Extreme dispute",
}


def weight(weights, user_id, evidence_id):
    return weights.get((user_id, evidence_id), 1.0)


def hypothesis_scores(ratings, weights, user_ids, evidence_ids, hypothesis_ids):
    """Weighted Inconsistency Score for each hypothesis, summed across the given analysts.

    Lower is more likely. Credibility weight scales each analyst's inconsistent ratings
    (High 2, Medium 1, Low 0.5).
    """
    scores = {h: 0.0 for h in hypothesis_ids}
    for u in user_ids:
        for e in evidence_ids:
            w = weight(weights, u, e)
            for h in hypothesis_ids:
                value = ratings.get((u, e, h))
                if value:
                    scores[h] += INCONSISTENCY[value] * w
    return scores


def diagnosticity(ratings, weights, user_ids, evidence_id, hypothesis_ids):
    """How much one item of evidence helps tell the hypotheses apart.

    For each analyst, the spread between the hypothesis this evidence counts most
    against and the one it counts least against, then summed across analysts.
    Evidence rated the same way against every hypothesis scores 0, however
    inconsistent it is, because it cannot discriminate between them.
    """
    total = 0.0
    for u in user_ids:
        points = [INCONSISTENCY[v] for h in hypothesis_ids if (v := ratings.get((u, evidence_id, h)))]
        if len(points) >= 2:
            total += (max(points) - min(points)) * weight(weights, u, evidence_id)
    return total


@dataclass
class GroupCell:
    level: str | None  # CONSENSUS, MILD, LARGE, EXTREME, or None when nobody has rated it
    consensus_value: str | None  # "C", "I" or "N" when the group agrees, else None
    count: int

    @property
    def label(self):
        return DISAGREEMENT_LABELS.get(self.level, "")


def group_cell(values):
    """Summarize the analysts' ratings of one evidence/hypothesis pair.

    Uses the population standard deviation of each rating's position on a
    -2..+2 scale, with the version 1 cut-offs.
    """
    positions = [AGREEMENT_POSITION[v] for v in values if v]
    if not positions:
        return GroupCell(level=None, consensus_value=None, count=0)

    spread = pstdev(positions) if len(positions) > 1 else 0.0
    if spread <= 0.25:
        level = CONSENSUS
    elif spread <= 1.0:
        level = MILD
    elif spread <= 1.74:
        level = LARGE
    else:
        level = EXTREME

    consensus_value = None
    if level == CONSENSUS:
        mean = fmean(positions)
        if mean <= -1.5:
            consensus_value = "I"
        elif mean >= 1.5:
            consensus_value = "C"
        else:
            consensus_value = "N"
    return GroupCell(level=level, consensus_value=consensus_value, count=len(positions))
