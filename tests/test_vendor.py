import csv
import io
import json
from pathlib import Path

import pytest

from surveykit.cli import main
from surveykit.vendor import VendorPeriod, _prepare_vendor_wave, prepare_vendor_month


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


def test_init_config_uses_explicit_branch_header_for_report_domain(tmp_path, capsys):
    source = tmp_path / "visits.csv"
    source.write_text(
        "Date,Strata,PSU,Final Weight,Branch,Branch Name,Ward Name,Ward Code,Outcome\n"
        "2026-11-30,A,01,1,Central,Other North,North,01,Yes\n"
        "2026-11-30,A,02,2,Harbor,Other South,South,02,No\n",
        encoding="utf-8",
    )
    args = ["init-config", "--input", str(source)]
    config = tmp_path / "visits.json"
    assert main(args + ["--domain", "Branch", "--output", str(config)]) == 0
    assert 'branch="Branch"' in capsys.readouterr().err
    draft = json.loads(config.read_text(encoding="utf-8"))
    assert draft["columns"]["branch"] == "Branch"
    assert "ward" not in draft["columns"]
    content, report, _ = prepare_vendor_month(source, config, "2026-11")
    assert report["domains"] == ["branch"]
    assert [row["branch"] for row in read_standard_csv(content)] == ["Central", "Harbor"]

    assert main(args + ["--domain", "branch name"]) == 0
    assert json.loads(capsys.readouterr().out)["columns"]["branch name"] == "Branch Name"
    assert main(args + ["--domain", "PSU"]) == 2
    assert "choose a categorical column that is separate from the date and design columns" in capsys.readouterr().err


