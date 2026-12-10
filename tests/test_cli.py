import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from surveykit.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def call_custom(output, *, config=None, respondents=None, margins=None):
    return main([
        "run", "--input", str(respondents or EXAMPLES / "quarter.csv"),
        "--margins", str(margins or EXAMPLES / "margins.csv"),
        "--config", str(config or EXAMPLES / "report.json"),
        "--output", str(output),
    ])


def test_custom_input_emits_complete_linked_bundle(tmp_path):
    path = tmp_path / "quarter"
    assert call_custom(path) == 0
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["format_version"] == 4
    assert manifest["software"]["version"]
    assert manifest["analysis"]["domains"] == [
        ["age_group"], ["sex"], ["age_group", "sex"], ["service_area"],
    ]
    assert manifest["analysis"]["disclosure"] == "precision"
    assert manifest["analysis"]["weighting"] == "raking"
    assert manifest["calibration"]["adjustment_factors"]["min"] > 0
    assert manifest["inputs"]["respondents"]["rows"] == 96
    assert len(manifest["inputs"]["respondents"]["sha256"]) == 64
    assert manifest["calibration"]["max_relative_error"] < 1e-8
    assert {entry["file"] for entry in manifest["artifacts"]} == {
        "board-summary.pdf", "board-summary.html", "crosstabs.pdf", "crosstabs.html", "crosstabs.xlsx", "estimates.csv",
    }
    assert len(PdfReader(path / "board-summary.pdf").pages) == 1
    assert load_workbook(path / "crosstabs.xlsx", read_only=True).sheetnames
    with (path / "estimates.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["table"] == "Overall"
    assert float(rows[0]["estimate"]) > 0
    held = [row for row in rows if row["status"] != "publishable"]
    assert held and all(not row["estimate"] and not row["margin_of_error"] for row in held)


@pytest.mark.parametrize(
    "settings, conclusion",
    [
        ("report.json", "Precision screening kept 6 of 11 cells."),
        ("report-complementary.json", "Precision and disclosure screening kept 5 of 11 cells."),
    ],
)
def test_run_explains_screening_and_separate_disclosure_review(tmp_path, capsys, settings, conclusion):
    bundle = tmp_path / "quarter"
    assert call_custom(bundle, config=EXAMPLES / settings) == 0
    assert capsys.readouterr().out.splitlines() == [
        conclusion,
        f"Open {bundle / 'crosstabs.xlsx'} to review the estimates.",
        "Public sharing requires a separate disclosure review.",
        f"See {bundle / 'manifest.json'} for the file list.",
    ]


def test_workbook_reports_screening_width_in_percentage_points(tmp_path):
    bundle = tmp_path / "quarter"
    assert call_custom(bundle) == 0
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        assert any(
            "The maximum untrimmed interval width in percentage points is 30." in details
            for topic, details in workbook["Notes"].values
            if topic == "Analysis note"
        )
    finally:
        workbook.close()


def test_run_identifies_unsupported_title_and_leaves_no_partial_reports(tmp_path, capsys):
    settings = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    settings["title"] = "\u5e02\u6c11\u670d\u52d9\u8abf\u67e5"
    config = tmp_path / "report.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, config=config) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "No report files were written." in result.err
    assert "The PDF font cannot display characters in the report title" in result.err
    assert "Replace those characters in the report title and rerun." in result.err
    assert list(tmp_path.iterdir()) == [config]


def test_run_reports_xlsx_control_character_in_source_settings(tmp_path, capsys):
    settings = json.loads((EXAMPLES / "report-supplied.json").read_text(encoding="utf-8"))
    settings["title"] = "Library access\u000bOctober-November 2026"
    config = tmp_path / "paste.json"
    config.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    bundle = tmp_path / "paste"
    args = [
        "run", "--input", str(EXAMPLES / "quarter.csv"), "--config", str(config),
        "--output", str(bundle), "--formats",
    ]

    assert main([*args, "xlsx,csv"]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "paste.json' line 2, column 27" in result.err
    assert "field 'title'" in result.err
    assert "U+000B" in result.err
    assert "remove it or replace it" in result.err
    assert not bundle.exists()

    assert main([*args, "csv"]) == 0
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["report"]["title"] == settings["title"]


def test_run_reports_xlsx_control_character_in_source_category(tmp_path, capsys):
    source = tmp_path / "respondents.csv"
    source.write_bytes((EXAMPLES / "quarter.csv").read_bytes().replace(b"Main service area", b"Main\x0c service area"))
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, respondents=source) == 2
    error = capsys.readouterr().err
    assert "respondents CSV 'respondents.csv' line 3, column 'service_area'" in error
    assert "U+000C" in error
    assert not bundle.exists()


def test_custom_input_accepts_spreadsheet_headers_and_named_extra_columns(tmp_path):
    clean = (EXAMPLES / "quarter.csv").read_text(encoding="utf-8")
    header, rows = clean.split("\n", 1)
    respondents = tmp_path / "respondents.csv"
    dirty_header = ",".join(f" {name.upper()} " for name in header.split(","))
    dirty_rows = rows.replace("S1,P1,78,", 'S1,P1,"1,078",', 1).splitlines()
    dirty_rows[0] = dirty_rows[0].replace(",1,", ",,", 1)
    respondent_lines = [f"{dirty_header},Collection channel", ""]
    respondent_lines.extend(f"{row},phone" for row in dirty_rows)
    respondents.write_bytes("\r\n".join(respondent_lines).encode("utf-8-sig"))
    margins = tmp_path / "controls.csv"
    margins.write_bytes((
        'FACTOR, Level , TARGET ,Source notes\r\n'
        'age_group,18-39,"4,000",Staff estimate\r\n\r\n'
        'age_group,40+,"6,000",\r\nsex,Female,"5,200",\r\nsex,Male,"4,800",\r\n'
    ).encode("utf-8-sig"))
    settings = tmp_path / "report.json"
    settings.write_text(
        (EXAMPLES / "report.json").read_text(encoding="utf-8").replace('"service_area"', '"Service_Area"'),
        encoding="utf-8",
    )

    bundle = tmp_path / "quarter"
    assert call_custom(bundle, config=settings, respondents=respondents, margins=margins) == 0
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["inputs"]["respondents"]["rows"] == len(dirty_rows)
    assert manifest["analysis"]["domains"][-1] == ["Service_Area"]
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        assert next(csv.DictReader(stream))["n"] == str(sum(bool(row.split(",")[-2]) for row in dirty_rows))


@pytest.mark.parametrize(
    "content, expected",
    [
        (
            b"Stratum,STRATUM,psu,base_weight,outcome\r\nS1,S1,P1,10,1\r\n",
            "line 1, column 'stratum': ambiguous header",
        ),
        (
            b"stratum,psu,base_weight,outcome\r\nS1,P1,10,1\r\nS1,P2,10,\xe9\r\n",
            "line 3, text column 10: invalid UTF-8; export the file as UTF-8 CSV",
        ),
        (
            b'stratum,psu,base_weight,outcome,note\r\nS1,P1,10,1,"first\r\nline"\r\n\r\n'
            b'S1,P2,"1,020"x,1,bad\r\n',
            "line 5, column 3: malformed CSV record",
        ),
        (
            b'stratum,psu,base_weight,outcome,note\r\nS1,P1,10,1,"first\r\nline"\r\n\r\n'
            b'S1,P2,10,1,"unclosed\r\n',
            "line 5, column 5: malformed CSV record",
        ),
        (
            b'stratum,psu,base_weight,outcome,age_group,sex,service_area\r\n'
            b'S1,P1,10,1,18-39,Male,Main\r\n\r\nS1,P2,10,1,,Female,Main\r\n',
            "line 4, column 'age_group': enter a category label",
        ),
    ],
)
def test_custom_input_reports_spreadsheet_error_location(tmp_path, capsys, content, expected):
    respondents = tmp_path / "respondents.csv"
    respondents.write_bytes(content)
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, respondents=respondents) == 2
    assert f"respondents CSV {respondents.name!r} {expected}" in capsys.readouterr().err
    assert not bundle.exists()


