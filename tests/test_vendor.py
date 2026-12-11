import csv
import io
import json

import pytest

from surveykit.cli import main
from surveykit.vendor import prepare_vendor_month


HEADER = (
    " Survey_DATE ,Sample_Stratum,Collection_Block_ID,Final_Household_Weight,"
    "Ward_Code,Household_ID, Pickup_Days_Late ,Filed_311_Request,Days_to_Resolve_311_Business,blank_key"
)
ON_TIME = "Pickup on time"
RESOLVED = "311 requests resolved within five business days"


def test_init_config_uses_exact_headers_and_lists_vendor_answers(tmp_path, capsys):
    outcome = "Q7 Feel safe walking at night"
    source = tmp_path / "vendor.csv"
    source.write_text(
        f"Interview Date,Sample Stratum,psu,Sample Block ID,WT_FINAL,Ward Name,{outcome},Extra\n"
        "13/11/2026,01,001,decoy,10,North,Agree,unused\n"
        "14/11/2026,01,002,decoy,20,North,Disagree,unused\n"
        "15/11/2026,01,003,decoy,30,South,Refused,\n"
        "13/10/2026,01,001,decoy,40,North,Agree,unused\n",
        encoding="utf-8-sig",
    )
    args = ["init-config", "--input", str(source)]
    assert main(args) == 0
    preview = capsys.readouterr()
    draft = json.loads(preview.out)
    assert draft["columns"] == {
        "stratum": "Sample Stratum", "psu": "psu", "base_weight": "WT_FINAL", "ward": "Ward Name",
    }
    assert draft["outcomes"] == {}
    assert '"Extra": ["", "unused"]' in preview.err
    assert f'"{outcome}": ["Agree", "Disagree", "Refused"]' in preview.err
    assert 'psu="psu"' in preview.err

    config = tmp_path / "month.json"
    assert main(args + [
        "--outcome", outcome, "--yes", "Agree", "--no", "Disagree", "--exclude", "Refused",
        "--output", str(config),
    ]) == 0
    assert capsys.readouterr().out == ""
    assert json.loads(config.read_text(encoding="utf-8"))["date_order"] == "dmy"
    content, report, counts = prepare_vendor_month(source, config, "2026-11")
    rows = read_standard_csv(content)
    assert report["domains"] == ["ward"]
    assert counts == {outcome: 2}
    assert [(row["psu"], row[outcome]) for row in rows] == [("001", "1"), ("002", "0"), ("003", "")]
    assert "Extra" not in rows[0]


