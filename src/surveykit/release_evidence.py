"""Validate the independent Washington release evidence and its implementation revision."""

import json
import re
import subprocess
import tomllib
from hashlib import sha256
from pathlib import Path


PINNED_R = "4.3.3"
PINNED_SURVEY = "4.2.1"
R_CHECK_TOLERANCE = 1e-9
R_CHECKED_FIELDS = ("weight", "n", "degrees_of_freedom", "estimate", "standard_error")
R_DISCREPANCIES = (
    "max_weight_relative_difference",
    "max_estimate_absolute_difference",
    "max_se_absolute_difference",
)
CDC_CHECKED_FIELDS = ("cases", "noncases", "valid_n", "prevalence_pct")
IMPLEMENTATION_PATHS = (
    "src/surveykit", "pyproject.toml", "uv.lock", "tests/reference",
    "scripts/check_washington_release.py", "scripts/verify_bundle.py",
)


def read_cdc_reference(repo_root: Path) -> dict:
    fixture = repo_root / "tests/reference/washington-cdc-reference.json"
    return json.loads(fixture.read_text(encoding="utf-8"))


def cdc_published(reference: dict) -> dict:
    rows = {row["response"]: row for row in reference["rows"]}
    fair = rows["Fair or Poor Health"]
    cases = int(fair["sample_size"])
    noncases = int(rows["Good or Better Health"]["sample_size"])
    return {
        "cases": cases,
        "noncases": noncases,
        "valid_n": cases + noncases,
        "prevalence_pct": float(fair["data_value"]),
        "confidence_interval_pct": [float(fair[key]) for key in ("confidence_limit_low", "confidence_limit_high")],
    }


def require_pinned_versions(r_version: str, survey_version: str) -> None:
    if (r_version, survey_version) != (PINNED_R, PINNED_SURVEY):
        raise ValueError(f"Release evidence requires the pinned R and survey versions ({PINNED_R}, {PINNED_SURVEY})")


def _git(root: Path, *args: str, check: bool = True):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=check)


def implementation_digest(repo_root: Path, revision: str) -> str:
    tree = _git(repo_root, "ls-tree", "-r", "-z", revision, "--", *IMPLEMENTATION_PATHS).stdout
    if not tree:
        raise ValueError("The recorded code revision has no Washington implementation tree")
    return sha256(tree).hexdigest()


def record_implementation(repo_root: Path) -> dict:
    if _git(repo_root, "status", "--porcelain", "--untracked-files=all", "--", *IMPLEMENTATION_PATHS).stdout:
        raise ValueError("Commit implementation changes before recording Washington release evidence")
    revision = _git(repo_root, "rev-parse", "HEAD").stdout.decode().strip()
    return {
        "code_revision": revision,
        "implementation_tree_sha256": implementation_digest(repo_root, revision),
    }


def _number(value) -> bool:
    return type(value) in (int, float) and -float("inf") < value < float("inf")


