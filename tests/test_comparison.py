import codecs
import csv
import json
import subprocess
import sys
from pathlib import Path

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
WORKBOOK_HEADERS = [
    "Outcome", "Table", "Group",
    "Earlier estimate (%)", "Earlier interval low (%)", "Earlier interval high (%)", "Earlier screening",
    "Later estimate (%)", "Later interval low (%)", "Later interval high (%)", "Later screening",
    "Change (percentage points)", "Cell ID",
]


def write_wave(
    root, wave, *, legacy=False, min_n=None, confidential=False, extra_table=False, definitions=False, formats="csv",
):
    earlier = wave == "earlier"
    respondents = root / f"{wave}-respondents.csv"
    with respondents.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        outcomes = ["outcome"] if legacy else [WAIT, SERVICE]
        writer.writerow(["stratum", "psu", "base_weight", "ward", "route", *outcomes])
        for ward in ("01", "02", "03" if earlier else "04"):
            wait_yes = (0 if earlier else 4) if ward == "02" else (4 if earlier else 8)
            for index in range(12):
                weight = 2 if index == 11 else 1
                service = "" if ward == "02" and not earlier else int(index < (8 if earlier else 4))
                row = ["all", f"{ward}-{index}", weight, ward, ward, int(index < wait_yes)]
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
            "min_n": min_n if min_n is not None else (2 if earlier else 3),
            "min_effective_n": 1, "min_degrees_of_freedom": 1, "max_ci_width": 1,
        },
    }
    if not legacy:
        settings["outcomes"] = [WAIT, SERVICE] if earlier else [SERVICE, WAIT]
    if confidential:
        settings.update(
            disclosure="complementary", release_profile="confidential", approved_levels={"ward": ["01", "02", "03"]},
        )
    if extra_table:
        settings["domains"].append("route")
    if definitions:
        settings["outcome_definitions"] = {WAIT: "Count waits over 15 minutes among riders who gave a wait time."}
        settings["survey_source"] = f"Synthetic interviews for {wave} fieldwork"
        settings["weights_source"] = f"Simulated rider-trip weights for {wave} fieldwork"
    config.write_text(json.dumps(settings), encoding="utf-8")
    bundle = root / wave
    assert main([
        "run" if legacy else "run-wave", "--input", str(respondents), "--config", str(config),
        "--output", str(bundle), "--formats", formats,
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


def test_compare_verifies_estimates_before_writing(waves, tmp_path, capsys):
    original = tmp_path / "original.xlsx"
    assert main([*compare_args(waves, original), "--verify-estimates"]) == 0
    assert original.is_file()
    capsys.readouterr()

    estimates = waves[1] / "estimates.csv"
    with estimates.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        columns, rows = reader.fieldnames, list(reader)
    row = next(row for row in rows if row["status"] == "publishable")
    row["estimate"] = str((float(row["estimate"]) + float(row["upper"])) / 2)
    with estimates.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    assert main(compare_args(waves, tmp_path / "unchecked.xlsx")) == 0
    output = tmp_path / "verified.xlsx"
    assert main([*compare_args(waves, output), "--verify-estimates"]) == 2
    error = capsys.readouterr().err
    assert f"{estimates}: fingerprint does not match {waves[1] / 'manifest.json'}" in error
    assert not output.exists()


@pytest.mark.parametrize("rewrite", ("same-length edit", "spreadsheet resave"))
def test_verify_estimates_checks_the_original_bytes(waves, tmp_path, capsys, rewrite):
    estimates = waves[0] / "estimates.csv"
    original = estimates.read_bytes()
    if rewrite == "same-length edit":
        changed = original.replace(b",36,0,", b",35,1,", 1)
        assert changed != original and len(changed) == len(original)
    else:
        changed = codecs.BOM_UTF8 + original.replace(b"\n", b"\r\n")
    estimates.write_bytes(changed)

    assert main(compare_args(waves, tmp_path / "unchecked.csv")) == 0
    output = tmp_path / "verified.csv"
    assert main([*compare_args(waves, output), "--verify-estimates"]) == 2
    assert "fingerprint does not match" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("artifact_list", ("missing", "duplicate"))
def test_verify_estimates_requires_one_manifest_entry(waves, tmp_path, capsys, artifact_list):
    manifest = waves[1] / "manifest.json"
    metadata = json.loads(manifest.read_bytes())
    if artifact_list == "missing":
        del metadata["artifacts"]
    else:
        metadata["artifacts"].extend(metadata["artifacts"][:])
    manifest.write_text(json.dumps(metadata), encoding="utf-8")

    assert main(compare_args(waves, tmp_path / "unchecked.csv")) == 0
    output = tmp_path / "verified.csv"
    assert main([*compare_args(waves, output), "--verify-estimates"]) == 2
    assert f"{manifest}: expected one fingerprint for estimates.csv" in capsys.readouterr().err
    assert not output.exists()


def test_verify_estimates_accepts_the_two_files_from_format_four_and_five_bundles(tmp_path, capsys):
    waves = (
        write_wave(tmp_path, "earlier", legacy=True, formats="xlsx,csv"),
        write_wave(tmp_path, "later", formats="xlsx,csv"),
    )
    for bundle in waves:
        (bundle / "crosstabs.xlsx").unlink()
    capsys.readouterr()

    output = tmp_path / "verified.xlsx"
    assert main([*compare_args(waves, output), "--verify-estimates"]) == 0
    assert "Verified both estimate CSVs against their manifests." in capsys.readouterr().out
    assert output.is_file()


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
    summary, location = capsys.readouterr().out.splitlines()
    assert summary == "Compared 4 of 10 cells across 2 outcomes."
    assert location.startswith("Wrote ") and location.endswith(".")
    assert Path(location.removeprefix("Wrote ").removesuffix(".")) == output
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
        assert workbook.sheetnames == ["Monthly summary", "Wave comparison", "Notes"]
        sheet = workbook["Wave comparison"]
        assert [cell.value for cell in sheet[4]] == WORKBOOK_HEADERS
        assert sheet.freeze_panes.endswith("5")
        assert sheet.auto_filter.ref == "A4:M14" or any(table.ref == "A4:M14" for table in sheet.tables.values())
        data = [dict(zip(WORKBOOK_HEADERS, cells)) for cells in sheet.iter_rows(min_row=5)]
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
        }.items():
            assert wait[label].value == pytest.approx(expected)
            assert wait[label].data_type == "n"
        suppressed = next(row for row in data if row["Outcome"].value == WAIT and row["Group"].value == "02")
        assert suppressed["Earlier screening"].value == "Suppressed"
        assert suppressed["Earlier estimate (%)"].value is None
        assert suppressed["Change (percentage points)"].value is None

        notes = workbook["Notes"]
        assert tuple(cell.value for cell in notes[4]) == ("Method", "Earlier", "Later")
        settings = {label: (earlier, later) for label, earlier, later in notes.iter_rows(min_row=5, values_only=True)}
        assert settings["Reporting period"] == (EARLIER_PERIOD, LATER_PERIOD)
        assert settings["Confidence level (%)"] == (95, 95)
        assert settings["Weighting method"] == ("Supplied final weights", "Supplied final weights")
        assert "minimum 2 responses" in settings["Screening settings"][0].casefold()
        assert "minimum 3 responses" in settings["Screening settings"][1].casefold()
        assert sum(
            isinstance(value, str) and "unrounded estimates" in value.casefold()
            for tab in workbook for row in tab.values for value in row
        ) == 1
    finally:
        workbook.close()


@pytest.mark.parametrize("legacy_flag", [[], ["--monthly-summary"]])
def test_monthly_summary_is_a_copyable_first_sheet(waves, tmp_path, capsys, legacy_flag):
    output = tmp_path / "comparison.xlsx"
    assert main([*compare_args(waves, output), *legacy_flag]) == 0
    summary, location = capsys.readouterr().out.splitlines()
    assert summary == "Compared 4 of 10 cells across 2 outcomes."
    assert Path(location.removeprefix("Wrote ").removesuffix(".")) == output
    assert list(output.parent.glob("comparison.*")) == [output]
    workbook = load_workbook(output)
    try:
        assert workbook.sheetnames == ["Monthly summary", "Wave comparison", "Notes"]
        sheet = workbook.active
        assert sheet.title == "Monthly summary"
        assert [cell.value for cell in sheet[6]] == [
            "Outcome", "Group", f"Earlier wave\n{EARLIER_PERIOD}", f"Later wave\n{LATER_PERIOD}",
            "Change (percentage points)",
        ]
        assert sheet.auto_filter.ref == "A6:E16"
        assert sheet.freeze_panes == "C7"
        assert "95%" in sheet["A2"].value and "unrounded estimates" in sheet["A2"].value
        assert "Valid n" in sheet["A3"].value and "descriptive" in sheet["A3"].value
        assert sheet["A4"].value == "Population — Illustrative transit riders"
        rows = {(row[0].value, row[1].value): row for row in sheet.iter_rows(min_row=7)}
        wait = rows[WAIT, "01"]
        assert wait[1].data_type == "s"
        assert wait[2].value == "30.8 (1.2 to 60.3); n=12"
        assert wait[3].value == "61.5 (27.9 to 95.2); n=12"
        # Four additional weighted yes responses out of 13 weighted rides.
        assert wait[4].value == pytest.approx(100 * 4 / 13)
        assert wait[4].number_format == "+0.0;-0.0;0.0"
        assert rows[WAIT, "02"][2].value == "Suppressed"
        assert rows[SERVICE, "02"][3].value == "Unavailable"
        assert rows[WAIT, "04"][2].value == "Not in this wave"
        assert all(rows[key][4].value is None for key in ((WAIT, "02"), (SERVICE, "02"), (WAIT, "04")))
        assert [cell.value for cell in workbook["Wave comparison"][4]] == WORKBOOK_HEADERS
        notes = workbook["Notes"]
        assert notes.max_column == 3
        assert all(label in notes["A2"].value for label in ("earlier", "later", "estimates.csv", "manifest.json", "version"))
    finally:
        workbook.close()


def test_monthly_summary_keeps_tables_with_the_same_group_keys_distinct(tmp_path):
    waves = (write_wave(tmp_path, "earlier", extra_table=True), write_wave(tmp_path, "later", extra_table=True))
    output = tmp_path / "comparison.xlsx"
    assert main(compare_args(waves, output)) == 0
    workbook = load_workbook(output)
    try:
        groups = [row[1] for row in workbook.active.iter_rows(min_row=7, values_only=True) if row[0] == WAIT]
        assert "Ward\n01" in groups and "Route\n01" in groups
        assert len(set(groups)) == len(groups)
    finally:
        workbook.close()


def test_handoff_names_groups_and_carries_reasons_and_provenance(tmp_path):
    waves = []
    for wave in ("earlier", "later"):
        bundle = write_wave(tmp_path, wave, definitions=True)
        parent = tmp_path / f"{wave}-month"
        parent.mkdir()
        waves.append(bundle.rename(parent / "report"))
    lookup = tmp_path / "ward-names.csv"
    lookup.write_text(" FIELD , Code , NAME \n\nWARD,01,Maple Ridge\nward,02,Multifield Park\n", encoding="utf-8-sig")
    output = tmp_path / "handoff.xlsx"
    assert main([*compare_args(waves, output), "--group-labels", str(lookup)]) == 0
    workbook = load_workbook(output)
    try:
        sheet = workbook.active
        assert sheet.max_column == 5
        summary = {(row[0], row[1]): row[2:] for row in sheet.iter_rows(min_row=7, values_only=True)}
        # Four additional weighted yes responses out of 13 weighted rides.
        assert summary[WAIT, "01 - Maple Ridge"][2] == pytest.approx(400 / 13)
        assert summary[WAIT, "02 - Multifield Park"][0] == "Suppressed"
        assert summary[WAIT, "02 - Multifield Park"][2] is None
        assert summary[WAIT, "03"][1] == "Not in this wave"

        detail = workbook["Wave comparison"]
        assert [cell.value for cell in detail[4]] == WORKBOOK_HEADERS
        details = {
            (row[0], row[12]): row for row in detail.iter_rows(min_row=5, values_only=True)
        }
        key = '[["ward"],["02"]]'
        assert details[WAIT, key][2] == "02"
        assert details[WAIT, key][6] == "Suppressed\nNo observed events or no observed non-events"
        assert details[SERVICE, key][10] == "Unavailable\nNo valid responses"
        notes = workbook["Notes"]
        assert all(name in notes["A2"].value for name in ("earlier-month/report", "later-month/report", "ward-names.csv"))
        methods = {label: (earlier, later) for label, earlier, later in notes.iter_rows(min_row=5, values_only=True)}
        assert methods["Confidence level (%)"] == (95, None)
        version_row = next(cell.row for cell in notes["A"] if cell.value == "Report version")
        assert f"B{version_row}:C{version_row}" in notes.merged_cells
        assert methods["Survey source"] == (
            "Synthetic interviews for earlier fieldwork", "Synthetic interviews for later fieldwork",
        )
        assert methods["Weight source"] == (
            "Simulated rider-trip weights for earlier fieldwork", "Simulated rider-trip weights for later fieldwork",
        )
        assert methods[f"Definition - {WAIT}"] == ("Count waits over 15 minutes among riders who gave a wait time.", None)
        assert methods[f"Definition - {SERVICE}"] == ("Not recorded", None)
        assert methods[f"Valid responses - {SERVICE}"] == (36, 24)
        assert methods[f"Valid responses - {WAIT}"] == (36, 36)
    finally:
        workbook.close()


def test_handoff_keeps_confidential_reasons_and_counts_redacted(tmp_path):
    waves = (write_wave(tmp_path, "earlier", confidential=True), write_wave(tmp_path, "later"))
    estimates = waves[0] / "estimates.csv"
    with estimates.open(encoding="utf-8-sig", newline="") as stream:
        header, *rows = csv.reader(stream)
    for row in rows:
        row[header.index("reasons")] = "Private diagnostics"
        row[header.index("n")] = "12"
    with estimates.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)
    manifest = waves[0] / "manifest.json"
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    metadata["report"]["valid_responses"] = {WAIT: 36}
    manifest.write_text(json.dumps(metadata), encoding="utf-8")
    output = tmp_path / "handoff.xlsx"
    assert main([*compare_args(waves, output), "--handoff"]) == 0
    workbook = load_workbook(output)
    try:
        detail = workbook["Wave comparison"]
        row = next(
            row for row in detail.iter_rows(min_row=5, values_only=True)
            if row[0] == WAIT and row[12] == '[["ward"],["02"]]'
        )
        assert row[6] == "Suppressed\nEstimate withheld under the release policy"
        notes = workbook["Notes"]
        methods = {label: (earlier, later) for label, earlier, later in notes.iter_rows(min_row=5, values_only=True)}
        assert methods[f"Valid responses - {WAIT}"] == ("Not released", 36)
    finally:
        workbook.close()


