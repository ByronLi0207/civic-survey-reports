import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from surveykit.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
OCTOBER = EXAMPLES / "collection-vendor-oct.csv"
NOVEMBER = EXAMPLES / "collection-vendor-nov.csv"
PICKUP = "On-time pickup"
REQUEST = "311 resolved within five business days"
# From a stratified cluster ratio with R survey, calculated on the raw exports.
REFERENCE_INTERVALS = {
    (OCTOBER, PICKUP): (0.7199455286, 0.8083886740),
    (OCTOBER, REQUEST): (0.6728038274, 0.7764767681),
    (NOVEMBER, PICKUP): (0.6693853388, 0.7755074848),
    (NOVEMBER, REQUEST): (0.6482733851, 0.7931089388),
}


def month_args(source, month, output):
    return [
        "run-month", "--input", str(source), "--config", str(EXAMPLES / "collection-month.json"),
        "--month", month, "--output", str(output),
    ]


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def test_vendor_week_reports_seven_dates_across_two_months(tmp_path, capsys):
    source = tmp_path / "visits.csv"
    source.write_text(
        "Date,Response Date,Strata,PSU,Final Weight,Outcome\n"
        "2026-12-07,2026-12-06,A,04,9,Yes\n"
        "2026-12-06T23:45:00-08:00,2026-12-07,A,03,3,Yes\n"
        "2026-11-29,2026-11-30,A,05,9,No\n"
        "2026-11-30,2026-11-30,A,01,1,No\n"
        "2026-12-01,2026-12-01,A,02,2,\n",
        encoding="utf-8",
    )
    config = tmp_path / "visits.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    capsys.readouterr()
    output = tmp_path / "week"
    args = ["run-week", "--input", str(source), "--config", str(config)]
    assert main(args + ["--week-of", "2026-11-30", "--output", str(output)]) == 0
    period = "2026-11-30 through 2026-12-06"
    assert f"Outcome had 2 valid responses in {period}." in capsys.readouterr().out
    _, respondents = csv_rows(output / "respondents.csv")
    assert [(row["psu"], row["Outcome"]) for row in respondents] == [("03", "1"), ("01", "0"), ("02", "")]
    report = output / "report"
    _, estimates = csv_rows(report / "estimates.csv")
    assert estimates[0]["n"] == "2"
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["report"]["period"] == period
    workbook = load_workbook(report / "crosstabs.xlsx", read_only=True)
    try:
        assert period in workbook["Crosstabs"]["A2"].value
    finally:
        workbook.close()

    month_only = source.read_text(encoding="utf-8").replace("2026-11-30,2026-11-30,A,01", "2026-11,2026-11-30,A,01")
    source.write_text(month_only, encoding="utf-8")
    bad_output = tmp_path / "month-only"
    assert main(args + ["--week-of", "2026-11-30", "--output", str(bad_output)]) == 2
    assert "line 5, column 'Date': use a valid date with a day for weekly reports" in capsys.readouterr().err
    assert not bad_output.exists()


def test_first_vendor_month_writes_crosstabs_without_an_earlier_report(tmp_path):
    output = tmp_path / "october"
    assert main(month_args(OCTOBER, "2026-10", output)) == 0
    report = output / "report"
    workbook_path = report / "crosstabs.xlsx"
    assert {path.name for path in report.iterdir()} == {"crosstabs.xlsx", "estimates.csv", "manifest.json"}
    assert not (output / "comparison.xlsx").exists()
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert [artifact["file"] for artifact in manifest["artifacts"]] == ["crosstabs.xlsx", "estimates.csv"]

    _, estimates = csv_rows(report / "estimates.csv")
    overall = next(row for row in estimates if row["outcome"] == PICKUP and row["cell_id"] == "[[],[]]")
    workbook = load_workbook(workbook_path, read_only=True)
    try:
        assert workbook.sheetnames == ["Crosstabs", "Notes"]
        headings, *rows = workbook["Crosstabs"].iter_rows(min_row=4, values_only=True)
        cells = [dict(zip(headings, row, strict=True)) for row in rows]
        pickup_overall = next(row for row in cells if row["Outcome"] == PICKUP and row["Cell ID"] == "[[],[]]")
        assert pickup_overall["Estimate"] == pytest.approx(float(overall["estimate"]))
        ward = next(row for row in cells if row["Outcome"] == PICKUP and row["Domain"] == "02")
        assert ward["Estimate"] is None
        assert "Domain design degrees of freedom below 8" in ward["Reason"]
    finally:
        workbook.close()


