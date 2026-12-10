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


@pytest.mark.parametrize("stage", ["base", "raked", "singleton-average", "raked-singleton-average"])
def test_point_estimates_and_taylor_variance_match_r_survey(sample, stage):
    targets = MARGINS if stage.startswith("raked") else None
    policy = "average" if stage.endswith("singleton-average") else "fail"
    if policy == "average":
        sample = sample.loc[~((sample.stratum == "S1") & (sample.psu == 2))]
    data = rake(sample, targets).data if targets else sample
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


@pytest.mark.parametrize("weight", [100.7, 1.0, 1e-6])
def test_equal_weights_at_the_effective_n_cutoff_publish(weight):
    frame = pd.DataFrame({
        "stratum": ["S"] * 30,
        "psu": range(30),
        "base_weight": [weight] * 30,
        "outcome": [1] * 3 + [0] * 27,
    })
    row, = estimate_crosstabs(frame, domains=[])
    assert row.effective_n == 30
    assert row.status == "publishable"

    frame.loc[0, "base_weight"] *= 1.05
    unequal, = estimate_crosstabs(frame, domains=[])
    assert unequal.effective_n < 30
    assert any("Kish effective sample size below 30" in reason for reason in unequal.reasons)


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


@pytest.mark.parametrize("lonely_psu", ["fail", "average"])
def test_design_without_a_multi_psu_stratum_explains_the_minimum(lonely_psu):
    frame = pd.DataFrame({
        "stratum": ["Pilot"], "psu": ["Block A"], "base_weight": [35.0], "outcome": [0],
    })
    with pytest.raises(ValueError, match="two or more sampled PSUs.*stratum and psu"):
        estimate_crosstabs(frame, domains=[], lonely_psu=lonely_psu)


def test_reliability_rejects_a_threshold_outside_the_numeric_range():
    with pytest.raises(ValueError, match="min_effective_n must be a finite positive number"):
        ReliabilityRules(min_effective_n=10**400)


@pytest.mark.filterwarnings("error:overflow encountered in reduce:RuntimeWarning")
@pytest.mark.parametrize(("overflow_column", "units"), [("base_weight", "weight"), ("target", "population")])
def test_raking_reports_an_overflowing_total_without_a_runtime_warning(overflow_column, units):
    frame = pd.DataFrame({"base_weight": [35.0, 65.0], "service_area": ["North", "South"]})
    targets = {"service_area": {"North": 35.0, "South": 65.0}}
    if overflow_column == "base_weight":
        frame["base_weight"] = [1e308, 1e308]
    else:
        targets["service_area"] = {"North": 1e308, "South": 1e308}
    with pytest.raises(ValueError, match=rf"{overflow_column}.*total.*{units} units"):
        rake(frame, targets)


def test_raking_names_the_control_with_an_unrepresentable_adjustment():
    frame = pd.DataFrame({"base_weight": [5e-324, 5e-324], "service_area": ["North", "North"]})
    with pytest.raises(ValueError, match="service_area.*numeric range.*base_weight.*target"):
        rake(frame, {"service_area": {"North": 100.0}})


def test_overall_label_applies_to_all_eligible_ages(sample):
    result, = estimate_crosstabs(sample, domains=())
    assert result.table == "Overall"
    assert result.domain == "All respondents"
    assert result.table_id == "[]"
    assert result.cell_id == "[[],[]]"


def test_stable_table_ids_keep_colliding_names_separate(sample):
    sample["overall"] = sample["sex"]
    sample["a_b"] = sample["age_group"]
    sample["a b"] = sample["age_group"]
    rows = estimate_crosstabs(sample, domains=["overall", "a_b", "a b"])

    assert {row.table_id for row in rows} == {"[]", '["overall"]', '["a_b"]', '["a b"]'}
    assert len({row.table for row in rows}) == 4
    assert len({row.cell_id for row in rows}) == len(rows)
    assert next(row for row in rows if row.domain == "Female").cell_id == '[["overall"],["Female"]]'


def test_cross_labels_that_contain_the_separator_remain_distinct(sample):
    sample["first"] = sample["age_group"].map({"Older": "A", "Young": "A / B"})
    sample["second"] = sample["sex"].map({"Male": "B / C", "Female": "C"})
    rows = estimate_crosstabs(sample, domains=[("first", "second")])

    assert len(rows) == len({row.domain for row in rows}) == 5
    assert len(rows) == len({row.cell_id for row in rows})


def test_large_custom_cross_is_rejected_before_calculating_cells(sample):
    sample["detail_a"] = [f"A{i}" for i in range(len(sample))]
    sample["detail_b"] = [f"B{i}" for i in range(len(sample))]
    with pytest.raises(ValueError, match="cells.*reduce|cells.*fewer"):
        estimate_crosstabs(sample, domains=[("detail_a", "detail_b")])


def test_high_dimensional_calibration_is_rejected_before_svd(sample):
    controls = {}
    sample["weight"] = sample["base_weight"]
    for index in range(13):
        name = f"control_{index}"
        sample[name] = [f"L{i}" for i in range(len(sample))]
        controls[name] = {label: 10 for label in sample[name]}
    with pytest.raises(ValueError, match="calibration.*columns.*fewer"):
        estimate_crosstabs(sample, domains=[], margins=controls)
