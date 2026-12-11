"""Raking, stratified cluster variance, and publication checks for proportions."""

import json
from collections import Counter
from dataclasses import dataclass
from itertools import product
from math import isclose, isfinite, prod, sqrt
from numbers import Integral, Real
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
from scipy.stats import t

Margins = Mapping[str, Mapping[str, float]]
Domain = str | tuple[str, ...]
ApprovedLevels = Mapping[str, Sequence[str]]
OVERALL_TABLE_ID = "[]"
OVERALL_CELL_ID = "[[],[]]"
MAX_REPORT_CELLS = 500
MAX_RECORD_CELL_PAIRS = 100_000_000
MAX_CALIBRATION_COLUMNS = 256
MAX_CALIBRATION_ELEMENTS = 10_000_000


class WeightRangeError(ValueError):
    """The total or reported weights exceed the supported numeric range."""


def table_identity(factors: Sequence[str]) -> str:
    """Serialize a table's ordered raw factor names."""
    return json.dumps(list(factors), ensure_ascii=False, separators=(",", ":"))


def cell_identity(factors: Sequence[str], levels: Sequence[str]) -> str:
    """Serialize a cell's raw factors and levels without delimiter collisions."""
    return json.dumps([list(factors), list(levels)], ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class BalanceRow:
    factor: str
    level: str
    target: float
    before: float
    after: float
    relative_error: float


@dataclass(frozen=True)
class RakingResult:
    data: pd.DataFrame
    balance: tuple[BalanceRow, ...]
    iterations: int
    max_relative_error: float


@dataclass(frozen=True)
class ReliabilityRules:
    """Editorial thresholds for publishing a cell."""

    min_n: int = 30
    min_effective_n: float = 30.0
    min_degrees_of_freedom: int = 8
    max_ci_width: float = 0.30

    def __post_init__(self):
        _check_positive_integer(self.min_n, "min_n")
        _check_positive_integer(self.min_degrees_of_freedom, "min_degrees_of_freedom")
        if not _positive_number(self.min_effective_n):
            raise ValueError("min_effective_n must be a finite positive number.")
        if not _positive_number(self.max_ci_width) or self.max_ci_width > 1:
            raise ValueError("max_ci_width must be a proportion greater than 0 and at most 1.")


@dataclass(frozen=True)
class Estimate:
    table: str
    domain: str
    n: int
    n_missing: int
    weighted_base: float
    estimate: float | None
    standard_error: float | None
    margin_of_error: float | None
    lower: float | None
    upper: float | None
    effective_n: float
    degrees_of_freedom: int
    status: str
    reasons: tuple[str, ...]
    table_id: str
    cell_id: str


def _positive_number(value):
    try:
        return (
            isinstance(value, Real) and not isinstance(value, (bool, np.bool_))
            and isfinite(value) and value > 0
        )
    except OverflowError:
        return False


def _check_positive_integer(value, name):
    if not isinstance(value, Integral) or not _positive_number(value):
        raise ValueError(f"{name} must be a positive integer.")


def _check_columns(data, columns):
    if data.empty:
        raise ValueError("The analysis data have no records.")
    if not data.columns.is_unique:
        raise ValueError("The analysis data contain duplicate column names.")
    missing = set(columns).difference(data.columns)
    if missing:
        raise ValueError("Missing required columns: " + ", ".join(sorted(missing)))


def _labels(values, name):
    if values.isna().any():
        raise ValueError(f"{name} contains missing labels. Use an explicit category or fix the input.")
    labels = values.astype(str)
    if labels.str.strip().eq("").any():
        raise ValueError(f"{name} contains blank labels.")
    return labels


def validate_approved_levels(data: pd.DataFrame, approved_levels: ApprovedLevels) -> None:
    """Reject unapproved reporting labels without exposing respondent values."""
    _check_columns(data, approved_levels)
    for factor, levels in approved_levels.items():
        if (
            not isinstance(levels, (list, tuple)) or not levels
            or any(not isinstance(level, str) or not level or level != level.strip() for level in levels)
            or len(set(levels)) != len(levels)
        ):
            raise ValueError(f"approved_levels for {factor} must be a nonempty array of unique, trimmed labels.")
        if not _labels(data[factor], factor).isin(levels).all():
            raise ValueError(f"{factor} contains labels outside approved_levels. Review the reporting categories.")


def _weights(values, name):
    try:
        weights = pd.to_numeric(values).to_numpy(dtype=float, na_value=np.nan)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{name} must contain finite positive weights.") from exc
    if not np.all(np.isfinite(weights) & (weights > 0)):
        raise ValueError(f"{name} must contain finite positive weights.")
    with np.errstate(over="ignore"):
        total = weights.sum()
    if not np.isfinite(total):
        raise WeightRangeError(f"Column {name!r} has a total outside the numeric range. Check the weight units.")
    return weights


def _margin_arrays(data, margins):
    """Validate margin support and align each target vector to record-level codes."""
    if not isinstance(margins, Mapping) or not margins:
        raise ValueError("Supply at least one set of population margins.")
    if any(not isinstance(factor, str) or not factor.strip() for factor in margins):
        raise ValueError("Margin factors must be nonblank column names.")
    _check_columns(data, margins)
    arrays = {}
    previous_total = None
    previous_factor = None
    for factor, targets in margins.items():
        if not isinstance(targets, Mapping) or not targets:
            raise ValueError(f"{factor} must have at least one population level.")
        if any(not isinstance(level, str) or not level.strip() for level in targets):
            raise ValueError(f"{factor} population levels must be nonblank strings.")
        if not all(_positive_number(target) for target in targets.values()):
            raise ValueError(f"{factor} population targets must be finite positive numbers.")
        target_values = np.array(list(targets.values()), dtype=float)
        with np.errstate(over="ignore"):
            total = target_values.sum()
        if not np.isfinite(total):
            raise ValueError(
                f"Column 'target' for factor {factor!r} has a total outside the numeric range. "
                "Check the population units."
            )
        if previous_total is not None and not isclose(total, previous_total, rel_tol=1e-12):
            raise ValueError(
                "All margins must sum to the same population total. "
                f"{previous_factor!r} totals {previous_total:.15g} and {factor!r} totals {total:.15g}. "
                "Check for missing levels or incorrect values in the 'target' column of the margins CSV."
            )
        previous_total, previous_factor = total, factor
        values = _labels(data[factor], factor)
        sample_levels = set(values)
        unsupported = set(targets).difference(sample_levels)
        untargeted = sample_levels.difference(targets)
        if unsupported or untargeted:
            raise ValueError(
                f"{factor} has incompatible sample and target levels. "
                f"Levels without sample support: {', '.join(sorted(unsupported)) or 'none'}. "
                f"Levels without targets: {', '.join(sorted(untargeted)) or 'none'}."
            )
        codes = pd.Categorical(values, categories=list(targets)).codes
        arrays[factor] = (codes, target_values)
    return arrays


def _totals(codes, weights, size):
    return np.bincount(codes, weights=weights, minlength=size)


def rake(
    data: pd.DataFrame,
    margins: Margins,
    *,
    tolerance: float = 1e-9,
    max_iterations: int = 1000,
) -> RakingResult:
    """Rake positive base weights to a set of categorical population totals."""
    if not _positive_number(tolerance) or tolerance >= 1:
        raise ValueError("tolerance must be between 0 and 1.")
    _check_positive_integer(max_iterations, "max_iterations")
    _check_columns(data, ("base_weight",))
    base_weights = _weights(data["base_weight"], "base_weight")
    controls = _margin_arrays(data, margins)

    weights = base_weights.copy()
    for iteration in range(1, max_iterations + 1):
        for factor, (codes, target) in controls.items():
            observed = _totals(codes, weights, len(target))
            with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                weights = weights * (target / observed)[codes]
            if not np.all(np.isfinite(weights) & (weights > 0)):
                raise ValueError(
                    f"Raking factor {factor!r} produced weights outside the numeric range. "
                    "Check the units in column 'base_weight' and margins column 'target'."
                )
        residuals = {
            factor: np.abs(_totals(codes, weights, len(target)) - target) / target
            for factor, (codes, target) in controls.items()
        }
        max_error = max(float(errors.max()) for errors in residuals.values())
        if max_error <= tolerance:
            break
    else:
        raise ValueError(
            f"Raking did not converge after {max_iterations} iterations "
            f"(largest relative margin error {max_error:.3g}). "
            "Check joint category support and the consistency of controls."
        )

    balance = []
    for factor, (codes, target) in controls.items():
        before = _totals(codes, base_weights, len(target))
        after = _totals(codes, weights, len(target))
        for i, level in enumerate(margins[factor]):
            balance.append(
                BalanceRow(
                    factor, level, float(target[i]), float(before[i]), float(after[i]),
                    float(residuals[factor][i]),
                )
            )
    return RakingResult(data.assign(weight=weights), tuple(balance), iteration, max_error)


@dataclass(frozen=True)
class _Design:
    record_psu: np.ndarray
    psu_stratum: np.ndarray
    psus_per_stratum: np.ndarray
    variance_scale: np.ndarray
    average_factor: float

    @classmethod
    def from_data(cls, data, lonely_psu):
        if lonely_psu not in ("fail", "average"):
            raise ValueError("lonely_psu must be 'fail' or 'average'.")
        strata = _labels(data["stratum"], "stratum")
        psus = _labels(data["psu"], "psu")
        nested_psus = pd.MultiIndex.from_arrays([strata, psus])
        record_psu, pairs = pd.factorize(nested_psus, sort=False)
        psu_stratum, stratum_names = pd.factorize(pairs.get_level_values(0), sort=False)
        psus_per_stratum = np.bincount(psu_stratum)
        regular = psus_per_stratum > 1
        if not regular.any():
            raise ValueError(
                "Variance estimation needs at least one stratum with two or more sampled PSUs. "
                "Check the stratum and psu columns against the sample design."
            )
        if not regular.all() and lonely_psu == "fail":
            names = ", ".join(str(name) for name in stratum_names[~regular][:8])
            raise ValueError(
                f"Only one PSU in design stratum or strata: {names}. "
                "Verify the design or explicitly use lonely_psu='average'."
            )
        scale = np.zeros(len(psus_per_stratum))
        scale[regular] = psus_per_stratum[regular] / (psus_per_stratum[regular] - 1)
        return cls(
            record_psu, psu_stratum, psus_per_stratum, scale,
            len(regular) / np.count_nonzero(regular),
        )

    def domain_df(self, valid):
        used_psus = np.unique(self.record_psu[valid])
        return int(len(used_psus) - len(np.unique(self.psu_stratum[used_psus])))

    def standard_error(self, weighted_scores):
        scores = np.bincount(self.record_psu, weights=weighted_scores)
        center = np.bincount(self.psu_stratum, weights=scores) / self.psus_per_stratum
        deviations = scores - center[self.psu_stratum]
        variance = np.dot(self.variance_scale[self.psu_stratum], deviations**2)
        return sqrt(float(variance) * self.average_factor)


def _calibration_basis(controls, root_weights):
    columns = 1 + sum(len(targets) - 1 for _, targets in controls.values())
    records = len(root_weights)
    if columns > MAX_CALIBRATION_COLUMNS or records * columns > MAX_CALIBRATION_ELEMENTS:
        raise ValueError(
            f"The calibration variance matrix needs {records:,} rows and {columns:,} columns. "
            "Use fewer calibration controls, combine sparse levels or analyze a smaller population."
        )
    matrix = np.empty((records, columns), order="F")
    matrix[:, 0] = root_weights
    column = 1
    for codes, targets in controls.values():
        for level_index in range(1, len(targets)):
            matrix[:, column] = root_weights * (codes == level_index)
            column += 1
    # With structural zeros some controls can be aliased. Project on their
    # joint column space without requiring the model matrix to have full rank.
    basis, singular_values, _ = np.linalg.svd(matrix, full_matrices=False)
    threshold = np.finfo(float).eps * max(matrix.shape) * singular_values[0]
    return basis[:, singular_values > threshold]


def _outcomes(data):
    try:
        values = pd.to_numeric(data["outcome"]).to_numpy(dtype=float, na_value=np.nan)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("outcome must contain only 0, 1, or missing values.") from exc
    if not np.all(np.isin(values, (0.0, 1.0)) | np.isnan(values)):
        raise ValueError("outcome must contain only 0, 1, or missing values.")
    return values


def _cell_estimate(
    table, label, selected, outcome, weights, root_weights, design, basis, rules,
    *, table_id, cell_id,
):
    valid = selected & ~np.isnan(outcome)
    n = int(valid.sum())
    n_missing = int(selected.sum()) - n
    if n == 0:
        return Estimate(
            table, label, 0, n_missing, 0.0, None, None, None, None, None,
            0.0, 0, "unavailable", ("No valid responses",), table_id, cell_id,
        )

    valid_weights = weights[valid]
    total = float(valid_weights.sum())
    # Scaling by the maximum avoids overflow and gives exact n for equal weights.
    scaled = valid_weights / valid_weights.max()
    effective_n = min(float(n), float(scaled.sum() ** 2 / np.dot(scaled, scaled)))
    df = design.domain_df(valid)
    events = int(np.count_nonzero(outcome[valid]))
    proportion = float(valid_weights[outcome[valid] == 1].sum() / total)

    # Ratio linearization uses zero contributions for missing outcomes and
    # out-of-domain respondents. Keep them to preserve full design structure.
    score = np.zeros(len(outcome))
    score[valid] = root_weights[valid] * (outcome[valid] - proportion) / total
    if basis is not None:
        score -= basis @ (basis.T @ score)
    standard_error = design.standard_error(root_weights * score)

    reasons = []
    if n < rules.min_n:
        reasons.append(f"Unweighted sample size below {rules.min_n}")
    if effective_n < rules.min_effective_n and not isclose(
        effective_n, rules.min_effective_n, rel_tol=8 * np.finfo(float).eps,
    ):
        reasons.append(f"Kish effective sample size below {rules.min_effective_n:g}")
    if df < rules.min_degrees_of_freedom:
        reasons.append(f"Domain design degrees of freedom below {rules.min_degrees_of_freedom}")

    margin = lower = upper = None
    if events in (0, n):
        reasons.append("No observed events or no observed non-events")
    elif standard_error <= np.finfo(float).eps:
        reasons.append("Estimated design variance is zero")
    elif df > 0:
        margin = float(t.ppf(0.975, df) * standard_error)
        lower = max(0.0, proportion - margin)
        upper = min(1.0, proportion + margin)
        if 2 * margin > rules.max_ci_width:
            reasons.append(
                f"95% interval width exceeds {rules.max_ci_width * 100:g} percentage points"
            )

    return Estimate(
        table, label, n, n_missing, total, proportion, standard_error, margin, lower, upper,
        effective_n, df, "unreliable" if reasons else "publishable", tuple(reasons), table_id, cell_id,
    )


def _distinct_labels(labels, details, *, reserved=()):
    counts = Counter(labels)
    occupied = set(reserved).union(counts)
    for label, detail in zip(labels, details):
        if counts[label] == 1 and label not in reserved:
            yield label
            continue
        display = f"{label} ({detail})"
        unique = display
        suffix = 2
        while unique in occupied:
            unique = f"{display} [{suffix}]"
            suffix += 1
        occupied.add(unique)
        yield unique


def estimate_crosstabs(
    data: pd.DataFrame,
    *,
    domains: Sequence[Domain] = ("age_group", "sex", ("age_group", "sex")),
    margins: Margins | None = None,
    rules: ReliabilityRules | None = None,
    lonely_psu: str = "fail",
    approved_levels: ApprovedLevels | None = None,
) -> list[Estimate]:
    """Estimate an overall binary proportion and requested survey domain cells.

    Pass the raking controls with the raked data to account for calibration in
    the variance. For a plain weighted design omit the controls. Include all
    design records, including records with missing outcomes. Approved levels,
    when supplied, set the order and retain empty categories in each table.
    """
    weight_column = "weight" if "weight" in data else "base_weight"
    groups = [(domain,) if isinstance(domain, str) else domain for domain in domains]
    if any(
        not isinstance(group, (tuple, list)) or not group
        or any(not isinstance(factor, str) or not factor.strip() for factor in group)
        or len(set(group)) != len(group)
        for group in groups
    ):
        raise ValueError("Each domain must name one column or a combination of distinct columns.")
    if len({tuple(group) for group in groups}) != len(groups):
        raise ValueError("Requested domains must be distinct.")

    factors = dict.fromkeys(factor for group in groups for factor in group)
    _check_columns(data, ["stratum", "psu", "outcome", weight_column, *factors])
    if approved_levels is not None:
        if not isinstance(approved_levels, Mapping) or set(approved_levels) != set(factors):
            raise ValueError("approved_levels must cover each reporting dimension exactly.")
        validate_approved_levels(data, approved_levels)
    if margins is not None and weight_column != "weight":
        raise ValueError("Calibration variance requires the raked 'weight' column.")
    controls = _margin_arrays(data, margins) if margins is not None else None

    values = {factor: _labels(data[factor], factor).to_numpy() for factor in factors}
    levels = approved_levels if approved_levels is not None else {
        factor: list(margins[factor]) if margins and factor in margins else sorted(set(labels))
        for factor, labels in values.items()
    }
    cell_count = 1 + sum(prod(len(levels[name]) for name in group) for group in groups)
    if cell_count > MAX_REPORT_CELLS or len(data) * cell_count > MAX_RECORD_CELL_PAIRS:
        raise ValueError(
            f"The requested cross tabulations imply {cell_count:,} cells over {len(data):,} records. "
            "Use fewer tables or combine category levels."
        )

    weights = _weights(data[weight_column], weight_column)
    root_weights = np.sqrt(weights)
    outcome = _outcomes(data)
    design = _Design.from_data(data, lonely_psu)
    basis = _calibration_basis(controls, root_weights) if controls is not None else None
    rules = rules or ReliabilityRules()
    rows = [
        _cell_estimate(
            "Overall", "All respondents", np.ones(len(data), dtype=bool),
            outcome, weights, root_weights, design, basis, rules,
            table_id=OVERALL_TABLE_ID, cell_id=OVERALL_CELL_ID,
        ),
    ]
    display_names = {
        factor: "Race and ethnicity" if factor == "race_ethnicity"
        else factor.replace("_", " ").capitalize()
        for factor in factors
    }
    table_labels = [" x ".join(display_names[factor] for factor in group) for group in groups]
    table_labels = _distinct_labels(
        table_labels, (", ".join(group) for group in groups), reserved=("Overall",),
    )
    for group, table in zip(groups, table_labels):
        table_id = table_identity(group)
        combinations = list(product(*(levels[factor] for factor in group)))
        domain_labels = _distinct_labels(
            [" / ".join(combination) for combination in combinations],
            (json.dumps(combination, ensure_ascii=False) for combination in combinations),
        )
        for combination, display in zip(combinations, domain_labels):
            selected = np.ones(len(data), dtype=bool)
            for factor, level in zip(group, combination):
                selected &= values[factor] == level
            rows.append(
                _cell_estimate(
                    table, display, selected, outcome, weights,
                    root_weights, design, basis, rules,
                    table_id=table_id, cell_id=cell_identity(group, combination),
                )
            )
    return rows
