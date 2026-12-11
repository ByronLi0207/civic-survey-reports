import codecs
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from surveykit.cli import main
from surveykit.reports import HTML_STYLES, write_reports


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
VERIFY = ROOT / "scripts" / "verify_bundle.py"


def _run_bundle(tmp_path, name, *, input_csv=None, formats="xlsx,pdf,csv,html", **settings):
    config = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    config.setdefault("disclosure", "precision")
    config.update(settings)
    if config.get("release_profile") == "confidential" and "approved_levels" not in config:
        fixture_levels = {
            "age_group": ["18-39", "40+"],
            "sex": ["Female", "Male"],
            "service_area": ["Main service area", "Small service area"],
        }
        factors = {factor for group in config["domains"] for factor in ([group] if isinstance(group, str) else group)}
        config["approved_levels"] = {factor: fixture_levels[factor] for factor in sorted(factors)}
    margins_option = ["--margins", str(EXAMPLES / "margins.csv")]
    if config.get("weighting") == "supplied":
        config.pop("margins_source")
        margins_option = []
    config_path = tmp_path / f"{name}.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / name
    assert main([
        "run", "--input", str(input_csv or EXAMPLES / "quarter.csv"), *margins_option,
        "--config", str(config_path), "--formats", formats, "--output", str(output),
    ]) == 0
    return output


@pytest.fixture
def bundle(tmp_path):
    return _run_bundle(tmp_path, "quarter", chart_table="age_group")


