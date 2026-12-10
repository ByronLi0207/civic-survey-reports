import codecs
import csv
import json
import subprocess
import sys

import pytest
from openpyxl import load_workbook

from surveykit.cli import main


WAIT = "Wait over 15 minutes"
SERVICE = "Service rated 4 or 5"
EARLIER_PERIOD = "October 2026 (fieldwork)"
LATER_PERIOD = "2026-11 / November"
HEADERS = [
    "Outcome", "Table", "Group",
    "Earlier period", "Earlier estimate (%)", "Earlier interval low (%)", "Earlier interval high (%)",
    "Earlier screening",
    "Later period", "Later estimate (%)", "Later interval low (%)", "Later interval high (%)", "Later screening",
    "Change (percentage points)", "Cell ID",
    "Earlier confidence level (%)", "Later confidence level (%)", "Earlier weighting", "Later weighting",
    "Earlier screening settings", "Later screening settings",
]


def write_wave(root, wave, *, legacy=False):
    earlier = wave == "earlier"
    respondents = root / f"{wave}-respondents.csv"
    with respondents.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        outcomes = ["outcome"] if legacy else [WAIT, SERVICE]
        writer.writerow(["stratum", "psu", "base_weight", "ward", *outcomes])
        for ward in ("01", "02", "03" if earlier else "04"):
            wait_yes = (0 if earlier else 4) if ward == "02" else (4 if earlier else 8)
            for index in range(12):
                weight = 2 if index == 11 else 1
                service = "" if ward == "02" and not earlier else int(index < (8 if earlier else 4))
                row = ["all", f"{ward}-{index}", weight, ward, int(index < wait_yes)]
                writer.writerow(row if legacy else [*row, service])
    config = root / f"{wave}-settings.json"
    settings = {
        "title": WAIT if legacy else "Transit fieldwork",
        "population": "Illustrative transit riders",
        "period": EARLIER_PERIOD if earlier else LATER_PERIOD,
        "survey_source": "Synthetic interviews",
        "weighting": "supplied",
        "disclosure": "precision",
        "domains": ["ward"],
        "reliability": {
            "min_n": 2 if earlier else 3,
            "min_effective_n": 1, "min_degrees_of_freedom": 1, "max_ci_width": 1,
        },
    }
    if not legacy:
        settings["outcomes"] = [WAIT, SERVICE] if earlier else [SERVICE, WAIT]
    config.write_text(json.dumps(settings), encoding="utf-8")
    bundle = root / wave
    assert main([
        "run" if legacy else "run-wave", "--input", str(respondents), "--config", str(config),
        "--output", str(bundle), "--formats", "csv",
    ]) == 0
    return bundle


@pytest.fixture
def waves(tmp_path, capsys):
    result = (write_wave(tmp_path, "earlier"), write_wave(tmp_path, "later"))
    capsys.readouterr()
    return result


def compare_args(waves, output, *, confirm=True):
    earlier, later = waves
    args = ["compare-waves", "--earlier", str(earlier), "--later", str(later), "--output", str(output)]
    return [*args, "--confirm-comparable"] if confirm else args


def comparison_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == HEADERS
        return {(row["Outcome"], row["Cell ID"]): row for row in reader}


def test_compare_csv_matches_outcome_and_raw_cell_id_after_reordering(waves, tmp_path, capsys):
    later = waves[1] / "estimates.csv"
    with later.open(encoding="utf-8", newline="") as stream:
        header, *rows = csv.reader(stream)
    key = header.index("cell_id")
    group = header.index("domain")
    for row in rows:
        if row[key] == '[["ward"],["01"]]':
            row[group] = "Renamed district for November"
    with later.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([f" {name.upper()} " for name in header])
        writer.writerow([])
        writer.writerows(reversed(rows))

    output = tmp_path / "comparison.CSV"
    assert main(compare_args(waves, output)) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Compared 4 of 10 cells across 2 outcomes.", f"Wrote {output}.",
    ]
    assert output.read_bytes().startswith(codecs.BOM_UTF8)
    rows = comparison_rows(output)
    assert len(rows) == 10

    wait = rows[WAIT, '[["ward"],["01"]]']
    assert (wait["Table"], wait["Group"]) == ("Ward", "01")
    assert (wait["Earlier period"], wait["Later period"]) == (EARLIER_PERIOD, LATER_PERIOD)
    assert wait["Earlier screening"] == wait["Later screening"] == "Passed screening"
    # Four of thirteen weighted rides meet the wait cutoff earlier and eight do later.
    assert float(wait["Earlier estimate (%)"]) == pytest.approx(400 / 13)
    assert float(wait["Later estimate (%)"]) == pytest.approx(800 / 13)
    assert float(wait["Change (percentage points)"]) == pytest.approx(400 / 13)
    service = rows[SERVICE, '[["ward"],["01"]]']
    assert float(service["Change (percentage points)"]) == pytest.approx(-400 / 13)


