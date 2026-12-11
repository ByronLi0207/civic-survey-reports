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