def test_init_config_keeps_ward_when_an_alias_contains_nonbreaking_space(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_bytes((
        '" Date "," STRATA ",PSU,Cluster ID,Final Survey Weight," Ward\u00a0Name ",Outcome\r\n'
        '2026-11-01,A,001,unused,"1,250.00",North, Yes \r\n'
        '2026-11-02,A,002,unused,1000,East,No\r\n'
        ',,,,,,\r\n'
    ).encode("utf-8-sig"))
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    draft = json.loads(config.read_text(encoding="utf-8"))
    assert draft["columns"]["ward"] == "Ward\u00a0Name"
    assert draft["report"]["domains"] == ["ward"]
    content, _, counts = prepare_vendor_month(source, config, "2026-11")
    assert counts == {"Outcome": 2}
    assert [(row["psu"], row["ward"]) for row in read_standard_csv(content)] == [("001", "North"), ("002", "East")]
    assert '"Ward\u00a0Name": ["East", "North"]' in capsys.readouterr().err


def test_init_config_requires_choosing_between_ward_aliases(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_bytes((
        "\r\nResponse Date,Strata,PSU,Final Survey Weight,Ward Name,Ward Code,Outcome\r\n"
        "2026-11-01,A,001,1,North,01,Yes\r\n2026-11-02,A,002,2,East,02,No\r\n"
    ).encode("utf-8-sig"))
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    diagnostic = capsys.readouterr().err
    assert "vendor CSV 'vendor.csv' line 2" in diagnostic
    assert "columns 'Ward Name', 'Ward Code'" in diagnostic
    assert "set columns.ward" in diagnostic
    with pytest.raises(ValueError, match=r"columns\.ward: enter nonempty text"):
        prepare_vendor_month(source, config, "2026-11")

    draft = json.loads(config.read_text(encoding="utf-8"))
    draft["columns"]["ward"] = "Ward Code"
    config.write_text(json.dumps(draft), encoding="utf-8")
    content, report, _ = prepare_vendor_month(source, config, "2026-11")
    assert report["domains"] == ["ward"]
    assert [row["ward"] for row in read_standard_csv(content)] == ["01", "02"]


def test_init_config_names_headers_that_collide_ignoring_case(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "\nResponse Date,Strata,PSU,psu,Final Survey Weight,Outcome\n2026-11-01,A,001,002,1,Yes\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 2
    message = capsys.readouterr().err
    assert "vendor CSV 'vendor.csv' line 2, column 'psu'" in message
    assert "column 'PSU'" in message
    assert "rename or remove" in message


def test_init_config_points_to_both_date_orders_after_a_multiline_record(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_bytes((
        'Response Date,Strata,PSU,Final Survey Weight,Outcome,Notes\r\n'
        '11/16/2026,A,001,1,Yes,"first export\r\nnote"\r\n'
        '17/11/2026,A,002,2,No,second export\r\n'
    ).encode("utf-8-sig"))
    assert main(["init-config", "--input", str(source)]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["date_order"] == ""
    assert "vendor CSV 'vendor.csv' line 4, column 'Response Date'" in result.err
    assert "'17/11/2026'" in result.err
    assert "'11/16/2026' on line 2" in result.err
    assert "re-export all dates as YYYY-MM-DD" in result.err


def test_init_config_points_to_invalid_numeric_date(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Response Date,Strata,PSU,Final Survey Weight,Outcome\n"
        "31/02/2026,A,001,1,Yes\n02/03/2026,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "vendor CSV 'vendor.csv' line 2, column 'Response Date'" in result.err
    assert "'31/02/2026'" in result.err
    assert "use a valid date" in result.err


def test_init_config_keeps_ambiguous_dates_unresolved_with_a_location(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Response Date,Strata,PSU,Final Survey Weight,Outcome\n"
        "11/11/2026,A,001,1,Yes\n04/11/2026,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["date_order"] == ""
    assert "vendor CSV 'vendor.csv' line 3, column 'Response Date'" in result.err
    assert "'04/11/2026'" in result.err
    assert "pass --date-order" in result.err


def test_init_config_explains_why_equal_day_and_month_cannot_determine_the_export_order(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Response Date,Strata,PSU,Final Survey Weight,Outcome\n"
        "11/11/2026,A,001,1,Yes\n11/11/2026,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out)["date_order"] == ""
    assert "vendor CSV 'vendor.csv' line 2, column 'Response Date'" in result.err
    assert "'11/11/2026'" in result.err
    assert "pass --date-order" in result.err


def test_init_config_keeps_date_order_unresolved_when_date_header_is_unknown(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Completed on,Strata,PSU,Final Survey Weight,Outcome\n"
        "04/11/2026,A,001,1,Yes\n05/11/2026,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 0
    result = capsys.readouterr()
    draft = json.loads(result.out)
    assert draft["date_column"] == draft["date_order"] == ""
    assert "vendor CSV 'vendor.csv' line 1" in result.err
    assert "set date_column" in result.err
    assert "set date_order" in result.err


def test_init_config_rejects_an_export_with_only_blank_records(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Response Date,Strata,PSU,Final Survey Weight,Outcome\n , , , , \n,,,,\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "vendor CSV 'vendor.csv' line 2, column 'Response Date'" in result.err
    assert "re-export with at least one survey record" in result.err


def test_vendor_skips_short_blank_records_but_keeps_answer_blanks(tmp_path):
    source = tmp_path / "vendor.csv"
    source.write_bytes((
        "Response Date,Strata,PSU,Final Survey Weight,Outcome\r\n"
        "2026-11-01,A,001,1,Yes\r\n,,\r\n2026-11-02,A,002,2,No\r\n2026-11-03,A,003,3,\r\n"
    ).encode("utf-8-sig"))
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    content, _, counts = prepare_vendor_month(source, config, "2026-11")
    assert counts == {"Outcome": 2}
    assert [row["Outcome"] for row in read_standard_csv(content)] == ["1", "0", ""]


def test_init_config_rejects_a_question_header_that_cannot_be_an_output_label(tmp_path, capsys):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "Response Date,Strata,PSU,Final Survey Weight,- Street light fixed?\n"
        "2026-11-01,A,001,1,Yes\n2026-11-02,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source), "--outcome", "- Street light fixed?"]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "vendor CSV 'vendor.csv' line 1, column '- Street light fixed?'" in result.err
    assert "rename the header" in result.err


@pytest.mark.parametrize(("character", "code"), [("\x0c", "U+000C"), ("\ufffe", "U+FFFE")])
def test_init_config_rejects_question_text_that_cannot_be_written_to_xlsx(tmp_path, capsys, character, code):
    source = tmp_path / "vendor.csv"
    question = f"Satisfied{character} with road service"
    source.write_text(
        f"Response Date,Strata,PSU,Final Survey Weight,{question}\n"
        "2026-11-01,A,001,1,Yes\n2026-11-02,A,002,2,No\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source), "--outcome", question]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert f"vendor CSV 'vendor.csv' line 1, column {question!r}" in result.err
    assert f"{code} cannot be written to XLSX" in result.err
    assert "remove it or replace it" in result.err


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


def test_vendor_drafts_date_order_and_reports_week_with_spreadsheet_timestamps(tmp_path, capsys):
    source = tmp_path / "park-visits.csv"
    source.write_text(
        "Date,Stratum,PSU,base_weight,Ward,Outcome\n"
        "29/11/2026 11:59 PM,A,001,90,01,No\n"
        "30/11/2026 12:00 AM,A,001,2,01,Yes\n"
        "06/12/2026 23:59:59,A,002,3,01,No\n"
        "07/12/2026 0:00,A,003,90,01,Yes\n",
        encoding="utf-8",
    )
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    assert json.loads(config.read_bytes())["date_order"] == "dmy"
    out = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(out),
    ]) == 0
    assert "Outcome had 2 valid responses" in capsys.readouterr().out
    rows = read_standard_csv((out / "respondents.csv").read_bytes())
    assert [(row["psu"], row["base_weight"], row["Outcome"]) for row in rows] == [
        ("001", "2", "1"), ("002", "3", "0"),
    ]


def test_qualtrics_headers_stay_out_of_the_preview_and_weekly_report(tmp_path, capsys):
    source = tmp_path / "gallery.csv"
    fields = ["EndDate", "Stratum", "PSU", "base_weight", "Gallery", "Q1"]
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerow(["End Date", "Sample stratum", "Exit block", "Final weight", "Gallery", "Satisfied?\nChoose one."])
        writer.writerow(json.dumps({"ImportId": field}) for field in fields)
        writer.writerows([
            ["2026-11-30 08:00:00", "A", "01", "2", "East Gallery", "Yes"],
            ["2026-12-06 20:00:00", "A", "02", "3", "East Gallery", "No"],
        ])
    config = tmp_path / "draft.json"
    assert main([
        "init-config", "--input", str(source), "--export-format", "qualtrics",
        "--domain", "Gallery", "--outcome", "Q1", "--output", str(config),
    ]) == 0
    draft = json.loads(config.read_bytes())
    assert draft["export_format"] == "qualtrics"
    assert draft["date_column"] == "EndDate"
    assert '"Q1": ["No", "Yes"]' in capsys.readouterr().err
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 0
    assert "Q1 had 2 valid responses" in capsys.readouterr().out
    rows = read_standard_csv((output / "respondents.csv").read_bytes())
    assert [(row["psu"], row["Q1"]) for row in rows] == [("01", "1"), ("02", "0")]


def test_localized_timestamp_with_one_blank_answer_prefers_exact_headers(tmp_path, capsys):
    source = tmp_path / "park-border.csv"
    source.write_bytes((
        "Date;Response Date;Stratum;PSU;base_weight;Final Survey Weight;Ward;Outcome\r\n"
        "13/12/2026 4:05:06 pm;2026-12-21;01;007;1\u202f250,50;9999;Côte Ward;\r\n"
    ).encode("utf-8-sig"))
    config = tmp_path / "draft.json"
    assert main([
        "init-config", "--input", str(source), "--delimiter", "semicolon", "--decimal", "comma",
        "--yes", "Yes", "--no", "No", "--output", str(config),
    ]) == 0
    draft = json.loads(config.read_bytes())
    assert draft["date_column"] == "Date"
    assert draft["date_order"] == "dmy"
    assert draft["columns"]["base_weight"] == "base_weight"
    content, _, counts, _ = _prepare_vendor_wave(source, config, VendorPeriod.for_week("2026-12-07"))
    assert counts == {"Outcome": 0}
    assert read_standard_csv(content) == [
        {"stratum": "01", "psu": "007", "base_weight": "1250.50", "ward": "Côte Ward"},
    ]
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-12-07", "--output", str(output),
    ]) == 2
    assert "Variance estimation needs at least one stratum with two or more sampled PSUs" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("timestamp", ["12/6/2026 13:04 PM", "2/29/2026 16:04:00", "12/6/2026 24:00:00"])
def test_vendor_rejects_invalid_spreadsheet_timestamps_at_the_original_line(tmp_path, capsys, timestamp):
    source = tmp_path / "bad-time.csv"
    source.write_bytes((
        "Date,Stratum,PSU,base_weight,Ward,Outcome,Note\r\n"
        '2026-11-29T23:00:00-08:00,01,007,2,North Ward,Yes,"First\r\nnote"\r\n'
        f"{timestamp},01,009,3,North Ward,No,\r\n"
    ).encode("utf-8-sig"))
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--date-order", "mdy", "--output", str(config)]) == 0
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 2
    error = capsys.readouterr().err
    assert "vendor CSV 'bad-time.csv' line 4, column 'Date': use a valid date" in error
    assert not output.exists()


def test_init_config_does_not_guess_the_date_order_from_an_ambiguous_timestamp(tmp_path, capsys):
    source = tmp_path / "ambiguous-time.csv"
    source.write_text(
        "Date,Stratum,PSU,base_weight,Ward,Outcome\n03/04/2026 4:05 PM,01,007,2,North Ward,Yes\n",
        encoding="utf-8",
    )
    assert main(["init-config", "--input", str(source)]) == 0
    preview = capsys.readouterr()
    assert json.loads(preview.out)["date_order"] == ""
    assert "line 2, column 'Date': '03/04/2026 4:05 PM' can use either date order" in preview.err


def test_qualtrics_one_response_checks_exact_headers_and_keeps_blank_outcomes(tmp_path, capsys):
    source = tmp_path / "gallery-border.csv"
    fields = [
        "Date", "EndDate", "Response Date", "Stratum", "PSU", "base_weight", "Final Survey Weight", "Gallery", "Q1",
    ]
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerow([*fields[:-1], "Café visit?\r\nChoose one."])
        writer.writerow(json.dumps({"ImportId": field}) for field in fields)
        writer.writerow(["2026-12-06", "2026-12-07", "2026-12-08", "A", "001", "1.25", "999", "Côte Gallery", ""])
    config = tmp_path / "draft.json"
    assert main([
        "init-config", "--input", str(source), "--export-format", "qualtrics",
        "--domain", "Gallery", "--outcome", "Q1", "--yes", "Yes", "--no", "No", "--output", str(config),
    ]) == 0
    draft = json.loads(config.read_bytes())
    assert draft["date_column"] == "Date"
    assert draft["columns"]["base_weight"] == "base_weight"
    content, _, counts, _ = _prepare_vendor_wave(source, config, VendorPeriod.for_week("2026-11-30"))
    assert counts == {"Q1": 0}
    assert read_standard_csv(content) == [
        {"stratum": "A", "psu": "001", "base_weight": "1.25", "gallery": "Côte Gallery"},
    ]
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 2
    preview = capsys.readouterr()
    assert '"Q1": [""]' in preview.err
    assert "Variance estimation needs at least one stratum with two or more sampled PSUs" in preview.err
    assert not output.exists()


@pytest.mark.parametrize(("problem", "line", "column", "message"), [
    ("flat", 3, "EndDate", "expected a Qualtrics ImportId"),
    ("damaged tag", 4, "Q1", "expected a Qualtrics ImportId"),
    ("bad weight", 5, "base_weight", "enter a number"),
])
def test_qualtrics_fails_before_writing_with_mislabeled_or_damaged_input(
    tmp_path, capsys, problem, line, column, message,
):
    source = tmp_path / "museum-intake.csv"
    fields = ["EndDate", "stratum", "psu", "base_weight", "Gallery", "Q1"]
    with source.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        if problem != "flat":
            writer.writerow([*fields[:-1], "Gallery satisfaction\r\nSelect one."])
            import_ids = [*fields[:-1], [] if problem == "damaged tag" else "Q1"]
            writer.writerow(json.dumps({"ImportId": key}) for key in import_ids)
        weight = "1,25" if problem == "bad weight" else "1"
        writer.writerow(["2026-11-30", "A", "01", weight, "Côte Gallery", "Very satisfied"])
        writer.writerow(["2026-12-06", "A", "02", "2", "Côte Gallery", "Very dissatisfied"])
    config = Path(__file__).resolve().parents[1] / "examples" / "museum-week.json"
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 2
    assert f"vendor CSV 'museum-intake.csv' line {line}, column {column!r}: {message}" in capsys.readouterr().err
    assert not output.exists()


def test_vendor_semicolon_export_can_be_configured_and_reported(tmp_path, capsys):
    source = tmp_path / "semicolon.csv"
    source.write_bytes(
        ('Date;Response Date;Strata;PSU;Final Survey Weight;Service Zone;Outcome;\r\n'
         '2026-11-30;2026-12-07;01;001;1.5;"Rivière; East";Yes;\r\n'
         '2026-12-01;2026-12-08;01;002;2.5;"Rivière; East";No;\r\n').encode("utf-8-sig")
    )
    config = tmp_path / "config.json"
    assert main([
        "init-config", "--input", str(source), "--delimiter", "semicolon",
        "--domain", "Service Zone", "--yes", "Yes", "--no", "No", "--output", str(config),
    ]) == 0
    assert json.loads(config.read_bytes())["delimiter"] == "semicolon"
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 0
    assert "Outcome had 2 valid responses" in capsys.readouterr().out
    assert read_standard_csv((output / "respondents.csv").read_bytes()) == [
        {"stratum": "01", "psu": "001", "base_weight": "1.5", "service zone": "Rivière; East", "Outcome": "1"},
        {"stratum": "01", "psu": "002", "base_weight": "2.5", "service zone": "Rivière; East", "Outcome": "0"},
    ]


def test_vendor_decimal_comma_preserves_weights_and_thresholds(tmp_path, settings):
    source = vendor_file(
        tmp_path,
        '2026-11-05,01,001,"1,250",01,0001,0,yes,"5,000",',
        '2026-11-06,01,002,"1\u202f250,50",01,0002,,yes,"5,001",',
        '2026-11-07,01,003,"2\u00a0500,75",01,0003,0,yes,,',
    )
    data = json.loads(settings.read_bytes())
    data["decimal"] = "comma"
    settings.write_text(json.dumps(data), encoding="utf-8")
    content, _, counts = prepare_vendor_month(source, settings, "2026-11")
    rows = read_standard_csv(content)
    assert [row["base_weight"] for row in rows] == ["1.250", "1250.50", "2500.75"]
    assert [row[RESOLVED] for row in rows] == ["1", "0", ""]
    assert counts == {ON_TIME: 2, RESOLVED: 2}


def test_vendor_semicolon_reports_the_bad_quote_after_a_multiline_field(tmp_path, capsys):
    source = tmp_path / "broken.csv"
    source.write_bytes(
        ('Date;Strata;PSU;Final Survey Weight;Ward;Outcome;\r\n'
         '2026-11-30;01;001;1,250;"Rivière;\r\nEast";"Yes"extra;\r\n').encode("utf-8-sig")
    )
    draft = tmp_path / "draft.json"
    assert main([
        "init-config", "--input", str(source), "--delimiter", "semicolon", "--decimal", "comma",
        "--output", str(draft),
    ]) == 2
    assert "vendor CSV 'broken.csv' line 2, column 6: malformed CSV record" in capsys.readouterr().err
    assert not draft.exists()


def test_vendor_semicolon_one_record_uses_exact_header_and_excludes_blank_answer(tmp_path, capsys):
    source = tmp_path / "one.csv"
    source.write_bytes(
        ('Date;Response Date;Strata;PSU;base_weight;Final Survey Weight;Ward;Outcome;\r\n'
         '2026-11-30;2026-12-01;01;001;1,250;99,999;Éast;;\r\n').encode("utf-8-sig")
    )
    config = tmp_path / "draft.json"
    assert main([
        "init-config", "--input", str(source), "--delimiter", "semicolon", "--decimal", "comma",
        "--yes", "Yes", "--no", "No", "--output", str(config),
    ]) == 0
    draft = json.loads(config.read_bytes())
    assert draft["date_column"] == "Date"
    assert draft["columns"]["base_weight"] == "base_weight"
    content, _, counts = prepare_vendor_month(source, config, "2026-11")
    assert counts == {"Outcome": 0}
    assert read_standard_csv(content) == [
        {"stratum": "01", "psu": "001", "base_weight": "1.250", "ward": "Éast"},
    ]
    output = tmp_path / "week"
    assert main([
        "run-week", "--input", str(source), "--config", str(config),
        "--week-of", "2026-11-30", "--output", str(output),
    ]) == 2
    assert "at least one stratum with two or more sampled PSUs" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize(
    ("weight", "days", "column", "message"),
    [
        ("1\u00a0250\u202f001,50", "5,000", "final_household_weight", "decimal comma"),
        ("1,250", "5.001", "days_to_resolve_311_business", "decimal comma"),
        ("0,000", "5,000", "final_household_weight", "finite positive number"),
    ],
)
def test_vendor_decimal_comma_rejects_invalid_values_at_the_source(
    tmp_path, settings, weight, days, column, message,
):
    source = vendor_file(tmp_path, f'2026-11-05,01,001,"{weight}",01,0001,0,yes,"{days}",')
    data = json.loads(settings.read_bytes())
    data["decimal"] = "comma"
    settings.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        prepare_vendor_month(source, settings, "2026-11")
    detail = str(error.value)
    assert f"vendor CSV 'vendor.csv' line 2, column {column!r}" in detail
    assert message in detail
    assert "use a decimal point" not in detail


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