def test_run_rejects_psu_labels_that_differ_only_in_surrounding_space(tmp_path, capsys):
    respondents = tmp_path / "psu.csv"
    respondents.write_text((EXAMPLES / "quarter.csv").read_text().replace(",P1,", ',"P1 ",', 1))
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, respondents=respondents) == 2
    error = capsys.readouterr().err
    assert "psu.csv' line 3, column 'psu'" in error
    assert "'P1 '" in error and "'P1'" in error
    assert "line 2" in error
    assert "use identical labels for the same group and distinctly named labels for different groups" in error
    assert not bundle.exists()


def test_csv_preserves_text_labels_with_unambiguous_spaces(tmp_path):
    from surveykit.cli import read_margins, read_respondents

    respondents = (
        b'stratum,psu,base_weight,outcome,service_area\n'
        b'"S1 ","P1 ", 125 , 1.0 ," North "\n'
        b'S2,P1,100,0," North "\n'
    )
    frame = read_respondents(respondents, factors=("service_area",))
    assert frame[["stratum", "psu", "service_area"]].values.tolist() == [
        ["S1 ", "P1 ", " North "], ["S2", "P1", " North "],
    ]
    margins = tmp_path / "margins.csv"
    margins.write_text('factor,level,target\nservice_area," North ", 225 \n')
    assert read_margins(margins) == {"service_area": {" North ": 225}}


