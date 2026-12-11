import csv
import json
import math
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.answers import parse_answer_codes
from surveykit.cli import main, read_respondents


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
OUTCOMES = ["Service satisfaction", "Hours support"]


def wave_args(destination, *, respondents=None, margins=None, settings=None):
    return [
        "run-wave", "--input", str(respondents or EXAMPLES / "wave.csv"),
        "--margins", str(margins or EXAMPLES / "wave-margins.csv"),
        "--config", str(settings or EXAMPLES / "wave.json"), "--output", str(destination),
    ]


def spreadsheet_copy(path, text):
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-8-sig"))
    return path


@pytest.mark.parametrize("quoting", [csv.QUOTE_MINIMAL, csv.QUOTE_ALL])
def test_wave_explains_how_to_reexport_semicolon_csv(tmp_path, capsys, quoting):
    respondents = tmp_path / "spreadsheet.csv"
    with respondents.open("w", encoding="utf-8-sig", newline="") as stream:
        stream.write("\r\n")
        writer = csv.writer(stream, delimiter=";", quoting=quoting)
        writer.writerow(["Sampling Stratum", "Cluster ID", "Final Weight", "District", *OUTCOMES])
        writer.writerow(["01", "001", "1,25", "Central", "1", ""])
    bundle = tmp_path / "wave"

    assert main(wave_args(bundle, respondents=respondents)) == 2
    error = capsys.readouterr().err
    assert f"respondents CSV {respondents.name!r} line 2" in error
    assert "semicolon-separated header" in error
    assert "UTF-8 CSV with a comma as the field separator" in error
    assert "decimal point" in error
    assert not bundle.exists()


@pytest.mark.parametrize(
    "weight, answer, column, fix",
    [
        ('"1,25"', "1", "base_weight", "write 1.25 for a decimal comma of 1,25"),
        ("1.25", "N/A", OUTCOMES[0], "Clear any missing-answer codes before exporting"),
    ],
)
def test_wave_explains_how_to_normalize_spreadsheet_values(tmp_path, capsys, weight, answer, column, fix):
    respondents = spreadsheet_copy(
        tmp_path / "spreadsheet.csv",
        f"Stratum,PSU,Base_Weight,District,{','.join(OUTCOMES)}\n01,001,{weight},Central,{answer},\n",
    )
    bundle = tmp_path / "wave"

    assert main(wave_args(bundle, respondents=respondents)) == 2
    error = capsys.readouterr().err
    assert f"respondents CSV {respondents.name!r} line 2, column {column!r}" in error
    assert fix in error
    assert not bundle.exists()


def test_wave_decodes_declared_answers_with_distinct_valid_bases(tmp_path, capsys):
    source = EXAMPLES / "tenant-services.csv"
    config = EXAMPLES / "tenant-services.json"
    output = tmp_path / "tenant-services"
    assert main([
        "run-wave", "--input", str(source), "--config", str(config),
        "--formats", "xlsx,csv", "--output", str(output),
    ]) == 0
    assert "Precision screening kept 5 of 6 cells across 2 outcomes." in capsys.readouterr().out
    with (output / "estimates.csv").open(newline="") as stream:
        overall = {row["outcome"]: row for row in csv.DictReader(stream) if row["table"] == "Overall"}
    for name, n, missing, base, yes in (
        ("Repairs completed", 108, 12, 161.50, 82.00),
        ("Updates helpful", 107, 13, 159.75, 77.25),
    ):
        row = overall[name]
        assert int(row["n"]) == n
        assert int(row["n_missing"]) == missing
        assert float(row["weighted_base"]) == pytest.approx(base)
        assert float(row["estimate"]) == pytest.approx(yes / base)
    assert (output / "crosstabs.xlsx").is_file()