def _verify_r(evidence: dict, manifest: dict) -> None:
    result = evidence.get("r_reference")
    if not isinstance(result, dict):
        raise ValueError("R survey reference results are missing")
    r_version, survey_version = (result.get(key) for key in ("r_version", "survey_version"))
    if any(not isinstance(item, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", item) for item in (r_version, survey_version)):
        raise ValueError("R survey runtime versions are missing or invalid")
    if evidence["format_version"] == 3:
        require_pinned_versions(r_version, survey_version)
    cells = result.get("cell_count")
    tolerance = result.get("tolerance")
    if (
        type(cells) is not int or cells != 60 or cells != sum(manifest["cell_counts"].values())
        or not _number(tolerance) or not 0 < tolerance <= R_CHECK_TOLERANCE
        or result.get("checked_fields") != list(R_CHECKED_FIELDS)
    ):
        raise ValueError("R survey cell count, checked fields or tolerance differ from the Washington release checks")
    discrepancies = result.get("discrepancies")
    if (
        not isinstance(discrepancies, dict) or set(discrepancies) != set(R_DISCREPANCIES)
        or any(not _number(value) or not 0 <= value < tolerance for value in discrepancies.values())
    ):
        raise ValueError("R survey discrepancies are missing or exceed the recorded tolerance")


def _verify_cdc(evidence: dict, manifest: dict, reference: dict) -> None:
    result = evidence.get("cdc_benchmark")
    if not isinstance(result, dict):
        raise ValueError("CDC benchmark results are missing")
    published = cdc_published(reference)
    inputs = manifest["inputs"]
    if (
        result.get("reference_url") != reference["source_url"]
        or result.get("reference_observed_on_utc") != reference["observed_on_utc"]
        or result.get("reference_rows") != reference["rows"]
        or result.get("weight_variable") != "_LLCPWT"
        or result.get("checked_fields") != list(CDC_CHECKED_FIELDS)
        or result.get("published") != published
        or published["valid_n"] != inputs["source_rows"] - inputs["missing_outcome_rows"]
    ):
        raise ValueError("CDC benchmark attribution, fields or published values differ from the pinned reference")
    computed = result.get("computed")
    if (
        not isinstance(computed, dict)
        or any(computed.get(field) != published[field] for field in CDC_CHECKED_FIELDS)
        or any(type(computed.get(field)) is not int for field in ("cases", "noncases", "valid_n"))
    ):
        raise ValueError("CDC benchmark computed counts or rounded prevalence differ from the published reference")
    interval = computed.get("confidence_interval_pct")
    if (
        not isinstance(interval, list) or len(interval) != 2 or not all(_number(item) for item in interval)
        or not 0 <= interval[0] < computed["prevalence_pct"] < interval[1] <= 100
    ):
        raise ValueError("CDC benchmark computed confidence interval is missing or invalid")


def _verify_revision(evidence: dict, manifest: dict, repo_root: Path) -> None:
    revision = evidence.get("code_revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision):
        raise ValueError("Validation evidence lacks a valid code revision")
    digest = evidence.get("implementation_tree_sha256")
    if evidence["format_version"] == 3 and (
        not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise ValueError("Validation evidence lacks an implementation tree SHA-256")
    if not (repo_root / ".git").exists():
        return
    resolved = _git(repo_root, "cat-file", "-t", revision, check=False)
    if resolved.returncode or resolved.stdout.strip() != b"commit":
        if _git(repo_root, "rev-parse", "--is-shallow-repository").stdout.strip() == b"true":
            return
        raise ValueError("Git cannot resolve the validation evidence code revision")
    project = _git(repo_root, "show", f"{revision}:pyproject.toml").stdout.decode("utf-8")
    if tomllib.loads(project)["project"]["version"] != manifest["software"]["version"]:
        raise ValueError("The code revision implements a different software version from the Washington release")
    if evidence["format_version"] == 3 and digest != implementation_digest(repo_root, revision):
        raise ValueError("The recorded implementation tree digest differs from the code revision")


def validate_results(evidence: dict, manifest: dict, *, repo_root: Path) -> None:
    """Check the actual reference results after the caller verifies the manifest SHA-256."""
    if type(evidence.get("format_version")) is not int or evidence["format_version"] not in (2, 3):
        raise ValueError("Unsupported Washington validation evidence format")
    if evidence["format_version"] == 2 and manifest["software"]["version"] != "0.4.0":
        raise ValueError("This Washington release requires implementation-bound evidence")
    inputs = manifest["inputs"]
    if evidence.get("year") != inputs.get("year") or evidence.get("geography") != inputs.get("geography"):
        raise ValueError("Validation evidence and manifest describe different Washington releases")
    _verify_r(evidence, manifest)
    _verify_cdc(evidence, manifest, read_cdc_reference(repo_root))
    _verify_revision(evidence, manifest, repo_root)
    if "ci_run" in evidence:
        run = evidence["ci_run"]
        if not isinstance(run, dict) or any(type(run.get(key)) is not int or run[key] < 1 for key in ("id", "attempt")):
            raise ValueError("Validation evidence has invalid CI run identifiers")
