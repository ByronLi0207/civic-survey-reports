import csv
import io
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest
from scipy.stats import t


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(scope="module")
def rscript():
    rscript = shutil.which("Rscript")
    if not rscript:
        pytest.skip("The optional transit example requires R and survey")
    check = subprocess.run(
        [rscript, "--vanilla", "-e", 'quit(status = !requireNamespace("survey", quietly = TRUE))'],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        pytest.skip("The optional transit example requires the R survey package")
    return rscript


@pytest.fixture
def waves(tmp_path):
    subprocess.run(
        [sys.executable, EXAMPLES / "prepare_transit.py", EXAMPLES / "boarding-interviews.csv",
         tmp_path, "--stratify-by-ward"],
        check=True,
    )
    return [tmp_path / f"transit-2026-{month}.csv" for month in (10, 11)]


def invoke(rscript, waves, output):
    return subprocess.run(
        [rscript, "--vanilla", EXAMPLES / "compare_transit_intervals.R", *waves, output],
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "LC_ALL": "C"},
    )


def linearized_wait_rate(data, ward):
    valid = [(r, float(r[2]), int(r[4])) for r in data if r[3] == ward and r[4] != ""]
    weight_total = sum(weight for _, weight, _ in valid)
    rate = sum(weight * answer for _, weight, answer in valid) / weight_total
    cluster_scores = defaultdict(dict)
    for stratum, psu, *_ in data:
        cluster_scores[stratum][psu] = 0
    supported = defaultdict(set)
    for row, weight, answer in valid:
        stratum, psu = row[:2]
        cluster_scores[stratum][psu] += weight * (answer - rate) / weight_total
        supported[stratum].add(psu)
    variance = 0
    for scores in cluster_scores.values():
        count = len(scores)
        mean = sum(scores.values()) / count
        variance += count / (count - 1) * sum((score - mean) ** 2 for score in scores.values())
    df = sum(len(psus) - 1 for psus in supported.values())
    return rate, variance, df


@pytest.mark.parametrize("suffix, tolerance", [("csv", 5.1e-7), ("md", 0.051)])
def test_transit_intervals_match_full_design_taylor_scores(rscript, waves, tmp_path, suffix, tolerance):
    data = []
    for wave in waves:
        with wave.open(encoding="utf-8", newline="") as stream:
            header, *rows = csv.reader(stream)
        data.append(rows)
        with wave.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([" " + name.upper() + " " for name in header])
            writer.writerow([])
            writer.writerow([""] * len(header))
            for row in rows:
                stratum, psu, weight, ward, *answers = row
                label = "02 Est\u00e9" if ward == "02" else ward
                writer.writerow([stratum, psu, f"{float(weight):,.2f}", label, *answers])
    output = tmp_path / f"wait-change.{suffix}"
    before = set(tmp_path.iterdir())
    result = invoke(rscript, waves, output)
    assert result.returncode == 0, result.stderr
    assert set(tmp_path.iterdir()) == before | {output}
    assert result.stdout.replace("\\", "/").splitlines() == [
        "95% intervals excluded zero in 0 of 2 wards.",
        f"Wrote {output.as_posix()}.",
    ]
    if suffix == "csv":
        assert output.read_bytes().startswith(b"\xef\xbb\xbf")
        header, *rows = csv.reader(io.StringIO(output.read_text(encoding="utf-8-sig")))
        assert header == ["Ward code", "Change (percentage points)", "95% interval lower", "95% interval upper"]
    else:
        report = output.read_text(encoding="utf-8")
        assert "transit-2026-10.csv" in report
        assert "transit-2026-11.csv" in report
        assert "Final weights represent rider trips." in report
        rows = [[field.strip() for field in line.strip("|").split("|")]
                for line in report.splitlines() if line.startswith(("| 01 ", "| 02 "))]
    assert [row[0] for row in rows] == ["01", "02 Est\u00e9"]
    for ward, (_, *values) in zip(("01", "02"), rows, strict=True):
        old, new = [linearized_wait_rate(wave, ward) for wave in data]
        variance = old[1] + new[1]
        df = variance ** 2 / (old[1] ** 2 / old[2] + new[1] ** 2 / new[2])
        change = (new[0] - old[0]) * 100
        margin = t.ppf(0.975, df) * variance ** 0.5 * 100
        assert list(map(float, values)) == pytest.approx(
            [change, change - margin, change + margin], abs=tolerance
        )


