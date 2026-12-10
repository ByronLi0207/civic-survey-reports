"""Check the Washington R and CDC references using the pinned local inputs."""

import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import pandas as pd

from surveykit.cli import demo_settings, parse_settings
from surveykit.sources import load_demo
from surveykit.statistics import estimate_crosstabs, rake


def check_cdc_benchmark(data: pd.DataFrame) -> tuple[dict, dict]:
    # Match CDC's crude, overall Washington result for question _RFHLTH.
    fixture = Path(__file__).with_name("washington-cdc-reference.json")
    reference = json.loads(fixture.read_text(encoding="utf-8"))
    rows = {row["response"]: row for row in reference["rows"]}
    fair = rows["Fair or Poor Health"]
    cases = int(fair["sample_size"])
    noncases = int(rows["Good or Better Health"]["sample_size"])
    published = {
        "cases": cases,
        "noncases": noncases,
        "valid_n": cases + noncases,
        "prevalence_pct": float(fair["data_value"]),
    }

    estimate, = estimate_crosstabs(
        data.assign(weight=data["official_weight"]), domains=(), lonely_psu="average",
    )
    computed = {
        "cases": int(data["outcome"].eq(1).sum()),
        "noncases": int(data["outcome"].eq(0).sum()),
        "valid_n": estimate.n,
        "prevalence_pct": round(100 * estimate.estimate, 2),
    }
    for field, value in published.items():
        if computed[field] != value:
            raise AssertionError(
                f"CDC benchmark {field} expected {value} and computed {computed[field]}"
            )
    return computed, published


def check_r_reference(data: pd.DataFrame, margins: dict, provenance: dict) -> dict:
    _, domains, lonely_psu, rules = parse_settings(demo_settings(provenance), margins)
    weights = rake(data, margins).data["weight"]
    crosstabs = estimate_crosstabs(
        data.assign(weight=weights), domains=domains, margins=margins,
        lonely_psu=lonely_psu, rules=rules,
    )

    with TemporaryDirectory(prefix="washington-r-") as temporary:
        work = Path(temporary)
        data.to_csv(work / "respondents.csv", index=False)
        weights.to_csv(work / "python-weights.csv", index=False)
        pd.DataFrame(asdict(row) for row in crosstabs).to_csv(
            work / "python-estimates.csv", index=False,
        )
        with (work / "controls.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["factor", "level", "target"])
            for factor, controls in margins.items():
                writer.writerows((factor, level, target) for level, target in controls.items())
        script = Path(__file__).with_suffix(".R")
        subprocess.run(["Rscript", "--vanilla", str(script), str(work)], check=True)
        with (work / "r-reference.csv").open(newline="", encoding="utf-8") as handle:
            result, = csv.DictReader(handle)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".survey-cache"), help="directory with both cached data files")
    args = parser.parse_args()

    data, margins, provenance = load_demo(args.cache, offline=True)
    r_reference = check_r_reference(data, margins, provenance)
    computed, published = check_cdc_benchmark(data)

    print(f"Washington checks passed against R survey ({r_reference['cell_count']} cells) and the CDC benchmark.")
    print(f"{'Measure':<42} {'Computed':>12} {'Reference':>12}")
    tolerance = f"< {float(r_reference['tolerance']):.0e}"
    for name, field in (
        ("R relative weight difference", "max_weight_relative_difference"),
        ("R absolute prevalence difference", "max_estimate_absolute_difference"),
        ("R absolute standard error difference", "max_se_absolute_difference"),
    ):
        print(f"{name:<42} {float(r_reference[field]):>12.3g} {tolerance:>12}")
    for name, field in (
        ("CDC fair or poor health responses", "cases"),
        ("CDC good or better health responses", "noncases"),
        ("CDC valid responses", "valid_n"),
    ):
        print(f"{name:<42} {computed[field]:>12,} {published[field]:>12,}")
    print(f"{'CDC fair or poor health prevalence':<42} "
          f"{computed['prevalence_pct']:>11.2f}% {published['prevalence_pct']:>11.2f}%")


if __name__ == "__main__":
    main()
