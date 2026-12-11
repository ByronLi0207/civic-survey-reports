from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.reports import board_chart_display_rows, write_reports


def estimates():
    overall = {
        "table": "Overall",
        "domain": "All adults",
        "n": 231,
        "n_missing": 7,
        "weighted_base": 5_900,
        "estimate": 0.185,
        "standard_error": 0.025,
        "margin_of_error": 0.050,
        "lower": 0.135,
        "upper": 0.235,
        "effective_n": 169.2,
        "degrees_of_freedom": 28,
        "status": "publishable",
        "reasons": (),
    }
    return [
        overall,
        {**overall, "table": "Age group", "domain": "18-24"},
        {
            **overall,
            "table": "Age group",
            "domain": "=25+34",
            "n": 12,
            "estimate": 0.982,
            "status": "unreliable",
            "reasons": ("Fewer than 30 valid responses",),
        },
        {
            **overall,
            "table": "Age group",
            "domain": "35-44",
            "n": 0,
            "estimate": None,
            "status": "unavailable",
            "reasons": ("No valid responses",),
        },
    ]


def test_public_workbook_preserves_numeric_results_and_flags(tmp_path):
    files = write_reports(
        estimates(),
        {
            "population": "Example adults",
            "calibration": [
                {"factor": "age_group", "level": "18-24", "target": 125, "before": 140, "calibrated": 125}
            ],
        },
        tmp_path,
    )
    workbook = load_workbook(files["crosstabs_xlsx"])
    tab = workbook["Crosstabs"]
    values = list(tab.values)[3:]
    records = [dict(zip(values[0], row)) for row in values[1:]]
    assert records[0]["Estimate"] == 0.185
    assert records[0]["Margin of error (pp)"] == 5.0
    assert records[0]["Valid n"] == 231
    assert records[0]["Status"] == "Passed screening"
    for record in records[-2:]:
        for field in ("Estimate", "SE (pp)", "Margin of error (pp)", "CI lower", "CI upper"):
            assert record[field] is None
    assert records[2]["Status"] == "Suppressed"
    assert records[3]["Status"] == "Unavailable"
    assert tab["B7"].value == "=25+34"
    assert tab["B7"].data_type == "s"
    assert tab.freeze_panes == "C5"
    assert "CrosstabEstimates" in tab.tables
    assert 125 in list(workbook["Calibration"].values)[4]
    workbook.close()
    with ZipFile(files["crosstabs_xlsx"]) as archive:
        theme = fromstring(archive.read("xl/theme/theme1.xml"))
        assert all(value.isascii() for node in theme.iter() for value in node.attrib.values())


def test_report_attachments_distinguish_screening_from_public_sharing(tmp_path):
    files = write_reports(estimates(), {}, tmp_path, include_html=True)
    warning = "Public sharing requires a separate disclosure review."
    workbook = load_workbook(files["crosstabs_xlsx"], read_only=True)
    try:
        assert workbook["Crosstabs"]["M5"].value == "Passed screening"
        assert any(warning in row for row in workbook["Notes"].values)
    finally:
        workbook.close()
    for name in ("crosstabs_html", "board_summary_html"):
        html = files[name].read_text(encoding="utf-8")
        assert "Passed screening" in html
        assert "Published" not in html
        assert warning in html
    for name in ("crosstabs_pdf", "board_summary_pdf"):
        text = " ".join(" ".join(page.extract_text().split()) for page in PdfReader(files[name]).pages)
        assert warning in text
        assert "Published" not in text
        if name == "crosstabs_pdf":
            assert "Passed screening" in text


def test_workbook_displays_fractional_weighted_bases(tmp_path):
    rows = estimates()[:2]
    rows[0]["weighted_base"] = 125.58
    rows[1]["weighted_base"] = 0.001
    files = write_reports(rows, {}, tmp_path, include_pdf=False)
    workbook = load_workbook(files["crosstabs_xlsx"], read_only=True)
    try:
        tab = workbook["Crosstabs"]
        assert tab["K4"].value == "Weighted base"
        assert tab["K5"].value == 125.58
        assert tab["K5"].number_format == "#,##0.00"
        assert tab["K6"].value == 0.001
        assert tab["K6"].number_format == "0.00E+00"
    finally:
        workbook.close()


