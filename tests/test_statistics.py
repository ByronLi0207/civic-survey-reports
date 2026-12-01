from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from surveykit.statistics import ReliabilityRules, estimate_crosstabs, rake

FIXTURES = Path(__file__).parent / "fixtures"
MARGINS = {
    "age_group": {"Older": 110, "Young": 190},
    "sex": {"Female": 165, "Male": 135},
}


@pytest.fixture
def sample():
    return pd.read_csv(FIXTURES / "r-survey-input.csv")


def test_raking_matches_independent_r_weights_and_both_controls(sample):
    expected = pd.read_csv(FIXTURES / "r-survey-weights.csv")
    result = rake(sample, MARGINS)

    np.testing.assert_allclose(result.data["weight"], expected["weight"], rtol=1e-8)
    assert result.max_relative_error <= 1e-9
    assert 0 < result.iterations < 1000
    assert [(row.factor, row.level) for row in result.balance] == [
        ("age_group", "Older"), ("age_group", "Young"), ("sex", "Female"),
        ("sex", "Male"),
    ]
    for row in result.balance:
        assert row.after == pytest.approx(row.target, rel=1e-9)
    assert "weight" not in sample


@pytest.mark.parametrize("stage", ["base", "raked", "singleton-average"])
def test_point_estimates_and_taylor_variance_match_r_survey(sample, stage):
    targets = MARGINS if stage == "raked" else None
    data = rake(sample, targets).data if targets else sample
    policy = "fail"
    if stage == "singleton-average":
        data = data.loc[~((data.stratum == "S1") & (data.psu == 2))]
        policy = "average"
    estimates = {
        (row.table, row.domain): row
        for row in estimate_crosstabs(data, margins=targets, lonely_psu=policy)
    }
    expected = pd.read_csv(FIXTURES / "r-survey-estimates.csv")
    expected = expected.loc[expected.stage == stage]
    assert len(estimates) == len(expected)
    for wanted in expected.itertuples():
        actual = estimates[wanted.table, wanted.domain]
        assert actual.n == wanted.n
        assert actual.n_missing == wanted.n_missing
        assert actual.degrees_of_freedom == wanted.degrees_of_freedom
        assert actual.weighted_base == pytest.approx(wanted.weighted_base, rel=1e-8)
        assert actual.estimate == pytest.approx(wanted.estimate, abs=1e-8)
        assert actual.standard_error == pytest.approx(wanted.standard_error, abs=1e-8)
        if pd.notna(wanted.margin_of_error):
            assert actual.margin_of_error == pytest.approx(wanted.margin_of_error, abs=1e-8)


def test_crossed_table_marks_empty_and_boundary_cells(sample):
    sample = sample.loc[~((sample.age_group == "Older") & (sample.sex == "Male"))].copy()
    sample.loc[(sample.age_group == "Young") & (sample.sex == "Female"), "outcome"] = 1
    rows = {
        row.domain: row for row in estimate_crosstabs(sample, domains=[("age_group", "sex")])
        if row.table == "Age group x Sex"
    }
    assert rows["Older / Male"].status == "unavailable"
    assert rows["Older / Male"].n == 0
    assert rows["Older / Male"].estimate is None
    assert rows["Young / Female"].status == "unreliable"
    assert rows["Young / Female"].estimate == 1.0
    assert rows["Young / Female"].margin_of_error is None
    assert rows["Young / Female"].lower is None


def test_small_cells_are_flagged_with_configurable_rules(sample):
    default, *_ = estimate_crosstabs(sample)
    liberal, *_ = estimate_crosstabs(
        sample, rules=ReliabilityRules(
            min_n=1, min_effective_n=1.0, min_degrees_of_freedom=1, max_ci_width=1.0,
        ),
    )
    assert default.status == "unreliable"
    assert any("sample size" in reason for reason in default.reasons)
    assert liberal.status == "publishable"
    assert liberal.reasons == ()


def test_raking_rejects_unsupported_levels(sample):
    sample = sample.loc[sample.sex == "Female"]
    with pytest.raises(ValueError, match="Male"):
        rake(sample, MARGINS)


def test_raking_rejects_inconsistent_totals(sample):
    with pytest.raises(ValueError, match="same population"):
        rake(sample, {"age_group": MARGINS["age_group"], "sex": {"Female": 20, "Male": 60}})


def test_raking_nonconvergence_reports_remaining_error(sample):
    with pytest.raises(ValueError, match="did not converge"):
        rake(sample, MARGINS, tolerance=1e-12, max_iterations=1)


def test_unknown_outcome_codes_fail_instead_of_becoming_missing(sample):
    sample.loc[0, "outcome"] = 7
    with pytest.raises(ValueError, match="0, 1"):
        estimate_crosstabs(sample)


def test_singleton_design_stratum_has_a_clear_diagnostic(sample):
    sample = sample.loc[~((sample.stratum == "S1") & (sample.psu == 2))]
    with pytest.raises(ValueError, match="one PSU.*S1"):
        estimate_crosstabs(sample)


def test_overall_label_applies_to_all_eligible_ages(sample):
    result, = estimate_crosstabs(sample, domains=())
    assert result.table == "Overall"
    assert result.domain == "All respondents"
