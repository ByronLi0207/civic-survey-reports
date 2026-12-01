"""Verify hashes, stable cell identities and visible cross-format results."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from math import isclose
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader
from PIL import Image, ImageChops, ImageStat

from build_preview import render_board
from surveykit.cli import spreadsheet_text
from surveykit.statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, cell_identity, table_identity


EXPECTED_ARTIFACTS = {"board-summary.pdf", "crosstabs.pdf", "crosstabs.xlsx", "estimates.csv"}
ESTIMATE_FIELDS = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
WORKBOOK_FIELDS = ("Estimate", "SE (pp)", "Margin of error (pp)", "CI lower", "CI upper")
STATUS_LABEL = {"publishable": "Published", "unreliable": "Suppressed", "unavailable": "Unavailable"}


def compact(value: str) -> str:
    return "".join(value.split())


def reason_text(row: dict) -> str:
    return ". ".join(reason.rstrip(".") for reason in row["reasons"].split(" | ") if reason)


def verify_csv(bundle: Path, manifest: dict) -> list[dict]:
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    statuses = Counter(row["status"] for row in rows)
    if not rows or dict(statuses) != manifest["cell_counts"]:
        raise ValueError("Estimate CSV and manifest have inconsistent cell counts")
    if manifest["format_version"] == 2:
        seen = set()
        for row in rows:
            factors, levels = json.loads(row["cell_id"])
            if (
                len(factors) != len(levels)
                or cell_identity(factors, levels) != row["cell_id"]
                or table_identity(factors) != row["table_id"]
                or row["cell_id"] in seen
            ):
                raise ValueError("Estimate CSV has an invalid or duplicate cell identity")
            seen.add(row["cell_id"])
        expected_tables = [OVERALL_TABLE_ID, *(table_identity(group) for group in manifest["analysis"]["domains"])]
        if rows[0]["cell_id"] != OVERALL_CELL_ID or list(dict.fromkeys(row["table_id"] for row in rows)) != expected_tables:
            raise ValueError("Estimate CSV and manifest have inconsistent table identities")
    elif rows[0]["table"] != "Overall":
        raise ValueError("Estimate CSV is missing its aggregate row")
    for row in rows:
        available = [bool(row[field]) for field in ESTIMATE_FIELDS]
        if available != [row["status"] == "publishable"] * len(ESTIMATE_FIELDS):
            raise ValueError("Estimate CSV contains inconsistent status and numeric estimates")
    return rows


def verify_workbook(bundle: Path, rows: list[dict], stable_ids: bool) -> list[str]:
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        sheet = workbook["Crosstabs"].values
        headings = [next(sheet) for _ in range(4)][-1]
        workbook_rows = [dict(zip(headings, row)) for row in sheet]
    finally:
        workbook.close()
    if len(workbook_rows) != len(rows):
        raise ValueError("Workbook and CSV cell counts differ")
    if stable_ids:
        by_id = {row["Cell ID"]: row for row in workbook_rows}
        if len(by_id) != len(rows) or set(by_id) != {row["cell_id"] for row in rows}:
            raise ValueError("Workbook and CSV cell identities differ")
        workbook_rows = [by_id[row["cell_id"]] for row in rows]
    domains = []
    for xlsx, csv_row in zip(workbook_rows, rows):
        if (
            (stable_ids and xlsx["Table ID"] != csv_row["table_id"])
            or spreadsheet_text(xlsx["Table"]) != csv_row["table"]
            or spreadsheet_text(xlsx["Domain"]) != csv_row["domain"]
            or xlsx["Status"] != STATUS_LABEL[csv_row["status"]]
            or (xlsx["Reason"] or "") != reason_text(csv_row)
        ):
            raise ValueError("Workbook and CSV labels, statuses or reasons differ")
        for xlsx_key, csv_key, scale in zip(WORKBOOK_FIELDS, ESTIMATE_FIELDS, (1, 100, 100, 1, 1)):
            if csv_row["status"] != "publishable":
                if xlsx[xlsx_key] is not None:
                    raise ValueError("Workbook discloses a withheld result")
            elif not isclose(xlsx[xlsx_key], scale * float(csv_row[csv_key]), rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("Workbook and CSV numeric estimates differ")
        for xlsx_key, csv_key in (
            ("Valid n", "n"), ("Missing n", "n_missing"), ("Effective n", "effective_n"),
            ("Weighted base", "weighted_base"), ("Design df", "degrees_of_freedom"),
        ):
            if not isclose(xlsx[xlsx_key], float(csv_row[csv_key]), rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("Workbook and CSV design diagnostics differ")
        domains.append(xlsx["Domain"])
    return domains


def verify_pdf_content(bundle: Path, rows: list[dict], domains: list[str], confidence_level: float) -> None:
    board = PdfReader(bundle / "board-summary.pdf")
    if len(board.pages) != 1:
        raise ValueError("Board summary is not one page")
    board_text = compact(board.pages[0].extract_text())
    overall = rows[0]
    confidence = f"{confidence_level:.0%}"
    estimate, interval = "Withheld", "-"
    if overall["status"] == "publishable":
        estimate = f"{float(overall['estimate']):.1%}"
        interval = f"{float(overall['lower']):.1%} to {float(overall['upper']):.1%}"
    headline = f"Overall estimate {estimate} {confidence} confidence interval {interval} Valid responses {int(overall['n']):,}"
    withheld = sum(row["status"] != "publishable" for row in rows[1:])
    group_count = f"{withheld:,} of {len(rows) - 1:,} subgroup estimates withheld"
    if compact(headline) not in board_text or compact(group_count) not in board_text:
        raise ValueError("Board summary and CSV headline or subgroup counts differ")

    crosstabs = PdfReader(bundle / "crosstabs.pdf")
    crosstabs_text = compact("".join(page.extract_text() for page in crosstabs.pages))
    cursor = 0
    for row, domain in zip(rows, domains):
        released = row["status"] == "publishable"
        statistics = (
            f"{float(row['estimate']):.1%}",
            f"{100 * float(row['margin_of_error']):.1f} pp",
            f"{100 * float(row['standard_error']):.1f} pp",
            f"{float(row['lower']):.1%}",
            f"{float(row['upper']):.1%}",
        ) if released else ("-",) * 5
        status = STATUS_LABEL[row["status"]]
        reason = reason_text(row)
        row_text = compact(" ".join((
            domain, f"{int(row['n']):,}", f"{int(row['n_missing']):,}", f"{float(row['effective_n']):,.1f}",
            *statistics, f"{status}. {reason}" if reason else status,
        )))
        position = crosstabs_text.find(row_text, cursor)
        if position == -1:
            raise ValueError(f"Crosstab PDF and CSV differ for the {row['table']} / {domain} cell")
        cursor = position + len(row_text)


def verify_preview(board: Path, preview: Path) -> None:
    with Image.open(preview) as image:
        if image.info.get("Board PDF SHA-256") != hashlib.sha256(board.read_bytes()).hexdigest():
            raise ValueError("The preview was generated from a different board PDF")
        expected = render_board(board)
        if image.size != expected.size:
            raise ValueError("The preview dimensions differ from the board PDF")
        delta = ImageChops.difference(image.convert("RGB"), expected)
        # PDFium can rasterize the same fonts slightly differently across platforms.
        if sum(ImageStat.Stat(delta).mean) / 3 > 1.25:
            raise ValueError("The preview pixels differ from the board PDF")


def verify_handoff(path: Path, rows: list[dict]) -> None:
    handoff = PdfReader(path)
    if len(handoff.pages) != 2:
        raise ValueError("Executive handoff is not two pages")
    overall = rows[0]
    if overall["status"] != "publishable":
        raise ValueError("Executive handoff requires a publishable overall row")
    withheld = sum(row["status"] != "publishable" for row in rows)
    text = compact(handoff.pages[0].extract_text())
    expected = compact(
        f"{float(overall['estimate']):.1%} Fair or poor health "
        f"{float(overall['lower']):.1%} to {float(overall['upper']):.1%} at 95% "
        f"{int(overall['n']):,} Valid health responses {withheld}/{len(rows)} Table cells withheld"
    )
    if expected not in text:
        raise ValueError("Executive handoff and CSV headline or cell counts differ")


def verify(bundle: Path, *, preview: Path | None = None, handoff: Path | None = None) -> None:
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    if manifest["format_version"] not in (1, 2):
        raise ValueError("Unsupported manifest format version")
    artifacts = manifest["artifacts"]
    if len(artifacts) != len(EXPECTED_ARTIFACTS) or {item["file"] for item in artifacts} != EXPECTED_ARTIFACTS:
        raise ValueError("Incomplete artifact list")
    for item in artifacts:
        content = (bundle / item["file"]).read_bytes()
        if len(content) != item["bytes"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"Integrity check failed for {item['file']}")
    rows = verify_csv(bundle, manifest)
    domains = verify_workbook(bundle, rows, manifest["format_version"] == 2)
    verify_pdf_content(bundle, rows, domains, manifest["report"]["confidence_level"])
    if preview is not None:
        verify_preview(bundle / "board-summary.pdf", preview)
    if handoff is not None:
        verify_handoff(handoff, rows)
    print(f"Verified bundle {bundle.name}: four artifacts, {len(rows)} cells, one-page board summary.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundles", type=Path, nargs="+")
    parser.add_argument("--preview", type=Path, help="check the PNG preview against the board PDF")
    parser.add_argument("--handoff", type=Path, help="check the executive handoff against the estimates")
    args = parser.parse_args()
    if len(args.bundles) != 1 and (args.preview or args.handoff):
        parser.error("preview and handoff checks require a single bundle")
    for directory in args.bundles:
        verify(directory, preview=args.preview, handoff=args.handoff)
