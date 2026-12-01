"""Verify the integrity and public release behavior of generated report bundles."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from math import isclose
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader


EXPECTED_ARTIFACTS = {"board-summary.pdf", "crosstabs.pdf", "crosstabs.xlsx", "estimates.csv"}
ESTIMATE_FIELDS = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
WORKBOOK_FIELDS = ("Estimate", "SE (pp)", "Margin of error (pp)", "CI lower", "CI upper")


def verify(bundle: Path) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    artifacts = manifest["artifacts"]
    if len(artifacts) != len(EXPECTED_ARTIFACTS) or {item["file"] for item in artifacts} != EXPECTED_ARTIFACTS:
        raise ValueError(f"{bundle} has an incomplete artifact list")
    for item in artifacts:
        content = (bundle / item["file"]).read_bytes()
        if len(content) != item["bytes"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"{bundle} failed integrity check for {item['file']}")
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    statuses = Counter(row["status"] for row in rows)
    if not rows or rows[0]["table"] != "Overall" or dict(statuses) != manifest["cell_counts"]:
        raise ValueError(f"{bundle} has inconsistent cell counts")
    for row in rows:
        available = [bool(row[field]) for field in ESTIMATE_FIELDS]
        if available != [row["status"] == "publishable"] * len(ESTIMATE_FIELDS):
            raise ValueError(f"{bundle} contains inconsistent release status and numeric estimates")
    with (bundle / "board-summary.pdf").open("rb") as stream:
        if len(PdfReader(stream).pages) != 1:
            raise ValueError(f"{bundle} board summary is not one page")
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        expected_status = {"publishable": "Published", "unreliable": "Suppressed", "unavailable": "Unavailable"}
        sheet = workbook["Crosstabs"].values
        _, _, _, headings = (next(sheet) for _ in range(4))
        workbook_rows = [dict(zip(headings, row)) for row in sheet]
        if len(workbook_rows) != len(rows):
            raise ValueError(f"{bundle} workbook and CSV cell counts differ")
        for xlsx, source in zip(workbook_rows, rows):
            if xlsx["Status"] != expected_status[source["status"]]:
                raise ValueError(f"{bundle} workbook and CSV statuses differ")
            for xlsx_key, csv_key, scale in zip(WORKBOOK_FIELDS, ESTIMATE_FIELDS, (1, 100, 100, 1, 1)):
                if source["status"] != "publishable":
                    if xlsx[xlsx_key] is not None:
                        raise ValueError(f"{bundle} workbook discloses a withheld result")
                elif not isclose(xlsx[xlsx_key], scale * float(source[csv_key]), rel_tol=1e-12, abs_tol=1e-12):
                    raise ValueError(f"{bundle} workbook and CSV numeric estimates differ")
    finally:
        workbook.close()
    print(f"Verified bundle {bundle.name}: four artifacts, {len(rows)} cells, one-page board summary.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundles", type=Path, nargs="+")
    for directory in parser.parse_args().bundles:
        verify(directory)
