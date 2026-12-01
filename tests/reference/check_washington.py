"""Check the Washington R and CDC references using the pinned local inputs."""

import argparse
import csv
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from math import isclose
import os
from pathlib import Path
from platform import python_version
import subprocess
from tempfile import TemporaryDirectory

import pandas as pd

from surveykit.cli import demo_settings, parse_settings
from surveykit.sources import load_demo
from surveykit.statistics import estimate_crosstabs, rake


CDC_REFERENCE_FILE = Path(__file__).with_name("washington-cdc-reference.json")
R_DISCREPANCIES = (
    "max_weight_relative_difference",
    "max_estimate_absolute_difference",
    "max_se_absolute_difference",
)


def check_cdc_benchmark(data: pd.DataFrame) -> dict:
    # Match CDC's crude, overall Washington result for question _RFHLTH.
    reference = json.loads(CDC_REFERENCE_FILE.read_text(encoding="utf-8"))
    responses = {row["response"]: row for row in reference["rows"]}
    fair = responses["Fair or Poor Health"]
    cases = int(fair["sample_size"])
    noncases = int(responses["Good or Better Health"]["sample_size"])
    estimate, = estimate_crosstabs(
        data.assign(weight=data["official_weight"]), domains=(), lonely_psu="average",
    )
    published = {
        "cases": cases,
        "noncases": noncases,
        "valid_n": cases + noncases,
        "prevalence_pct": float(fair["data_value"]),
        "confidence_interval_pct": [float(fair[key]) for key in ("confidence_limit_low", "confidence_limit_high")],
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
        "reference_url": reference["source_url"],
        "reference_observed_on_utc": reference["observed_on_utc"],
        "reference_rows": reference["rows"],
        "weight_variable": "_LLCPWT",
        "checked_fields": checked_fields,
        "published": published,
        "computed": computed,
    }


def check_release_rows(crosstabs: list, release_csv: Path) -> None:
    with release_csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != len(crosstabs):
        raise ValueError("The released estimates do not contain all Washington comparison cells")
    fields = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
    for observed, expected in zip(rows, crosstabs):
        if observed["cell_id"] != expected.cell_id or observed["status"] != expected.status:
            raise ValueError("The released cell identity or suppression status differs from the R check inputs")
        if int(observed["n"]) != expected.n or int(observed["degrees_of_freedom"]) != expected.degrees_of_freedom:
            raise ValueError("The released cell support differs from the R check inputs")
        for field in fields:
            value = observed[field]
            agrees = (
                value and isclose(float(value), getattr(expected, field), rel_tol=0, abs_tol=1e-12)
                if expected.status == "publishable" else not value
            )
            if not agrees:
                raise ValueError("A released estimate or interval differs from the R check inputs")


def check_r_reference(
    data: pd.DataFrame, margins: dict, provenance: dict, cache: Path, release_csv: Path | None = None,
) -> dict:
    _, domains, lonely_psu, rules = parse_settings(demo_settings(provenance), margins)
    weights = rake(data, margins).data["weight"]
    crosstabs = estimate_crosstabs(
        data.assign(weight=weights), domains=domains, margins=margins,
        lonely_psu=lonely_psu, rules=rules,
    )
    if release_csv is not None:
        check_release_rows(crosstabs, release_csv)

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


def evidence_binding(path: Path, provenance: dict) -> tuple[bytes, dict]:
    content = path.read_bytes()
    manifest = json.loads(content)
    if (
        manifest["inputs"]["sources"] != provenance["sources"]
        or manifest["software"]["version"] != version("civic-survey-reports")
        or manifest["inputs"]["year"] != provenance["year"]
        or manifest["inputs"]["geography"] != provenance["geography"]
    ):
        raise ValueError("The release manifest does not match the Washington data and installed package")
    release = path.with_name("estimates.csv").read_bytes()
    checksums = {entry["file"]: entry["sha256"] for entry in manifest["artifacts"]}
    if checksums.get("estimates.csv") != sha256(release).hexdigest():
        raise ValueError("The published estimates checksum does not match the release manifest")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2], text=True,
    ).strip()
    binding = {"release_manifest_sha256": sha256(content).hexdigest(), "code_revision": commit}
    if os.environ.get("GITHUB_ACTIONS") == "true":
        binding["ci_run"] = {
            "id": int(os.environ["GITHUB_RUN_ID"]),
            "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        }
    return content, binding


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".survey-cache"))
    parser.add_argument("--evidence", type=Path, help="write versioned JSON for the completed checks")
    parser.add_argument("--manifest", type=Path, help="release manifest to bind to the evidence")
    args = parser.parse_args()
    if (args.evidence is None) != (args.manifest is None):
        parser.error("--manifest and --evidence must be supplied together")
    data, margins, provenance = load_demo(args.cache, offline=True)
    release_csv = None
    if args.manifest is not None:
        manifest_bytes, binding = evidence_binding(args.manifest, provenance)
        release_csv = args.manifest.with_name("estimates.csv")
    r_reference = check_r_reference(data, margins, provenance, args.cache, release_csv)
    cdc_benchmark = check_cdc_benchmark(data)
    if args.evidence is not None:
        if args.manifest.read_bytes() != manifest_bytes:
            raise ValueError("The release manifest changed during validation")
        manifest = json.loads(manifest_bytes)
        if sum(manifest["cell_counts"].values()) != r_reference["cell_count"]:
            raise ValueError("The release cell count does not match the R comparison")
        evidence = {
            "format_version": 2,
            **binding,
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