def test_confidential_run_rejects_spaced_variant_of_approved_label(tmp_path, capsys):
    respondents = tmp_path / "allowed.csv"
    respondents.write_text((EXAMPLES / "quarter.csv").read_text().replace(
        "Small service area", '"Small service area "', 1,
    ))
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, config=EXAMPLES / "report-confidential.json", respondents=respondents) == 2
    error = capsys.readouterr().err
    assert "allowed.csv' line 2, column 'service_area'" in error
    assert "match an approved_levels label exactly" in error
    assert "Small service area" not in error
    assert not bundle.exists()


@pytest.mark.parametrize(("text", "expected"), [
    ("1,250", 1250),
    ("12,480", 12480),
    ("123,456,789", 123456789),
    ("1,250.5", 1250.5),
    ("+1,250.5", 1250.5),
])
def test_csv_reads_grouped_weights_and_control_totals(tmp_path, text, expected):
    from surveykit.cli import read_margins, read_respondents

    respondents = f'stratum,psu,base_weight,outcome\nS1,P1,"{text}",1\n'.encode("ascii")
    assert read_respondents(respondents)["base_weight"].tolist() == [expected]

    margins = tmp_path / "margins.csv"
    margins.write_text(f'factor,level,target\nservice_area,North,"{text}"\n', encoding="utf-8")
    assert read_margins(margins) == {"service_area": {"North": expected}}


@pytest.mark.parametrize("text", ["0,125", "01,250", "1,25", "12,34,567", "1,2500", "1234,567"])
def test_run_rejects_invalid_weight_comma_grouping(tmp_path, capsys, text):
    respondents = tmp_path / "comma.csv"
    respondents.write_text((EXAMPLES / "quarter.csv").read_text().replace(",78,", f',"{text}",', 1))
    bundle = tmp_path / "quarter"

    assert main([
        "run", "--input", str(respondents), "--config", str(EXAMPLES / "report-supplied.json"),
        "--formats", "csv", "--output", str(bundle),
    ]) == 2
    error = capsys.readouterr().err
    assert "comma.csv' line 2, column 'base_weight'" in error
    assert "use a decimal point" in error
    assert 'thousands commas as in "1,250"' in error
    assert not bundle.exists()


@pytest.mark.parametrize("value", ["1.0000000000000001", "1e-400"])
def test_run_rejects_outcome_that_only_rounds_to_binary_value(tmp_path, capsys, value):
    respondents = tmp_path / "outcome.csv"
    respondents.write_text((EXAMPLES / "quarter.csv").read_text().replace(
        ",0,Main service area", f",{value},Main service area", 1,
    ))
    bundle = tmp_path / "quarter"

    assert call_custom(bundle, respondents=respondents) == 2
    error = capsys.readouterr().err
    assert "outcome.csv' line 3, column 'outcome'" in error
    assert "enter exactly 0 or 1 or leave the field blank" in error
    assert not bundle.exists()


@pytest.mark.parametrize("low", ["3e-324", "1e-400"])
def test_run_rejects_weights_too_small_for_reliable_floats(tmp_path, capsys, low):
    respondents = tmp_path / "tiny.csv"
    with respondents.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["stratum", "psu", "base_weight", "outcome"])
        writer.writerows(("S1", f"P{i}", low if i < 40 else "7e-324", int(i >= 40)) for i in range(80))
    settings = json.loads((EXAMPLES / "report-supplied.json").read_text())
    settings["domains"] = []
    config = tmp_path / "tiny.json"
    config.write_text(json.dumps(settings))
    bundle = tmp_path / "quarter"

    assert main([
        "run", "--input", str(respondents), "--config", str(config),
        "--formats", "csv", "--output", str(bundle),
    ]) == 2
    error = capsys.readouterr().err
    assert "tiny.csv' line 2, column 'base_weight'" in error
    assert "too small" in error
    assert "rescale" in error
    assert not bundle.exists()


