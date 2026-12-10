import codecs
import csv
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_washington_release.py"


def write_bundle(path, rows, source_digest="a" * 64):
    path.mkdir()
    manifest = {
        "inputs": {
            "year": 2024, "geography": "Washington State", "base_weight_variable": "_LLCPWT2",
            "source_rows": 25_800, "missing_outcome_rows": 57,
            "sources": [{"url": "https://example.com/data", "sha256": source_digest, "bytes": 100}],
        },
        "cell_counts": {"publishable": 1, "unreliable": 1},
    }
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with (path / "estimates.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def parity():
    spec = importlib.util.spec_from_file_location("washington_release", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.compare_washington


def fixture_rows():
    overall = {
        "cell_id": "[[],[]]", "table_id": "[]", "table": "Overall", "domain": "All respondents",
        "status": "publishable", "reasons": "", "n": "25743", "n_missing": "57",
        "degrees_of_freedom": "25644", "weighted_base": "6242075.7", "effective_n": "19842.5",
        "estimate": "0.160621984", "standard_error": "0.00257996",
        "margin_of_error": "0.00505688", "lower": "0.1555651018", "upper": "0.1656788665",
    }
    withheld = {
        **overall, "cell_id": '[["age_group"],["Small group"]]', "table_id": '["age_group"]',
        "table": "Age group", "domain": "Small group", "status": "unreliable",
        "reasons": "Small sample", "n": "6", "n_missing": "0", "degrees_of_freedom": "2",
        "weighted_base": "1720", "effective_n": "5.7", "estimate": "",
        "standard_error": "", "margin_of_error": "", "lower": "", "upper": "",
    }
    return [overall, withheld]


def test_washington_comparison_joins_by_cell_identity_and_matches_numbers(tmp_path, capsys):
    rows = fixture_rows()
    write_bundle(tmp_path / "reference", rows)
    write_bundle(tmp_path / "run", [rows[1], {**rows[0], "estimate": "0.16062198400001"}])
    csv_path = tmp_path / "run" / "estimates.csv"
    csv_path.write_bytes(codecs.BOM_UTF8 + csv_path.read_bytes())
    parity()(tmp_path / "run", tmp_path / "reference")
    assert "Washington release matched 2 cells" in capsys.readouterr().out


@pytest.mark.parametrize(("change", "error"), [
    ({"status": "unavailable"}, "status changed"),
    ({"cell_id": "[[],[]]"}, "duplicate cell IDs"),
    ({"estimate": "0.07"}, "estimate changed"),
])
def test_washington_comparison_rejects_changed_cells(tmp_path, change, error):
    rows = fixture_rows()
    write_bundle(tmp_path / "reference", rows)
    write_bundle(tmp_path / "run", [rows[0], {**rows[1], **change}])
    with pytest.raises(ValueError, match=error):
        parity()(tmp_path / "run", tmp_path / "reference")


def test_washington_comparison_rejects_changed_source_fingerprint(tmp_path):
    rows = fixture_rows()
    write_bundle(tmp_path / "reference", rows)
    write_bundle(tmp_path / "run", rows, source_digest="b" * 64)
    with pytest.raises(ValueError, match="source fingerprints"):
        parity()(tmp_path / "run", tmp_path / "reference")