@pytest.mark.parametrize(
    ("weight", "range_description"),
    [("1e308", "total outside the numeric range"), ("5e307", "Weighted base outside the XLSX numeric range")],
)
def test_monthly_weight_range_errors_identify_the_source_column(tmp_path, capsys, weight, range_description):
    source = tmp_path / "vendor.csv"
    source.write_text(
        "\nResponse Date,Strata,PSU,FINAL weight,Outcome\n"
        f"2026-11-01,A,001,{weight},Yes\n2026-11-02,A,002,{weight},No\n",
        encoding="utf-8",
    )
    config = tmp_path / "draft.json"
    assert main(["init-config", "--input", str(source), "--output", str(config)]) == 0
    capsys.readouterr()
    output = tmp_path / "november"
    assert main([
        "run-month", "--input", str(source), "--config", str(config), "--month", "2026-11", "--output", str(output),
    ]) == 2
    message = capsys.readouterr().err
    assert "vendor CSV 'vendor.csv' line 2, column 'FINAL weight'" in message
    assert range_description in message
    assert "rescale" in message and "common factor" in message
    assert not output.exists()


def test_monthly_workflow_keeps_keys_and_matches_independent_weighted_rates(tmp_path, capsys):
    october = tmp_path / "october"
    november = tmp_path / "november"
    assert main(month_args(OCTOBER, "2026-10", october)) == 0
    first_output = capsys.readouterr().out.splitlines()
    assert first_output[0] == f"{PICKUP} had 464 valid responses in 2026-10."
    assert not (october / "comparison.xlsx").exists()
    assert main(month_args(NOVEMBER, "2026-11", november) + [
        "--earlier", str(october / "report"), "--confirm-comparable",
        "--group-labels", str(EXAMPLES / "collection-wards.csv"),
    ]) == 0
    output = capsys.readouterr().out.replace("\\", "/").splitlines()
    assert output == [
        "Compared 2 of 10 cells across 2 outcomes.",
        f"{PICKUP} had 464 valid responses in 2026-11.",
        f"{REQUEST} had 216 valid responses in 2026-11.",
        f"Wrote {(november / 'comparison.xlsx').as_posix()}.",
        f"Wrote {(november / 'respondents.csv').as_posix()} and the report in {(november / 'report').as_posix()}.",
    ]

    # Sum the weights of valid households and qualifying households directly
    # from each raw vendor export, using exact decimal weights.
    expected = {}
    for source, month_folder in ((OCTOBER, october), (NOVEMBER, november)):
        _, vendor = csv_rows(source)
        vendor = [{key.strip().casefold(): value for key, value in row.items()} for row in vendor]
        fields, prepared = csv_rows(month_folder / "respondents.csv")
        assert fields == ["stratum", "psu", "base_weight", "ward", "household_id", PICKUP, REQUEST]
        assert (month_folder / "respondents.csv").read_bytes().startswith(b"\xef\xbb\xbf")
        assert len(prepared) == len(vendor) == 480
        for raw, row in zip(vendor, prepared, strict=True):
            assert row["household_id"] == raw["household_id"]
            assert row["ward"] == raw["ward_code"]
            assert row["stratum"] == raw["sample_stratum"]
            assert row["psu"] == raw["collection_block_id"]
        _, estimates = csv_rows(month_folder / "report" / "estimates.csv")
        overall = {row["outcome"]: row for row in estimates if row["cell_id"] == "[[],[]]"}
        for outcome, column, limit in (
            (PICKUP, "pickup_days_late", 0), (REQUEST, "days_to_resolve_311_business", 5),
        ):
            eligible = [row for row in vendor if row[column].strip() and (
                outcome == PICKUP or row["filed_311_request"].strip().casefold() in {"1", "yes"}
            )]
            weights = [Decimal(row["final_household_weight"].replace(",", "")) for row in eligible]
            total = sum(weights)
            yes = sum(weight for weight, row in zip(weights, eligible, strict=True) if Decimal(row[column]) <= limit)
            rate = float(yes / total)
            assert int(overall[outcome]["n"]) == len(eligible)
            assert float(overall[outcome]["weighted_base"]) == pytest.approx(float(total))
            assert float(overall[outcome]["estimate"]) == pytest.approx(rate)
            interval = tuple(float(overall[outcome][name]) for name in ("lower", "upper"))
            assert interval == pytest.approx(REFERENCE_INTERVALS[source, outcome], abs=1e-8)
            expected[month_folder, outcome] = rate

    with (november / "report" / "manifest.json").open(encoding="utf-8") as stream:
        manifest = json.load(stream)
    assert manifest["report"]["valid_responses"] == {PICKUP: 464, REQUEST: 216}
    workbook = load_workbook(november / "comparison.xlsx", read_only=True)
    try:
        assert workbook.sheetnames == ["Monthly summary", "Wave comparison", "Notes"]
        summary = list(workbook["Monthly summary"].values)
        assert all(len(row) == 5 for row in summary)
        pickup_overall = next(row for row in summary if row[:2] == (PICKUP, "All respondents"))
        assert pickup_overall[4] == pytest.approx(100 * (expected[november, PICKUP] - expected[october, PICKUP]))
        assert (PICKUP, "02 - East Grove", "Suppressed", "Suppressed", None) in summary
        detail = next(row for row in workbook["Wave comparison"].values if row[0] == PICKUP and row[2] == "02")
        assert detail[12] == '[["ward"],["02"]]'
        assert "Domain design degrees of freedom below 8" in detail[10]
        notes = "\n".join(str(value) for row in workbook["Notes"].values for value in row if value is not None)
        for note in ("represented households", "business days", OCTOBER.name, NOVEMBER.name, "collection-month.json"):
            assert note in notes
    finally:
        workbook.close()