def test_handoff_accepts_group_lookup_with_excel_padding(waves, tmp_path):
    lookup = tmp_path / "ward-names.csv"
    lookup.write_bytes("Field,Code,Name,\r\nward,01,Cedar Heights,\r\n,,,\r\n".encode("utf-8-sig"))
    output = tmp_path / "handoff.xlsx"

    assert main([*compare_args(waves, output), "--group-labels", str(lookup)]) == 0
    workbook = load_workbook(output)
    try:
        assert "01 - Cedar Heights" in [cell.value for cell in workbook["Monthly summary"]["B"]]
    finally:
        workbook.close()


@pytest.mark.parametrize(("data", "location", "cause"), [
    ("field,code\nward,01\n", "line 1, column 'name'", "add or rename a header"),
    ("field,code,name\nward,01,Maple Ridge\nWARD,01,Maple Ridge\n", "line 3, column 'code'", "only one name"),
    ("field,code,name\nward,01,\n", "line 2, column 'name'", "enter a value"),
])
def test_handoff_rejects_invalid_group_lookup(waves, tmp_path, capsys, data, location, cause):
    lookup = tmp_path / "ward-names.csv"
    lookup.write_text(data, encoding="utf-8-sig")
    output = tmp_path / "handoff.xlsx"
    assert main([*compare_args(waves, output), "--group-labels", str(lookup)]) == 2
    error = capsys.readouterr().err
    assert f"{lookup} {location}" in error
    assert cause in error
    assert not output.exists()