def _verify(bundle):
    return subprocess.run(
        [sys.executable, str(VERIFY), str(bundle)],
        cwd=ROOT, encoding="utf-8", capture_output=True, check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def _update_artifact_hash(bundle, filename):
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    content = (bundle / filename).read_bytes()
    entry = next(item for item in manifest["artifacts"] if item["file"] == filename)
    entry.update(sha256=hashlib.sha256(content).hexdigest(), bytes=len(content))
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_verifier_joins_sorted_workbook_by_cell_id_and_checks_reasons(bundle):
    path = bundle / "crosstabs.xlsx"
    workbook = load_workbook(path)
    sheet = workbook["Crosstabs"]
    rows = list(sheet.values)[4:]
    for number, row in enumerate(reversed(rows), 5):
        for column, value in enumerate(row, 1):
            sheet.cell(number, column).value = value
    workbook.save(path)
    _update_artifact_hash(bundle, path.name)
    check = _verify(bundle)
    assert check.returncode == 0, check.stderr

    withheld = next(number for number in range(5, sheet.max_row + 1) if sheet.cell(number, 13).value == "Suppressed")
    sheet.cell(withheld, 14).value = "Incorrect reason"
    workbook.save(path)
    workbook.close()
    _update_artifact_hash(bundle, path.name)
    check = _verify(bundle)
    assert check.returncode == 1
    assert "Workbook and CSV labels, statuses or reasons differ" in check.stderr


def test_verifier_detects_a_rehashed_board_with_the_wrong_headline(bundle):
    path = bundle / "board-summary.pdf"
    fake = Canvas(str(path), invariant=1)
    fake.drawString(50, 500, "Overall estimate 99.9%")
    fake.showPage()
    fake.save()
    _update_artifact_hash(bundle, path.name)
    check = _verify(bundle)
    assert check.returncode == 1
    assert "Board summary and CSV headline or subgroup counts differ" in check.stderr


@pytest.mark.parametrize("formats", ["xlsx,csv", "csv", "xlsx", "pdf", "html", "csv,pdf", "csv,html"])
def test_verifier_checks_selected_formats(tmp_path, formats):
    bundle = tmp_path / "tables"
    config, responses = "report-tables.json", "service-area-tables.csv"
    if "pdf" in formats:
        config, responses = "report-supplied.json", "quarter.csv"
    assert main([
        "run", "--input", str(EXAMPLES / responses),
        "--config", str(EXAMPLES / config), "--formats", formats, "--output", str(bundle),
    ]) == 0
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr
    if "csv" in formats:
        assert result.stdout.startswith("Verified bundle tables:")
    else:
        assert result.stdout.startswith("Checked bundle tables:")
        assert "no CSV for estimate comparisons" in result.stdout

    item = next(path for path in sorted(bundle.iterdir()) if path.name != "manifest.json")
    with item.open("ab") as stream:
        stream.write(b"changed")
    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert f"Integrity check failed for {item.name}" in result.stderr


def test_verifier_accepts_rehashed_html_with_different_css(bundle):
    path = bundle / "board-summary.html"
    original = path.read_text(encoding="utf-8")
    assert f"<style>{HTML_STYLES}</style>" in original
    updated = original.replace("background: #fff", "background: #fdfdfd", 1)
    assert updated != original
    path.write_text(updated, encoding="utf-8")
    _update_artifact_hash(bundle, path.name)

    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


def test_verifier_accepts_rehashed_csv_with_bom(bundle):
    path = bundle / "estimates.csv"
    path.write_bytes(codecs.BOM_UTF8 + path.read_bytes())
    _update_artifact_hash(bundle, path.name)

    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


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


@pytest.mark.parametrize(
    ("weight", "population", "display"), [(8e299, 1.6e300, "1.60e+300"), (5e-101, 1e-100, "1.00e-100")],
)
def test_calibration_totals_use_compact_numbers_and_verify(tmp_path, weight, population, display):
    respondents = tmp_path / "respondents.csv"
    respondents.write_text(
        "stratum,psu,base_weight,outcome,service_area\n"
        f"Pilot,Block A,{weight},0,North\nPilot,Block B,{weight},1,North\n",
        encoding="utf-8",
    )
    margins = tmp_path / "margins.csv"
    margins.write_text(f"factor,level,target\nservice_area,North,{population}\n", encoding="utf-8")
    settings = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    settings["domains"] = ["service_area"]
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    bundle = tmp_path / "output"

    assert main([
        "run", "--input", str(respondents), "--margins", str(margins),
        "--config", str(config), "--output", str(bundle),
    ]) == 0
    assert (bundle / "crosstabs.html").read_text(encoding="utf-8").count(f">{display}<") == 3
    pdf = PdfReader(bundle / "crosstabs.pdf")
    assert sum(page.extract_text().count(display) for page in pdf.pages) == 3
    book = load_workbook(bundle / "crosstabs.xlsx")
    try:
        for cell in book["Calibration"]["C5:E5"][0]:
            assert cell.value == pytest.approx(population, rel=1e-12, abs=0)
            assert cell.number_format == "0.00E+00"
        assert book["Crosstabs"]["K5"].number_format == "0.00E+00"
    finally:
        book.close()
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def zone_bundle(tmp_path):
    respondents = tmp_path / "zones.csv"
    factors = ("service_zone", "service zone")
    with (EXAMPLES / "quarter.csv").open(newline="", encoding="utf-8") as source:
        with respondents.open("w", newline="", encoding="utf-8") as output:
            reader = csv.DictReader(source)
            writer = csv.DictWriter(output, fieldnames=[*reader.fieldnames, *factors])
            writer.writeheader()
            for row in reader:
                row["service_zone"] = "North" if row["age_group"] == "18-39" else "South"
                row["service zone"] = "North" if row["sex"] == "Male" else "South"
                writer.writerow(row)
    margins = tmp_path / "zones-margins.csv"
    margins.write_text(
        "factor,level,target\nservice_zone,North,4000\nservice_zone,South,6000\n"
        "service zone,North,4800\nservice zone,South,5200\n",
        encoding="utf-8",
    )
    settings = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    settings["domains"] = factors
    config = tmp_path / "zones.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    bundle = tmp_path / "zones"
    assert main([
        "run", "--input", str(respondents), "--margins", str(margins),
        "--config", str(config), "--output", str(bundle),
    ]) == 0
    return bundle


def test_calibration_preserves_distinct_factor_names(zone_bundle):
    book = load_workbook(zone_bundle / "crosstabs.xlsx", read_only=True)
    try:
        rows = book["Calibration"].iter_rows(min_row=5, max_row=8, values_only=True)
        assert [(row[0], row[1], row[3]) for row in rows] == [
            ("service_zone", "North", 4000), ("service_zone", "South", 6000),
            ("service zone", "North", 4800), ("service zone", "South", 5200),
        ]
    finally:
        book.close()
    html = (zone_bundle / "crosstabs.html").read_text(encoding="utf-8")
    calibration = html.rsplit("Calibration to population totals", 1)[1]
    assert '<th scope="row">service_zone</th><td>North</td>' in calibration
    assert '<th scope="row">service zone</th><td>North</td>' in calibration
    pdf = PdfReader(zone_bundle / "crosstabs.pdf")
    calibration = "\n".join(page.extract_text() for page in pdf.pages).rsplit("Calibration to population totals", 1)[1]
    assert "service_zone\nNorth" in calibration
    assert "service zone\nNorth" in calibration
    result = _verify(zone_bundle)
    assert result.returncode == 0, result.stderr


def test_verifier_rejects_rehashed_ambiguous_calibration_factors(zone_bundle):
    path = zone_bundle / "crosstabs.xlsx"
    book = load_workbook(path)
    sheet = book["Calibration"]
    for row in range(5, 9):
        sheet.cell(row, 1, "Service zone")
    book.save(path)
    book.close()
    _update_artifact_hash(zone_bundle, path.name)

    result = _verify(zone_bundle)
    assert result.returncode != 0, result.stdout
    assert "crosstabs.xlsx, row 5, column 'Factor'" in result.stderr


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
    if damage == "margin":
        assert "crosstabs.xlsx, row 5, column 'Target'" in result.stderr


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


def test_crosstab_pdf_preserves_full_population_and_period_on_every_page(tmp_path):
    population = (
        "Adults living in the North, Central, South, and Lakeside service districts "
        "who were eligible for the household health survey"
    )
    period = "October through December 2026 (Q4)"
    bundle = _run_bundle(tmp_path, "full-scope", population=population, period=period)
    pages = PdfReader(bundle / "crosstabs.pdf").pages
    assert len(pages) > 1
    for page in pages:
        text = " ".join(page.extract_text().split())
        assert f"Population: {population}" in text
        assert f"Reporting period: {period}" in text
    result = _verify(bundle)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("filename", "formats"), [
    ("board-summary.pdf", "pdf"), ("crosstabs.pdf", "pdf"), ("crosstabs.pdf", "pdf,csv"),
])
def test_verifier_rejects_rehashed_pdf_with_wrong_period(tmp_path, filename, formats):
    bundle = _run_bundle(tmp_path, "quarter", formats=formats)
    other = _run_bundle(tmp_path, "wrong-period", formats=formats, period="April through June 2026")
    (bundle / filename).write_bytes((other / filename).read_bytes())
    _update_artifact_hash(bundle, filename)

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "reporting period differs" in result.stderr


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