def test_monthly_omits_empty_outcome_column_but_keeps_its_report_rows(tmp_path, capsys):
    fields, rows = csv_rows(OCTOBER)
    input_path = tmp_path / "all-ineligible.csv"
    with input_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            row["filed_311_request"] = "No"
            writer.writerow(row)
    output = tmp_path / "month"
    assert main(month_args(input_path, "2026-10", output)) == 0
    assert f"{REQUEST} had 0 valid responses in 2026-10." in capsys.readouterr().out
    columns, _ = csv_rows(output / "respondents.csv")
    assert REQUEST not in columns
    _, estimates = csv_rows(output / "report" / "estimates.csv")
    overall = next(row for row in estimates if row["cell_id"] == "[[],[]]" and row["outcome"] == REQUEST)
    assert overall["n"] == "0"
    assert overall["estimate"] == ""


def test_monthly_failure_leaves_no_partial_output_or_replaces_prior_results(tmp_path, capsys):
    output = tmp_path / "month"
    args = month_args(NOVEMBER, "2026-11", output)
    earlier = ["--earlier", str(tmp_path / "missing")]
    assert main(args + earlier) == 2
    assert "--confirm-comparable" in capsys.readouterr().err
    assert main(args + earlier + ["--confirm-comparable"]) == 2
    assert "missing manifest" in capsys.readouterr().err
    assert not output.exists()
    assert list(tmp_path.iterdir()) == []
    assert main(args) == 0
    source = (output / "respondents.csv").read_bytes()
    assert main(args) == 2
    assert "output directory already exists" in capsys.readouterr().err
    assert (output / "respondents.csv").read_bytes() == source


def test_confidential_month_keeps_valid_counts_out_of_console_and_report(tmp_path, capsys):
    config = json.loads((EXAMPLES / "collection-month.json").read_text(encoding="utf-8"))
    config["report"].update(
        release_profile="confidential", disclosure="complementary", approved_levels={"ward": ["01", "02", "03", "04"]},
    )
    settings = tmp_path / "confidential.json"
    settings.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / "private-month"
    args = month_args(NOVEMBER, "2026-11", output)
    args[args.index("--config") + 1] = str(settings)
    assert main(args) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("Prepared the 2026-11 wave.\n")
    assert "valid responses" not in printed
    manifest = json.loads((output / "report" / "manifest.json").read_text(encoding="utf-8"))
    assert "valid_responses" not in manifest["report"]
    assert "vendor_input" not in manifest["report"]
    assert "vendor_settings" not in manifest["report"]
    assert (output / "respondents.csv").is_file()


