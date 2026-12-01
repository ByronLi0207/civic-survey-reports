import json

import numpy as np
import pandas as pd
import pytest

from surveykit.disclosure import apply_complementary_suppression, redact_confidential_rows
from surveykit.statistics import Estimate


def cell(data, factors=(), levels=(), *, status="publishable"):
    selected = data["outcome"].notna()
    for factor, level in zip(factors, levels):
        selected &= data[factor].eq(level)
    n = int(selected.sum())
    return Estimate(
        table=" / ".join(factors) or "Overall",
        domain=" / ".join(levels) or "All respondents",
        n=n,
        n_missing=0,
        weighted_base=float(n),
        estimate=0.5 if n else None,
        standard_error=0.1 if n else None,
        margin_of_error=0.2 if n else None,
        lower=0.3 if n else None,
        upper=0.7 if n else None,
        effective_n=float(n),
        degrees_of_freedom=max(n - 1, 0),
        status=status,
        reasons=("Small cell",) if status == "unreliable" else (),
        table_id=json.dumps(factors, separators=(",", ":")),
        cell_id=json.dumps([factors, levels], separators=(",", ":")),
    )


def membership(data, row):
    chosen = data["outcome"].notna()
    factors, levels = json.loads(row.cell_id)
    for factor, level in zip(factors, levels):
        chosen &= data[factor].eq(level)
    return chosen.to_numpy(dtype=int)


def test_protects_withheld_numerator_through_linked_margins_and_crosstabs():
    data = pd.DataFrame({
        "age": ["Young", "Young", "Old", "Old"] * 2,
        "region": ["North", "South", "North", "South"] * 2,
        "outcome": [0, 1, 0, 1, 1, 0, 1, 0],
    })
    rows = [
        cell(data),
        *(cell(data, ("age",), (age,)) for age in ("Young", "Old")),
        *(cell(data, ("region",), (region,)) for region in ("North", "South")),
        *(
            cell(
                data,
                ("age", "region"),
                (age, region),
                status="unreliable" if (age, region) == ("Old", "South") else "publishable",
            )
            for age in ("Young", "Old")
            for region in ("North", "South")
        ),
    ]
    original_span = [membership(data, row) for row in rows if row.status == "publishable"]
    original_target = membership(data, rows[-1])
    assert np.linalg.matrix_rank([*original_span, original_target]) == np.linalg.matrix_rank(original_span)

    revised = apply_complementary_suppression(data, rows)

    assert [row.cell_id for row in revised] == [row.cell_id for row in rows]
    assert revised[0] == rows[0]
    assert any(row.status != old.status for old, row in zip(rows, revised))
    safe_span = [membership(data, row) for row in revised if row.status == "publishable"]
    rank = np.linalg.matrix_rank(safe_span)
    for row in revised:
        if row.status == "unreliable":
            assert np.linalg.matrix_rank([*safe_span, membership(data, row)]) > rank
    for old, row in zip(rows, revised):
        if old.status == "publishable" and row.status == "unreliable":
            assert row.reasons == ("Complementary suppression to prevent exact linear recovery",)
            assert row.estimate is row.standard_error is row.margin_of_error is row.lower is row.upper is None


def test_uses_valid_outcome_support_when_distinct_cells_have_identical_numerators():
    data = pd.DataFrame({
        "region": ["North", "North", "South"],
        "outcome": [0, 1, None],
    })
    rows = [cell(data), cell(data, ("region",), ("North",), status="unreliable")]

    revised = apply_complementary_suppression(data, rows)

    assert revised[0].status == "unreliable"
    assert revised[1].status == "unreliable"


def test_no_effect_without_a_positive_base_primary_suppression():
    data = pd.DataFrame({"region": ["North", "South"], "outcome": [0, 1]})
    rows = [cell(data), cell(data, ("region",), ("Absent",), status="unavailable")]

    assert apply_complementary_suppression(data, rows) == rows


def test_confidential_rows_cannot_distinguish_absent_and_suppressed_outcomes():
    data = pd.DataFrame({"region": ["North", "South"], "outcome": [0, None]})
    rows = [
        cell(data, ("region",), ("North",), status="unreliable"),
        cell(data, ("region",), ("South",), status="unavailable"),
    ]

    north, south = redact_confidential_rows(rows)

    fields = ("table", "n", "n_missing", "weighted_base", "effective_n", "degrees_of_freedom", "status", "reasons")
    assert {field: north[field] for field in fields} == {field: south[field] for field in fields}
    assert north["estimate"] is None
    assert rows[0].estimate == 0.5 and rows[0].reasons == ("Small cell",)


def test_reports_an_actionable_error_for_large_protected_releases():
    levels = [f"Region {index}" for index in range(257)]
    data = pd.DataFrame({"region": levels, "outcome": [0, 1] * 128 + [0]})
    rows = [
        cell(data, ("region",), (level,), status="unreliable" if index == 0 else "publishable")
        for index, level in enumerate(levels)
    ]

    with pytest.raises(ValueError, match="Use fewer reporting domains"):
        apply_complementary_suppression(data, rows)