@pytest.mark.parametrize(
    ("filename", "old", "new"),
    [
        ("board-summary.html", r"<dd>([0-9.]+)%</dd>", "<dd>99.9%</dd>"),
        ("board-summary.html", r"<td>([0-9.]+)%</td>", "<td>99.9%</td>"),
        ("crosstabs.html", r"<td>([0-9.]+)%</td>", "<td>99.9%</td>"),
        ("crosstabs.html", "Suppressed.", "Published."),
    ],
)
def test_verifier_rejects_rehashed_html_drift(bundle, filename, old, new):
    path = bundle / filename
    original = path.read_text(encoding="utf-8")
    modified, substitutions = re.subn(old, new, original, count=1)
    assert substitutions == 1 and modified != original
    path.write_text(modified, encoding="utf-8")
    _update_artifact_hash(bundle, filename)

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "HTML" in result.stderr


@pytest.mark.parametrize("artifact", ["board-summary.html", "crosstabs.html"])
def test_verifier_rejects_rehashed_confidential_html_support_count(tmp_path, artifact):
    bundle = _run_bundle(tmp_path, "private", release_profile="confidential", disclosure="complementary")
    path = bundle / artifact
    content = path.read_text(encoding="utf-8")
    old = "<dt>Valid responses</dt><dd>-</dd>" if artifact == "board-summary.html" else "<td>-</td>"
    assert old in content
    path.write_text(content.replace(old, old.replace(">-<", ">33<"), 1), encoding="utf-8")
    _update_artifact_hash(bundle, artifact)

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "HTML" in result.stderr


@pytest.mark.parametrize("kind", ["sidecar", "subdirectory", "symlink"])
def test_verifier_rejects_unlisted_confidential_members(tmp_path, kind):
    bundle = _run_bundle(tmp_path, "private", release_profile="confidential", disclosure="complementary")
    if kind == "subdirectory":
        (bundle / "analyst").mkdir()
    elif kind == "symlink":
        target = bundle / "board-summary.html"
        outside = tmp_path / target.name
        target.rename(outside)
        try:
            target.symlink_to(outside)
        except OSError:
            pytest.skip("Creating a symlink is unavailable in this environment")
    else:
        (bundle / "diagnostics.json").write_text("{}", encoding="utf-8")

    result = _verify(bundle)
    assert result.returncode != 0, result.stdout
    assert "directory" in result.stderr.lower() or "symlink" in result.stderr.lower()