@pytest.mark.parametrize(("updates", "n_updates"), [(" ", 0), ("1.0", 1)])
def test_coded_wave_keeps_one_unicode_answer_and_unmapped_outcome_behavior(tmp_path, capsys, updates, n_updates):
    source = spreadsheet_copy(
        tmp_path / "tenant-single.csv",
        "Stratum,PSU,base_weight,Final Weight,service_area,Repairs completed,Updates helpful\n"
        f'A,001,"1,250.50",987,02 - Côte Terrace, CAFÉ OK ,{updates}\n',
    )
    raw = json.loads((EXAMPLES / "tenant-services.json").read_bytes())
    raw["outcome_answers"] = {"Repairs completed": {"yes": ["Café OK"], "no": ["No"]}}
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(raw), encoding="utf-8")
    answer_codes = parse_answer_codes(raw["outcome_answers"]["Repairs completed"], "Repairs completed")
    frame = read_respondents(
        source.read_bytes(), outcomes=raw["outcomes"], factors=("service_area",),
        outcome_answers={"Repairs completed": answer_codes},
    )
    assert frame.at[0, "repairs completed"] == 1.0
    assert frame.at[0, "base_weight"] == 1250.50
    assert frame.at[0, "service_area"] == "02 - Côte Terrace"
    assert frame["updates helpful"].count() == n_updates
    if n_updates:
        assert frame.at[0, "updates helpful"] == 1.0
    output = tmp_path / "wave"
    assert main([
        "run-wave", "--input", str(source), "--config", str(config),
        "--formats", "csv", "--output", str(output),
    ]) == 2
    assert "Variance estimation needs at least one stratum with two or more sampled PSUs" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize(("problem", "message"), [
    ("literal code", "line 2, column 'Repairs completed': answer code '01' is missing from outcome_answers"),
    ("wrong key", "outcome_answers must be an object keyed by the configured outcome names"),
    ("conflicting codes", "outcome_answers.Repairs completed.no: put each answer in only one of yes, no and exclude"),
    ("weight format", "line 2, column 'base_weight':"),
])
def test_coded_wave_rejects_ambiguous_codes_and_bad_weights_before_writing(tmp_path, capsys, problem, message):
    raw = json.loads((EXAMPLES / "tenant-services.json").read_bytes())
    if problem == "wrong key":
        raw["outcome_answers"]["repairs completed"] = raw["outcome_answers"].pop("Repairs completed")
    if problem == "conflicting codes":
        raw["outcome_answers"]["Repairs completed"] = {"yes": ["Café OK"], "no": [" CAFÉ OK "]}
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(raw), encoding="utf-8")
    repair = "01" if problem == "literal code" else "1"
    weight = '"1,25"' if problem == "weight format" else "1.25"
    source = spreadsheet_copy(
        tmp_path / "tenant-check.csv",
        "Stratum,PSU,base_weight,service_area,Repairs completed,Updates helpful\n"
        f"A,001,{weight},02 - Côte Terrace,{repair},Helpful\n",
    )
    output = tmp_path / "wave"
    assert main([
        "run-wave", "--input", str(source), "--config", str(config),
        "--formats", "csv", "--output", str(output),
    ]) == 2
    error = capsys.readouterr().err
    assert message in error
    if problem == "weight format":
        assert "write 1.25 for a decimal comma of 1,25" in error
    assert not output.exists()


