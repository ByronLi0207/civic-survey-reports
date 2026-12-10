import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "prepare_transit.py"
HEADER = (
    " interview MONTH ,Service Period,Sampled Route Shift, Ward ,Final Survey Weight,"
    "Wait at Boarding (Minutes),Overall Service Rating (1-5)\n"
)


def prepare(tmp_path, content):
    source = tmp_path / "fieldwork.csv"
    source.write_text(content, encoding="utf-8-sig")
    output = tmp_path / "prepared"
    result = subprocess.run([sys.executable, SCRIPT, source, output], capture_output=True, text=True)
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
