import csv
import hashlib
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DISTRICT = "\u4e2d\u592e\u5340"


def wave_args(bundle, formats):
    return [
        "run-wave", "--input", str(EXAMPLES / "wave.csv"),
        "--margins", str(EXAMPLES / "wave-margins.csv"),
        "--config", str(EXAMPLES / "wave.json"), "--output", str(bundle), "--formats", formats,
    ]


@pytest.fixture
def survey(tmp_path):
    settings = json.loads((EXAMPLES / "report-supplied.json").read_text(encoding="utf-8"))
    settings.update(domains=["district"], reliability={
        "min_n": 2, "min_effective_n": 2, "min_degrees_of_freedom": 1, "max_ci_width": 1,
    })
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    respondents = tmp_path / "survey-export.csv"
    respondents.write_bytes((
        " STRATUM , PsU , BASE_WEIGHT , OUTCOME , District ,Collection channel\r\n"
        f'S1,P1,"1,200",1,{DISTRICT},phone\r\n\r\n'
        f'S1,P1,800,0,{DISTRICT},phone\r\n'
        f'S1,P2,"1,500",1,{DISTRICT},phone\r\n'
        f'S1,P2,500,0,{DISTRICT},phone\r\n'
        f'S1,P3,"1,000",1,{DISTRICT},phone\r\n'
        f'S1,P3,"1,000",0,{DISTRICT},phone\r\n'
        f'S1,P4,"1,300",1,{DISTRICT},phone\r\n'
        f'S1,P4,700,0,{DISTRICT},phone\r\n'
        f'S1,P4,"4,000",,{DISTRICT},phone\r\n'
    ).encode("utf-8-sig"))
    return respondents, ["run", "--input", str(respondents), "--config", str(config)]


def assert_artifacts(bundle, *filenames):
    assert {path.name for path in bundle.iterdir()} == {*filenames, "manifest.json"}
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    expected = []
    for filename in sorted(filenames):
        data = (bundle / filename).read_bytes()
        expected.append({"file": filename, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    assert manifest["artifacts"] == expected


def test_csv_and_workbook_preserve_dirty_survey_labels_and_estimates(tmp_path, capsys, survey):
    _, args = survey
    bundle = tmp_path / "reports"
    assert main([*args, "--output", str(bundle), "--formats", "csv, XLSX, csv"]) == 0
    assert_artifacts(bundle, "crosstabs.xlsx", "estimates.csv")
    assert capsys.readouterr().out.splitlines()[:2] == [
        "Precision screening kept 2 of 2 cells.",
        f"Open {bundle / 'crosstabs.xlsx'} to review the estimates.",
    ]
    with (bundle / "estimates.csv").open(encoding="utf-8", newline="") as source:
        overall, district = csv.DictReader(source)
    assert district["domain"] == DISTRICT
    # Four PSUs contribute 2,000 units each. The 4,000-unit row has no outcome.
    for row in (overall, district):
        assert int(row["n"]) == 8
        assert float(row["weighted_base"]) == 8000
        assert float(row["estimate"]) == pytest.approx((1200 + 1500 + 1000 + 1300) / 8000)
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        assert (DISTRICT, 0.625) in list(
            workbook["Crosstabs"].iter_rows(min_row=5, min_col=2, max_col=3, values_only=True)
        )
    finally:
        workbook.close()


def test_html_only_preserves_labels_outside_pdf_font(tmp_path, capsys, survey):
    _, args = survey
    bundle = tmp_path / "reports"
    assert main([*args, "--output", str(bundle), "--formats", "html"]) == 0
    assert_artifacts(bundle, "crosstabs.html", "board-summary.html")
    assert DISTRICT in (bundle / "crosstabs.html").read_text(encoding="utf-8")
    assert str(bundle / "crosstabs.html") in capsys.readouterr().out.splitlines()[1]


def test_requested_pdf_rejects_unsupported_glyph_without_partial_bundle(tmp_path, capsys, survey):
    _, args = survey
    bundle = tmp_path / "reports"
    assert main([*args, "--output", str(bundle), "--formats", "csv,pdf"]) == 2
    output = capsys.readouterr()
    assert not output.out
    assert "The PDF font cannot display characters in the category label" in output.err
    assert not bundle.exists()


@pytest.mark.parametrize(("formats", "files", "board_note"), [
    ("csv", ("estimates.csv",), False),
    ("pdf", ("crosstabs.pdf", "board-summary.pdf"), True),
    ("pdf, HTML, PDF", ("crosstabs.html", "board-summary.html", "crosstabs.pdf", "board-summary.pdf"), True),
])
def test_wave_selects_formats_and_links_to_generated_estimates(tmp_path, capsys, formats, files, board_note):
    bundle = tmp_path / "wave"
    assert main(wave_args(bundle, formats)) == 0
    assert_artifacts(bundle, *files)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Precision screening kept 6 of 6 cells across 2 outcomes."
    assert str(bundle / files[0]) in lines[1]
    assert any("board brief covers only the first outcome" in line for line in lines) == board_note
    if "board-summary.pdf" in files:
        reader = PdfReader(bundle / "board-summary.pdf")
        assert len(reader.pages) == 1
        assert "Service satisfaction" in reader.pages[0].extract_text()


@pytest.mark.parametrize("formats", ["docx", "csv,,pdf", "csv,", "   "])
def test_formats_reject_invalid_values_at_argument_parsing(tmp_path, capsys, formats):
    bundle = tmp_path / "wave"
    with pytest.raises(SystemExit) as error:
        main(wave_args(bundle, formats))
    assert error.value.code == 2
    assert "argument --formats:" in capsys.readouterr().err
    assert not bundle.exists()


@pytest.mark.parametrize(("original", "changed", "location", "guidance"), [
    (" OUTCOME ", " Response ", "line 1, column 'outcome'", "missing required column"),
    ('"1,500"', '"1,50"', "line 5, column 'base_weight'", "finite positive number"),
])
def test_selected_format_reports_csv_filename_and_bad_field(
    tmp_path, capsys, survey, original, changed, location, guidance,
):
    respondents, args = survey
    respondents.write_bytes(respondents.read_bytes().replace(original.encode(), changed.encode(), 1))
    bundle = tmp_path / "reports"
    assert main([*args, "--output", str(bundle), "--formats", "csv"]) == 2
    error = capsys.readouterr().err
    assert respondents.name in error
    assert location in error
    assert guidance in error
    assert not bundle.exists()