def test_wave_calibrates_all_records_and_checks_each_outcome_with_its_own_valid_base(tmp_path, capsys):
    respondents = spreadsheet_copy(tmp_path / "respondents.csv", (EXAMPLES / "wave.csv").read_text())
    margins = spreadsheet_copy(tmp_path / "margins.csv", (EXAMPLES / "wave-margins.csv").read_text())
    bundle = tmp_path / "wave"
    assert main(wave_args(bundle, respondents=respondents, margins=margins)) == 0
    output = capsys.readouterr().out.splitlines()
    assert output[0] == "Precision screening kept 6 of 6 cells across 2 outcomes."
    assert output[1] == f"Open {bundle / 'crosstabs.xlsx'} to review the estimates."
    assert "The board brief covers only the first outcome, 'Service satisfaction'." in output
    with respondents.open(encoding="utf-8-sig", newline="") as stream:
        records = [{key.casefold(): value for key, value in row.items()} for row in csv.DictReader(stream)]
    district = [row["district"] for row in records]
    start = [float(row["base_weight"].replace(",", "")) for row in records]
    targets = {"Central": 26000, "Outlying": 14000}
    # A single control factor has a closed-form solution.
    starts_by_district = {level: sum(w for w, d in zip(start, district) if d == level) for level in targets}
    weights = [w * targets[d] / starts_by_district[d] for w, d in zip(start, district)]
    with (bundle / "estimates.csv").open(newline="") as stream:
        estimates = list(csv.DictReader(stream))
    assert [(row["outcome"], row["domain"]) for row in estimates] == [
        (outcome, domain) for outcome in OUTCOMES for domain in ("All respondents", *targets)
    ]
    for row in estimates:
        label = row["domain"]
        values = [record[row["outcome"].casefold()] for record in records]
        valid = [bool(y) and label in (d, "All respondents") for y, d in zip(values, district)]
        base = sum(w for w, keep in zip(weights, valid) if keep)
        rate = sum(w for w, y, keep in zip(weights, values, valid) if keep and y == "1") / base
        # With one control, residualize the ratio score by subtracting its weighted district mean.
        scores = [(int(y) - rate) / base if keep else 0 for y, keep in zip(values, valid)]
        means = {
            level: sum(w * s for w, s, d in zip(weights, scores, district) if d == level) / targets[level]
            for level in targets
        }
        by_stratum = defaultdict(lambda: defaultdict(float))
        for record, w, score, d in zip(records, weights, scores, district):
            by_stratum[record["stratum"]][record["psu"]] += w * (score - means[d])
        variance = 0
        for cluster_totals in by_stratum.values():
            m = len(cluster_totals)
            mean = sum(cluster_totals.values()) / m
            variance += m / (m - 1) * sum((score - mean) ** 2 for score in cluster_totals.values())
        assert int(row["n"]) == sum(valid)
        assert float(row["weighted_base"]) == pytest.approx(base)
        assert float(row["estimate"]) == pytest.approx(rate)
        assert float(row["standard_error"]) == pytest.approx(math.sqrt(variance))

    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["analysis"]["outcomes"] == OUTCOMES
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        values = list(workbook["Crosstabs"].values)
        assert values[3][0] == "Outcome"
        assert [row[0] for row in values[4:]] == [outcome for outcome in OUTCOMES for _ in range(3)]
        assert workbook.sheetnames.count("Calibration") == 1
    finally:
        workbook.close()
    board = PdfReader(bundle / "board-summary.pdf")
    assert len(board.pages) == 1
    assert OUTCOMES[0] in board.pages[0].extract_text()
    assert OUTCOMES[1] not in board.pages[0].extract_text()
    for outcome in OUTCOMES:
        caption = f"{outcome} / Overall"
        assert caption in (bundle / "crosstabs.html").read_text()
        assert any(caption in page.extract_text() for page in PdfReader(bundle / "crosstabs.pdf").pages)
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_bundle.py"), str(bundle)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_wave_applies_complementary_suppression_to_each_outcomes_valid_members(tmp_path):
    config = json.loads((EXAMPLES / "wave.json").read_text())
    config["disclosure"] = "complementary"
    config["reliability"]["min_n"] = 15
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps(config))
    bundle = tmp_path / "wave"
    assert main(wave_args(bundle, settings=settings)) == 0
    with (bundle / "estimates.csv").open(newline="") as stream:
        cells = {(row["outcome"], row["domain"]): row for row in csv.DictReader(stream)}
    for outcome in OUTCOMES:
        assert cells[outcome, "All respondents"]["status"] == "publishable"
        assert cells[outcome, "Outlying"]["estimate"] == ""
    assert "Unweighted sample size" in cells[OUTCOMES[0], "Central"]["reasons"]
    assert "Complementary suppression" in cells[OUTCOMES[1], "Central"]["reasons"]
    assert cells[OUTCOMES[1], "Central"]["estimate"] == ""


@pytest.mark.parametrize(
    "source, old, new, line, column",
    [
        ("respondents", ",Hours support", ",Unlisted", 1, "Hours support"),
        ("respondents", ",District,", ",Unlisted,", 1, "district"),
        ("respondents", ",Hours support", ",service satisfaction", 1, "service satisfaction"),
        ("respondents", '"1,100"', '"1,10"', 2, "base_weight"),
        ("respondents", 'South,S01,995,Central,0,1', 'South,S01,995,Central,0,2', 19, "Hours support"),
        ("respondents", 'South,S01,995,Central,0,1', 'South,S01,995,Central,0', 19, "Hours support"),
        ("margins", "Factor,Level,Target", "Factor,Level,Unlisted", 1, "target"),
        ("margins", '"26,000"', '"26,00"', 2, "target"),
    ],
)
def test_wave_reports_csv_locations(tmp_path, capsys, source, old, new, line, column):
    contents = {
        "respondents": (EXAMPLES / "wave.csv").read_text(),
        "margins": (EXAMPLES / "wave-margins.csv").read_text(),
    }
    contents[source] = contents[source].replace(old, new, 1)
    inputs = {key: spreadsheet_copy(tmp_path / f"{key}.csv", value) for key, value in contents.items()}
    destination = tmp_path / "wave"
    assert main(wave_args(destination, **inputs)) == 2
    error = capsys.readouterr().err.casefold()
    assert f"{source} CSV {inputs[source].name!r} line {line}, column {column!r}".casefold() in error
    assert not destination.exists()
