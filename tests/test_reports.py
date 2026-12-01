from xml.etree.ElementTree import fromstring
from zipfile import ZipFile

from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.reports import write_reports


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
    assert records[0]["Status"] == "Published"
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
