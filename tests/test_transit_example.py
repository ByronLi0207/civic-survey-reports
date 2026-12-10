import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "prepare_transit.py"
HEADER = (
    " interview MONTH ,Service Period,Sampled Route Shift, Ward ,Final Survey Weight,"
    "Wait at Boarding (Minutes),Overall Service Rating (1-5)\n"
)


def prepare(tmp_path, content, *options):
    source = tmp_path / "fieldwork.csv"
    source.write_text(content, encoding="utf-8-sig")
    output = tmp_path / "prepared"
    result = subprocess.run(
        [sys.executable, SCRIPT, source, output, *options], capture_output=True, text=True,
        env={**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0"},
    )
    return result, output


def test_transit_example_preserves_keys_and_recodes_raw_interviews(tmp_path):
    result, output = prepare(tmp_path, HEADER + (
        '2026-10-31, midday BENCHMARK ,rOUTE-A,nORTH," 1,250.50 ",15,4\n'
        '\n,,,,,,\n \n'
        '10/31/2026, midday BENCHMARK ,rOUTE-A,nORTH,1000,15.5,3\n'
        ' 10/2026 , midday BENCHMARK ,rOUTE-A,nORTH,1000,,\n'
        '2026-11, midday BENCHMARK ,rOUTE-B,nORTH,1000,16,5\n'
    ))
    assert result.returncode == 0, result.stderr
    with (output / "transit-2026-10.csv").open(newline="") as stream:
        header, *interviews = csv.reader(stream)
    assert header == [
        "stratum", "psu", "base_weight", "Ward", "Waited more than 15 minutes", "Rated service 4 or 5 of 5",
    ]
    assert interviews == [
        [" midday BENCHMARK ", "rOUTE-A", "1250.50", "nORTH", "0", "1"],
        [" midday BENCHMARK ", "rOUTE-A", "1000", "nORTH", "1", "0"],
        [" midday BENCHMARK ", "rOUTE-A", "1000", "nORTH", "", ""],
    ]
    assert (output / "transit-2026-11.csv").read_text().splitlines()[1].endswith(",1,1")
    configs = [json.loads((output / f"transit-2026-{month}.json").read_text()) for month in (10, 11)]
    assert [config.pop("period") for config in configs] == ["October 2026", "November 2026"]
    assert configs[0] == configs[1]


def test_ward_stratified_export_accepts_raw_column_names_and_keeps_zero_prefix(tmp_path):
    result, output = prepare(tmp_path, (
        ' Interview MONTH , Sampled route shift , wArd code , Final RIDER-TRIP Weight ,'
        'Wait at boarding (minutes),Overall service rating (1-5)\n'
        '10/22/2026,02-shift-06,02,"1,250.50",15.1,4\n'
        '\n2026-11-23,02-shift-24,02,1100,15,\n'
    ), "--stratify-by-ward")
    assert result.returncode == 0, result.stderr
    for month, expected in [
        (10, ["02", "02-shift-06", "1250.50", "02", "1", "1"]),
        (11, ["02", "02-shift-24", "1100", "02", "0", ""]),
    ]:
        with (output / f"transit-2026-{month}.csv").open(encoding="utf-8", newline="") as stream:
            _, *interviews = csv.reader(stream)
        assert interviews == [expected]


def test_ward_stratified_export_error_names_actual_weight_column(tmp_path):
    result, output = prepare(tmp_path, (
        'Interview month,Sampled route shift,Ward code,Final rider-trip weight,'
        'Wait at boarding (minutes),Overall service rating (1-5)\n'
        '2026-10-01,02-shift-06,02,"1,20.50",16,4\n'
    ), "--stratify-by-ward")
    assert result.returncode == 2
    assert "fieldwork.csv:2: Final rider-trip weight" in result.stderr
    assert 'positive weight such as "1,250.50"' in result.stderr
    assert not output.exists()


def test_transit_example_points_to_malformed_csv_row(tmp_path):
    result, output = prepare(tmp_path, HEADER + '2026-10,AM,Route-A,02,"1250,15,4\n')
    assert result.returncode == 2
    assert "fieldwork.csv:2: CSV row" in result.stderr
    assert "double quotes" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize(
    "column, raw, repair",
    [
        (0, "October", "YYYY-MM"),
        (4, '"1,05"', "positive weight"),
        (5, "-1", "nonnegative number"),
        (6, "7", "whole number from 1 to 5"),
    ],
)
def test_transit_example_reports_source_column_and_repair(tmp_path, column, raw, repair):
    interview = ["2026-10", "Weekday AM", "Route-A", "North", "1000", "15", "5"]
    interview[column] = raw
    result, output = prepare(tmp_path, HEADER + ",".join(interview) + "\n")
    assert result.returncode == 2
    assert "fieldwork.csv:2" in result.stderr
    assert HEADER.split(",")[column].strip().casefold() in result.stderr.casefold()
    assert repair in result.stderr
    assert not output.exists()


def test_transit_example_names_missing_column(tmp_path):
    result, output = prepare(tmp_path, HEADER.replace(" Ward ,", ""))
    assert result.returncode == 2
    assert "Ward" in result.stderr
    assert "add this column" in result.stderr
    assert not output.exists()
