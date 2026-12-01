import csv
import json
import os
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.cli import main


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
SUPPORT_FIELDS = ("n", "n_missing", "weighted_base", "effective_n", "degrees_of_freedom")


def _run(tmp_path, settings, *, diagnostics=None):
    config = tmp_path / "settings.json"
    config.write_text(json.dumps(settings), encoding="utf-8")
    args = [
        "run",
        "--input", str(EXAMPLES / "quarter.csv"),
        "--margins", str(EXAMPLES / "margins.csv"),
        "--config", str(config),
        "--output", str(tmp_path / "release"),
    ]
    if diagnostics is not None:
        args.extend(["--analyst-diagnostics", str(diagnostics)])
    return main(args)


def _settings():
    return {
        "title": "Survey release",
        "population": "Example adults",
        "period": "Example wave",
        "survey_source": "Synthetic respondent fixture",
        "margins_source": "Synthetic controls",
        "domains": ["service_area"],
    }


def test_client_requires_explicit_disclosure_policy(tmp_path, capsys):
    assert _run(tmp_path, _settings()) == 2
    assert "choose a disclosure policy" in capsys.readouterr().err.lower()
    assert not (tmp_path / "release").exists()


def test_confidential_release_requires_complementary_policy(tmp_path, capsys):
    settings = {**_settings(), "disclosure": "precision", "release_profile": "confidential"}
    assert _run(tmp_path, settings) == 2
    assert "requires complementary" in capsys.readouterr().err
    assert not (tmp_path / "release").exists()


def test_confidential_release_redacts_support_across_files(tmp_path, capsys):
    settings = {**_settings(), "disclosure": "complementary", "release_profile": "confidential"}
    analyst_file = tmp_path / "analyst" / "diagnostics.json"
    assert _run(tmp_path, settings, diagnostics=analyst_file) == 0
    out = capsys.readouterr().out
    assert "96 respondents" not in out and "Calibration residual" not in out

    public = tmp_path / "release"
    manifest = json.loads((public / "manifest.json").read_text())
    assert manifest["format_version"] == 4
    assert manifest["analysis"]["release_profile"] == "confidential"
    assert manifest["inputs"] == {}
    assert manifest["design"] == {"lonely_psu": "fail"}
    assert manifest["calibration"] == {"method": "raking"}
    assert "calibration" not in manifest["report"]
    assert "weight_adjustments" not in manifest["report"]
    assert not any("singleton strata." in note for note in manifest["report"]["analysis_notes"])

    with (public / "estimates.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert set(row["domain"] for row in rows) == {"All respondents", "Main service area", "Small service area"}
    assert all(not row[field] for row in rows for field in SUPPORT_FIELDS)
    assert all(
        row["reasons"] == "Estimate withheld under the release policy"
        for row in rows if row["status"] != "publishable"
    )
    assert rows[0]["estimate"]

    workbook = load_workbook(public / "crosstabs.xlsx", read_only=True)
    assert "Calibration" not in workbook.sheetnames
    sheet = list(workbook["Crosstabs"].values)
    for row in sheet[4:]:
        cells = dict(zip(sheet[3], row))
        assert all(cells.get(name) is None for name in ("Valid n", "Missing n", "Weighted base", "Effective n", "Design df"))
        if cells["Status"] != "Published":
            assert cells["Reason"] == "Estimate withheld under the release policy"
    workbook.close()

    for filename in ("board-summary.pdf", "crosstabs.pdf"):
        text = "\n".join(page.extract_text() for page in PdfReader(public / filename).pages)
        assert "Kish effective sample size below" not in text
        assert "Complementary suppression to prevent exact linear recovery" not in text
    for filename in ("board-summary.html", "crosstabs.html"):
        text = (public / filename).read_text(encoding="utf-8")
        assert "Kish effective sample size below" not in text
        assert "Complementary suppression to prevent exact linear recovery" not in text

    diagnostics = json.loads(analyst_file.read_text())
    assert diagnostics["design"]["respondents"] == 96
    assert diagnostics["inputs"]["respondents"]["rows"] == 96
    assert diagnostics["calibration"]["adjustment_factors"]
    analyst_rows = {row["domain"]: row for row in diagnostics["cells"]}
    assert analyst_rows["All respondents"]["n"] == 95
    assert analyst_rows["Main service area"]["release_reasons"] == [
        "Complementary suppression to prevent exact linear recovery",
    ]
    assert analyst_rows["Small service area"]["reasons"]
    if os.name != "nt":
        assert analyst_file.stat().st_mode & 0o077 == 0


def test_analyst_diagnostics_cannot_be_written_inside_public_bundle(tmp_path, capsys):
    settings = {**_settings(), "disclosure": "complementary", "release_profile": "confidential"}
    target = tmp_path / "release" / "internal.json"
    assert _run(tmp_path, settings, diagnostics=target) == 2
    assert "outside the public bundle" in capsys.readouterr().err
    assert not target.exists()
    assert not (tmp_path / "release").exists()


def test_analyst_diagnostics_never_overwrites_a_file(tmp_path, capsys):
    settings = {**_settings(), "disclosure": "complementary", "release_profile": "confidential"}
    target = tmp_path / "internal.json"
    target.write_text("keep this file")
    assert _run(tmp_path, settings, diagnostics=target) == 2
    assert "already exists" in capsys.readouterr().err
    assert target.read_text() == "keep this file"
    assert not (tmp_path / "release").exists()