@pytest.mark.parametrize(
    "column, split_ward",
    [
        pytest.param("psu", False, id="psu"),
        pytest.param("stratum", False, id="stratum"),
        pytest.param("Ward", False, id="single-ward-row"),
        pytest.param("Ward", True, id="split-ward"),
    ],
)
def test_transit_intervals_trim_design_codes(rscript, waves, tmp_path, column, split_ward):
    baseline = tmp_path / "baseline.csv"
    result = invoke(rscript, waves, baseline)
    assert result.returncode == 0, result.stderr

    padded_waves = waves if split_ward else waves[1:]
    for wave in padded_waves:
        with wave.open(encoding="utf-8", newline="") as stream:
            header, *rows = csv.reader(stream)
        index = header.index(column)
        if split_ward:
            ward_rows = [row for row in rows if row[index] == "02"]
            for row in ward_rows[::2]:
                row[index] += " "
        elif column == "Ward":
            rows[1][index] += " "
        else:
            rows[1][index] = " " + rows[1][index]
        with wave.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
            writer.writerow(header)
            writer.writerows(rows)

    output = tmp_path / "padded.csv"
    result = invoke(rscript, waves, output)
    assert result.returncode == 0, result.stderr
    assert output.read_bytes() == baseline.read_bytes()


@pytest.mark.parametrize(
    "row, column, repair",
    [
        ('01,shift,"1,05",01,1', "base_weight", "enter a positive final rider-trip weight"),
        ("01,shift,1000,01,yes", "Waited more than 15 minutes", "enter 0, 1"),
        ("01,shift,1000,01", "Waited more than 15 minutes", "include a field even when blank"),
        ('01,shift,"1000,01,1', "CSV", "close the quoted field"),
    ],
)
def test_transit_intervals_explain_invalid_export_rows(rscript, waves, tmp_path, row, column, repair):
    header = "stratum,psu,base_weight,Ward,Waited more than 15 minutes"
    waves[0].write_text(f"{header}\n\n{row}\n", encoding="utf-8-sig")
    output = tmp_path / "wait-change.md"
    result = invoke(rscript, waves, output)
    assert result.returncode != 0
    assert f"{waves[0].name}:3: {column}: {repair}" in result.stderr
    assert not output.exists()


def test_transit_intervals_keep_existing_output(rscript, waves, tmp_path):
    output = tmp_path / "wait-change.md"
    output.write_bytes(b"Keep the first report.\n")
    before = set(tmp_path.iterdir())
    result = invoke(rscript, waves, output)
    assert result.returncode != 0
    assert "wait-change.md: output file already exists. Choose a new file." in result.stderr
    assert output.read_bytes() == b"Keep the first report.\n"
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@"])
def test_transit_interval_csv_rejects_formula_prefix(rscript, waves, tmp_path, prefix):
    header, first, *_ = waves[0].read_text(encoding="utf-8").splitlines()
    ward = f'  {prefix}02'
    fields = first.split(",")
    fields[3] = f'"{ward}"'
    waves[0].write_text(f"{header}\n{','.join(fields)}\n", encoding="utf-8-sig")
    output = tmp_path / "wait-change.csv"
    result = invoke(rscript, waves, output)
    assert result.returncode != 0
    assert f"{waves[0].name}:2: Ward: choose Markdown output" in result.stderr
    assert not output.exists()


def test_transit_interval_markdown_escapes_ward_text(rscript, waves, tmp_path):
    ward = "02 | <tag> * [name](link)"
    for wave in waves:
        with wave.open(encoding="utf-8", newline="") as stream:
            header, *rows = csv.reader(stream)
        with wave.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            for row in rows:
                if row[3] == "02":
                    row[3] = ward
                writer.writerow(row)
    output = tmp_path / "wait-change.md"
    result = invoke(rscript, waves, output)
    assert result.returncode == 0, result.stderr
    row = next(line for line in output.read_text(encoding="utf-8").splitlines() if line.startswith("| 02"))
    assert row.count("|") == 5
    assert "02 &#124; &lt;tag&gt; &#42; &#91;name&#93;(link)" in row