def test_compare_workbook_preserves_numeric_intervals_and_literal_ids(waves, tmp_path):
    output = tmp_path / "comparison.XLSX"
    assert main(compare_args(waves, output)) == 0
    workbook = load_workbook(output)
    try:
        assert workbook.sheetnames[0] == "Wave comparison"
        sheet = workbook["Wave comparison"]
        assert [cell.value for cell in sheet[4]] == HEADERS
        assert sheet.freeze_panes.endswith("5")
        assert sheet.auto_filter.ref == "A4:U14" or any(table.ref == "A4:U14" for table in sheet.tables.values())
        data = [dict(zip(HEADERS, cells)) for cells in sheet.iter_rows(min_row=5)]
        wait = next(row for row in data if row["Outcome"].value == WAIT and row["Group"].value == "01")
        assert wait["Group"].data_type == "s"
        assert wait["Cell ID"].value == '[["ward"],["01"]]'
        assert wait["Cell ID"].data_type == "s"
        # For this ward there are 12 valid PSUs and 36 total PSUs in the stratum.
        # Apply t(11) to the linearized score with the stratum factor 36/35.
        for label, expected in {
            "Earlier estimate (%)": 400 / 13,
            "Earlier interval low (%)": 1.23452558,
            "Earlier interval high (%)": 60.30393596,
            "Later estimate (%)": 800 / 13,
            "Later interval low (%)": 27.91556371,
            "Later interval high (%)": 95.16135937,
            "Change (percentage points)": 400 / 13,
            "Earlier confidence level (%)": 95,
            "Later confidence level (%)": 95,
        }.items():
            assert wait[label].value == pytest.approx(expected)
            assert wait[label].data_type == "n"
        assert "supplied" in wait["Earlier weighting"].value.casefold()
        assert "supplied" in wait["Later weighting"].value.casefold()
        assert "minimum 2 responses" in wait["Earlier screening settings"].value.casefold()
        assert "minimum 3 responses" in wait["Later screening settings"].value.casefold()
        suppressed = next(row for row in data if row["Outcome"].value == WAIT and row["Group"].value == "02")
        assert suppressed["Earlier screening"].value == "Suppressed"
        assert suppressed["Earlier estimate (%)"].value is None
        assert suppressed["Change (percentage points)"].value is None
    finally:
        workbook.close()


def test_compare_cells_retain_screening_and_blank_withheld_values(waves, tmp_path):
    output = tmp_path / "comparison.csv"
    assert main(compare_args(waves, output)) == 0
    rows = comparison_rows(output)
    for outcome, group, earlier, later in [
        (WAIT, "02", "Suppressed", "Passed screening"),
        (SERVICE, "02", "Passed screening", "Unavailable"),
        (WAIT, "03", "Passed screening", "Not in this wave"),
        (WAIT, "04", "Not in this wave", "Passed screening"),
    ]:
        row = rows[outcome, f'[["ward"],["{group}"]]']
        assert row["Change (percentage points)"] == ""
        assert (row["Earlier period"], row["Later period"]) == (EARLIER_PERIOD, LATER_PERIOD)
        for side, status in [("Earlier", earlier), ("Later", later)]:
            assert row[f"{side} screening"] == status
            values = [row[f"{side} {field} (%)"] for field in ("estimate", "interval low", "interval high")]
            if status == "Passed screening":
                assert all(value != "" for value in values)
            else:
                assert values == ["", "", ""]