@pytest.fixture
def settings(tmp_path):
    path = tmp_path / "settings.json"
    data = {
        "date_column": "survey_date",
        "columns": {
            "stratum": "sample_stratum",
            "psu": "collection_block_id",
            "base_weight": "final_household_weight",
            "Ward": "ward_code",
            "Household ID": "household_id",
            "Optional key": "blank_key",
        },
        "outcomes": {
            ON_TIME: {
                "column": "pickup_days_late",
                "at_most": 0,
                "unit": "days",
                "definition": "Whether pickup took place by the scheduled day.",
            },
            RESOLVED: {
                "column": "days_to_resolve_311_business",
                "at_most": 5,
                "minimum": 0,
                "unit": "business days",
                "definition": "Whether a filed request was resolved on time.",
                "eligible": {"column": "filed_311_request", "yes": ["Yes", "1"], "no": ["No", "0"]},
            },
        },
        "report": {"domains": ["Ward"], "weights_source": "Example final household weights"},
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def vendor_file(tmp_path, *rows):
    path = tmp_path / "vendor.csv"
    path.write_bytes(("\n".join((HEADER, *rows)) + "\n").encode("utf-8-sig"))
    return path


def read_standard_csv(content):
    with io.StringIO(content.decode("utf-8-sig"), newline="") as stream:
        return list(csv.DictReader(stream))


def test_vendor_csv_preserves_keys_and_recounts_each_denominator(tmp_path, settings):
    source = vendor_file(
        tmp_path,
        "2026-10-30,01,001,earlier,01,0000,earlier,earlier,earlier,",
        '2026-11-05T12:34:00-08:00,02,003,"1,250.50",02,0001,0, YES ,5,',
        "",
        ",,,,,,,,,",
        " 11/6/2026 ,02,004,82.5,02,0002,1,1,5.25,",
        "11-07-2026,02,004,82.5,02,0003,,No,ignored,",
        "2026/11/09,02,005,82.5,02,0004,-1,yes,,",
        "2026-11,02,006,82.5,02,0005,-0.25,,9,",
    )
    content, report, counts = prepare_vendor_month(source, settings, "2026-11")
    assert content.startswith(b"\xef\xbb\xbf")
    rows = read_standard_csv(content)
    assert list(rows[0]) == ["stratum", "psu", "base_weight", "Ward", "Household ID", ON_TIME, RESOLVED]
    assert [row["Household ID"] for row in rows] == ["0001", "0002", "0003", "0004", "0005"]
    assert (rows[0]["stratum"], rows[0]["psu"], rows[0]["Ward"], rows[0]["base_weight"]) == (
        "02", "003", "02", "1250.50"
    )
    # Four households gave a pickup day. Two filers both gave elapsed days.
    assert counts == {ON_TIME: 4, RESOLVED: 2}
    assert [row[ON_TIME] for row in rows] == ["1", "0", "", "1", "1"]
    assert [row[RESOLVED] for row in rows] == ["1", "0", "", "", ""]
    assert report["period"] == "2026-11"
    assert report["outcomes"] == [ON_TIME, RESOLVED]
    assert "at or below 5 business days" in report["outcome_definitions"][RESOLVED]


def test_vendor_csv_ignores_empty_trailing_columns(tmp_path, settings):
    source = tmp_path / "vendor.csv"
    source.write_bytes((
        f"{HEADER},,\r\n"
        "2026-11-01,01,001,12,01,0001,0,yes,5,, ,\r\n"
        ",,,,,,,,,,,\r\n"
        "2026-11-02,01,002,10,01,0002,,no,,,\r\n"
    ).encode("utf-8-sig"))

    content, _, counts = prepare_vendor_month(source, settings, "2026-11")
    rows = read_standard_csv(content)
    assert [row["Household ID"] for row in rows] == ["0001", "0002"]
    assert [row[ON_TIME] for row in rows] == ["1", ""]
    assert all("" not in row for row in rows)
    assert counts == {ON_TIME: 1, RESOLVED: 1}


def test_vendor_csv_rejects_values_under_unnamed_trailing_headers(tmp_path, settings):
    source = tmp_path / "vendor.csv"
    source.write_text(
        f"{HEADER},,\n2026-11-01,01,001,12,01,0001,0,yes,5,,,unexpected\n",
        encoding="utf-8-sig",
    )

    with pytest.raises(ValueError, match=r"line 2, column 12: name the header or clear the unnamed column"):
        prepare_vendor_month(source, settings, "2026-11")


def test_day_first_month_selection_and_empty_outcome(tmp_path, settings):
    raw = json.loads(settings.read_text(encoding="utf-8"))
    raw["date_order"] = "dmy"
    settings.write_text(json.dumps(raw), encoding="utf-8")
    source = vendor_file(
        tmp_path,
        "11/10/2026,01,001,12,01,0001,1,yes,2,",
        "10/11/2026,01,001,12,01,0002,0,no,2,kept",
    )
    content, report, counts = prepare_vendor_month(source, settings, "2026-11")
    rows = read_standard_csv(content)
    assert len(rows) == 1
    assert rows[0]["Household ID"] == "0002"
    assert rows[0]["Optional key"] == "kept"
    assert RESOLVED not in rows[0]
    assert RESOLVED in report["outcomes"]
    assert counts[RESOLVED] == 0


def test_vendor_date_error_explains_how_to_reexport_a_two_digit_year(tmp_path, settings):
    raw = json.loads(settings.read_text(encoding="utf-8"))
    raw["date_order"] = "dmy"
    settings.write_text(json.dumps(raw), encoding="utf-8")
    source = vendor_file(tmp_path, "03/11/26,01,001,12,01,0001,0,no,,")

    with pytest.raises(ValueError) as caught:
        prepare_vendor_month(source, settings, "2026-11")

    message = str(caught.value)
    assert "vendor CSV 'vendor.csv' line 2, column 'survey_date'" in message
    assert "re-export the date column with a four-digit year" in message
    assert "YYYY-MM-DD or DD/MM/YYYY" in message
    assert "date_order=dmy" in message


@pytest.mark.parametrize(
    ("row", "column", "fix"),
    [
        ("2026-11-31,01,001,12,01,0011,0,yes,5,", "survey_date", "use a valid date"),
        ('2026-11-01,01,001,"12,50",01,0011,0,yes,5,', "final_household_weight", "Use a decimal point"),
        ("2026-11-01,01,001,0,01,0011,0,yes,5,", "final_household_weight", "finite positive number"),
        ("2026-11-01,01,001,12,01,0011,0,maybe,5,", "filed_311_request", "use an answer code"),
        ("2026-11-01,01,001,12,01,0011,0,yes,-1,", "days_to_resolve_311_business", "enter at least 0"),
        ("2026-11-01,01,001,12,01,=A1,0,yes,5,", "household_id", "use a text key"),
        ("2026-11-01,01,,12,01,0011,0,yes,5,", "collection_block_id", "enter the original group key"),
    ],
)
def test_vendor_row_errors_include_the_source_and_fix(tmp_path, settings, row, column, fix):
    source = vendor_file(tmp_path, "", row)
    with pytest.raises(ValueError) as caught:
        prepare_vendor_month(source, settings, "2026-11")
    assert "vendor CSV 'vendor.csv' line 3" in str(caught.value)
    assert f"column {column!r}" in str(caught.value)
    assert fix in str(caught.value)


def test_vendor_rejects_missing_source_header(tmp_path, settings):
    source = vendor_file(tmp_path, "2026-11-01,01,001,12,01,0011,0,yes,5,")
    source.write_bytes(source.read_bytes().replace(b"Filed_311_Request", b"Received_311_Request"))
    with pytest.raises(
        ValueError, match=r"vendor CSV 'vendor.csv' line 1, column 'filed_311_request':.*add or rename"
    ) as caught:
        prepare_vendor_month(source, settings, "2026-11")
    expected, found = str(caught.value).split("Expected headers: ", 1)[1].split("Found headers: ", 1)
    assert "'filed_311_request'" in expected and "'household_id'" in expected
    assert "'received_311_request'" in found and "'filed_311_request'" not in found


def test_vendor_points_to_inconsistent_eligibility_settings(tmp_path, settings):
    raw = json.loads(settings.read_text(encoding="utf-8"))
    raw["outcomes"][RESOLVED]["eligible"]["no"].append(" YES ")
    settings.write_text(json.dumps(raw), encoding="utf-8")
    source = vendor_file(tmp_path, "2026-11-01,01,001,12,01,0011,0,yes,5,")
    with pytest.raises(ValueError, match=r"vendor settings 'settings.json': .*eligible: use distinct yes and no codes"):
        prepare_vendor_month(source, settings, "2026-11")


def answer_settings(path, **changes):
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["outcomes"][RESOLVED] = {
        "column": "days_to_resolve_311_business",
        "definition": "Did the filer say the request was resolved?",
        "answers": {"yes": ["Resolved"], "no": ["Unresolved"], "exclude": ["Don't know"]},
        "eligible": {"column": "filed_311_request", "yes": ["Yes"], "no": ["No"]},
        **changes,
    }
    path.write_text(json.dumps(raw), encoding="utf-8")


def test_answer_mapping_uses_existing_eligibility_and_numeric_rules(tmp_path, settings):
    answer_settings(settings)
    source = vendor_file(
        tmp_path,
        "2026-11-01,01,001,12,01,0001,0,Yes, RESOLVED ,",
        "2026-11-01,01,001,12,01,0002,2,yes,Unresolved,",
        "2026-11-01,01,001,12,01,0003,0,no,Not asked,",
        "2026-11-01,01,001,12,01,0004,0,yes,Don't know,",
        "2026-11-01,01,001,12,01,0005,0,yes,,",
    )
    content, report, counts = prepare_vendor_month(source, settings, "2026-11")
    rows = read_standard_csv(content)
    assert [row[ON_TIME] for row in rows] == ["1", "0", "1", "1", "1"]
    assert [row[RESOLVED] for row in rows] == ["1", "0", "", "", ""]
    assert counts[RESOLVED] == 2
    assert "Include only rows with filed_311_request equal to yes" in report["outcome_definitions"][RESOLVED]


def test_unlisted_answer_reports_exact_input_location_and_repair(tmp_path, settings):
    answer_settings(settings)
    source = vendor_file(tmp_path, "", "2026-11-01,01,001,12,01,0001,0,Yes,Resolvd,")
    with pytest.raises(ValueError, match=(
        r"vendor CSV 'vendor.csv' line 3, column 'days_to_resolve_311_business': unlisted answer 'Resolvd'."
        r" Correct it in the CSV or add it to answers.yes"
    )):
        prepare_vendor_month(source, settings, "2026-11")


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"answers": {"yes": ["Resolved"], "no": ["  resolved  "]}}, "put each answer in only one"),
        ({"answers": {"yes": ["Resolved"], "no": ["Unresolved"], "exclude": ["Resolved"]}}, "put each answer in only one"),
        ({"answers": {"yes": ["Resolved", "RESOLVED"], "no": ["Unresolved"]}}, "list each answer code once"),
        ({"answers": {"yes": [], "no": ["Unresolved"]}}, "list one or more answer codes"),
        ({"at_most": 5}, "remove unsupported settings at_most"),
    ],
)
def test_answer_group_errors_point_to_vendor_settings(tmp_path, settings, changes, message):
    answer_settings(settings, **changes)
    source = vendor_file(tmp_path, "2026-11-01,01,001,12,01,0001,0,Yes,Resolved,")
    with pytest.raises(ValueError, match=rf"vendor settings 'settings.json': outcomes\..*{message}"):
        prepare_vendor_month(source, settings, "2026-11")


def test_excluded_answers_omit_empty_column_without_dropping_records(tmp_path, settings):
    answer_settings(settings)
    source = vendor_file(tmp_path, "2026-11-01,01,001,12,01,0001,0,Yes,Don't know,")
    content, report, counts = prepare_vendor_month(source, settings, "2026-11")
    rows = read_standard_csv(content)
    assert rows[0]["Household ID"] == "0001"
    assert RESOLVED not in rows[0]
    assert RESOLVED in report["outcomes"]
    assert counts[RESOLVED] == 0
