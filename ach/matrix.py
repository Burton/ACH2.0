"""Builds the rows and columns that the matrix templates render."""

from dataclasses import dataclass, field

from . import scoring
from .models import Credibility, Evidence, Hypothesis, Rating

PERSONAL = "personal"
USER = "user"
GROUP = "group"
COMPARE = "compare"

HYPOTHESIS_SORTS = [
    ("added", "Order added"),
    ("most_likely", "Most likely first"),
    ("least_likely", "Least likely first"),
    ("alpha", "Alphabetically"),
]

EVIDENCE_SORTS = [
    ("number", "Order added"),
    ("diag", "Diagnosticity"),
    ("type", "Type"),
    ("date_of_source", "Date/time"),
    ("code", "Code"),
    ("flag", "Flag"),
    ("name", "Name"),
    ("weight", "Credibility weight"),
]

OPTIONAL_COLUMNS = [
    ("number", "No."),
    ("type", "Type"),
    ("date_of_source", "Date/time"),
    ("code", "Code"),
    ("flag", "Flag"),
    ("weight", "Cred. weight"),
    ("diag", "Diagnosticity"),
]
DEFAULT_COLUMNS = {"number", "type"}

RATING_LABELS = dict(Rating.VALUE_CHOICES)
WEIGHT_LABELS = {1.0: "Medium", 2.0: "High", 0.5: "Low"}


@dataclass
class Cell:
    hypothesis: Hypothesis
    value: str = ""  # this analyst's rating, for personal and user matrices
    group: scoring.GroupCell | None = None  # for group and compare matrices
    by_user: list = field(default_factory=list)  # [(username, rating label)] for tooltips


@dataclass
class Row:
    evidence: Evidence
    diag: float
    weight: float | None
    cells: list

    @property
    def weight_label(self):
        return WEIGHT_LABELS.get(self.weight, "") if self.weight is not None else ""


@dataclass
class Matrix:
    kind: str
    users: list
    hypotheses: list
    scores: dict
    rows: list
    columns: set
    hypothesis_sort: str
    evidence_sort: list

    @property
    def scored_hypotheses(self):
        return [(h, self.scores[h.pk]) for h in self.hypotheses]


def parse_options(params):
    """Read sort and column choices from a GET query dict, ignoring anything unexpected."""
    valid_h = {k for k, _ in HYPOTHESIS_SORTS}
    valid_e = {k for k, _ in EVIDENCE_SORTS}
    hsort = params.get("hsort") if params.get("hsort") in valid_h else "added"

    esort = []
    for i in (1, 2):
        key = params.get(f"esort{i}")
        if key in valid_e:
            esort.append((key, params.get(f"edir{i}") == "desc"))
    if not esort:
        esort = [("number", False)]

    if "cols" in params:
        valid_c = {k for k, _ in OPTIONAL_COLUMNS}
        columns = {c for c in params.getlist("cols") if c in valid_c}
    else:
        columns = set(DEFAULT_COLUMNS)
    return hsort, esort, columns


def build(project, kind, users, hsort="added", esort=None, columns=None):
    """Assemble a matrix for `users`: one analyst for PERSONAL/USER, several for GROUP/COMPARE."""
    esort = esort or [("number", False)]
    columns = DEFAULT_COLUMNS if columns is None else columns
    user_ids = [u.pk for u in users]
    names = {u.pk: u.username for u in users}

    hypotheses = list(project.hypotheses.all())
    evidence = list(project.evidence.all())
    h_ids = [h.pk for h in hypotheses]
    e_ids = [e.pk for e in evidence]

    ratings = {
        (u, e, h): v
        for u, e, h, v in Rating.objects.filter(evidence__project=project, user_id__in=user_ids).values_list(
            "user_id", "evidence_id", "hypothesis_id", "value"
        )
    }
    weights = {
        (u, e): float(w)
        for u, e, w in Credibility.objects.filter(evidence__project=project, user_id__in=user_ids).values_list(
            "user_id", "evidence_id", "weight"
        )
    }

    scores = scoring.hypothesis_scores(ratings, weights, user_ids, e_ids, h_ids)

    if hsort == "alpha":
        hypotheses.sort(key=lambda h: h.label.lower())
    elif hsort == "most_likely":
        hypotheses.sort(key=lambda h: scores[h.pk])
    elif hsort == "least_likely":
        hypotheses.sort(key=lambda h: -scores[h.pk])
    h_ids = [h.pk for h in hypotheses]

    single = len(user_ids) == 1
    rows = []
    for e in evidence:
        cells = []
        for h in hypotheses:
            if single:
                cells.append(Cell(hypothesis=h, value=ratings.get((user_ids[0], e.pk, h.pk), "")))
            else:
                values = [ratings.get((u, e.pk, h.pk), "") for u in user_ids]
                cells.append(
                    Cell(
                        hypothesis=h,
                        group=scoring.group_cell(values),
                        by_user=[(names[u], RATING_LABELS.get(v, "not rated")) for u, v in zip(user_ids, values)],
                    )
                )
        rows.append(
            Row(
                evidence=e,
                diag=scoring.diagnosticity(ratings, weights, user_ids, e.pk, h_ids),
                weight=scoring.weight(weights, user_ids[0], e.pk) if single else None,
                cells=cells,
            )
        )

    # Stable sorts applied last-key-first give a primary sort with a secondary tie-breaker.
    for key, descending in reversed(esort):
        rows.sort(key=_row_sort_key(key), reverse=descending)

    return Matrix(
        kind=kind,
        users=list(users),
        hypotheses=hypotheses,
        scores=scores,
        rows=rows,
        columns=set(columns),
        hypothesis_sort=hsort,
        evidence_sort=esort,
    )


def _row_sort_key(key):
    if key == "diag":
        # Most diagnostic first when ascending, matching the old "sort by diagnosticity".
        return lambda r: -r.diag
    if key == "weight":
        return lambda r: -(r.weight or 0)
    if key == "flag":
        return lambda r: not r.evidence.flag
    if key == "date_of_source":
        # Undated items go last.
        return lambda r: (r.evidence.date_of_source is None, r.evidence.date_of_source or 0)
    if key == "number":
        return lambda r: r.evidence.number
    return lambda r: (getattr(r.evidence, key) or "").lower()
