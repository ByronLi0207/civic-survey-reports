"""Compare a fresh Washington demo with the committed public release."""

import argparse
import csv
import json
from collections import Counter
from math import isclose, isfinite
from pathlib import Path


OVERALL_ID = "[[],[]]"
INPUT_FIELDS = ("year", "geography", "base_weight_variable", "source_rows", "missing_outcome_rows")
EXACT_FIELDS = (
    "table_id", "table", "domain", "status", "reasons", "n", "n_missing", "degrees_of_freedom",
)
NUMERIC_FIELDS = (
    "weighted_base", "estimate", "standard_error", "margin_of_error", "lower", "upper", "effective_n",
)


def read_inputs(bundle: Path) -> tuple[dict, dict]:
    metadata = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    inputs = metadata["inputs"]
    if inputs["year"] != 2024 or inputs["geography"] != "Washington State":
        raise ValueError(f"{bundle.name} is not a 2024 Washington demo")
    fingerprints = sorted((entry["url"], entry["sha256"], entry["bytes"]) for entry in inputs["sources"])
    if not fingerprints:
        raise ValueError(f"{bundle.name} has no source fingerprints")
    settings = {field: inputs[field] for field in INPUT_FIELDS}
    return {**settings, "fingerprints": fingerprints}, metadata["cell_counts"]


def read_rows(bundle: Path) -> dict:
    rows = {}
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"cell_id", *EXACT_FIELDS, *NUMERIC_FIELDS}
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError(f"{bundle.name} is missing required crosstab fields")
        for row in reader:
            identity = row["cell_id"]
            if not identity or identity in rows:
                raise ValueError(f"{bundle.name} contains missing or duplicate cell IDs")
            rows[identity] = row
    if OVERALL_ID not in rows:
        raise ValueError(f"{bundle.name} has no overall estimate")
    return rows


def numeric_match(value: str, expected: str) -> bool:
    if not value or not expected:
        return value == expected
    actual_number, expected_number = float(value), float(expected)
    return (
        isfinite(actual_number) and isfinite(expected_number)
        and isclose(actual_number, expected_number, rel_tol=1e-10, abs_tol=1e-12)
    )


def compare_washington(actual: Path, reference: Path) -> None:
    actual_inputs, actual_counts = read_inputs(actual)
    reference_inputs, reference_counts = read_inputs(reference)
    if actual_inputs != reference_inputs:
        raise ValueError("Washington source fingerprints or input metadata changed")

    actual_rows = read_rows(actual)
    reference_rows = read_rows(reference)
    if actual_rows.keys() != reference_rows.keys():
        raise ValueError("Washington crosstab cell IDs changed")
    for identity, actual_row in actual_rows.items():
        reference_row = reference_rows[identity]
        for field in EXACT_FIELDS:
            if actual_row[field] != reference_row[field]:
                raise ValueError(f"Washington cell {identity}: {field} changed")
        for field in NUMERIC_FIELDS:
            if not numeric_match(actual_row[field], reference_row[field]):
                raise ValueError(f"Washington cell {identity}: {field} changed")

    statuses = dict(Counter(row["status"] for row in actual_rows.values()))
    if statuses != actual_counts or statuses != reference_counts:
        raise ValueError("Washington release cell counts disagree with the manifests")
    overall = actual_rows[OVERALL_ID]
    if overall["status"] != "publishable":
        raise ValueError("The Washington overall estimate is withheld")
    lower, upper = float(overall["lower"]), float(overall["upper"])
    print(
        f"Washington release matched {len(actual_rows)} cells ({statuses['publishable']} released). "
        f"Overall {float(overall['estimate']):.1%} (95% CI {lower:.1%} to {upper:.1%})."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("actual", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    try:
        compare_washington(args.actual, args.reference)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))