@pytest.mark.parametrize("argument", [["--handoff"], ["--group-labels", "ward-names.csv"]])
def test_handoff_requires_xlsx(waves, tmp_path, capsys, argument):
    output = tmp_path / "handoff.csv"
    assert main([*compare_args(waves, output), *argument]) == 2
    assert "require an .xlsx output" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("earlier_population", [None, "Morning riders"])
def test_monthly_summary_identifies_wave_settings_when_they_differ(waves, tmp_path, earlier_population):
    manifest = waves[0] / "manifest.json"
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    metadata["analysis"]["confidence_level"] = 0.90
    del metadata["software"]
    if earlier_population is None:
        del metadata["report"]["population"]
    else:
        metadata["report"]["population"] = earlier_population
    manifest.write_text(json.dumps(metadata), encoding="utf-8")
    output = tmp_path / "comparison.xlsx"
    assert main(compare_args(waves, output)) == 0
    workbook = load_workbook(output)
    try:
        assert "90% earlier, 95% later" in workbook.active["A2"].value
        assert "earlier (version unknown)" in workbook["Notes"]["A2"].value
        population = workbook.active["A4"].value
        if earlier_population is None:
            assert population == "Later population — Illustrative transit riders"
        else:
            assert population == "Earlier population — Morning riders\nLater population — Illustrative transit riders"
    finally:
        workbook.close()


