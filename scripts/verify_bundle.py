"""Verify hashes, stable cell identities and visible cross-format results."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from math import isclose, isfinite
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader
from PIL import Image, ImageChops, ImageStat

from build_preview import render_board
from surveykit.cli import spreadsheet_text
from surveykit.statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, cell_identity, table_identity


EXPECTED_ARTIFACTS = {"board-summary.pdf", "crosstabs.pdf", "crosstabs.xlsx", "estimates.csv"}
HTML_ARTIFACTS = {"board-summary.html", "crosstabs.html"}
ESTIMATE_FIELDS = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
WORKBOOK_FIELDS = ("Estimate", "SE (pp)", "Margin of error (pp)", "CI lower", "CI upper")
SUPPORT_FIELDS = (
    ("Valid n", "n"), ("Missing n", "n_missing"), ("Effective n", "effective_n"),
    ("Weighted base", "weighted_base"), ("Design df", "degrees_of_freedom"),
)
STATUS_LABEL = {"publishable": "Published", "unreliable": "Suppressed", "unavailable": "Unavailable"}
CALIBRATION_HEADERS = ("Factor", "Level", "Before calibration", "Target", "After calibration", "Relative error")
ADJUSTMENT_FIELDS = ("min", "p05", "median", "p95", "max")
ADJUSTMENT_HEADERS = ("Minimum", "5th percentile", "Median", "95th percentile", "Maximum")
WEIGHTING_LABEL = {"raking": "Raking", "supplied": "Supplied final weights"}
DISCLOSURE_LABEL = {"precision": "Precision screening", "complementary": "Complementary suppression"}
PUBLIC_WITHHELD_REASON = "Estimate withheld under the release policy"


def compact(value: str) -> str:
    return "".join(value.split())


def reason_text(row: dict) -> str:
    return ". ".join(reason.rstrip(".") for reason in row["reasons"].split(" | ") if reason)


def _confidential(manifest: dict) -> bool:
    return manifest["format_version"] >= 4 and manifest["analysis"]["release_profile"] == "confidential"


def verify_release_profile(manifest: dict) -> None:
    if manifest["format_version"] < 4:
        return
    analysis, report = manifest["analysis"], manifest["report"]
    profile = analysis.get("release_profile")
    if profile not in ("standard", "confidential") or report.get("release_profile") != profile:
        raise ValueError("Manifest and report release profiles differ or are unsupported")
    if profile == "confidential" and (
        analysis.get("disclosure") != "complementary"
        or manifest.get("inputs") != {}
        or set(manifest.get("design", ())) != {"lonely_psu"}
        or "calibration" in report
        or "weight_adjustments" in report
    ):
        raise ValueError("Confidential manifest exposes input or design diagnostics or lacks complementary suppression")


def verify_csv(bundle: Path, manifest: dict) -> list[dict]:
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    statuses = Counter(row["status"] for row in rows)
    if not rows or dict(statuses) != manifest["cell_counts"]:
        raise ValueError("Estimate CSV and manifest have inconsistent cell counts")
    if manifest["format_version"] >= 2:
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
        if _confidential(manifest) and (
            any(row[key] != "" for _, key in SUPPORT_FIELDS)
            or row["status"] not in ("publishable", "unreliable")
            or row["reasons"] != ("" if row["status"] == "publishable" else PUBLIC_WITHHELD_REASON)
        ):
            raise ValueError("Confidential CSV exposes support fields or an outcome-dependent reason")
    return rows


def _numeric_matches(actual, expected) -> bool:
    return all(type(value) in (int, float) and isfinite(value) for value in (actual, expected)) and isclose(
        actual, expected, rel_tol=1e-12,
    )


def verify_calibration(workbook, manifest: dict) -> None:
    weighting = manifest["analysis"].get("weighting")
    report = manifest["report"]
    calibration = manifest.get("calibration")
    if weighting not in WEIGHTING_LABEL or report.get("weighting") != weighting:
        raise ValueError("Manifest and report weighting methods differ or are unsupported")
    if weighting == "supplied":
        if (
            "Calibration" in workbook.sheetnames
            or calibration is not None
            or report.get("calibration")
            or report.get("weight_adjustments")
        ):
            raise ValueError("Supplied final weights must not include a Calibration sheet or calibration values")
        return
    if _confidential(manifest):
        if "Calibration" in workbook.sheetnames or calibration != {"method": "raking"}:
            raise ValueError("Confidential bundle exposes calibration diagnostics")
        return

    margins = report.get("calibration")
    if "Calibration" not in workbook.sheetnames or not isinstance(margins, list) or not margins:
        raise ValueError("Calibration sheet or manifest margins are missing")
    if not isinstance(calibration, dict) or calibration.get("method") != "raking":
        raise ValueError("Raking calibration metadata are missing or inconsistent")
    sheet = workbook["Calibration"]
    contents = list(sheet.iter_rows(min_row=4, max_col=6, values_only=True))
    if sheet.max_column != 6 or len(contents) != len(margins) + 5 or contents[0] != CALIBRATION_HEADERS:
        raise ValueError("Calibration sheet structure or row count differs from the manifest")
    for actual, margin in zip(contents[1:], margins):
        label = (margin["factor"].replace("_", " ").capitalize(), margin["level"])
        values = (margin["before"], margin["target"], margin["after"], margin["relative_error"])
        if (
            actual[:2] != label
            or not all(_numeric_matches(a, b) for a, b in zip(actual[2:], values))
            or not _numeric_matches(margin.get("calibrated", margin["after"]), margin["after"])
        ):
            raise ValueError(f"Calibration sheet differs from the manifest for {label[0]} / {label[1]}")

    blank, marker, headers, quantiles = contents[-4:]
    if (
        any(value is not None for value in blank)
        or marker != ("Calibrated weight / starting weight", None, None, None, None, None)
        or headers != (*ADJUSTMENT_HEADERS, None)
        or quantiles[-1] is not None
    ):
        raise ValueError("Calibration sheet adjustment headings differ from the expected layout")
    factors = calibration.get("adjustment_factors") or {}
    report_factors = report.get("weight_adjustments") or {}
    for key, actual in zip(ADJUSTMENT_FIELDS, quantiles):
        expected = factors.get(key)
        if not _numeric_matches(actual, expected) or not _numeric_matches(report_factors.get(key), expected):
            raise ValueError(f"Calibration sheet adjustment {key} differs from the manifest")


def verify_workbook(bundle: Path, rows: list[dict], manifest: dict) -> list[tuple[str, str]]:
    stable_ids = manifest["format_version"] >= 2
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        sheet = workbook["Crosstabs"].values
        headings = [next(sheet) for _ in range(4)][-1]
        workbook_rows = [dict(zip(headings, row)) for row in sheet]
        if manifest["format_version"] >= 3:
            verify_calibration(workbook, manifest)
    finally:
        workbook.close()
    if len(workbook_rows) != len(rows):
        raise ValueError("Workbook and CSV cell counts differ")
    if stable_ids:
        by_id = {row["Cell ID"]: row for row in workbook_rows}
        if len(by_id) != len(rows) or set(by_id) != {row["cell_id"] for row in rows}:
            raise ValueError("Workbook and CSV cell identities differ")
        workbook_rows = [by_id[row["cell_id"]] for row in rows]
    display_labels = []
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
        for xlsx_key, csv_key in SUPPORT_FIELDS:
            if _confidential(manifest):
                if xlsx[xlsx_key] is not None:
                    raise ValueError("Confidential workbook exposes support fields")
            elif not isclose(xlsx[xlsx_key], float(csv_row[csv_key]), rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError("Workbook and CSV design diagnostics differ")
        display_labels.append((xlsx["Table"], xlsx["Domain"]))
    return display_labels


def verify_board_chart(
    text: str, rows: list[dict], display_labels: list[tuple[str, str]], manifest: dict, group_count: str,
) -> None:
    from surveykit.reports import BOARD_CHART_LIMIT, board_chart_display_row, board_chart_heading

    analysis = manifest["analysis"]
    report = manifest["report"]
    series = []
    table_label = "Crosstabs"
    chart = analysis["chart_table"]
    if chart is None:
        if len(rows) != 1 or report.get("chart_table_id") is not None:
            raise ValueError("Board chart selection is missing from the manifest")
    else:
        if not isinstance(chart, list) or chart not in analysis["domains"]:
            raise ValueError("Board chart table is outside the manifest's requested crosstabs")
        selected_id = table_identity(chart)
        if report.get("chart_table_id") != selected_id:
            raise ValueError("Board chart table differs between manifest and report metadata")
        for row, (table, domain) in zip(rows, display_labels):
            if row["table_id"] == selected_id:
                table_label = table
                series.append({
                    "domain": domain, "status": row["status"],
                    **{key: float(row[key]) if row[key] else None for key in ("estimate", "lower", "upper")},
                })
        if not series:
            raise ValueError("Board chart has no cells for the manifest's selected table")

    confidence = report["confidence_level"]
    if analysis.get("confidence_level") != confidence:
        raise ValueError("Board chart confidence level differs between manifest and report metadata")
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    heading = " ".join(board_chart_heading(table_label).split())
    subtitle = f"Weighted estimates with {confidence:.0%} confidence intervals"
    try:
        stop = next(i for i, heading in enumerate(lines[:-1]) if heading == group_count and lines[i + 1] == "Release policy")
        start = next(i for i in range(stop - 1, 0, -1) if lines[i - 1:i + 1] == [heading, subtitle])
    except StopIteration as exc:
        raise ValueError("Board chart heading or footer differs from the manifest's selected table") from exc

    actual = lines[start + 1:stop]
    if series:
        shown = series[:BOARD_CHART_LIMIT]
        if manifest["format_version"] >= 4:
            from surveykit.reports import board_chart_display_rows, board_chart_footnote

            displayed = board_chart_display_rows(shown)
            if len({row[0] for row in displayed}) != len(displayed):
                raise ValueError("Board chart requires distinct displayed subgroup labels")
            footnote = board_chart_footnote(series)
        else:
            displayed = [board_chart_display_row(row) for row in shown]
            footnote = (
                f"First {len(shown)} of {len(series)} rows shown. See the crosstabs for all groups."
                if len(shown) < len(series) else ""
            )
        expected = [" ".join(part.split()) for display in displayed for part in display]
        if footnote:
            expected.append(footnote)
        payload = " ".join(actual)
        axis = payload.removesuffix(" " + " ".join(expected))
        if axis == payload or any(not re.fullmatch(r"\d{1,3}(?:\.\d)?%", tick) for tick in axis.split()):
            raise ValueError("Board chart labels, estimates or interval bounds differ from the CSV")
    elif actual != ["This run contains an overall estimate only."]:
        raise ValueError("Board chart includes unexpected subgroup results")

    policy = analysis.get("disclosure")
    weighting = analysis["weighting"]
    if policy not in DISCLOSURE_LABEL or report.get("disclosure") != policy:
        raise ValueError("Manifest and report release policies differ or are unsupported")
    expected_footer = ["Release policy", DISCLOSURE_LABEL[policy], "Weighting method", WEIGHTING_LABEL[weighting]]
    if lines[stop + 1:stop + 5] != expected_footer:
        raise ValueError("Board weighting method or release policy differs from the manifest")


def verify_pdf_content(
    bundle: Path, rows: list[dict], display_labels: list[tuple[str, str]], manifest: dict,
) -> None:
    board = PdfReader(bundle / "board-summary.pdf")
    if len(board.pages) != 1:
        raise ValueError("Board summary is not one page")
    text = board.pages[0].extract_text()
    board_text = compact(text)
    overall = rows[0]
    confidence = f"{manifest['report']['confidence_level']:.0%}"
    estimate, interval = "Withheld", "-"
    if overall["status"] == "publishable":
        estimate = f"{float(overall['estimate']):.1%}"
        interval = f"{float(overall['lower']):.1%} to {float(overall['upper']):.1%}"
    support_n = "-" if _confidential(manifest) else f"{int(overall['n']):,}"
    headline = f"Overall estimate {estimate} {confidence} confidence interval {interval} Valid responses {support_n}"
    withheld = sum(row["status"] != "publishable" for row in rows[1:])
    group_count = f"{withheld:,} of {len(rows) - 1:,} subgroup estimates withheld"
    if compact(headline) not in board_text or compact(group_count) not in board_text:
        raise ValueError("Board summary and CSV headline or subgroup counts differ")
    if manifest["format_version"] >= 4:
        from surveykit.reports import board_scope_lines

        scope_and_headline = compact(" ".join((*board_scope_lines(manifest["report"]), headline)))
        if scope_and_headline not in board_text:
            raise ValueError("Board population or reporting period differs from the manifest")
    if manifest["format_version"] >= 3:
        verify_board_chart(text, rows, display_labels, manifest, group_count)

    crosstabs = PdfReader(bundle / "crosstabs.pdf")
    crosstabs_text = compact("".join(page.extract_text() for page in crosstabs.pages))
    cursor = 0
    for row, (_, domain) in zip(rows, display_labels):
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
        support = ("-",) * 3 if _confidential(manifest) else (
            f"{int(row['n']):,}", f"{int(row['n_missing']):,}", f"{float(row['effective_n']):,.1f}",
        )
        row_text = compact(" ".join((
            domain, *support,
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


def verify_evidence(path: Path, manifest: dict, manifest_bytes: bytes) -> None:
    evidence = json.loads(path.read_text(encoding="utf-8"))
    if evidence.get("release_manifest_sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise ValueError("Validation evidence does not bind to this release manifest")
    code_revision = evidence.get("code_revision")
    if not isinstance(code_revision, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", code_revision):
        raise ValueError("Validation evidence lacks a valid code revision")
    sources = manifest.get("inputs", {}).get("sources")
    if not sources or evidence.get("sources") != sources:
        raise ValueError("Validation evidence and release manifest have different source hashes or provenance")
    if evidence.get("software", {}).get("civic_survey_reports") != manifest.get("software", {}).get("version"):
        raise ValueError("Validation evidence and release manifest have different software versions")


def verify(
    bundle: Path, *, preview: Path | None = None, handoff: Path | None = None, evidence: Path | None = None,
) -> None:
    manifest_bytes = (bundle / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest["format_version"] not in (1, 2, 3, 4):
        raise ValueError("Unsupported manifest format version")
    verify_release_profile(manifest)
    artifacts = manifest["artifacts"]
    filenames = {item["file"] for item in artifacts}
    expected = EXPECTED_ARTIFACTS | HTML_ARTIFACTS if manifest["format_version"] >= 4 else EXPECTED_ARTIFACTS
    if len(artifacts) != len(filenames) or filenames != expected:
        raise ValueError("Incomplete artifact list")
    for item in artifacts:
        content = (bundle / item["file"]).read_bytes()
        if len(content) != item["bytes"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"Integrity check failed for {item['file']}")
    rows = verify_csv(bundle, manifest)
    display_labels = verify_workbook(bundle, rows, manifest)
    verify_pdf_content(bundle, rows, display_labels, manifest)
    if preview is not None:
        verify_preview(bundle / "board-summary.pdf", preview)
    if handoff is not None:
        verify_handoff(handoff, rows)
    if evidence is not None:
        verify_evidence(evidence, manifest, manifest_bytes)
    artifact_count = "four" if len(artifacts) == 4 else "six"
    print(f"Verified bundle {bundle.name}: {artifact_count} artifacts, {len(rows)} cells, one-page board summary.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundles", type=Path, nargs="+")
    parser.add_argument("--preview", type=Path, help="check the PNG preview against the board PDF")
    parser.add_argument("--handoff", type=Path, help="check the executive handoff against the estimates")
    parser.add_argument("--evidence", type=Path, help="check R and CDC evidence binding to the release manifest")
    args = parser.parse_args()
    if len(args.bundles) != 1 and (args.preview or args.handoff or args.evidence):
        parser.error("preview, handoff and evidence checks require a single bundle")
    for directory in args.bundles:
        verify(directory, preview=args.preview, handoff=args.handoff, evidence=args.evidence)