def test_compare_uses_legacy_report_title_to_identify_single_outcome(tmp_path, capsys):
    waves = (write_wave(tmp_path, "earlier", legacy=True), write_wave(tmp_path, "later"))
    capsys.readouterr()
    output = tmp_path / "comparison.csv"
    assert main(compare_args(waves, output)) == 0
    assert capsys.readouterr().out.splitlines()[0] == "Compared 2 of 9 cells across 2 outcomes."
    rows = comparison_rows(output)
    key = '[["ward"],["01"]]'
    assert float(rows[WAIT, key]["Change (percentage points)"]) == pytest.approx(400 / 13)
    assert rows[SERVICE, key]["Earlier screening"] == "Not in this wave"
    assert rows[SERVICE, key]["Later screening"] == "Passed screening"


def test_compare_requires_explicit_confirmation_before_writing(waves, tmp_path):
    output = tmp_path / "comparison.csv"
    completed = subprocess.run(
        [sys.executable, "-m", "surveykit", *compare_args(waves, output, confirm=False)],
        capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 2
    assert "--confirm-comparable" in completed.stderr
    assert not output.exists()


@pytest.mark.parametrize(("side", "field", "value", "cause"), [
    ("later", "cell_id", None, "duplicate"),
    ("later", "estimate", "not-a-number", "proportion from 0 to 1"),
    ("earlier", "lower", "0.1234", "blank"),
])
def test_compare_rejects_invalid_estimate_records(waves, tmp_path, capsys, side, field, value, cause):
    estimates = waves[0 if side == "earlier" else 1] / "estimates.csv"
    with estimates.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        header = reader.fieldnames
        rows = list(reader)
    if value is None:
        rows.append(rows[0].copy())
        bad_line = len(rows) + 1
    else:
        index = 0 if side == "later" else next(i for i, row in enumerate(rows) if row["status"] == "unreliable")
        rows[index][field] = value
        bad_line = index + 2
    with estimates.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header)
        writer.writeheader()
        writer.writerows(rows)

    output = tmp_path / "comparison.csv"
    assert main(compare_args(waves, output)) == 2
    error = capsys.readouterr().err.casefold()
    assert str(estimates).casefold() in error
    assert f"line {bad_line}, column '{field}'" in error
    assert cause in error
    assert any(action in error for action in ("remove", "regenerate", "replace", "use", "leave", "export"))
    assert not output.exists()


@pytest.mark.parametrize("filename", ["estimates.csv", "manifest.json"])
def test_compare_requires_both_bundle_files(waves, tmp_path, capsys, filename):
    missing = waves[0] / filename
    missing.unlink()
    output = tmp_path / "comparison.csv"
    assert main(compare_args(waves, output)) == 2
    error = capsys.readouterr().err.casefold()
    assert str(missing).casefold() in error
    assert not output.exists()


def test_compare_rejects_unsupported_output_extension(waves, tmp_path, capsys):
    output = tmp_path / "comparison.pdf"
    assert main(compare_args(waves, output)) == 2
    error = capsys.readouterr().err.casefold()
    assert ".csv" in error and ".xlsx" in error
    assert not output.exists()


def test_compare_preserves_an_existing_output_file(waves, tmp_path, capsys):
    output = tmp_path / "comparison.csv"
    output.write_bytes(b"existing analyst file\n")
    assert main(compare_args(waves, output)) == 2
    assert "already exists" in capsys.readouterr().err.casefold()
    assert output.read_bytes() == b"existing analyst file\n"


@pytest.mark.parametrize("invalid_label", ["Overall\x01", "Large" * 6554])
def test_comparison_names_source_column_when_excel_cannot_store_a_label(waves, tmp_path, capsys, invalid_label):
    estimates = waves[0] / "estimates.csv"
    with estimates.open(newline="", encoding="utf-8") as stream:
        header, *rows = csv.reader(stream)
    rows[0][header.index("table")] = invalid_label
    with estimates.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)

    output = tmp_path / "comparison.xlsx"
    assert main(compare_args(waves, output)) == 2
    assert f"{estimates} line 2, column 'table'" in capsys.readouterr().err
    assert not output.exists()
