"""Write publication tables and a board brief from validated survey estimates."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, is_dataclass
from functools import cache
from html import escape as escape_html
from math import ceil, isfinite
from numbers import Real
from pathlib import Path
from xml.etree.ElementTree import fromstring, tostring
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table as ExcelTable
from openpyxl.worksheet.table import TableStyleInfo
from openpyxl.writer.theme import theme_xml
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
from reportlab.platypus.doctemplate import LayoutError

from .statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, WeightRangeError, cell_identity, table_identity


NAVY = "142B40"
INK = "23384B"
TEAL = "116D6C"
MINT = "E7F3F0"
PAPER = "F3F6F8"
OCHRE = "75490E"
AMBER = "FCF0DB"

REPORT_TEXT = "000000"
REPORT_MUTED = "333333"
REPORT_RULE = "D6D6D6"

PRODUCT = "Civic Survey Reports"
BOARD_CHART_LIMIT = 8
BOARD_CHART_LABEL_WIDTH = 132
MAX_REPORT_LABEL_LENGTH = 240
REPORT_FONTS = ("DejaVuLGCSans", "DejaVuLGCSans-Bold")
WEIGHTING_LABEL = {"raking": "Raking", "supplied": "Supplied final weights"}
RELEASE_LABEL = {"precision": "Precision screening", "complementary": "Complementary suppression"}
STATUS = {"publishable": "Passed screening", "unreliable": "Suppressed", "unavailable": "Unavailable"}
DISCLOSURE_REVIEW_NOTE = "Public sharing requires a separate disclosure review."
CROSSTAB_HEADERS = (
    "Domain", "Valid n", "Missing n", "Kish n", "Estimate", "Margin of error", "SE", "CI lower", "CI upper",
    "Status and reason",
)
CALIBRATION_HEADERS = ("Factor", "Level", "Before calibration", "Target", "After calibration", "Relative error")
XLSX_HEADERS = (
    "Table", "Domain", "Estimate", "CI lower", "CI upper", "Margin of error (pp)", "SE (pp)",
    "Valid n", "Missing n", "Effective n", "Weighted base", "Design df", "Status", "Reason",
    "Table ID", "Cell ID",
)
XLSX_WIDTHS = (24, 38, 13, 13, 13, 22, 11, 12, 12, 13, 20, 12, 16, 57)
XLSX_MIN_POSITIVE = 2.2250738585072014e-308
XLSX_MAX_NUMBER = 9.99999999999999e307
XLSX_FIXED_DECIMALS = {"#,##0": 0, "#,##0.0": 1, "#,##0.00": 2, "0.000": 3}
CrosstabTable = tuple[str, str, list[dict]]


def write_reports(
    rows, metadata: Mapping, output_dir: str | Path, *,
    include_html: bool = False, include_pdf: bool = True, include_xlsx: bool = True,
) -> dict[str, Path]:
    """Render selected report formats from the same release decisions.

    ``rows`` accepts estimate dataclasses, mappings, or a pandas DataFrame.
    Estimates and interval endpoints are proportions. Calibration rows can be
    included in ``metadata`` with keys ``factor``, ``level``, ``target``, ``before``,
    ``calibrated`` (or ``after``), and ``relative_error`` (a proportion).
    Previously serialized rows without IDs are accepted using their display labels.
    With an ordered ``outcomes`` list in metadata, each row names its ``outcome``
    and the board brief uses the first outcome.
    """
    if hasattr(rows, "to_dict"):
        rows = rows.to_dict("records")
    data = [asdict(row) if is_dataclass(row) else dict(row) for row in rows]
    if not data:
        raise ValueError("At least one estimate row is required to write reports.")
    _validate_label_lengths(data, metadata)
    if include_xlsx:
        _validate_xlsx_weight_ranges(data, metadata)
    for row in data:
        if row["status"] not in STATUS:
            raise ValueError(f"Unknown estimate status {row['status']!r}.")
        if "table_id" not in row and "cell_id" not in row:
            if row["table"] == "Overall":
                row["table_id"] = OVERALL_TABLE_ID
                row["cell_id"] = OVERALL_CELL_ID
            else:
                factors = (row["table"],)
                row["table_id"] = table_identity(factors)
                row["cell_id"] = cell_identity(factors, (row["domain"],))
        if not all(isinstance(row.get(key), str) and row[key] for key in ("table_id", "cell_id")):
            raise ValueError("Estimate rows must supply both a table_id and a cell_id.")

    if metadata.get("release_profile") == "confidential":
        visible_support = ("n", "n_missing", "effective_n", "weighted_base", "degrees_of_freedom")
        if metadata.get("calibration") or metadata.get("weight_adjustments") or any(
            any(row.get(field) is not None for field in visible_support)
            or _reason(row) not in ("", "Estimate withheld under the release policy")
            for row in data
        ):
            raise ValueError("Confidential report rows and calibration metadata must be redacted before rendering.")
    outcomes = metadata.get("outcomes")
    board_metadata = metadata
    if outcomes:
        outcome_rows = {outcome: [] for outcome in outcomes}
        for row in data:
            outcome = row.get("outcome")
            if not isinstance(outcome, str) or outcome not in outcome_rows:
                raise ValueError("Each estimate row must name a configured outcome.")
            outcome_rows[outcome].append(row)
        if any(not rows for rows in outcome_rows.values()):
            raise ValueError("Each configured outcome must have estimate rows.")
        groups_by_outcome = {outcome: _groups(rows) for outcome, rows in outcome_rows.items()}
        board_metadata = {**metadata, "title": outcomes[0]}
    else:
        groups_by_outcome = {None: _groups(data)}
    board_groups = next(iter(groups_by_outcome.values()))
    chart_id = _chart_identity(board_groups, board_metadata)
    tables = _crosstab_tables(groups_by_outcome)
    if include_pdf:
        _validate_glyphs(data, metadata)
        board_text = _board_text_blocks(board_metadata)
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    if include_pdf:
        paths["crosstabs_pdf"] = directory / "crosstabs.pdf"
        try:
            _write_crosstabs(tables, metadata, paths["crosstabs_pdf"])
        except LayoutError:
            raise ValueError("Crosstab text does not fit on a PDF page. Shorten table labels, category labels or notes.") from None
    if include_xlsx:
        paths["crosstabs_xlsx"] = directory / "crosstabs.xlsx"
        _write_workbook(data, metadata, paths["crosstabs_xlsx"])
    if include_pdf:
        paths["board_summary_pdf"] = directory / "board-summary.pdf"
        _write_board(board_groups, chart_id, board_metadata, board_text, paths["board_summary_pdf"])
    if include_html:
        paths["board_summary_html"] = directory / "board-summary.html"
        paths["crosstabs_html"] = directory / "crosstabs.html"
        _write_board_html(board_groups, chart_id, board_metadata, paths["board_summary_html"])
        _write_crosstabs_html(tables, metadata, paths["crosstabs_html"])
    return paths


def _title(metadata: Mapping) -> str:
    return str(metadata.get("title") or "Survey outcome")


def _scope(metadata: Mapping) -> str:
    return " / ".join(str(metadata[key]) for key in ("population", "period") if metadata.get(key))


def _validate_label_lengths(rows: list[dict], metadata: Mapping) -> None:
    for key, name in (("table", "Table"), ("domain", "Category")):
        if any(len(str(row[key])) > MAX_REPORT_LABEL_LENGTH for row in rows):
            raise ValueError(
                f"{name} labels must be at most {MAX_REPORT_LABEL_LENGTH} characters. "
                "Use shorter reporting labels or fewer crossed fields."
            )
    if any(len(label) > MAX_REPORT_LABEL_LENGTH for row in _calibration(metadata) for label in row[:2]):
        raise ValueError(
            f"Calibration labels must be at most {MAX_REPORT_LABEL_LENGTH} characters. "
            "Use shorter labels in the responses and calibration targets."
        )


def board_scope_lines(metadata: Mapping) -> tuple[str, ...]:
    """Return the scope and wave lines, in display order."""
    return tuple(
        f"{label}: {metadata[key]}"
        for key, label in (("population", "Population"), ("period", "Reporting period"))
        if metadata.get(key)
    )


@cache
def _embedded_font_names() -> tuple[str, str]:
    folder = Path(__file__).with_name("fonts")
    for name in REPORT_FONTS:
        pdfmetrics.registerFont(TTFont(name, str(folder / f"{name}.ttf")))
    return REPORT_FONTS


def _font_name(bold=False) -> str:
    return _embedded_font_names()[int(bold)]


def _validate_glyphs(rows: list[dict], metadata: Mapping) -> None:
    normal, bold = (pdfmetrics.getFont(name) for name in _embedded_font_names())
    regular_glyphs = {point for point, index in normal.face.charToGlyph.items() if index}
    bold_glyphs = {point for point, index in bold.face.charToGlyph.items() if index}
    supported = regular_glyphs & bold_glyphs
    fields = [
        ("report title", _title(metadata)),
        ("population label", str(metadata.get("population") or "")),
        ("reporting period", str(metadata.get("period") or "")),
        ("board note", str(metadata.get("board_note") or "")),
        *(("outcome name", name) for name in (metadata.get("outcomes") or ())),
        *((label.lower(), text) for label, text in _method_notes(metadata)),
        *(("table label", str(row["table"])) for row in rows),
        *(("category label", str(row["domain"])) for row in rows),
        *(("cell note", _reason(row)) for row in rows),
        *(("calibration label", label) for row in _calibration(metadata) for label in row[:2]),
    ]
    for field, text in fields:
        missing = sorted({ord(char) for char in text if char not in "\r\n\t"} - supported)
        if missing:
            codes = ", ".join(f"U+{point:04X}" for point in missing[:8])
            raise ValueError(
                "No report files were written. "
                f"The PDF font cannot display characters in the {field} ({codes}). "
                f"Replace those characters in the {field} and rerun."
            )


def _weighting_method(metadata: Mapping) -> str:
    return WEIGHTING_LABEL[metadata.get("weighting", "raking")]


def _release_policy(metadata: Mapping) -> str:
    return RELEASE_LABEL[metadata.get("disclosure", "precision")]


def _sources(metadata: Mapping) -> list[tuple[str, str]]:
    controls = (
        ("weights_source", "Weight source") if metadata.get("weighting") == "supplied"
        else ("margins_source", "Population controls")
    )
    keys = (("survey_source", "Survey source"), controls)
    return [(label, str(metadata[key])) for key, label in keys if metadata.get(key)]


def _confidence(metadata: Mapping) -> str:
    percentage = float(metadata.get("confidence_level", 0.95)) * 100
    return f"{percentage:.6f}".rstrip("0").rstrip(".") + "%"


def _number(value):
    if isinstance(value, Real) and isfinite(value):
        return float(value)
    return None


def _format(value, spec: str, suffix: str = "") -> str:
    value = _number(value)
    return f"{value:{spec}}{suffix}" if value is not None else "-"


def _use_scientific(value: float | None, decimals: int) -> bool:
    if value is None:
        return False
    magnitude = abs(value)
    return 0 < magnitude < 0.5 * 10 ** -decimals or magnitude >= 1e12


def _reason(row: Mapping) -> str:
    reasons = row.get("reasons")
    if isinstance(reasons, str):
        return reasons
    return ". ".join(str(reason).rstrip(".") for reason in reasons) if reasons else ""


def _published(row: Mapping, field: str):
    return _number(row.get(field)) if row["status"] == "publishable" else None


def _points(row: Mapping, field: str):
    value = _published(row, field)
    return value * 100 if value is not None else None


def _method_notes(metadata: Mapping) -> list[tuple[str, str]]:
    supplied = metadata.get("weighting") == "supplied"
    weighting = (
        "Supplied final weights are used as provided. "
        "Rates exclude missing outcomes from their denominators."
        if supplied else
        "Raking aligns the weighted sample with the supplied population margins. "
        "Rates use the calibrated weights and exclude missing outcomes from their denominators."
    )
    design = "strata and primary sampling units" if supplied else "calibration residuals, strata and primary sampling units"
    support = (
        "Support counts and detailed release reasons are withheld in this profile."
        if metadata.get("release_profile") == "confidential" else
        "Valid and missing n are unweighted counts. Effective n is Kish's weight-based diagnostic. "
        "The weighted base sums the weights of valid responses. Design df measures cluster support. "
        "Suppressed and unavailable cells show the reason and omit the rate and its uncertainty."
    )
    notes = [
        ("Weighting method", weighting),
        (
            "Uncertainty",
            f"Standard errors use Taylor linearization with {design}. "
            f"Margins of error use a t critical value at {_confidence(metadata)} confidence and are in percentage points. "
            "Interval bounds are clipped to 0% and 100%. The intervals are pointwise.",
        ),
        ("Release policy", _release_policy(metadata)),
        ("Support and release", support),
    ]
    notes.extend(_sources(metadata))
    for note in metadata.get("analysis_notes", ()):
        notes.append(("Analysis note", str(note)))
    return notes


def calibration_factor_labels(rows: Iterable[Mapping]) -> dict[str, str]:
    """Use original names when formatted calibration labels collide."""
    factors = {str(row["factor"]) for row in rows}
    labels = {factor: factor.replace("_", " ").capitalize() for factor in factors}
    if len(set(labels.values())) != len(labels):
        return {factor: factor for factor in factors}
    return labels


def _calibration(metadata: Mapping) -> Iterable[tuple]:
    rows = tuple(metadata.get("calibration", ()))
    labels = calibration_factor_labels(rows)
    for row in rows:
        yield (
            labels[str(row["factor"])],
            str(row["level"]),
            _number(row.get("before")),
            _number(row.get("target")),
            _number(row.get("calibrated", row.get("after"))),
            _number(row.get("relative_error")),
        )


def _validate_xlsx_weight_ranges(rows: list[dict], metadata: Mapping) -> None:
    weight_values = (
        ("Weighted base", (row.get("weighted_base") for row in rows)),
        ("Calibration totals", (value for row in _calibration(metadata) for value in row[2:5])),
        ("Weight adjustment factors", (metadata.get("weight_adjustments") or {}).values()),
    )
    for label, values in weight_values:
        if any(
            value is not None and value != 0 and not XLSX_MIN_POSITIVE <= abs(value) <= XLSX_MAX_NUMBER
            for value in map(_number, values)
        ):
            raise WeightRangeError(
                f"{label} outside the XLSX numeric range. Check the weight units in the input "
                "and any population controls."
            )


def _fill(hex_color: str):
    return PatternFill("solid", fgColor=hex_color)


def _store_cell(sheet, row: int, column: int, value):
    cell = sheet.cell(row, column)
    cell.value = value
    if isinstance(value, str):
        # Labels can come from client files. Excel must never interpret a label as a formula.
        cell.data_type = "s"
    return cell


def _sheet_heading(sheet, title: str, subtitle: str, widths: tuple[int, ...]):
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.page_setup.orientation = "landscape"
    sheet.print_title_rows = "1:4"
    for row, text, background, foreground, height, size in (
        (1, title, NAVY, "FFFFFF", 32, 17),
        (2, subtitle, MINT, NAVY, 28, 11),
    ):
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(widths))
        cell = _store_cell(sheet, row, 1, text)
        cell.fill = _fill(background)
        cell.font = Font(name="Calibri", size=size, bold=row == 1, color=foreground)
        cell.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        sheet.row_dimensions[row].height = height
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width


def _sheet_header(sheet, headings: Iterable[str], *, row_number: int = 4):
    for column, value in enumerate(headings, 1):
        cell = _store_cell(sheet, row_number, column, value)
        cell.font = Font(name="Calibri", color="FFFFFF", bold=True, size=11)
        cell.fill = _fill(TEAL)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[row_number].height = 25


def _sheet_rows(sheet, data: Iterable[tuple], formats: Mapping, wrap: set[int], *, start_row: int = 5):
    # Excel column widths are based on digits in its default font. A margin
    # allows for different font metrics and cell padding.
    digit_width = pdfmetrics.stringWidth("0", _font_name(), 11)
    text_widths = {
        column: max(1, sheet.column_dimensions[get_column_letter(column)].width - 4) * digit_width
        for column in wrap
    }
    for row_number, values in enumerate(data, start_row):
        for column, value in enumerate(values, 1):
            cell = _store_cell(sheet, row_number, column, value)
            cell.font = Font(name="Calibri", size=11, color=INK)
            cell.fill = _fill("FFFFFF" if row_number % 2 else PAPER)
            cell.alignment = Alignment(vertical="center", wrap_text=column in wrap)
            if column in formats:
                fixed_format = formats[column]
                decimals = XLSX_FIXED_DECIMALS.get(fixed_format)
                cell.number_format = (
                    "0.00E+00" if decimals is not None and _use_scientific(value, decimals) else fixed_format
                )
        lines = max(
            (_sheet_text_lines(str(values[column - 1]), width) for column, width in text_widths.items()),
            default=1,
        )
        sheet.row_dimensions[row_number].height = min(400, max(19, 15 * lines + 4))


def _sheet_text_lines(text: str, width: float) -> int:
    lines = 0
    for line in text.splitlines():
        paragraph = _paragraph(line, 11)
        height = paragraph.wrap(width, 400)[1]
        lines += max(1, round(height / paragraph.style.leading))
    return lines


@dataclass(frozen=True)
class MonthlySummary:
    headers: tuple[str, ...]
    subtitle: str
    population: str
    rows: list[tuple]
    handoff: bool = False
    title: str = "Monthly summary"


def _write_monthly_summary(workbook: Workbook, summary: MonthlySummary) -> None:
    sheet = workbook.create_sheet(summary.title, 0)
    workbook.active = sheet
    widths = (32, 23, 29, 29, 19)
    _sheet_heading(sheet, summary.title, summary.subtitle, widths)
    note = (
        "Valid n counts answers used in the estimate. "
        "The count is shown when the source releases it and the estimate passes screening. "
        "Changes are descriptive. "
    )
    note += (
        "See Wave comparison for cell IDs and screening reasons. "
        "See Notes for outcome definitions, valid response counts and survey sources."
        if summary.handoff else "See Wave comparison for cell IDs and Notes for wave settings."
    )
    digit_width = pdfmetrics.stringWidth("0", _font_name(), 11)
    for row, value in ((3, note), (4, summary.population)):
        if not value:
            continue
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        cell = _store_cell(sheet, row, 1, value)
        cell.font = Font(name="Calibri", size=11, color=INK)
        cell.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        lines = _sheet_text_lines(value, (sum(widths) - 6) * digit_width)
        sheet.row_dimensions[row].height = min(400, 15 * lines + 4)

    _sheet_header(sheet, summary.headers, row_number=6)
    header_lines = max(
        _sheet_text_lines(label, (width - 4) * digit_width)
        for label, width in zip(summary.headers, widths, strict=True)
    )
    sheet.row_dimensions[6].height = min(400, 15 * header_lines + 8)
    _sheet_rows(sheet, summary.rows, {5: "+0.0;-0.0;0.0"}, {1, 2, 3, 4}, start_row=7)
    sheet.auto_filter.ref = f"A6:E{sheet.max_row}"
    sheet.freeze_panes = "C7"
    sheet.print_title_rows = "1:6"


def write_comparison_workbook(
    path: Path, headers: tuple[str, ...], rows: list[tuple], methods: list[tuple], *,
    summary: MonthlySummary | None = None, sources: str = "", handoff: bool = False,
) -> None:
    workbook = Workbook()
    workbook.properties.creator = PRODUCT
    workbook.properties.title = "Wave comparison"
    tab = workbook.active
    tab.title = "Wave comparison"
    widths = (31, 20, 23, 16, 18, 18, 19, 16, 18, 18, 19, 19, 34)
    change_note = (
        "Change is later minus earlier in percentage points, calculated from the unrounded estimates."
        if summary is None else f"See {summary.title} for the change calculation."
    )
    _sheet_heading(
        tab, "Wave comparison",
        f"Estimates and interval endpoints are percentages. {change_note} See Notes for wave settings.", widths,
    )
    _sheet_header(tab, headers)
    tab.row_dimensions[4].height = 39
    formats = dict.fromkeys((4, 5, 6, 8, 9, 10), "0.0")
    formats[12] = "+0.0;-0.0;0.0"
    _sheet_rows(tab, rows, formats, {1, 2, 3, 7, 11, 13} if handoff else {1, 2, 3, 13})
    tab.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{tab.max_row}"
    tab.freeze_panes = "D5"

    notes = workbook.create_sheet("Notes")
    notes_widths = (25, 58, 58)
    _sheet_heading(notes, "Wave methods", sources or "Settings from the two source report manifests.", notes_widths)
    if sources:
        digit_width = pdfmetrics.stringWidth("0", _font_name(), 11)
        lines = _sheet_text_lines(sources, (sum(notes_widths) - 6) * digit_width)
        notes.row_dimensions[2].height = min(400, max(28, 15 * lines + 8))
    _sheet_header(notes, ("Method", "Earlier", "Later"))
    _sheet_rows(notes, methods, {2: "0.0", 3: "0.0"}, {1, 2, 3})
    if handoff:
        for row, (label, earlier, later) in enumerate(methods, 5):
            if earlier == later and isinstance(earlier, (str, float)) and not label.startswith("Valid responses - "):
                notes.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
            for column, value in enumerate((earlier, later), 2):
                if type(value) is int:
                    notes.cell(row, column).number_format = "#,##0"
    if summary is not None:
        _write_monthly_summary(workbook, summary)
    workbook.save(path)


def _write_workbook(rows: list[dict], metadata: Mapping, path: Path):
    workbook = Workbook()
    # The stock theme embeds non-ASCII names for optional locale-specific fonts.
    theme = fromstring(theme_xml)
    drawing = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    for family in theme.findall(f".//{drawing}fontScheme/*"):
        for fallback in family.findall(f"{drawing}font"):
            if not fallback.get("typeface", "").isascii():
                family.remove(fallback)
    workbook.loaded_theme = tostring(theme, encoding="utf-8", xml_declaration=True)
    workbook.properties.creator = PRODUCT
    workbook.properties.title = _title(metadata)
    tab = workbook.active
    tab.title = "Crosstabs"
    subtitle = _scope(metadata) or f"{_confidence(metadata)} confidence intervals"
    if _scope(metadata):
        subtitle += f" / {_confidence(metadata)} confidence intervals"
    separate_outcomes = bool(metadata.get("outcomes"))
    offset = int(separate_outcomes)
    headings = ("Outcome", *XLSX_HEADERS) if separate_outcomes else XLSX_HEADERS
    widths = (28, *XLSX_WIDTHS) if separate_outcomes else XLSX_WIDTHS
    _sheet_heading(tab, _title(metadata), subtitle, widths)
    _sheet_header(tab, headings)
    formats = {
        3: "0.0%", 4: "0.0%", 5: "0.0%", 6: '0.0" pp"', 7: '0.0" pp"', 8: "#,##0",
        9: "#,##0", 10: "#,##0.0", 11: "#,##0.00", 12: "#,##0",
    }
    wrap = {column + offset for column in (1, 2, 14)}
    if separate_outcomes:
        wrap.add(1)
    _sheet_rows(
        tab,
        (
            ((row["outcome"],) if separate_outcomes else ()) + (
                row["table"], row["domain"], _published(row, "estimate"), _published(row, "lower"),
                _published(row, "upper"), _points(row, "margin_of_error"), _points(row, "standard_error"),
                _number(row.get("n")), _number(row.get("n_missing")), _number(row.get("effective_n")),
                _number(row.get("weighted_base")), _number(row.get("degrees_of_freedom")),
                STATUS[row["status"]], _reason(row), row["table_id"], row["cell_id"],
            )
            for row in rows
        ),
        {column + offset: format_code for column, format_code in formats.items()},
        wrap,
    )
    status_column = 13 + offset
    for row_number, row in enumerate(rows, 5):
        tab.cell(row_number, status_column).alignment = Alignment(horizontal="center", vertical="center")
        if row["status"] != "publishable":
            for column in (status_column, status_column + 1):
                cell = tab.cell(row_number, column)
                cell.fill = _fill(AMBER)
                cell.font = Font(name="Calibri", size=11, color=OCHRE, bold=column == status_column)
    last_column = get_column_letter(len(headings))
    table = ExcelTable(displayName="CrosstabEstimates", ref=f"A4:{last_column}{tab.max_row}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=False)
    tab.add_table(table)
    tab.column_dimensions[get_column_letter(len(headings) - 1)].hidden = True
    tab.column_dimensions[last_column].hidden = True
    tab.freeze_panes = f"{get_column_letter(3 + offset)}5"

    calibration = list(_calibration(metadata))
    if calibration:
        tab = workbook.create_sheet("Calibration")
        _sheet_heading(tab, "Calibration to population totals", subtitle, (24, 28, 22, 22, 22, 21))
        _sheet_header(tab, ("Factor", "Level", "Before calibration", "Target", "After calibration", "Relative error"))
        _sheet_rows(tab, calibration, {3: "#,##0.0", 4: "#,##0.0", 5: "#,##0.0", 6: "0.00E+00"}, {1, 2})
        tab.auto_filter.ref = f"A4:F{tab.max_row}"
        tab.freeze_panes = "C5"
        adjustments = metadata.get("weight_adjustments")
        if adjustments:
            marker = tab.max_row + 2
            tab.merge_cells(start_row=marker, start_column=1, end_row=marker, end_column=6)
            cell = _store_cell(tab, marker, 1, "Calibrated weight / starting weight")
            cell.font = Font(name="Calibri", color=NAVY, bold=True, size=12)
            _sheet_header(
                tab, ("Minimum", "5th percentile", "Median", "95th percentile", "Maximum"),
                row_number=marker + 1,
            )
            values = tuple(_number(adjustments.get(key)) for key in ("min", "p05", "median", "p95", "max"))
            _sheet_rows(tab, [values], dict.fromkeys(range(1, 6), "0.000"), set(), start_row=marker + 2)

    tab = workbook.create_sheet("Notes")
    _sheet_heading(tab, "Methods and sources", subtitle, (24, 104))
    _sheet_header(tab, ("Topic", "Details"))
    notes = [("Disclosure review", DISCLOSURE_REVIEW_NOTE), *_method_notes(metadata)]
    _sheet_rows(tab, notes, {}, {1, 2})
    for row_number, (_, note) in enumerate(notes, 5):
        tab.row_dimensions[row_number].height = min(400, max(24, 16 * ceil(len(note) / 92) + 5))
    workbook.save(path)


def _color(hex_color: str):
    return HexColor(f"#{hex_color}")


def _paragraph(text, size: int = 10, color: str = REPORT_TEXT, bold: bool = False, **layout) -> Paragraph:
    style = ParagraphStyle(
        "report",
        fontName=_font_name(bold),
        textColor=_color(color),
        fontSize=size,
        leading=size * 1.24,
        **layout,
    )
    return Paragraph(escape(str(text)), style)


def _report_table(
    section: str, headings: tuple[str, ...], rows: list[tuple], widths: tuple[int, ...],
    *, numeric_columns: set[int],
) -> LongTable:
    title = [_paragraph(section, 14, bold=True)] + [""] * (len(headings) - 1)
    header = [
        _paragraph(text, 8, bold=True, alignment=TA_RIGHT if column in numeric_columns else TA_LEFT)
        for column, text in enumerate(headings)
    ]
    body = [
        [
            _paragraph(
                value, 8,
                alignment=TA_RIGHT if column in numeric_columns else TA_LEFT,
            )
            for column, value in enumerate(row)
        ]
        for row in rows
    ]
    table = LongTable([title, header, *body], colWidths=widths, repeatRows=2, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)),
        ("LEFTPADDING", (0, 0), (-1, 0), 0),
        ("LINEBELOW", (0, 1), (-1, 1), 0.6, _color(REPORT_TEXT)),
        ("LINEBELOW", (0, 2), (-1, -1), 0.4, _color(REPORT_RULE)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        *(
            (position, (column, 1), (column, -1), 4)
            for column in numeric_columns
            for position in ("LEFTPADDING", "RIGHTPADDING")
        ),
    ]))
    return table


def _groups(rows: list[dict]) -> dict[str, list[dict]]:
    groups = {}
    seen = set()
    for row in rows:
        if row["cell_id"] in seen:
            raise ValueError(f"Duplicate estimate cell_id {row['cell_id']!r}.")
        seen.add(row["cell_id"])
        groups.setdefault(row["table_id"], []).append(row)
    return groups


def _crosstab_tables(groups_by_outcome: Mapping[str | None, dict[str, list[dict]]]) -> list[CrosstabTable]:
    tables = []
    for outcome, groups in groups_by_outcome.items():
        for table_id, group in groups.items():
            caption = group[0]["table"]
            if outcome is not None:
                caption = f"{outcome} / {caption}"
                table_id = json.dumps([outcome, json.loads(table_id)], ensure_ascii=False, separators=(",", ":"))
            tables.append((table_id, caption, group))
    return tables


def _chart_identity(groups: dict[str, list[dict]], metadata: Mapping) -> str | None:
    explicit = metadata.get("chart_table_id")
    if explicit is not None:
        if not isinstance(explicit, str) or explicit == OVERALL_TABLE_ID or explicit not in groups:
            raise ValueError("chart_table_id must identify a reported subgroup table.")
        return explicit
    subgroup_ids = [key for key in groups if key != OVERALL_TABLE_ID]
    age_id = table_identity(("age_group",))
    if "chart_table" not in metadata and age_id in subgroup_ids:
        return age_id
    label = metadata.get("chart_table", "Age group")
    return next((key for key in subgroup_ids if groups[key][0]["table"] == label), None) or next(
        iter(subgroup_ids), None,
    )


def crosstab_display_row(row: Mapping) -> tuple[str, ...]:
    """Return the ordered visible cells of one PDF crosstab row."""
    reason = _reason(row)
    status = STATUS[row["status"]]
    return (
        row["domain"], _format(row.get("n"), ",.0f"), _format(row.get("n_missing"), ",.0f"),
        _format(row.get("effective_n"), ",.1f"), _format(_published(row, "estimate"), ".1%"),
        _format(_points(row, "margin_of_error"), ".1f", " pp"),
        _format(_points(row, "standard_error"), ".1f", " pp"),
        _format(_published(row, "lower"), ".1%"), _format(_published(row, "upper"), ".1%"),
        f"{status}. {reason}" if reason else status,
    )


def _crosstab_intro(metadata: Mapping) -> str:
    release_note = (
        "Support counts and detailed release reasons are withheld in this profile."
        if metadata.get("release_profile") == "confidential"
        else "Suppressed or unavailable estimates show support counts and a reason."
    )
    return f"Weighted shares with {_confidence(metadata)} confidence intervals. {release_note} {DISCLOSURE_REVIEW_NOTE}"


def _display_calibration_row(row: tuple) -> tuple:
    totals = (_format(value, ".2e" if _use_scientific(value, 1) else ",.1f") for value in row[2:5])
    return (*row[:2], *totals, _format(row[5], ".1e"))


def _write_crosstabs(tables: list[CrosstabTable], metadata: Mapping, path: Path):
    width, height = landscape(letter)
    heading = _fit_paragraphs(
        (_title(metadata),), width - 84, 40, 20, 10, REPORT_TEXT, "Crosstab title", bold=True,
    )
    scope = _fit_paragraphs(
        board_scope_lines(metadata), width - 108, 62, 8, 8, REPORT_MUTED, "Crosstab population and period",
    )
    footer_top = max(35, 25 + sum(block_height for _, block_height in scope))
    pdf = SimpleDocTemplate(
        str(path), pagesize=(width, height), title=f"Survey crosstabs - {_title(metadata)}", author=PRODUCT,
        leftMargin=36, rightMargin=36, topMargin=89, bottomMargin=footer_top + 9, invariant=1,
    )

    def frame(page, document):
        page.saveState()
        _text(page, 42, height - 25, "Survey crosstabs", 9, REPORT_MUTED)
        _draw_paragraphs(page, heading, 42, height - 31)
        page.setStrokeColor(_color(REPORT_RULE))
        page.setLineWidth(0.5)
        page.line(42, footer_top, width - 42, footer_top)
        _draw_paragraphs(page, scope, 42, footer_top - 8)
        _text(page, width - 46, 21, str(document.page), 8, REPORT_TEXT, align="right")
        page.restoreState()

    flowables = [_paragraph(_crosstab_intro(metadata), 10), Spacer(1, 12)]
    for _, caption, rows in tables:
        flowables.append(_report_table(
            caption, CROSSTAB_HEADERS, [crosstab_display_row(row) for row in rows],
            (174, 40, 43, 45, 50, 57, 40, 47, 47, 165),
            numeric_columns=set(range(1, 9)),
        ))
        flowables.append(Spacer(1, 10))

    for index, (label, note) in enumerate(_method_notes(metadata)):
        section = [_paragraph(label, 10, bold=True), _paragraph(note, 9), Spacer(1, 8)]
        if index == 0:
            section[:0] = [_paragraph("Methods and sources", 17, bold=True), Spacer(1, 9)]
        flowables.append(KeepTogether(section))
    calibration = list(_calibration(metadata))
    if calibration:
        flowables.append(_report_table(
            "Calibration to population totals", CALIBRATION_HEADERS,
            [_display_calibration_row(row) for row in calibration],
            (128, 134, 115, 108, 119, 104), numeric_columns={2, 3, 4, 5},
        ))
    pdf.build(flowables, onFirstPage=frame, onLaterPages=frame)


def _text(page, x: float, y: float, text: str, size: int, color: str, *, bold: bool = False, align: str = "left"):
    page.setFont(_font_name(bold), size)
    page.setFillColor(_color(color))
    if align == "right":
        page.drawRightString(x, y, text)
    elif align == "center":
        page.drawCentredString(x, y, text)
    else:
        page.drawString(x, y, text)


def _fit_paragraphs(
    texts: tuple[str, ...], width: float, height: float, size: int, minimum_size: int,
    color: str, field: str, *, bold: bool = False,
) -> tuple[tuple[Paragraph, float], ...]:
    for half_points in range(size * 2, minimum_size * 2 - 1, -1):
        paragraphs = (_paragraph(text, half_points / 2, color, bold) for text in texts)
        measured = tuple((paragraph, paragraph.wrap(width, height)[1]) for paragraph in paragraphs)
        if sum(block_height for _, block_height in measured) <= height:
            return measured
    raise ValueError(f"{field} does not fit in the PDF. Use shorter wording.")


def _draw_paragraphs(page, fitted: tuple[tuple[Paragraph, float], ...], x: float, top: float) -> float:
    for paragraph, height in fitted:
        top -= height
        paragraph.drawOn(page, x, top)
    return top


def _fit(text: str, width: float, size: int, *, bold=False) -> str:
    text = " ".join(text.split())
    font = _font_name(bold)
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while pdfmetrics.stringWidth(text + "...", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "..."


def _overall_facts(overall: Mapping, confidence: str) -> tuple[tuple[str, str], ...]:
    published = overall["status"] == "publishable"
    return (
        ("Overall estimate", _format(_published(overall, "estimate"), ".1%") if published else "Withheld"),
        (
            f"{confidence} confidence interval",
            f"{_format(_published(overall, 'lower'), '.1%')} to {_format(_published(overall, 'upper'), '.1%')}"
            if published else "-",
        ),
        ("Valid responses", _format(overall.get("n"), ",.0f")),
    )


def _draw_overall_facts(page, overall: Mapping, confidence: str, top: float) -> float:
    page.setStrokeColor(_color(REPORT_TEXT))
    page.setLineWidth(0.5)
    page.line(48, top, 362, top)
    page.setStrokeColor(_color(REPORT_RULE))
    for label, value in _overall_facts(overall, confidence):
        _text(page, 48, top - 12, label, 10, REPORT_TEXT)
        _text(page, 362, top - 12, value, 10, REPORT_TEXT, align="right")
        top -= 18
        page.line(48, top, 362, top)
    if overall["status"] != "publishable":
        reason = _fit(_reason(overall) or STATUS[overall["status"]], 510, 9)
        top -= 15
        _text(page, 48, top, reason, 9, REPORT_TEXT)
    return top


def _axis_scale(bounds: Iterable[float]) -> tuple[float, float]:
    maximum = max(bounds, default=0.2)
    step = next(value for value in (0.01, 0.025, 0.05, 0.1, 0.2, 0.25) if maximum <= 6 * value)
    limit = min(1.0, max(4, ceil(maximum / step)) * step)
    return limit, step


def board_chart_heading(table: str) -> str:
    """Return the visible heading of the board subgroup chart."""
    return _fit(table, 480, 17, bold=True)


def board_chart_display_row(row: Mapping) -> tuple[str, ...]:
    """Return one chart row using the historical prefix-only label."""
    label = _fit(str(row["domain"]), BOARD_CHART_LABEL_WIDTH, 10)
    estimate, lower, upper = (_published(row, field) for field in ("estimate", "lower", "upper"))
    if estimate is None or lower is None or upper is None:
        return label, STATUS[row["status"]]
    return label, f"{estimate:.1%}", f"{lower:.1%} to {upper:.1%}"


def _chart_label_ends(text: str, width: float) -> str:
    """Abbreviate in the middle so trailing distinctions can remain visible."""
    text = " ".join(text.split())
    font = _font_name()
    if pdfmetrics.stringWidth(text, font, 10) <= width:
        return text
    remaining = width - pdfmetrics.stringWidth("...", font, 10)

    def take_edge(characters, budget):
        edge = []
        for char in characters:
            budget -= pdfmetrics.stringWidth(char, font, 10)
            if budget < 0:
                break
            edge.append(char)
        return "".join(edge)

    beginning = take_edge(text, remaining * 0.32).rstrip()
    ending = take_edge(reversed(text), remaining * 0.68)[::-1].lstrip()
    return f"{beginning}...{ending}"


def board_chart_display_rows(rows: list[dict]) -> list[tuple[str, ...]]:
    """Return visible chart rows with a distinct label for each category."""
    labels = [_chart_label_ends(str(row["domain"]), BOARD_CHART_LABEL_WIDTH) for row in rows]
    if len(set(labels)) != len(labels):
        # Shared labels or identical long edges retain their order from the selected table.
        labels = []
        for index, row in enumerate(rows, 1):
            prefix = f"{index}. "
            available = BOARD_CHART_LABEL_WIDTH - pdfmetrics.stringWidth(prefix, _font_name(), 10)
            labels.append(prefix + _chart_label_ends(str(row["domain"]), available))
    return [(label, *board_chart_display_row(row)[1:]) for label, row in zip(labels, rows)]


def board_chart_footnote(rows: list[dict]) -> str:
    shown = rows[:BOARD_CHART_LIMIT]
    shortened = any(
        item[0] != " ".join(str(row["domain"]).split())
        for row, item in zip(shown, board_chart_display_rows(shown))
    )
    if len(shown) < len(rows):
        note = f"First {len(shown)} of {len(rows)} rows shown."
        return f"{note} See the crosstabs for {'full labels and all groups' if shortened else 'all groups'}."
    return "See the crosstabs for full labels." if shortened else ""


def _plot_domains(page, table: str, rows: list[dict], confidence: str, top: float) -> float:
    _text(page, 48, top, board_chart_heading(table), 17, REPORT_TEXT, bold=True)
    _text(page, 48, top - 18, f"Weighted estimates with {confidence} confidence intervals", 10, REPORT_TEXT)
    plotted = rows[:BOARD_CHART_LIMIT]
    if not plotted:
        _text(page, 48, top - 49, "This run contains an overall estimate only.", 11, REPORT_TEXT)
        return top - 49

    axis_upper, step = _axis_scale(
        min(1.0, value) for row in plotted if (value := _published(row, "upper")) is not None
    )
    start_x, end_x = 205, 436
    chart_top = top - 33
    chart_bottom = max(218, chart_top - 36 * len(plotted))

    def x_position(value: float) -> float:
        return start_x + (end_x - start_x) * max(0, min(axis_upper, value)) / axis_upper

    page.setStrokeColor(_color(REPORT_RULE))
    page.setLineWidth(0.4)
    for index in range(round(axis_upper / step) + 1):
        value = index * step
        x = x_position(value)
        page.line(x, chart_bottom, x, chart_top)
        label = f"{value:.1%}" if step == 0.025 else f"{value:.0%}"
        _text(page, x, chart_bottom - 13, label, 8, REPORT_TEXT, align="center")

    spacing = (chart_top - chart_bottom) / len(plotted)
    page.setStrokeColor(_color(REPORT_MUTED))
    page.setLineWidth(0.7)
    for index, (row, display) in enumerate(zip(plotted, board_chart_display_rows(plotted))):
        y = chart_top - (index + 0.5) * spacing
        label, metric, *interval = display
        _text(page, 48, y - 3, label, 10, REPORT_TEXT)
        if not interval:
            _text(page, 564, y - 3, metric, 8, REPORT_TEXT, align="right")
            continue
        estimate = _published(row, "estimate")
        lower, upper = (_published(row, field) for field in ("lower", "upper"))
        low_x, high_x = (x_position(value) for value in (lower, upper))
        page.line(low_x, y, high_x, y)
        for x in (low_x, high_x):
            page.line(x, y - 3, x, y + 3)
        page.setFillColor(_color(REPORT_TEXT))
        page.circle(x_position(estimate), y, 2.2, fill=1, stroke=0)
        _text(page, 564, y + 1, metric, 10, REPORT_TEXT, align="right")
        _text(page, 564, y - 10, interval[0], 8, REPORT_TEXT, align="right")

    footnote = board_chart_footnote(rows)
    if footnote:
        _text(page, 48, chart_bottom - 30, footnote, 8, REPORT_TEXT)
        return chart_bottom - 30
    return chart_bottom - 13


def _subgroup_release_summary(groups: dict[str, list[dict]]) -> str:
    domains = [row for key, group in groups.items() if key != OVERALL_TABLE_ID for row in group]
    withheld = sum(row["status"] != "publishable" for row in domains)
    return f"{withheld:,} of {len(domains):,} subgroup estimates withheld"


def _board_note(metadata: Mapping) -> str:
    return str(metadata.get("board_note") or (
        "Intervals show sampling uncertainty. See the crosstabs for coverage limits and rules for withholding an estimate."
    ))


def _board_text_blocks(metadata: Mapping) -> tuple:
    sources = " / ".join(value for _, value in _sources(metadata))
    return (
        _fit_paragraphs((_title(metadata),), 516, 75, 26, 12, REPORT_TEXT, "Board title", bold=True),
        _fit_paragraphs(board_scope_lines(metadata), 516, 62, 11, 7, REPORT_TEXT, "Board population and period"),
        _fit_paragraphs((_board_note(metadata),), 516, 50, 10, 7, REPORT_TEXT, "Board note"),
        _fit_paragraphs((sources,) if sources else (), 516, 37, 8, 6, REPORT_MUTED, "Board sources"),
    )


def _write_board(groups: dict[str, list[dict]], chart_id: str | None, metadata: Mapping, text: tuple, path: Path):
    page = canvas.Canvas(str(path), pagesize=letter, invariant=1, pageCompression=1)
    page.setTitle(f"Board brief - {_title(metadata)}")
    page.setAuthor(PRODUCT)
    _text(page, 48, 752, "Board brief", 9, REPORT_MUTED)
    title, scope, note, sources = text
    top = _draw_paragraphs(page, title, 48, 733)
    top = _draw_paragraphs(page, scope, 48, top - 8) - 13

    overall = next(iter(groups.get(OVERALL_TABLE_ID, [])), None)
    if overall:
        top = _draw_overall_facts(page, overall, _confidence(metadata), top)
    else:
        _text(page, 48, top, "No overall estimate was supplied for this report.", 11, REPORT_TEXT)
    chart_rows = groups[chart_id] if chart_id is not None else []
    chart_title = chart_rows[0]["table"] if chart_rows else "Crosstabs"
    chart_bottom = _plot_domains(page, chart_title, chart_rows, _confidence(metadata), top - 32)

    release_y = chart_bottom - 34
    _text(page, 48, release_y, _subgroup_release_summary(groups), 12, REPORT_TEXT, bold=True)
    _text(page, 48, release_y - 19, "Release policy", 9, REPORT_TEXT, bold=True)
    _text(page, 132, release_y - 19, _release_policy(metadata), 9, REPORT_TEXT)
    _text(page, 313, release_y - 19, "Weighting method", 9, REPORT_TEXT, bold=True)
    _text(page, 414, release_y - 19, _weighting_method(metadata), 9, REPORT_TEXT)
    _draw_paragraphs(page, note, 48, release_y - 33)
    _text(page, 48, 63, DISCLOSURE_REVIEW_NOTE, 9, REPORT_TEXT)
    page.setStrokeColor(_color(REPORT_RULE))
    page.setLineWidth(0.5)
    page.line(48, 57, 564, 57)
    _draw_paragraphs(page, sources, 48, 45)
    page.showPage()
    page.save()


HTML_STYLES = """
:root { color: #000; background: #fff; font: 16px/1.5 system-ui, sans-serif; }
body { margin: 0; }
main { max-width: 72rem; margin: 0 auto; padding: clamp(1rem, 4vw, 2.5rem); overflow-wrap: anywhere; }
header { border-bottom: 1px solid #000; padding-bottom: 0.75rem; }
header p { margin: 0.3rem 0; }
h1, h2 { line-height: 1.2; }
h1 { margin: 0 0 0.5rem; font-size: 2rem; }
h2 { margin: 0 0 0.75rem; font-size: 1.25rem; }
section { margin: 1.5rem 0; }
a { color: inherit; }
dl { margin: 0.75rem 0; border-top: 1px solid #000; }
dl div {
    display: grid;
    grid-template-columns: minmax(0, min(42%, 14rem)) minmax(0, 1fr);
    gap: 0.75rem;
    padding: 0.35rem 0;
    border-bottom: 1px solid #ddd;
}
dt { font-weight: 600; }
dd { margin: 0; }
caption, th, td { padding: 0.4rem 0.65rem; text-align: left; }
caption { padding-left: 0; font-weight: 700; font-size: 1.1rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
thead { border-top: 1px solid #000; border-bottom: 1px solid #000; }
thead th { white-space: nowrap; }
tbody tr { border-bottom: 1px solid #ddd; }
th, td { vertical-align: top; }
tbody th { min-width: 7rem; }
tbody td:last-child { min-width: 9rem; }
table[data-table-id] tbody td:not(:last-child),
table:not([data-table-id]) tbody td:nth-child(n+3) { white-space: nowrap; }
table:not([data-table-id]) tbody td:nth-child(2) { min-width: 6ch; }
.table-scroll { overflow-x: auto; margin-bottom: 1.25rem; }
.table-scroll:focus-visible { outline: 2px solid #000; outline-offset: 2px; }
"""


def _html_facts(pairs: Iterable[tuple[str, str]]) -> str:
    return "<dl>" + "".join(
        f"<div><dt>{escape_html(label)}</dt><dd>{escape_html(value)}</dd></div>"
        for label, value in pairs
    ) + "</dl>"


def _html_table(
    caption: str, headers: tuple[str, ...], rows: Iterable[tuple], *, table_id: str | None = None,
) -> str:
    heading = "".join(f'<th scope="col">{escape_html(label)}</th>' for label in headers)
    body = []
    for label, *values in rows:
        cells = "".join(f"<td>{escape_html(str(value))}</td>" for value in values)
        body.append(f'<tr><th scope="row">{escape_html(str(label))}</th>{cells}</tr>')
    identity = f' data-table-id="{escape_html(table_id)}"' if table_id is not None else ""
    return (
        f'<div class="table-scroll" role="region" aria-label="{escape_html(caption)}" tabindex="0">'
        f'<table{identity}><caption>{escape_html(caption)}</caption>'
        f"<thead><tr>{heading}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def _write_html(path: Path, kind: str, metadata: Mapping, sections: Iterable[str]) -> None:
    title = escape_html(_title(metadata))
    scope = "".join(f"<p>{escape_html(line)}</p>" for line in board_scope_lines(metadata))
    path.write_text(
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{kind} - {title}</title><style>{HTML_STYLES}</style></head>"
        f"<body><main><header><h1>{title}</h1><p>{kind}</p>{scope}</header>"
        f"{''.join(sections)}</main></body></html>\n",
        encoding="utf-8",
    )


def _write_board_html(
    groups: dict[str, list[dict]], chart_id: str | None, metadata: Mapping, path: Path,
) -> None:
    overall = next(iter(groups.get(OVERALL_TABLE_ID, [])), None)
    sections = []
    if overall:
        sections.append("<section><h2>Overall</h2>" + _html_facts(_overall_facts(overall, _confidence(metadata))))
        if overall["status"] != "publishable" and _reason(overall):
            sections.append(f"<p>{escape_html(_reason(overall))}</p>")
        sections.append("</section>")
    if chart_id is not None:
        rows = groups[chart_id]
        chart_rows = [
            (
                row["domain"], _format(_published(row, "estimate"), ".1%"),
                _format(_published(row, "lower"), ".1%"), _format(_published(row, "upper"), ".1%"),
                STATUS[row["status"]],
            )
            for row in rows[:BOARD_CHART_LIMIT]
        ]
        sections.append("<section><h2>Subgroup estimates</h2>")
        sections.append(_html_table(
            rows[0]["table"], ("Domain", "Estimate", "CI lower", "CI upper", "Status"), chart_rows,
            table_id=chart_id,
        ))
        if len(rows) > BOARD_CHART_LIMIT:
            sections.append(f"<p>First {BOARD_CHART_LIMIT} of {len(rows)} rows shown.</p>")
        sections.append("</section>")
    sections.append(f"<section><h2>Release notes</h2><p>{_subgroup_release_summary(groups)}</p>")
    sections.append(_html_facts((
        ("Release policy", _release_policy(metadata)), ("Weighting method", _weighting_method(metadata)),
        *_sources(metadata),
    )))
    sections.append(
        f'<p>{escape_html(_board_note(metadata))}</p><p>{escape_html(DISCLOSURE_REVIEW_NOTE)}</p>'
        '<p><a href="crosstabs.html">Detailed crosstabs and methods</a></p>'
        "</section>"
    )
    _write_html(path, "Board brief", metadata, sections)


def _write_crosstabs_html(tables: list[CrosstabTable], metadata: Mapping, path: Path) -> None:
    sections = [
        '<p><a href="board-summary.html">Board brief</a></p>',
        f"<section><h2>Crosstabs</h2><p>{escape_html(_crosstab_intro(metadata))}</p>",
    ]
    sections.extend(
        _html_table(caption, CROSSTAB_HEADERS, map(crosstab_display_row, rows), table_id=table_id)
        for table_id, caption, rows in tables
    )
    sections.append("</section><section><h2>Methods and sources</h2>")
    sections.append(_html_facts(_method_notes(metadata)))
    calibration = list(_calibration(metadata))
    if calibration:
        sections.append(_html_table(
            "Calibration to population totals", CALIBRATION_HEADERS, map(_display_calibration_row, calibration),
        ))
    sections.append("</section>")
    _write_html(path, "Survey crosstabs", metadata, sections)
