"""Check the Washington R and CDC references using the pinned local inputs."""

import argparse
import csv
from dataclasses import asdict
from importlib.metadata import version
import json
import os
from pathlib import Path
from platform import python_version
import subprocess
from tempfile import TemporaryDirectory

import pandas as pd

from surveykit.cli import demo_settings, parse_settings
from surveykit.sources import load_demo
from surveykit.statistics import estimate_crosstabs, rake


CDC_REFERENCE = (
    "https://data.cdc.gov/resource/dttw-5yxu.json"
    "?%24where=locationabbr%3D%27WA%27%20AND%20year%3D2024%20AND"
    "%20break_out_category%3D%27Overall%27%20AND%20questionid%3D%27_RFHLTH%27"
)
R_DISCREPANCIES = (
    "max_weight_relative_difference",
    "max_estimate_absolute_difference",
    "max_se_absolute_difference",
)


def check_cdc_benchmark(data: pd.DataFrame) -> dict:
    # Match CDC's crude, overall Washington result for question _RFHLTH.
    estimate, = estimate_crosstabs(
        data.assign(weight=data["official_weight"]), domains=(), lonely_psu="average",
    )
    published = {
        "cases": 4_479,
        "noncases": 21_264,
        "valid_n": 25_743,
        "prevalence_pct": 17.23,
        "confidence_interval_pct": [16.64, 17.82],
    }
    computed = {
        "cases": int(data["outcome"].eq(1).sum()),
        "noncases": int(data["outcome"].eq(0).sum()),
        "valid_n": estimate.n,
        "prevalence_pct": round(100 * estimate.estimate, 2),
        "confidence_interval_pct": [round(100 * limit, 2) for limit in (estimate.lower, estimate.upper)],
    }
    checked_fields = ["cases", "noncases", "valid_n", "prevalence_pct"]
    for field in checked_fields:
        if computed[field] != published[field]:
            raise AssertionError(
                f"CDC benchmark {field} expected {published[field]} and computed {computed[field]}"
            )
    print(f"CDC _LLCPWT benchmark matched {computed['valid_n']:,} responses and {computed['prevalence_pct']:.2f}%.")
    return {
        "reference_url": CDC_REFERENCE,
        "weight_variable": "_LLCPWT",
        "checked_fields": checked_fields,
        "published": published,
        "computed": computed,
    }


def check_r_reference(data: pd.DataFrame, margins: dict, provenance: dict, cache: Path) -> dict:
    _, domains, lonely_psu, rules = parse_settings(demo_settings(provenance), margins)
    weights = rake(data, margins).data["weight"]
    crosstabs = estimate_crosstabs(
        data.assign(weight=weights), domains=domains, margins=margins,
        lonely_psu=lonely_psu, rules=rules,
    )

    with TemporaryDirectory(prefix="r-survey-check-", dir=cache) as temporary:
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
        subprocess.run(
            ["Rscript", "--vanilla", str(script), str(work)],
            env={**os.environ, "TMPDIR": str(work.resolve())},
            check=True,
        )
        with (work / "r-reference.csv").open(newline="", encoding="utf-8") as handle:
            result, = csv.DictReader(handle)
    return {
        "r_version": result["r_version"],
        "survey_version": result["survey_version"],
        "cell_count": int(result["cell_count"]),
        "tolerance": float(result["tolerance"]),
        "checked_fields": ["weight", "n", "degrees_of_freedom", "estimate", "standard_error"],
        "discrepancies": {key: float(result[key]) for key in R_DISCREPANCIES},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".survey-cache"))
    parser.add_argument("--evidence", type=Path, help="write versioned JSON for the completed checks")
    args = parser.parse_args()
    data, margins, provenance = load_demo(args.cache, offline=True)
    r_reference = check_r_reference(data, margins, provenance, args.cache)
    cdc_benchmark = check_cdc_benchmark(data)
    if args.evidence is not None:
        evidence = {
            "format_version": 1,
            "year": provenance["year"],
            "geography": provenance["geography"],
            "software": {
                "civic_survey_reports": version("civic-survey-reports"),
                "python": python_version(),
            },
            "sources": provenance["sources"],
            "r_reference": r_reference,
            "cdc_benchmark": cdc_benchmark,
        }
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".washington-evidence-", dir=args.evidence.parent) as temporary:
            staged = Path(temporary) / args.evidence.name
            staged.write_text(json.dumps(evidence, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            staged.replace(args.evidence)
        print(f"Wrote validation evidence to {args.evidence}")


if __name__ == "__main__":
    main()
