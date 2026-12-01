import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.cli import main
from surveykit.reports import write_reports


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
VERIFY = ROOT / "scripts" / "verify_bundle.py"


def _run_bundle(tmp_path, name, *, input_csv=None, **settings):
    config = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    config.setdefault("disclosure", "precision")
    config.update(settings)
    margins_option = ["--margins", str(EXAMPLES / "margins.csv")]
    if config.get("weighting") == "supplied":
        config.pop("margins_source")
        margins_option = []
    config_path = tmp_path / f"{name}.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / name
    assert main([
        "run", "--input", str(input_csv or EXAMPLES / "quarter.csv"), *margins_option,
        "--config", str(config_path), "--output", str(output),
    ]) == 0
    return output


@pytest.fixture
def bundle(tmp_path):
    return _run_bundle(tmp_path, "quarter", chart_table="age_group")


def _verify(bundle, *options):
    return subprocess.run(
        [sys.executable, str(VERIFY), str(bundle), *map(str, options)],
        cwd=ROOT, text=True, capture_output=True, check=False,
    )


def _update_artifact_hash(bundle, filename):
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    content = (bundle / filename).read_bytes()
    entry = next(item for item in manifest["artifacts"] if item["file"] == filename)
    entry.update(sha256=hashlib.sha256(content).hexdigest(), bytes=len(content))
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _report_rows(bundle):
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        for key in (
            "n", "n_missing", "degrees_of_freedom", "effective_n", "weighted_base",
            "estimate", "standard_error", "margin_of_error", "lower", "upper",
        ):
            row[key] = float(row[key]) if row[key] else None
        row["reasons"] = tuple(reason for reason in row["reasons"].split(" | ") if reason)
    return rows


def test_verifier_rejects_rehashed_board_with_different_selected_chart(bundle, tmp_path):
    other = _run_bundle(tmp_path, "sex-chart", chart_table="sex")
    (bundle / "board-summary.pdf").write_bytes((other / "board-summary.pdf").read_bytes())
    _update_artifact_hash(bundle, "board-summary.pdf")
    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Board chart" in result.stderr


def test_verifier_finds_chart_caption_after_an_identically_titled_report(tmp_path):
    bundle = _run_bundle(tmp_path, "duplicate-caption", title="Weighted estimates with 95% confidence intervals")
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("field", ["domain", "estimate", "lower", "upper"])
def test_verifier_rejects_drift_in_visible_board_chart_rows(bundle, tmp_path, field):
    assert _verify(bundle).returncode == 0
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    rows = _report_rows(bundle)
    changed = next(row for row in rows if row["table"] == "Age group" and row["status"] == "publishable")
    changed[field] = "Wrong chart label" if field == "domain" else changed[field] * 0.9
    files = write_reports(rows, manifest["report"], tmp_path / "mismatched-board")
    (bundle / "board-summary.pdf").write_bytes(files["board_summary_pdf"].read_bytes())
    _update_artifact_hash(bundle, "board-summary.pdf")
    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Board chart labels, estimates or interval bounds differ" in result.stderr


@pytest.mark.parametrize("damage", ["missing", "margin", "median"])
def test_verifier_rejects_workbook_calibration_drift(bundle, damage):
    path = bundle / "crosstabs.xlsx"
    book = load_workbook(path)
    sheet = book["Calibration"]
    if damage == "missing":
        book.remove(sheet)
    elif damage == "margin":
        sheet["D5"] = 999999
    else:
        sheet.cell(sheet.max_row, 3, 999)
    book.save(path)
    book.close()
    _update_artifact_hash(bundle, path.name)
    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Calibration sheet" in result.stderr


def test_verifier_supports_aggregate_only_supplied_weights_and_rejects_calibration_sheet(tmp_path):
    bundle = _run_bundle(tmp_path, "supplied", weighting="supplied", domains=[])
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr

    path = bundle / "crosstabs.xlsx"
    book = load_workbook(path)
    book.create_sheet("Calibration")
    book.save(path)
    book.close()
    _update_artifact_hash(bundle, path.name)
    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Supplied final weights must not include a Calibration sheet" in result.stderr


@pytest.mark.parametrize("field", ["population", "period"])
def test_verifier_rejects_rehashed_board_with_wrong_population_or_period(bundle, tmp_path, field):
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    metadata = {**manifest["report"], field: "A different label"}
    files = write_reports(_report_rows(bundle), metadata, tmp_path / "wrong-scope")
    (bundle / "board-summary.pdf").write_bytes(files["board_summary_pdf"].read_bytes())
    _update_artifact_hash(bundle, "board-summary.pdf")

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Board population or reporting period differs" in result.stderr


def test_verifier_accepts_distinct_board_labels_with_a_long_shared_prefix(tmp_path):
    data_path = tmp_path / "labels.csv"
    base = (EXAMPLES / "quarter.csv").read_text(encoding="utf-8")
    prefix = "Quarterly respondents receiving the same neighborhood service " * 2
    data_path.write_text(
        base.replace("Main service area", prefix + "East clinic")
        .replace("Small service area", prefix + "West clinic"),
        encoding="utf-8",
    )
    bundle = _run_bundle(tmp_path, "long-labels", input_csv=data_path, domains=["service_area"])
    text = PdfReader(bundle / "board-summary.pdf").pages[0].extract_text()
    assert "East clinic" in text and "West clinic" in text

    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


def test_verifier_requires_evidence_bound_to_exact_manifest_bytes(bundle, tmp_path):
    manifest_path = bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["inputs"]["sources"] = [{
        "label": "Synthetic benchmark", "sha256": "a" * 64,
    }]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    evidence = {
        "release_manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "code_revision": "1" * 40,
        "sources": manifest["inputs"]["sources"],
        "software": {"civic_survey_reports": manifest["software"]["version"]},
    }
    evidence_path = tmp_path / "validation.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    result = _verify(bundle, "--evidence", evidence_path)
    assert result.returncode == 0, result.stderr

    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
    result = _verify(bundle, "--evidence", evidence_path)
    assert result.returncode != 0, result.stdout
    assert "does not bind to this release manifest" in result.stderr


def test_verifier_rejects_rehashed_confidential_workbook_with_support_count(tmp_path):
    bundle = _run_bundle(tmp_path, "private", release_profile="confidential", disclosure="complementary")
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr

    path = bundle / "crosstabs.xlsx"
    workbook = load_workbook(path)
    sheet = workbook["Crosstabs"]
    support_col = next(cell.column for cell in sheet[4] if cell.value == "Valid n")
    sheet.cell(5, support_col, 33)
    workbook.save(path)
    workbook.close()
    _update_artifact_hash(bundle, "crosstabs.xlsx")

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "Confidential workbook exposes support fields" in result.stderr