@pytest.mark.parametrize(
    ("field", "value", "label"),
    [
        ("weighted_base", 1.6e308, "Weighted base"),
        ("target", 1e-323, "Calibration totals"),
        ("adjustment", 1.6e308, "Weight adjustment factors"),
    ],
)
def test_reports_reject_weight_values_outside_the_xlsx_numeric_range(tmp_path, field, value, label):
    rows = estimates()
    calibration = {"factor": "age_group", "level": "18-24", "target": 125, "before": 140, "calibrated": 125}
    metadata = {"calibration": [calibration]}
    if field == "weighted_base":
        rows[0][field] = value
    elif field == "target":
        calibration[field] = value
    else:
        metadata["weight_adjustments"] = {"max": value}
    with pytest.raises(ValueError, match=rf"{label}.*XLSX numeric range.*weight units"):
        write_reports(rows, metadata, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_pdfs_preserve_suppression_and_board_fits_one_page(tmp_path):
    rows = estimates()
    rows += [
        {**rows[0], "table": "Age group x Sex", "domain": f"Group {index} & South"}
        for index in range(35)
    ]
    files = write_reports(
        rows,
        {"title": "Fair or poor health", "population": "Example adults", "period": "2024"},
        tmp_path,
    )
    board = PdfReader(files["board_summary_pdf"])
    assert len(board.pages) == 1
    board_text = board.pages[0].extract_text()
    assert "18.5%" in board_text
    assert "13.5% to 23.5%" in board_text
    assert "2 of 38 subgroup estimates withheld" in board_text
    assert "98.2%" not in board_text

    crosstabs = PdfReader(files["crosstabs_pdf"])
    assert len(crosstabs.pages) > 1
    page_text = [page.extract_text() for page in crosstabs.pages]
    full_text = "\n".join(page_text)
    assert "Group 34 & South" in full_text
    assert "Fewer than 30 valid responses" in " ".join(full_text.split())
    assert "98.2%" not in full_text
    assert "Unavailable" in full_text
    assert page_text[0].count("Margin") >= 1
    continuation_pages = [page for page in page_text if " & South" in page]
    assert len(continuation_pages) > 1
    assert all("Age group x Sex" in page and "CI lower" in page for page in continuation_pages)


def test_unreliable_overall_has_no_headline_estimate(tmp_path):
    row = {**estimates()[0], "status": "unreliable", "reasons": ("Unstable interval",)}
    files = write_reports([row], {"title": "Survey response"}, tmp_path)
    text = PdfReader(files["board_summary_pdf"]).pages[0].extract_text()
    assert "Withheld" in text
    assert "Unstable interval" in text
    assert "18.5%" not in text


def test_chart_and_workbook_follow_raw_table_and_cell_ids(tmp_path):
    base = estimates()[0]
    rows = [
        {**base, "table_id": "[]", "cell_id": "[[],[]]"},
        {
            **base, "table": "Overall (overall)", "domain": "Local survey group",
            "table_id": '["overall"]', "cell_id": '[["overall"],["Local survey group"]]',
        },
        {
            **base, "table": "Other group", "domain": "Different category",
            "table_id": '["other"]', "cell_id": '[["other"],["Different category"]]',
        },
    ]
    files = write_reports(rows, {"chart_table_id": '["overall"]'}, tmp_path)
    board = PdfReader(files["board_summary_pdf"]).pages[0].extract_text()
    assert "Overall (overall)" in board
    assert "Local survey group" in board
    assert "Different category" not in board
    assert "0 of 2 subgroup estimates withheld" in board

    workbook = load_workbook(files["crosstabs_xlsx"])
    tab = workbook["Crosstabs"]
    headings = [item.value for item in tab[4]]
    assert headings[-2:] == ["Table ID", "Cell ID"]
    assert tab.cell(6, 15).value == '["overall"]'
    assert tab.cell(6, 16).value == '[["overall"],["Local survey group"]]'
    workbook.close()


def test_board_rejects_explicit_aggregate_chart_selection(tmp_path):
    with pytest.raises(ValueError, match="chart_table_id.*subgroup"):
        write_reports(estimates(), {"chart_table_id": "[]"}, tmp_path)


def test_workbook_includes_calibration_adjustment_diagnostics(tmp_path):
    files = write_reports(
        estimates(),
        {
            "calibration": [{"factor": "age_group", "level": "18-24", "target": 125}],
            "weight_adjustments": {"min": 0.5, "p05": 0.8, "median": 1, "p95": 1.2, "max": 1.7},
        },
        tmp_path,
    )
    workbook = load_workbook(files["crosstabs_xlsx"])
    rows = list(workbook["Calibration"].values)
    assert any("Calibrated weight / starting weight" in row for row in rows)
    assert any(row[:5] == (0.5, 0.8, 1, 1.2, 1.7) for row in rows)
    workbook.close()


def test_embedded_pdf_fonts_preserve_utf8_labels_and_chart_intervals(tmp_path):
    label = "\u0141\u00f3d\u017a"
    rows = estimates()
    rows[1]["domain"] = label
    files = write_reports(
        rows,
        {"title": f"Health survey for {label}", "disclosure": "complementary", "weighting": "supplied"},
        tmp_path,
    )
    board = PdfReader(files["board_summary_pdf"]).pages[0]
    text = board.extract_text()
    assert f"{label}\n18.5%\n13.5% to 23.5%" in text
    assert "Release policy\nComplementary suppression" in text
    assert "Weighting method\nSupplied final weights" in text
    assert any(
        font.get_object().get("/FontDescriptor", {}).get("/FontFile2")
        for font in board["/Resources"]["/Font"].values()
    )
    crosstabs = PdfReader(files["crosstabs_pdf"])
    report = "\n".join(page.extract_text() for page in crosstabs.pages)
    assert label in report
    assert "Supplied final weights" in report
    assert "with calibration residuals" not in report
    workbook = load_workbook(files["crosstabs_xlsx"])
    assert workbook["Crosstabs"]["B6"].value == label
    assert "Calibration" not in workbook.sheetnames
    assert "Supplied final weights" in " ".join(
        str(cell) for row in workbook["Notes"].values for cell in row
    )
    workbook.close()


def test_pdf_rejects_missing_glyph_before_writing_artifacts(tmp_path):
    with pytest.raises(ValueError, match=r"PDF font cannot display characters in the report title.*U\+1F680"):
        write_reports(estimates(), {"title": "Survey \U0001F680"}, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_board_preserves_long_category_distinctions_and_reporting_period(tmp_path):
    overall, first, second, _ = estimates()
    common = "Survey respondents receiving the regional support package"
    first["domain"] = f"{common} in North district"
    second["domain"] = f"{common} in South district"
    population = (
        "Adults enrolled in the regional services program who completed a telephone "
        "interview and lived in a participating county"
    )
    files = write_reports(
        [overall, first, second],
        {"population": population, "period": "October to December 2025"},
        tmp_path,
    )
    pages = PdfReader(files["board_summary_pdf"]).pages
    assert len(pages) == 1
    board = " ".join(pages[0].extract_text().split())
    assert f"Population: {population}" in board
    assert "Reporting period: October to December 2025" in board
    assert "North district" in board and "South district" in board


def test_optional_html_has_semantic_tables_and_preserves_release_decisions(tmp_path):
    rows = estimates()
    rows[1]["domain"] = "Community <North>"
    files = write_reports(
        rows,
        {"title": "Fair or poor health", "population": "Example adults", "period": "2025"},
        tmp_path,
        include_html=True,
    )
    board = files["board_summary_html"].read_text(encoding="utf-8")
    crosstabs = files["crosstabs_html"].read_text(encoding="utf-8")
    for html in (board, crosstabs):
        assert '<html lang="en">' in html
        assert "<main>" in html
        assert "<caption>" in html
        assert '<th scope="col">' in html
        assert '<th scope="row">Community &lt;North&gt;</th>' in html
        assert "2025" in html
        assert "98.2%" not in html
        assert "Suppressed" in html
    assert "<td>13.5%</td><td>23.5%</td>" in board
    assert "Fewer than 30 valid responses" in crosstabs


def test_chart_labels_with_shared_edges_keep_distinct_row_numbers():
    _, first, second, _ = estimates()
    prefix = "Repeat this introductory category label "
    suffix = " with the same closing words for both categories"
    first["domain"] = f"{prefix}North{suffix}"
    second["domain"] = f"{prefix}South{suffix}"
    labels = [display[0] for display in board_chart_display_rows([first, second])]
    assert labels[0].startswith("1. ")
    assert labels[1].startswith("2. ")


def test_confidential_renderer_rejects_raw_diagnostics(tmp_path):
    with pytest.raises(ValueError, match="must be redacted before rendering"):
        write_reports(estimates(), {"release_profile": "confidential"}, tmp_path, include_html=True)
    assert list(tmp_path.iterdir()) == []


def test_reports_reject_oversized_category_labels_before_writing(tmp_path):
    rows = estimates()
    rows[1]["domain"] = ("Example respondent label " * 70)[:1540]
    with pytest.raises(ValueError, match="Category labels must be at most 240 characters") as error:
        write_reports(rows, {}, tmp_path)
    assert "Example respondent label" not in str(error.value)
    assert list(tmp_path.iterdir()) == []


def test_board_preserves_full_maximum_length_cli_text(tmp_path):
    metadata = {
        "title": "W" * 150 + " Title end",
        "population": "M" * 150 + " Scope end",
        "period": "N" * 151 + " Wave end",
        "board_note": "W" * 316 + " Note end",
        "survey_source": "W" * 150 + " Source ID",
        "margins_source": "W" * 150 + " Target ID",
    }
    assert [len(value) for value in metadata.values()] == [160, 160, 160, 325, 160, 160]
    files = write_reports(estimates(), metadata, tmp_path)
    board = PdfReader(files["board_summary_pdf"]).pages
    assert len(board) == 1
    extracted = "".join(board[0].extract_text().split())
    for value in metadata.values():
        assert "".join(value.split()) in extracted


def test_board_reports_actual_note_overflow_before_writing(tmp_path):
    with pytest.raises(ValueError, match="Board note does not fit.*shorter"):
        write_reports(estimates(), {"board_note": "W" * 1200}, tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("label", "height"), [("A detailed survey factor " * 5, 75), ("W" * 120, 120)])
def test_xlsx_crosstab_heights_account_for_long_table_headings(tmp_path, label, height):
    rows = estimates()
    rows[1]["table"] = label
    files = write_reports(rows, {}, tmp_path)
    workbook = load_workbook(files["crosstabs_xlsx"])
    sheet = workbook["Crosstabs"]
    assert sheet["A6"].alignment.wrap_text
    assert sheet.row_dimensions[6].height >= height
    workbook.close()


def test_reports_preserve_category_at_length_limit(tmp_path):
    rows = estimates()
    rows[1]["domain"] = "W" * 240
    files = write_reports(rows, {}, tmp_path)
    pdf = PdfReader(files["crosstabs_pdf"])
    assert rows[1]["domain"] in "".join("".join(page.extract_text().split()) for page in pdf.pages)
    workbook = load_workbook(files["crosstabs_xlsx"])
    assert workbook["Crosstabs"]["B6"].value == rows[1]["domain"]
    workbook.close()