def test_monthly_summary_respects_confidential_and_older_wave_counts(tmp_path):
    waves = (write_wave(tmp_path, "earlier", confidential=True), write_wave(tmp_path, "later", legacy=True))
    for bundle, retain_fake_counts in zip(waves, (True, False), strict=True):
        estimates = bundle / "estimates.csv"
        with estimates.open(encoding="utf-8", newline="") as stream:
            header, *rows = csv.reader(stream)
        column = header.index("n")
        for row in rows:
            if retain_fake_counts:
                row[column] = "1,250"
            else:
                del row[column]
        if not retain_fake_counts:
            del header[column]
        with estimates.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)
    output = tmp_path / "comparison.xlsx"
    assert main(compare_args(waves, output)) == 0
    workbook = load_workbook(output)
    try:
        row = next(row for row in workbook.active.iter_rows(min_row=7, values_only=True) if row[:2] == (WAIT, "01"))
        assert " to " in row[2] and " to " in row[3]
        assert "n=" not in row[2] and "n=" not in row[3]
    finally:
        workbook.close()


@pytest.mark.parametrize("value", ["1,250", "12,50", "0", "12.5"])
def test_monthly_summary_reads_published_counts_with_file_line_errors(waves, tmp_path, capsys, value):
    estimates = waves[0] / "estimates.csv"
    with estimates.open(encoding="utf-8", newline="") as stream:
        header, *rows = csv.reader(stream)
    rows[0][header.index("n")] = value
    with estimates.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([f" {name.upper()} " for name in header])
        writer.writerow([])
        writer.writerows(rows)
    output = tmp_path / "comparison.xlsx"
    result = main(compare_args(waves, output))
    if value == "1,250":
        assert result == 0
        workbook = load_workbook(output)
        try:
            assert workbook.active["C7"].value.endswith("n=1,250")
        finally:
            workbook.close()
    else:
        assert result == 2
        error = capsys.readouterr().err
        assert f"{estimates} line 3, column 'n'" in error
        assert "whole number" in error
        assert not output.exists()