def test_park_text_answers_feed_the_same_workbook_in_single_file_mode(tmp_path, capsys):
    outcome = "Satisfied with park cleanliness"
    source = EXAMPLES / "park-vendor.csv"
    settings = EXAMPLES / "park-month.json"
    october = tmp_path / "october"
    november = tmp_path / "november"
    workbook_path = tmp_path / "handoff" / "park.xlsx"

    def args(month, output):
        return [
            "run-month", "--input", str(source), "--config", str(settings),
            "--month", month, "--output", str(output),
        ]

    assert main(args("2026-10", october)) == 0
    assert main(args("2026-11", november)) == 0
    capsys.readouterr()

    # Recalculate directly from the survey answers and weights. A neutral
    # answer goes into the denominator but contributes no yes weight.
    _, original = csv_rows(source)
    original = {row["household_id"]: row for row in original}
    rates = []
    counts = []
    for folder, month in ((october, "10"), (november, "11")):
        fields, prepared = csv_rows(folder / "respondents.csv")
        assert fields == ["stratum", "psu", "base_weight", "ward", "household_id", outcome]
        assert len(prepared) == 96
        assert {row["household_id"] for row in prepared} == {
            code for code in original if code.startswith(month)
        }
        positive = total = Decimal(0)
        valid_count = 0
        for row in prepared:
            raw = original[row["household_id"]]
            assert row["ward"] == raw["ward_code"]
            assert row["stratum"] == raw["Sample_Stratum"]
            assert row["psu"] == raw["sample_block_id"]
            answer = raw[" Park_Cleanliness_Rating "].strip().lower()
            if answer in {"", "not applicable", "don't know"}:
                assert row[outcome] == ""
                continue
            weight = Decimal(raw[" FINAL_HOUSEHOLD_WEIGHT "].replace(",", ""))
            total += weight
            valid_count += 1
            if answer in {"very satisfied", "somewhat satisfied"}:
                positive += weight
                assert row[outcome] == "1"
            else:
                assert row[outcome] == "0"
        rates.append(float(100 * positive / total))
        counts.append(valid_count)

    comparison_args = args("2026-11", workbook_path) + [
        "--earlier", str(october / "report"), "--confirm-comparable", "--comparison-only",
    ]
    assert main(comparison_args) == 0
    assert capsys.readouterr().out.replace("\\", "/").splitlines() == [
        "Compared 2 of 3 cells across 1 outcome.",
        f"{outcome} had {counts[1]} valid responses in 2026-11.",
        f"Wrote {workbook_path.as_posix()}.",
    ]
    assert list(workbook_path.parent.iterdir()) == [workbook_path]
    workbook = load_workbook(workbook_path, read_only=True)
    try:
        assert workbook.sheetnames == ["Monthly summary", "Wave comparison", "Notes"]
        summary = list(workbook["Monthly summary"].values)
        assert summary[2][0].startswith("Valid n counts answers used in the estimate.")
        overall = next(row for row in summary if row[:2] == (outcome, "All respondents"))
        assert [float(value.split()[0]) for value in overall[2:4]] == pytest.approx(rates, abs=0.051)
        assert overall[4] == pytest.approx(rates[1] - rates[0])
        ward = next(row for row in workbook["Wave comparison"].values if row[0] == outcome and row[2] == "02")
        assert ward[12] == '[["ward"],["02"]]'
        notes = {row[0]: row[1:] for row in workbook["Notes"].values}
        definition, later_definition = notes[f"Definition - {outcome}"]
        assert later_definition is None  # The shared definition appears once.
        for phrase in (
            '"Very satisfied", "Somewhat satisfied" as yes (1)',
            '"Very dissatisfied" as no (0)',
            "The denominator includes only these answers.",
            'Exclude blank answers and "Not applicable", "Don\'t know".',
        ):
            assert phrase in definition
        assert notes[f"Valid responses - {outcome}"] == tuple(counts)
        assert notes["Weight source"] == ("Simulated final weights in represented households", None)
    finally:
        workbook.close()

    original_workbook = workbook_path.read_bytes()
    assert main(comparison_args) == 2
    assert "output file already exists" in capsys.readouterr().err
    assert workbook_path.read_bytes() == original_workbook


@pytest.mark.parametrize(("extension", "with_earlier"), [("xlsx", False), ("csv", True)])
def test_comparison_only_requires_an_earlier_report_and_excel_path(tmp_path, capsys, extension, with_earlier):
    output = tmp_path / f"comparison.{extension}"
    args = month_args(NOVEMBER, "2026-11", output) + ["--comparison-only"]
    if with_earlier:
        args += ["--earlier", str(tmp_path / "earlier" / "report"), "--confirm-comparable"]
    assert main(args) == 2
    assert "--comparison-only requires --earlier and a new .xlsx output file." in capsys.readouterr().err
    assert not output.exists()
