"""Verify hashes, stable cell identities and visible cross-format results."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from html.parser import HTMLParser
from itertools import groupby
from math import isclose, isfinite
from pathlib import Path
from xml.etree.ElementTree import Element, TreeBuilder

from openpyxl import load_workbook
from pypdf import PdfReader

from surveykit.cli import spreadsheet_text
from surveykit.reports import calibration_factor_labels
from surveykit.statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, cell_identity, table_identity


PDF_ARTIFACTS = {"board-summary.pdf", "crosstabs.pdf"}
HTML_ARTIFACTS = {"board-summary.html", "crosstabs.html"}
EXPECTED_ARTIFACTS = PDF_ARTIFACTS | {"crosstabs.xlsx", "estimates.csv"}
ESTIMATE_FIELDS = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
WORKBOOK_FIELDS = ("Estimate", "SE (pp)", "Margin of error (pp)", "CI lower", "CI upper")
SUPPORT_FIELDS = (
    ("Valid n", "n"), ("Missing n", "n_missing"), ("Effective n", "effective_n"),
    ("Weighted base", "weighted_base"), ("Design df", "degrees_of_freedom"),
)
STATUS_LABEL = {"publishable": "Passed screening", "unreliable": "Suppressed", "unavailable": "Unavailable"}
STATUS_FROM_LABEL = {**{label: status for status, label in STATUS_LABEL.items()}, "Published": "publishable"}
CALIBRATION_HEADERS = ("Factor", "Level", "Before calibration", "Target", "After calibration", "Relative error")
ADJUSTMENT_FIELDS = ("min", "p05", "median", "p95", "max")
ADJUSTMENT_HEADERS = ("Minimum", "5th percentile", "Median", "95th percentile", "Maximum")
WEIGHTING_LABEL = {"raking": "Raking", "supplied": "Supplied final weights"}
DISCLOSURE_LABEL = {"precision": "Precision screening", "complementary": "Complementary suppression"}
PUBLIC_WITHHELD_REASON = "Estimate withheld under the release policy"
REVIEW_WARNING = "Public sharing requires a separate disclosure review."


def compact(value: str) -> str:
    return "".join(value.split())


def reason_text(row: dict) -> str:
    return ". ".join(reason.rstrip(".") for reason in row["reasons"].split(" | ") if reason)


def _confidential(manifest: dict) -> bool:
    return manifest["format_version"] >= 4 and manifest["analysis"]["release_profile"] == "confidential"


def _outcome_labels(manifest: dict) -> dict[str, str]:
    if manifest["format_version"] < 5:
        return {}
    return {spreadsheet_text(label): label for label in manifest["analysis"]["outcomes"]}


def _primary_outcome_rows(rows: list[dict], outcomes: dict[str, str]) -> list[dict]:
    if not outcomes:
        return rows
    primary = next(iter(outcomes))
    return [row for row in rows if row["outcome"] == primary]


def _crosstab_heading(row: dict, table: str, outcomes: dict[str, str]) -> tuple[str, str]:
    if not outcomes:
        return row["table_id"], table
    outcome = outcomes[row["outcome"]]
    table_id = json.dumps([outcome, json.loads(row["table_id"])], ensure_ascii=False, separators=(",", ":"))
    return table_id, f"{outcome} / {table}"


def verify_release_profile(manifest: dict) -> None:
    if manifest["format_version"] < 4:
        return
    analysis, report = manifest["analysis"], manifest["report"]
    profile = analysis.get("release_profile")
    if profile not in ("standard", "confidential") or report.get("release_profile") != profile:
        raise ValueError("Manifest and report release profiles differ or are unsupported")
    if manifest["format_version"] >= 5:
        outcomes = analysis.get("outcomes")
        if (
            not isinstance(outcomes, list) or not outcomes
            or any(not isinstance(label, str) or not label.strip() for label in outcomes)
            or len(_outcome_labels(manifest)) != len(outcomes)
            or report.get("outcomes") != outcomes
        ):
            raise ValueError("Manifest and report outcome lists differ or have invalid labels")
    if profile == "confidential" and (
        analysis.get("disclosure") != "complementary"
        or manifest.get("inputs") != {}
        or set(manifest.get("design", ())) != {"lonely_psu"}
        or "calibration" in report
        or "weight_adjustments" in report
    ):
        raise ValueError("Confidential manifest exposes input or design diagnostics or lacks complementary suppression")


def verify_csv(bundle: Path, manifest: dict) -> list[dict]:
    with (bundle / "estimates.csv").open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    statuses = Counter(row["status"] for row in rows)
    if not rows or dict(statuses) != manifest["cell_counts"]:
        raise ValueError("Estimate CSV and manifest have inconsistent cell counts")
    if manifest["format_version"] >= 2:
        expected_tables = [OVERALL_TABLE_ID, *(table_identity(group) for group in manifest["analysis"]["domains"])]
        outcomes = _outcome_labels(manifest)
        groups = [(None, rows)]
        if outcomes:
            groups = [(key, list(group)) for key, group in groupby(rows, key=lambda row: row.get("outcome"))]
            if [key for key, _ in groups] != list(outcomes):
                raise ValueError("Estimate CSV and manifest have inconsistent outcome order or labels")
        primary_cells = [row["cell_id"] for row in groups[0][1]]
        for _, group in groups:
            seen = set()
            for row in group:
                factors, levels = json.loads(row["cell_id"])
                if (
                    len(factors) != len(levels)
                    or cell_identity(factors, levels) != row["cell_id"]
                    or table_identity(factors) != row["table_id"]
                    or row["cell_id"] in seen
                ):
                    raise ValueError("Estimate CSV has an invalid or duplicate cell identity")
                seen.add(row["cell_id"])
            if (
                group[0]["cell_id"] != OVERALL_CELL_ID
                or list(dict.fromkeys(row["table_id"] for row in group)) != expected_tables
            ):
                raise ValueError("Estimate CSV and manifest have inconsistent table identities")
            if outcomes and [row["cell_id"] for row in group] != primary_cells:
                raise ValueError("Estimate CSV has different cell identities for different outcomes")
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
    labels = calibration_factor_labels(margins)
    for row_number, (actual, margin) in enumerate(zip(contents[1:], margins), 5):
        values = (
            labels[margin["factor"]], margin["level"], margin["before"], margin["target"],
            margin["after"], margin["relative_error"],
        )
        for index, (column, value, expected) in enumerate(zip(CALIBRATION_HEADERS, actual, values)):
            matches = value == expected if index < 2 else _numeric_matches(value, expected)
            if not matches:
                raise ValueError(
                    f"Calibration sheet in crosstabs.xlsx, row {row_number}, column {column!r}: "
                    f"expected {expected!r} from the manifest. Export the bundle again."
                )
        if not _numeric_matches(margin.get("calibrated", margin["after"]), margin["after"]):
            raise ValueError(
                f"manifest.json, report.calibration row {row_number - 4}, field 'calibrated': "
                "does not match 'after'. Export the bundle again."
            )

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


def verify_workbook(bundle: Path, rows: list[dict] | None, manifest: dict) -> list[tuple[str, str]]:
    stable_ids = manifest["format_version"] >= 2
    outcomes = _outcome_labels(manifest)
    workbook = load_workbook(bundle / "crosstabs.xlsx", read_only=True)
    try:
        sheet = workbook["Crosstabs"].values
        headings = [next(sheet) for _ in range(4)][-1]
        if outcomes and headings[0] != "Outcome":
            raise ValueError("Wave workbook must identify the outcome in its first column")
        workbook_rows = [dict(zip(headings, row)) for row in sheet]
        if manifest["format_version"] >= 3:
            verify_calibration(workbook, manifest)
    finally:
        workbook.close()
    if rows is None:
        counts = Counter()
        for row_number, xlsx in enumerate(workbook_rows, start=5):
            status = STATUS_FROM_LABEL.get(xlsx["Status"])
            counts[status] += 1
            for field in WORKBOOK_FIELDS:
                value = xlsx[field]
                if status == "publishable" and (type(value) not in (int, float) or not isfinite(value)):
                    raise ValueError(f"crosstabs.xlsx, Crosstabs row {row_number}, {field}: expected a finite number. Export again.")
                if status != "publishable" and value is not None:
                    raise ValueError(f"crosstabs.xlsx, Crosstabs row {row_number}, {field}: withheld results must be blank. Export again.")
            if _confidential(manifest) and (
                any(xlsx[key] is not None for key, _ in SUPPORT_FIELDS)
                or status not in ("publishable", "unreliable")
                or (xlsx["Reason"] or "") != ("" if status == "publishable" else PUBLIC_WITHHELD_REASON)
            ):
                raise ValueError(f"crosstabs.xlsx, Crosstabs row {row_number}: check support columns, Status and Reason. Export again.")
        if not counts or dict(counts) != manifest["cell_counts"]:
            raise ValueError("Workbook and manifest have inconsistent cell counts")
        return []
    if len(workbook_rows) != len(rows):
        raise ValueError("Workbook and CSV cell counts differ")
    if stable_ids:
        if outcomes:
            by_id = {(row["Outcome"], row["Cell ID"]): row for row in workbook_rows}
            csv_ids = [(outcomes[row["outcome"]], row["cell_id"]) for row in rows]
        else:
            by_id = {row["Cell ID"]: row for row in workbook_rows}
            csv_ids = [row["cell_id"] for row in rows]
        if len(by_id) != len(rows) or set(by_id) != set(csv_ids):
            raise ValueError("Workbook and CSV cell identities differ")
        workbook_rows = [by_id[identity] for identity in csv_ids]
    display_labels = []
    for xlsx, csv_row in zip(workbook_rows, rows):
        if (
            (stable_ids and xlsx["Table ID"] != csv_row["table_id"])
            or spreadsheet_text(xlsx["Table"]) != csv_row["table"]
            or spreadsheet_text(xlsx["Domain"]) != csv_row["domain"]
            or STATUS_FROM_LABEL.get(xlsx["Status"]) != csv_row["status"]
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
    bundle: Path, rows: list[dict] | None, display_labels: list[tuple[str, str]], manifest: dict,
) -> None:
    board = PdfReader(bundle / "board-summary.pdf")
    if len(board.pages) != 1:
        raise ValueError("Board summary is not one page")
    text = board.pages[0].extract_text()
    board_text = compact(text)
    crosstab_pages = [page.extract_text() for page in PdfReader(bundle / "crosstabs.pdf").pages]
    if not board_text:
        raise ValueError("board-summary.pdf has no readable text. Export again.")
    if not crosstab_pages or not all(page.strip() for page in crosstab_pages):
        raise ValueError("crosstabs.pdf has a missing or unreadable page. Export again.")
    scope = None
    if manifest["format_version"] >= 4:
        from surveykit.reports import board_scope_lines

        report = manifest["report"]
        scope = compact(" ".join(board_scope_lines(report)))
        if rows is None and scope + compact("Overall estimate") not in board_text:
            raise ValueError("Board population or reporting period differs from the manifest")
        legacy_scope = " / ".join(str(report[key]) for key in ("population", "period") if report.get(key))
        expected_prefixes = {
            compact(f"{label} {report['title']} {scope_text}")
            for label in ("Survey crosstabs", "SURVEY CROSSTABS")
            for scope_text in (scope, legacy_scope)
        }
        for number, page in enumerate(crosstab_pages, 1):
            # Text is drawn in title, scope, page number, then body order.
            prefix = ""
            for line in page.splitlines():
                if line.strip() == str(number) and prefix in expected_prefixes:
                    break
                prefix += compact(line)
            else:
                raise ValueError(
                    f"crosstabs.pdf page {number}: population or reporting period differs from the manifest. "
                    "Export the bundle again."
                )
    if rows is None:
        if _confidential(manifest) and compact("Valid responses -") not in board_text:
            raise ValueError("Confidential board PDF exposes its valid response count")
        return
    outcomes = _outcome_labels(manifest)
    board_rows = _primary_outcome_rows(rows, outcomes)
    overall, *subgroups = board_rows
    confidence = f"{manifest['report']['confidence_level']:.0%}"
    estimate, interval = "Withheld", "-"
    if overall["status"] == "publishable":
        estimate = f"{float(overall['estimate']):.1%}"
        interval = f"{float(overall['lower']):.1%} to {float(overall['upper']):.1%}"
    support_n = "-" if _confidential(manifest) else f"{int(overall['n']):,}"
    headline = f"Overall estimate {estimate} {confidence} confidence interval {interval} Valid responses {support_n}"
    withheld = sum(row["status"] != "publishable" for row in subgroups)
    group_count = f"{withheld:,} of {len(subgroups):,} subgroup estimates withheld"
    if compact(headline) not in board_text or compact(group_count) not in board_text:
        raise ValueError("Board summary and CSV headline or subgroup counts differ")
    if scope is not None:
        scope_and_headline = scope + compact(headline)
        if scope_and_headline not in board_text:
            raise ValueError("Board population or reporting period differs from the manifest")
        if outcomes:
            primary = next(iter(outcomes.values()))
            if not any(
                compact(f"{label} {primary} {scope_and_headline}") in board_text
                for label in ("Board brief", "BOARD BRIEF")
            ):
                raise ValueError("Board PDF title differs from the primary outcome")
    if manifest["format_version"] >= 3:
        verify_board_chart(text, board_rows, display_labels[:len(board_rows)], manifest, group_count)

    crosstabs_text = compact("".join(crosstab_pages))
    cursor = 0
    previous_table = None
    for row, (table, domain) in zip(rows, display_labels):
        if outcomes:
            table_id, caption = _crosstab_heading(row, table, outcomes)
            if table_id != previous_table:
                heading = compact(caption)
                position = crosstabs_text.find(heading, cursor)
                if position == -1:
                    raise ValueError(f"Crosstab PDF is missing the {caption!r} outcome table")
                cursor = position + len(heading)
                previous_table = table_id
        cells = _crosstab_cells(row, domain, _confidential(manifest))
        variants = [cells]
        if row["status"] == "publishable":
            variants.append((*cells[:-1], cells[-1].replace(STATUS_LABEL["publishable"], "Published", 1)))
        matches = []
        for variant in variants:
            row_text = compact(" ".join(variant))
            if (position := crosstabs_text.find(row_text, cursor)) != -1:
                matches.append((position, len(row_text)))
        if not matches:
            raise ValueError(f"Crosstab PDF and CSV differ for the {row['table']} / {domain} cell")
        position, length = min(matches)
        cursor = position + length


def _crosstab_cells(row: dict, domain: str, confidential: bool) -> tuple[str, ...]:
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
    support = ("-",) * 3 if confidential else (
        f"{int(row['n']):,}", f"{int(row['n_missing']):,}", f"{float(row['effective_n']):,.1f}",
    )
    return domain, *support, *statistics, f"{status}. {reason}" if reason else status


HTML_TAGS = set("html head meta title style body main header h1 h2 p section dl div dt dd a table caption thead tbody tr th td".split())
HTML_ATTRIBUTES = {
    "html": {"lang"}, "meta": {"name", "content", "charset"}, "a": {"href"}, "table": {"data-table-id"},
    "th": {"scope"}, "div": {"class", "role", "aria-label", "tabindex"},
}


class _ReportHTML(HTMLParser):
    """Read the static report markup without executing the document."""

    def __init__(self) -> None:
        super().__init__()
        self.tree = TreeBuilder()
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        attrs = dict(attributes)
        if tag not in HTML_TAGS or len(attrs) != len(attributes) or set(attrs) - HTML_ATTRIBUTES.get(tag, set()):
            raise ValueError("Unexpected report markup")
        self.tree.start(tag, attrs)
        if tag == "meta":
            self.tree.end(tag)
        else:
            self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            raise ValueError("Mismatched report markup")
        self.tree.end(tag)

    def handle_data(self, content: str) -> None:
        if self.stack:
            self.tree.data(content)
        elif content.strip():
            raise ValueError("Unexpected content outside the report")

    def handle_comment(self, _comment: str) -> None:
        raise ValueError("Unexpected HTML comment")

    def parse(self, path: Path) -> Element:
        self.feed(path.read_text(encoding="utf-8"))
        self.close()
        if self.stack:
            raise ValueError("Unclosed report markup")
        return self.tree.close()


def _normalize(value: str | None) -> str:
    return " ".join((value or "").split())


def _html_text(node: Element):
    if node.tag == "table":
        return
    if text := _normalize(node.text):
        yield node.tag, text
    for child in node:
        yield from _html_text(child)
        if text := _normalize(child.tail):
            yield "tail", text


def _read_html_table(table: Element) -> tuple:
    if [child.tag for child in table] != ["caption", "thead", "tbody"]:
        raise ValueError("HTML table requires a caption, column headings and rows")
    caption, head, body = table
    if len(caption) or len(head) != 1 or head[0].tag != "tr":
        raise ValueError("HTML table has an invalid caption or heading row")
    if any(cell.tag != "th" or cell.get("scope") != "col" or len(cell) for cell in head[0]):
        raise ValueError("HTML table has an invalid column heading")
    headers = tuple(_normalize(cell.text) for cell in head[0])
    rows = []
    for row in body:
        if (
            row.tag != "tr" or len(row) != len(head[0]) or not len(row)
            or row[0].tag != "th" or row[0].get("scope") != "row"
            or any(len(cell) for cell in row)
            or any(cell.tag != "td" for cell in list(row)[1:])
        ):
            raise ValueError("HTML table has an invalid data row or row heading")
        values = tuple(_normalize(cell.text) for cell in row)
        if headers[-1] in ("Status", "Status and reason") and values[-1] == "Published":
            values = (*values[:-1], STATUS_LABEL["publishable"])
        rows.append(values)
    for node in table.iter():
        if _normalize(node.tail) or (node.tag in {"table", "tr", "thead", "tbody"} and _normalize(node.text)):
            raise ValueError("HTML table contains unexpected text outside a cell")
    return table.get("data-table-id"), _normalize(caption.text), headers, rows


def _legacy_html_text(text: list[tuple[str, str]]) -> list[tuple[str, str]]:
    if text[-2:] == [("p", REVIEW_WARNING), ("a", "Detailed crosstabs and methods")]:
        return [*text[:-2], text[-1]]
    return [
        (tag, value.removesuffix(" " + REVIEW_WARNING) if tag == "p" and value.startswith("Weighted shares with ") else value)
        for tag, value in text
    ]


def _verify_html(
    path: Path, title: str, link: str, expected_text: list[tuple[str, str]] | None = None,
    expected_tables: list[tuple] | None = None,
) -> tuple[list[tuple[str, str]], list[tuple]]:
    try:
        document = _ReportHTML().parse(path)
        if document.tag != "html" or document.get("lang") != "en" or [item.tag for item in document] != ["head", "body"]:
            raise ValueError("expected an English HTML document")
        head, body = document
        if (
            [item.tag for item in head] != ["meta", "meta", "title", "style"]
            or head[0].attrib != {"charset": "utf-8"}
            or head[1].attrib != {"name": "viewport", "content": "width=device-width, initial-scale=1"}
            or head[2].text != title
            or [item.tag for item in body] != ["main"]
        ):
            raise ValueError("unexpected report document structure")
        if [node.get("href") for node in body.iter("a")] != [link]:
            raise ValueError("unexpected companion-report link")
        tables = list(body.iter("table"))
        table_regions = set()
        for div in body.iter("div"):
            if div.attrib:
                if len(div) != 1 or div[0].tag != "table" or not len(div[0]) or div.attrib != {
                    "class": "table-scroll", "role": "region", "aria-label": div[0][0].text, "tabindex": "0",
                }:
                    raise ValueError("unexpected table region or accessible name")
                table_regions.add(div[0])
        actual_tables = [_read_html_table(table) for table in tables]
        if set(tables) != table_regions or (expected_tables is not None and actual_tables != expected_tables):
            raise ValueError("table captions, headers or released values differ from the CSV and manifest")
        text = list(_html_text(body))
        if expected_text is not None:
            expected = [(tag, _normalize(value)) for tag, value in expected_text]
            if text != expected and text != _legacy_html_text(expected):
                raise ValueError("scope, headline or release notes differ from the CSV and manifest")
        return text, actual_tables
    except (AssertionError, ValueError) as exc:
        raise ValueError(f"HTML {path.name}: {exc}") from exc


def _expected_table(table_id: str | None, caption: str, headers: tuple, rows) -> tuple:
    return table_id, _normalize(caption), headers, [tuple(map(_normalize, row)) for row in rows]


def _facts_text(facts) -> list[tuple[str, str]]:
    return [(tag, text) for label, value in facts for tag, text in (("dt", label), ("dd", value))]


def verify_html_content(
    bundle: Path, rows: list[dict] | None, display_labels: list[tuple[str, str]], manifest: dict,
) -> None:
    from surveykit.reports import BOARD_CHART_LIMIT, _board_note, _crosstab_intro, _method_notes, _sources

    report = manifest["report"]
    analysis = manifest["analysis"]
    title = report["title"]
    outcomes = _outcome_labels(manifest)
    board_title = next(iter(outcomes.values()), title)
    board_path, crosstabs_path = bundle / "board-summary.html", bundle / "crosstabs.html"
    board_heading, crosstabs_heading = f"Board brief - {board_title}", f"Survey crosstabs - {title}"
    scope = [("p", f"Population: {report['population']}"), ("p", f"Reporting period: {report['period']}")]
    confidential = _confidential(manifest)
    if rows is None:
        board_text, _ = _verify_html(board_path, board_heading, "crosstabs.html")
        _, tables = _verify_html(crosstabs_path, crosstabs_heading, "board-summary.html")
        if confidential and [
            next_part for part, next_part in zip(board_text, board_text[1:]) if part == ("dt", "Valid responses")
        ] != [("dd", "-")]:
            raise ValueError("Confidential board HTML exposes its valid response count")
        counts = Counter()
        for table_id, caption, headers, contents in tables:
            if table_id is None and not confidential:
                continue  # Calibration is separate from the estimates.
            if table_id is None or len(headers) != 10 or headers[-1] != "Status and reason":
                raise ValueError("Crosstab HTML has an unexpected estimates table")
            for row_number, row in enumerate(contents, start=1):
                label, _, reason = row[-1].partition(". ")
                status = STATUS_FROM_LABEL.get(label)
                counts[status] += 1
                if [value != "-" for value in row[4:9]] != [status == "publishable"] * 5:
                    raise ValueError(f"crosstabs.html, {caption}, row {row_number}: status and estimates differ. Export again.")
                if confidential and (
                    row[1:4] != ("-",) * 3 or status not in ("publishable", "unreliable")
                    or reason != ("" if status == "publishable" else PUBLIC_WITHHELD_REASON)
                ):
                    raise ValueError(f"crosstabs.html, {caption}, row {row_number}: check support columns, status and reason. Export again.")
        if not counts or dict(counts) != manifest["cell_counts"]:
            raise ValueError("Crosstab HTML and manifest have inconsistent cell counts")
        return
    board_rows = _primary_outcome_rows(rows, outcomes)
    overall, *subgroups = board_rows
    available = overall["status"] == "publishable"
    withheld = sum(row["status"] != "publishable" for row in subgroups)
    estimate = f"{float(overall['estimate']):.1%}" if available else "Withheld"
    interval = f"{float(overall['lower']):.1%} to {float(overall['upper']):.1%}" if available else "-"
    board = [("h1", board_title), ("p", "Board brief"), *scope, ("h2", "Overall")]
    board.extend(_facts_text((
        ("Overall estimate", estimate),
        (f"{report['confidence_level']:.0%} confidence interval", interval),
        ("Valid responses", "-" if confidential else f"{int(overall['n']):,}"),
    )))
    if not available and (reason := reason_text(overall)):
        board.append(("p", reason))
    board_tables = []
    if analysis["chart_table"] is not None:
        board.append(("h2", "Subgroup estimates"))
        table_id = table_identity(analysis["chart_table"])
        series = [
            (row, table, domain) for row, (table, domain) in zip(board_rows, display_labels)
            if row["table_id"] == table_id
        ]
        chart_rows = [
            (domain, *(f"{float(row[field]):.1%}" if row[field] else "-" for field in ("estimate", "lower", "upper")),
             STATUS_LABEL[row["status"]])
            for row, _, domain in series[:BOARD_CHART_LIMIT]
        ]
        board_tables.append(_expected_table(
            table_id, series[0][1], ("Domain", "Estimate", "CI lower", "CI upper", "Status"), chart_rows,
        ))
        if len(series) > BOARD_CHART_LIMIT:
            board.append(("p", f"First {BOARD_CHART_LIMIT} of {len(series)} rows shown."))
    board.extend([
        ("h2", "Release notes"), ("p", f"{withheld:,} of {len(subgroups):,} subgroup estimates withheld"),
        *_facts_text((
            ("Release policy", DISCLOSURE_LABEL[analysis["disclosure"]]),
            ("Weighting method", WEIGHTING_LABEL[analysis["weighting"]]),
            *_sources(report),
        )),
        ("p", _board_note(report)), ("p", REVIEW_WARNING), ("a", "Detailed crosstabs and methods"),
    ])
    _verify_html(board_path, board_heading, "crosstabs.html", board, board_tables)

    crosstabs = [
        ("h1", title), ("p", "Survey crosstabs"), *scope, ("a", "Board brief"), ("h2", "Crosstabs"),
        ("p", _crosstab_intro(report)), ("h2", "Methods and sources"), *_facts_text(_method_notes(report)),
    ]
    headers = ("Domain", "Valid n", "Missing n", "Kish n", "Estimate", "Margin of error", "SE",
               "CI lower", "CI upper", "Status and reason")
    groups: dict[str, list[tuple[dict, str, str]]] = {}
    for row, (table, domain) in zip(rows, display_labels):
        table_id, caption = _crosstab_heading(row, table, outcomes)
        groups.setdefault(table_id, []).append((row, caption, domain))
    tables = [
        _expected_table(table_id, series[0][1], headers, (
            _crosstab_cells(row, domain, confidential) for row, _, domain in series
        ))
        for table_id, series in groups.items()
    ]
    if report.get("calibration"):
        labels = calibration_factor_labels(report["calibration"])
        tables.append(_expected_table(None, "Calibration to population totals", CALIBRATION_HEADERS, (
            (labels[margin["factor"]], margin["level"],
             *(f"{value:.2e}" if 0 < abs(value) < 0.05 or abs(value) >= 1e12 else f"{value:,.1f}"
               for value in (margin[field] for field in ("before", "target", "after"))),
             f"{margin['relative_error']:.1e}")
            for margin in report["calibration"]
        )))
    _verify_html(crosstabs_path, crosstabs_heading, "board-summary.html", crosstabs, tables)


def verify_bundle_directory(bundle: Path, filenames: set[str]) -> None:
    required = filenames | {"manifest.json"}
    entries = {entry.name: entry for entry in bundle.iterdir()}
    if entries.keys() != required:
        raise ValueError("Bundle directory contains missing or unlisted files")
    if any(entry.is_symlink() or not entry.is_file() for entry in entries.values()):
        raise ValueError("Bundle directory members must be regular files, without symlinks")


def _csv_display_labels(row: dict) -> tuple[str, str]:
    table, domain = row["table"], row["domain"]
    # CSV adds an apostrophe to formula-like fields. Use the raw identities to
    # distinguish that prefix from an apostrophe that belongs to the label.
    if table.startswith("'") or domain.startswith("'"):
        factors, levels = json.loads(row["cell_id"])
        raw_table = " x ".join(factor.replace("_", " ") for factor in factors)
        raw_domain = " / ".join(levels)
        if spreadsheet_text(raw_table) != raw_table:
            table = table.removeprefix("'")
        if spreadsheet_text(raw_domain) != raw_domain:
            domain = domain.removeprefix("'")
    return table, domain


def verify(bundle: Path) -> None:
    manifest_path = bundle / "manifest.json"
    if bundle.is_symlink() or manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("Bundle directory and manifest must be present, without symlinks")
    manifest = json.loads(manifest_path.read_bytes())
    if manifest["format_version"] not in (1, 2, 3, 4, 5):
        raise ValueError("Unsupported manifest format version")
    verify_release_profile(manifest)
    artifacts = manifest["artifacts"]
    filenames = {item["file"] for item in artifacts}
    expected = EXPECTED_ARTIFACTS | HTML_ARTIFACTS if manifest["format_version"] >= 4 else EXPECTED_ARTIFACTS
    if (
        not filenames or len(artifacts) != len(filenames) or not filenames <= expected
        or (manifest["format_version"] < 4 and filenames != expected)
        or any(filenames & pair and not pair <= filenames for pair in (PDF_ARTIFACTS, HTML_ARTIFACTS))
    ):
        raise ValueError(f"Invalid artifact list in {manifest_path}. List each exported file once and include both PDF or HTML reports.")
    verify_bundle_directory(bundle, filenames)
    for item in artifacts:
        content = (bundle / item["file"]).read_bytes()
        if len(content) != item["bytes"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise ValueError(f"Integrity check failed for {item['file']}")
    rows = verify_csv(bundle, manifest) if "estimates.csv" in filenames else None
    if "crosstabs.xlsx" in filenames:
        display_labels = verify_workbook(bundle, rows, manifest)
    else:
        display_labels = [_csv_display_labels(row) for row in rows or []]
    if PDF_ARTIFACTS <= filenames:
        verify_pdf_content(bundle, rows, display_labels, manifest)
    if HTML_ARTIFACTS <= filenames:
        verify_html_content(bundle, rows, display_labels, manifest)

    if filenames == expected:
        artifact_count = "four" if len(artifacts) == 4 else "six"
    else:
        artifact_count = str(len(artifacts))
    checked = [f"{artifact_count} {'artifact' if len(artifacts) == 1 else 'artifacts'}"]
    if rows is not None:
        checked.append(f"{len(rows)} cells")
    if PDF_ARTIFACTS <= filenames:
        checked.append("one-page board summary")
    if rows is None:
        checked.append("no CSV for estimate comparisons")
    verb = "Checked" if rows is None else "Verified"
    print(f"{verb} bundle {bundle.name}: {', '.join(checked)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundles", type=Path, nargs="+")
    args = parser.parse_args()
    for directory in args.bundles:
        verify(directory)
