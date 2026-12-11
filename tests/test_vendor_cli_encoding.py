import json
import os
import subprocess
import sys


def invoke_legacy_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "surveykit", *args],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252:strict"},
    )


def test_init_config_stdout_remains_utf8_json_with_legacy_encoding(tmp_path):
    source = tmp_path / "vendor.csv"
    outcome = "\u00c9valuation"
    source.write_text(
        f"date,stratum,psu,base_weight,ward,{outcome}\n"
        "2026-11-01,01,01,2,\u6771\u5340,yes\n"
        "2026-11-02,01,02,1,\u6771\u5340,no\n",
        encoding="utf-8",
    )

    result = invoke_legacy_cli("init-config", "--input", source, "--outcome", outcome)

    assert result.returncode == 0, result.stderr.decode("cp1252")
    settings = json.loads(result.stdout.decode("utf-8"))
    assert settings["outcomes"][outcome]["column"] == outcome
    assert '"ward": ["\\u6771\\u5340"]' in result.stderr.decode("cp1252")


def test_run_month_reports_non_ascii_outcome_under_legacy_encoding(tmp_path):
    source = tmp_path / "vendor.csv"
    config = tmp_path / "settings.json"
    report = tmp_path / "november"
    outcome = "\u6e80\u8db3"
    source.write_text(
        f"date,stratum,psu,base_weight,ward,{outcome}\n"
        "2026-11-01,01,01,2,01,yes\n"
        "2026-11-02,01,02,1,01,no\n",
        encoding="utf-8",
    )
    draft = invoke_legacy_cli("init-config", "--input", source, "--outcome", outcome, "--output", config)
    assert draft.returncode == 0, draft.stderr.decode("cp1252")

    result = invoke_legacy_cli(
        "run-month", "--input", source, "--config", config, "--month", "2026-11", "--output", report,
    )

    assert result.returncode == 0, result.stderr.decode("cp1252")
    assert "\\u6e80\\u8db3 had 2 valid responses in 2026-11." in result.stdout.decode("cp1252")
    assert (report / "report" / "crosstabs.xlsx").is_file()