def test_legacy_monthly_summary_flag_requires_an_excel_output(waves, tmp_path, capsys):
    output = tmp_path / "comparison.csv"
    assert main([*compare_args(waves, output), "--monthly-summary"]) == 2
    assert "--monthly-summary requires an .xlsx output" in capsys.readouterr().err
    assert not output.exists()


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


def test_compare_csv_omits_columns_empty_for_every_cell(tmp_path):
    waves = (write_wave(tmp_path, "earlier", min_n=99), write_wave(tmp_path, "later"))
    output = tmp_path / "comparison.csv"
    assert main(compare_args(waves, output)) == 0
    with output.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        empty_columns = {
            "Earlier estimate (%)", "Earlier interval low (%)", "Earlier interval high (%)", "Change (percentage points)",
        }
        assert reader.fieldnames == [header for header in HEADERS if header not in empty_columns]
        rows = list(reader)
        assert len(rows) == 10
        assert {row["Earlier screening"] for row in rows} == {"Suppressed", "Not in this wave"}
        assert any(row["Later estimate (%)"] for row in rows)


def test_compare_csv_keeps_a_column_of_zero_changes(waves, tmp_path):
    output = tmp_path / "comparison.csv"
    assert main(compare_args((waves[0], waves[0]), output)) == 0
    rows = comparison_rows(output)
    changes = {row["Change (percentage points)"] for row in rows.values()}
    assert {float(change) for change in changes if change} == {0.0}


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
