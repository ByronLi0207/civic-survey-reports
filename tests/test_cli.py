import csv
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def call_custom(output, *, config=None):
    return main([
        "run", "--input", str(EXAMPLES / "quarter.csv"),
        "--margins", str(EXAMPLES / "margins.csv"),
        "--config", str(config or EXAMPLES / "report.json"),
        "--output", str(output),
    ])


def test_custom_input_emits_complete_linked_bundle(tmp_path):
    path = tmp_path / "quarter"
    assert call_custom(path) == 0
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["inputs"]["respondents"]["rows"] == 96
    assert len(manifest["inputs"]["respondents"]["sha256"]) == 64
    assert manifest["calibration"]["max_relative_error"] < 1e-8
    assert {entry["file"] for entry in manifest["artifacts"]} == {
        "board-summary.pdf", "crosstabs.pdf", "crosstabs.xlsx", "estimates.csv",
    }
    assert len(PdfReader(path / "board-summary.pdf").pages) == 1
    assert load_workbook(path / "crosstabs.xlsx", read_only=True).sheetnames
    with (path / "estimates.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["table"] == "Overall"
    assert float(rows[0]["estimate"]) > 0
    held = [row for row in rows if row["status"] != "publishable"]
    assert held and all(not row["estimate"] and not row["margin_of_error"] for row in held)


def test_existing_output_and_bad_config_are_safe(tmp_path, capsys):
    existing = tmp_path / "existing"
    existing.mkdir()
    prior = existing / "prior"
    prior.write_text("keep this")
    assert call_custom(existing) == 2
    assert "output directory already exists" in capsys.readouterr().err
    assert prior.read_text() == "keep this"

    config = tmp_path / "report.json"
    config.write_text('{"title":"Example","typo":true}')
    destination = tmp_path / "failed"
    assert call_custom(destination, config=config) == 2
    assert "unsupported report settings: typo" in capsys.readouterr().err
    assert not destination.exists()


def test_bad_margins_reject_duplicate_instead_of_overwriting(tmp_path):
    from surveykit.cli import read_margins

    margins = tmp_path / "margins.csv"
    margins.write_text("factor,level,target\nage,Adult,100\nage,Adult,110\n")
    with pytest.raises(ValueError, match="duplicate margin"):
        read_margins(margins)
