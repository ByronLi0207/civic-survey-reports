import json
from pathlib import Path

import pytest

from surveykit.release_evidence import PINNED_R, PINNED_SURVEY, validate_results


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def release():
    evidence = json.loads((ROOT / "deliverables/washington-validation.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "deliverables/demo/manifest.json").read_text(encoding="utf-8"))
    return evidence, manifest


def test_complete_washington_results_validate(release):
    validate_results(*release, repo_root=ROOT)


@pytest.mark.parametrize("section", ["r_reference", "cdc_benchmark"])
def test_reference_sections_are_required(release, section):
    evidence, manifest = release
    del evidence[section]
    with pytest.raises(ValueError, match="reference results|benchmark results"):
        validate_results(evidence, manifest, repo_root=ROOT)


@pytest.mark.parametrize(
    ("field", "value"),
    [("cell_count", 59), ("tolerance", 0.01), ("checked_fields", ["estimate"])],
)
def test_r_summary_checks_cell_count_tolerance_and_fields(release, field, value):
    evidence, manifest = release
    evidence["r_reference"][field] = value
    with pytest.raises(ValueError, match="R survey"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_reported_discrepancies_must_meet_tolerance(release):
    evidence, manifest = release
    evidence["r_reference"]["discrepancies"]["max_se_absolute_difference"] = 1e-8
    with pytest.raises(ValueError, match="R survey discrepancies"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_reported_cdc_count_must_match_published_reference(release):
    evidence, manifest = release
    evidence["cdc_benchmark"]["computed"]["cases"] += 1
    with pytest.raises(ValueError, match="CDC benchmark"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_invalid_revision_rejected_in_full_checkout(release):
    if not (ROOT / ".git").exists():
        pytest.skip("requires a Git checkout")
    evidence, manifest = release
    evidence["code_revision"] = "0" * 40
    with pytest.raises(ValueError, match="cannot resolve"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_versioned_evidence_checks_runtime_pins(release):
    evidence, manifest = release
    evidence["format_version"] = 3
    evidence["r_reference"]["r_version"] = "3.6.0"
    with pytest.raises(ValueError, match="pinned R and survey"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_implementation_tree_digest_must_match_resolved_revision(release):
    if not (ROOT / ".git").exists():
        pytest.skip("requires a Git checkout")
    evidence, manifest = release
    evidence["format_version"] = 3
    evidence["implementation_tree_sha256"] = "0" * 64
    evidence["r_reference"].update(r_version=PINNED_R, survey_version=PINNED_SURVEY)
    with pytest.raises(ValueError, match="tree digest differs"):
        validate_results(evidence, manifest, repo_root=ROOT)


def test_new_releases_cannot_fall_back_to_legacy_evidence(release):
    evidence, manifest = release
    evidence["format_version"] = 2
    manifest["software"]["version"] = "0.5.0"
    with pytest.raises(ValueError, match="requires implementation-bound"):
        validate_results(evidence, manifest, repo_root=ROOT)