def test_existing_output_and_bad_config_are_safe(tmp_path, capsys):
    existing = tmp_path / "existing"
    existing.mkdir()
    prior = existing / "prior"
    prior.write_text("keep this")
    assert call_custom(existing) == 2
    assert "output directory already exists" in capsys.readouterr().err
    assert prior.read_text() == "keep this"

    config = tmp_path / "report.json"
    config.write_text('{"title":"Example","typo":true}')
    destination = tmp_path / "failed"
    assert call_custom(destination, config=config) == 2
    assert "unsupported report settings: typo" in capsys.readouterr().err
    assert not destination.exists()


@pytest.mark.parametrize(
    "key, replacement",
    [
        ("disclosure", '"disclosure": "complementary", "disclosure": "precision"'),
        ("weighting", '"weighting": "supplied", "weighting": "raking"'),
        ("min_n", '"reliability": {"min_n": 50, "min_n": 30}'),
    ],
)
def test_settings_reject_duplicate_json_keys(tmp_path, capsys, key, replacement):
    original = json.loads((EXAMPLES / "report.json").read_text(encoding="utf-8"))
    original.pop("disclosure")
    if key != "disclosure":
        original["disclosure"] = "precision"
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(original)[:-1] + ", " + replacement + "}", encoding="utf-8")
    target = tmp_path / "duplicate"

    assert call_custom(target, config=config) == 2
    assert f"Duplicate report settings key '{key}'" in capsys.readouterr().err
    assert not target.exists()


def test_bad_margins_reject_duplicate_instead_of_overwriting(tmp_path):
    from surveykit.cli import read_margins

    margins = tmp_path / "margins.csv"
    margins.write_text("factor,level,target\nage,Adult,100\nage,Adult,110\n")
    with pytest.raises(ValueError, match="duplicate margin"):
        read_margins(margins)


def test_mismatched_margin_totals_name_both_factors_and_the_target_column(tmp_path, capsys):
    controls = tmp_path / "controls.csv"
    controls.write_text("factor,level,target\nage_group,18-39,4000\nage_group,40+,6000\nsex,Female,5200\n")
    output = tmp_path / "quarter"

    assert call_custom(output, margins=controls) == 2
    error = capsys.readouterr().err
    assert "'age_group' totals 10000" in error
    assert "'sex' totals 5200" in error
    assert "'target' column" in error
    assert not output.exists()


def test_chart_setting_resolves_raw_table_and_rejects_unknown_table(tmp_path, capsys):
    settings = json.loads((EXAMPLES / "report.json").read_text())
    settings["chart_table"] = ["sex"]
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings))
    path = tmp_path / "with-chart"
    assert call_custom(path, config=config) == 0
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["analysis"]["chart_table"] == ["sex"]
    assert "\nSex\nWeighted estimates" in PdfReader(path / "board-summary.pdf").pages[0].extract_text()

    settings["chart_table"] = "unknown"
    config.write_text(json.dumps(settings))
    assert call_custom(tmp_path / "invalid-chart", config=config) == 2
    assert "chart_table must match" in capsys.readouterr().err
    assert not (tmp_path / "invalid-chart").exists()


def test_complementary_policy_reaches_all_exports(tmp_path):
    settings = json.loads((EXAMPLES / "report.json").read_text())
    settings.update(domains=["service_area"], disclosure="complementary")
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings))
    path = tmp_path / "protected"
    assert call_custom(path, config=config) == 0
    with (path / "estimates.csv").open(newline="") as stream:
        rows = {row["domain"]: row for row in csv.DictReader(stream)}
    assert rows["All respondents"]["status"] == "publishable"
    assert rows["Main service area"]["status"] == "unreliable"
    assert "Complementary suppression" in rows["Main service area"]["reasons"]
    assert not rows["Main service area"]["estimate"]
    assert not rows["Small service area"]["estimate"]
    workbook = load_workbook(path / "crosstabs.xlsx", read_only=True)
    try:
        values = list(workbook["Crosstabs"].values)
        records = {row[1]: dict(zip(values[3], row)) for row in values[4:]}
        assert records["Main service area"]["Estimate"] is None
        assert "Complementary suppression" in records["Main service area"]["Reason"]
    finally:
        workbook.close()
    report = "\n".join(page.extract_text() for page in PdfReader(path / "crosstabs.pdf").pages)
    assert "Complementary suppression" in report


def test_fractional_precision_limit_is_reported_without_integer_rounding(tmp_path):
    settings = json.loads((EXAMPLES / "report.json").read_text())
    settings["reliability"] = {"max_ci_width": 0.005}
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings))
    path = tmp_path / "strict-width"
    assert call_custom(path, config=config) == 0
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["release_rules"]["max_ci_width"] == 0.005
    assert any(
        "maximum untrimmed interval width in percentage points is 0.5." in note
        for note in manifest["report"]["analysis_notes"]
    )
    with (path / "estimates.csv").open(newline="") as stream:
        assert "95% interval width exceeds 0.5 percentage points" in next(csv.DictReader(stream))["reasons"]


def test_supplied_approved_weights_are_preserved_and_require_no_controls(tmp_path, capsys):
    settings = json.loads((EXAMPLES / "report.json").read_text())
    settings.pop("margins_source")
    settings.pop("domains")
    settings.update(weighting="supplied", weights_source="Approved survey weights")
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings))
    path = tmp_path / "supplied"
    args = [
        "run", "--input", str(EXAMPLES / "quarter.csv"), "--config", str(config), "--output", str(path),
    ]
    assert main(args) == 0
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["calibration"] is None
    assert manifest["analysis"]["weighting"] == "supplied"
    assert manifest["analysis"]["chart_table"] is None
    assert manifest["report"]["weights_source"] == "Approved survey weights"
    assert "controls" not in manifest["inputs"]
    assert capsys.readouterr().out.splitlines()[0] == "Precision screening kept 1 of 1 cell."

    with (EXAMPLES / "quarter.csv").open(newline="") as stream:
        valid = [row for row in csv.DictReader(stream) if row["outcome"] != ""]
    base = sum(float(row["base_weight"]) for row in valid)
    numerator = sum(float(row["base_weight"]) * float(row["outcome"]) for row in valid)
    with (path / "estimates.csv").open(newline="") as stream:
        row, = list(csv.DictReader(stream))
    assert float(row["weighted_base"]) == pytest.approx(base)
    assert float(row["estimate"]) == pytest.approx(numerator / base)
    workbook = load_workbook(path / "crosstabs.xlsx", read_only=True)
    assert "Calibration" not in workbook.sheetnames
    workbook.close()

    assert call_custom(tmp_path / "margins-conflict", config=config) == 2
    assert "--margins is only used with raking" in capsys.readouterr().err


def sync_artifact_hash(bundle, filename):
    content = (bundle / filename).read_bytes()
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text())
    item = next(item for item in manifest["artifacts"] if item["file"] == filename)
    item.update(bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
    path.write_text(json.dumps(manifest))


def verify_bundle(bundle):
    script = EXAMPLES.parent / "scripts" / "verify_bundle.py"
    return subprocess.run(
        [sys.executable, str(script), str(bundle)], capture_output=True, text=True, check=False,
    )


def test_verifier_joins_sorted_workbook_by_cell_id_and_checks_reasons(tmp_path):
    bundle = tmp_path / "quarter"
    assert call_custom(bundle) == 0
    workbook_path = bundle / "crosstabs.xlsx"
    workbook = load_workbook(workbook_path)
    sheet = workbook["Crosstabs"]
    rows = list(sheet.values)[4:]
    for number, row in enumerate(reversed(rows), 5):
        for column, value in enumerate(row, 1):
            sheet.cell(number, column).value = value
    workbook.save(workbook_path)
    sync_artifact_hash(bundle, workbook_path.name)
    check = verify_bundle(bundle)
    assert check.returncode == 0, check.stderr

    withheld = next(number for number in range(5, sheet.max_row + 1) if sheet.cell(number, 13).value == "Suppressed")
    sheet.cell(withheld, 14).value = "Incorrect reason"
    workbook.save(workbook_path)
    workbook.close()
    sync_artifact_hash(bundle, workbook_path.name)
    check = verify_bundle(bundle)
    assert check.returncode == 1
    assert "Workbook and CSV labels, statuses or reasons differ" in check.stderr


def test_verifier_detects_a_rehashed_board_with_the_wrong_headline(tmp_path):
    bundle = tmp_path / "quarter"
    assert call_custom(bundle) == 0
    path = bundle / "board-summary.pdf"
    fake = Canvas(str(path), invariant=1)
    fake.drawString(50, 500, "Overall estimate 99.9%")
    fake.showPage()
    fake.save()
    sync_artifact_hash(bundle, path.name)
    check = verify_bundle(bundle)
    assert check.returncode == 1
    assert "Board summary and CSV headline or subgroup counts differ" in check.stderr
