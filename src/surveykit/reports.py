"""Write publication tables and a board brief from validated survey estimates."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, is_dataclass
from functools import cache
from math import ceil, isfinite
from numbers import Real
from pathlib import Path
from textwrap import shorten
from xml.etree.ElementTree import fromstring, tostring
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table as ExcelTable
from openpyxl.worksheet.table import TableStyleInfo
from openpyxl.writer.theme import theme_xml
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from .statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, cell_identity, table_identity


NAVY = "142B40"
INK = "23384B"
SLATE = "4A5D6B"
TEAL = "116D6C"
MINT = "E7F3F0"
PAPER = "F3F6F8"
LINE = "D7E1E8"
OCHRE = "75490E"
AMBER = "FCF0DB"

PRODUCT = "Civic Survey Reports"
BOARD_CHART_LIMIT = 8
BOARD_CHART_LABEL_WIDTH = 132
REPORT_FONTS = ("DejaVuLGCSans", "DejaVuLGCSans-Bold")
WEIGHTING_LABEL = {"raking": "Raking", "supplied": "Supplied final weights"}
RELEASE_LABEL = {"precision": "Precision screening", "complementary": "Complementary suppression"}
STATUS = {"publishable": "Published", "unreliable": "Suppressed", "unavailable": "Unavailable"}
XLSX_HEADERS = (
    "Table", "Domain", "Estimate", "CI lower", "CI upper", "Margin of error (pp)", "SE (pp)",
    "Valid n", "Missing n", "Effective n", "Weighted base", "Design df", "Status", "Reason",
    "Table ID", "Cell ID",
)
XLSX_WIDTHS = (24, 38, 13, 13, 13, 22, 11, 12, 12, 13, 17, 12, 16, 57)


def write_reports(rows, metadata: Mapping, output_dir: str | Path) -> dict[str, Path]:
    """Render PDF and XLSX reports, withholding figures for non-publishable estimates.

    ``rows`` accepts estimate dataclasses, mappings, or a pandas DataFrame.
    Estimates and interval endpoints are proportions. Calibration rows can be
    included in ``metadata`` with keys ``factor``, ``level``, ``target``, ``before``,
    ``calibrated`` (or ``after``), and ``relative_error`` (a proportion).
    Previously serialized rows without IDs are accepted using their display labels.
    """
    if hasattr(rows, "to_dict"):
        rows = rows.to_dict("records")
    data = [asdict(row) if is_dataclass(row) else dict(row) for row in rows]
    if not data:
        raise ValueError("At least one estimate row is required to write reports.")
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

    groups = _groups(data)
    chart_id = _chart_identity(groups, metadata)
    _validate_glyphs(data, metadata)
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "crosstabs_pdf": directory / "crosstabs.pdf",
        "crosstabs_xlsx": directory / "crosstabs.xlsx",
        "board_summary_pdf": directory / "board-summary.pdf",
    }
    _write_crosstabs(groups, metadata, paths["crosstabs_pdf"])
    _write_workbook(data, metadata, paths["crosstabs_xlsx"])
    _write_board(groups, chart_id, metadata, paths["board_summary_pdf"])
    return paths


def _title(metadata: Mapping) -> str:
    return str(metadata.get("title") or "Survey outcome")


def _scope(metadata: Mapping) -> str:
    return " / ".join(str(metadata[key]) for key in ("population", "period") if metadata.get(key))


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
    strings = [
        _title(metadata),
        _scope(metadata),
        str(metadata.get("board_note") or ""),
        *(text for _, text in _method_notes(metadata)),
        *(str(label) for row in rows for label in (row["table"], row["domain"], _reason(row))),
        *(str(label) for row in _calibration(metadata) for label in row[:2]),
    ]
    missing = sorted({ord(char) for text in strings for char in text if char not in "\r\n\t"} - supported)
    if missing:
        codes = ", ".join(f"U+{point:04X}" for point in missing[:8])
        raise ValueError(
            f"Report text contains unsupported PDF glyphs ({codes}). "
            "Use labels covered by the bundled DejaVu LGC Sans font."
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
    notes = [
        ("Weighting method", weighting),
        (
            "Uncertainty",
            f"Standard errors use Taylor linearization with {design}. "
            f"Margins of error use a t critical value at {_confidence(metadata)} confidence and are in percentage points. "
            "Interval bounds are clipped to 0% and 100%. The intervals are pointwise.",
        ),
        ("Release policy", _release_policy(metadata)),
        (
            "Support and release",
            "Valid and missing n are unweighted counts. Effective n is Kish's weight-based diagnostic. "
            "The weighted base sums the weights of valid responses. Design df measures cluster support. "
            "Suppressed and unavailable cells show the reason and omit the rate and its uncertainty.",
        ),
    ]
    notes.extend(_sources(metadata))
    for note in metadata.get("analysis_notes", ()):
        notes.append(("Analysis note", str(note)))
    return notes


def _calibration(metadata: Mapping) -> Iterable[tuple]:
    for row in metadata.get("calibration", ()):
        yield (
            str(row["factor"]).replace("_", " ").capitalize(),
            str(row["level"]),
            _number(row.get("before")),
            _number(row.get("target")),
            _number(row.get("calibrated", row.get("after"))),
            _number(row.get("relative_error")),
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
    for row_number, values in enumerate(data, start_row):
        for column, value in enumerate(values, 1):
            cell = _store_cell(sheet, row_number, column, value)
            cell.font = Font(name="Calibri", size=11, color=INK)
            cell.fill = _fill("FFFFFF" if row_number % 2 else PAPER)
            cell.alignment = Alignment(vertical="center", wrap_text=column in wrap)
            if column in formats:
                cell.number_format = formats[column]
        sheet.row_dimensions[row_number].height = 19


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
    _sheet_heading(tab, _title(metadata), subtitle, XLSX_WIDTHS)
    _sheet_header(tab, XLSX_HEADERS)
    _sheet_rows(
        tab,
        (
            (
                row["table"], row["domain"], _published(row, "estimate"), _published(row, "lower"),
                _published(row, "upper"), _points(row, "margin_of_error"), _points(row, "standard_error"),
                _number(row.get("n")), _number(row.get("n_missing")), _number(row.get("effective_n")),
                _number(row.get("weighted_base")), _number(row.get("degrees_of_freedom")),
                STATUS[row["status"]], _reason(row), row["table_id"], row["cell_id"],
            )
            for row in rows
        ),
        {3: "0.0%", 4: "0.0%", 5: "0.0%", 6: '0.0" pp"', 7: '0.0" pp"', 8: "#,##0",
         9: "#,##0", 10: "#,##0.0", 11: "#,##0", 12: "#,##0"},
        {1, 2, 14},
    )
    for row_number, row in enumerate(rows, 5):
        tab.cell(row_number, 13).alignment = Alignment(horizontal="center", vertical="center")
        if row["status"] != "publishable":
            for column in (13, 14):
                cell = tab.cell(row_number, column)
                cell.fill = _fill(AMBER)
                cell.font = Font(name="Calibri", size=11, color=OCHRE, bold=column == 13)
        text_width = max(len(str(row["domain"])) / 35, len(_reason(row)) / 53)
        tab.row_dimensions[row_number].height = min(400, max(19, 15 * ceil(text_width) + 4))
    table = ExcelTable(displayName="CrosstabEstimates", ref=f"A4:P{tab.max_row}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=False)
    tab.add_table(table)
    tab.column_dimensions["O"].hidden = True
    tab.column_dimensions["P"].hidden = True
    tab.freeze_panes = "C5"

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
    notes = _method_notes(metadata)
    _sheet_rows(tab, notes, {}, {1, 2})
    for row_number, (_, note) in enumerate(notes, 5):
        tab.row_dimensions[row_number].height = min(400, max(24, 16 * ceil(len(note) / 92) + 5))
    workbook.save(path)


def _color(hex_color: str):
    return HexColor(f"#{hex_color}")


def _paragraph(text, size: int = 10, color: str = INK, bold: bool = False, **layout) -> Paragraph:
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
    *, numeric_columns: set[int], flags: bool = False,
) -> LongTable:
    title = [_paragraph(section, 14, NAVY, bold=True)] + [""] * (len(headings) - 1)
    header = [
        _paragraph(text, 8, "FFFFFF", bold=True, alignment=TA_RIGHT if column in numeric_columns else TA_LEFT)
        for column, text in enumerate(headings)
    ]
    body = [
        [
            _paragraph(
                value, 8, OCHRE if flags and column == len(row) - 1 and value != STATUS["publishable"] else INK,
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
        ("BACKGROUND", (0, 1), (-1, 1), _color(TEAL)),
        ("ROWBACKGROUNDS", (0, 2), (-1, -1), [white, _color(PAPER)]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, -1), (-1, -1), 0.5, _color(LINE)),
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


def _write_crosstabs(groups: dict[str, list[dict]], metadata: Mapping, path: Path):
    width, height = landscape(letter)
    confidence = _confidence(metadata)
    pdf = SimpleDocTemplate(
        str(path), pagesize=(width, height), title=f"Survey crosstabs - {_title(metadata)}", author=PRODUCT,
        leftMargin=36, rightMargin=36, topMargin=89, bottomMargin=44, invariant=1,
    )

    def frame(page, document):
        page.saveState()
        page.setFillColor(_color(NAVY))
        page.rect(0, height - 73, width, 73, fill=1, stroke=0)
        _text(page, 42, height - 25, "SURVEY CROSSTABS", 9, "C0DDDC", bold=True)
        _draw_para(page, _title(metadata), 42, height - 31, width - 84, 16, "FFFFFF", bold=True, max_height=40)
        page.setStrokeColor(_color(LINE))
        page.line(42, 35, width - 42, 35)
        _text(page, 42, 21, shorten(_scope(metadata), 105), 8, SLATE)
        _text(page, width - 46, 21, str(document.page), 8, SLATE, align="right")
        page.restoreState()

    flowables = [
        _paragraph(
            f"Weighted shares with {confidence} confidence intervals. "
            "Suppressed or unavailable estimates show support counts and a reason.",
            10, SLATE,
        ),
        Spacer(1, 12),
    ]
    headings = (
        "Domain", "Valid n", "Missing n", "Kish n", "Estimate", "Margin of error", "SE", "CI lower", "CI upper",
        "Status and reason",
    )
    for group in groups.values():
        flowables.append(_report_table(
            group[0]["table"], headings, [crosstab_display_row(row) for row in group],
            (174, 40, 43, 45, 50, 57, 40, 47, 47, 165),
            numeric_columns=set(range(1, 9)), flags=True,
        ))
        flowables.append(Spacer(1, 10))

    for index, (label, note) in enumerate(_method_notes(metadata)):
        section = [_paragraph(label, 10, TEAL, bold=True), _paragraph(note, 9, INK), Spacer(1, 8)]
        if index == 0:
            section[:0] = [_paragraph("Methods and sources", 17, NAVY, bold=True), Spacer(1, 9)]
        flowables.append(KeepTogether(section))
    calibration = list(_calibration(metadata))
    if calibration:
        flowables.append(_report_table(
            "Calibration to population totals",
            ("Factor", "Level", "Before calibration", "Target", "After calibration", "Relative error"),
            [(*row[:2], *(_format(value, ",.1f") for value in row[2:5]), _format(row[5], ".1e")) for row in calibration],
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


def _draw_para(
    page, text: str, x: float, top: float, width: float, size: int, color: str = INK,
    *, bold: bool = False, max_height: float,
):
    available = text
    while True:
        content = _paragraph(available, size, color, bold)
        _, height = content.wrap(width, max_height)
        if height <= max_height:
            break
        available = available.removesuffix("...")[:-8].rstrip() + "..."
    content.drawOn(page, x, top - height)


def _fit(text: str, width: float, size: int, *, bold=False) -> str:
    text = " ".join(text.split())
    font = _font_name(bold)
    if pdfmetrics.stringWidth(text, font, size) <= width:
        return text
    while pdfmetrics.stringWidth(text + "...", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "..."


def _headline(page, overall: Mapping, confidence: str):
    published = overall["status"] == "publishable"
    interval = (
        f"{_format(_published(overall, 'lower'), '.1%')} to {_format(_published(overall, 'upper'), '.1%')}"
        if published else "-"
    )
    widgets = (
        (48, 163, "Overall estimate", _format(_published(overall, "estimate"), ".1%") if published else "Withheld", 28, MINT),
        (223, 170, f"{confidence} confidence interval", interval, 16, PAPER),
        (405, 159, "Valid responses", _format(overall.get("n"), ",.0f"), 24, PAPER),
    )
    for x, width, title, value, size, fill in widgets:
        page.setFillColor(_color(fill))
        page.roundRect(x, 520, width, 67, 7, fill=1, stroke=0)
        _text(page, x + 13, 565, title, 10, SLATE, bold=True)
        _text(page, x + 13, 541, value, size, NAVY, bold=True)
    if not published:
        reason = _fit(_reason(overall) or STATUS[overall["status"]], 510, 9)
        _text(page, 48, 504, reason, 9, OCHRE)


def _axis_scale(bounds: Iterable[float]) -> tuple[float, float]:
    maximum = max(bounds, default=0.2)
    step = next(value for value in (0.01, 0.025, 0.05, 0.1, 0.2, 0.25) if maximum <= 6 * value)
    limit = min(1.0, max(4, ceil(maximum / step)) * step)
    return limit, step


def board_chart_heading(table: str) -> str:
    """Return the visible heading of the board subgroup chart."""
    return _fit(table, 480, 17, bold=True)


def board_chart_display_row(row: Mapping) -> tuple[str, ...]:
    """Return the visible chart row text in reading order."""
    label = _fit(str(row["domain"]), BOARD_CHART_LABEL_WIDTH, 10)
    estimate, lower, upper = (_published(row, field) for field in ("estimate", "lower", "upper"))
    if estimate is None or lower is None or upper is None:
        return label, STATUS[row["status"]]
    return label, f"{estimate:.1%}", f"{lower:.1%} to {upper:.1%}"


def _plot_domains(page, table: str, rows: list[dict], confidence: str):
    page.setFillColor(white)
    page.setStrokeColor(_color(LINE))
    page.roundRect(48, 174, 516, 303, 9, fill=1, stroke=1)
    _text(page, 66, 448, board_chart_heading(table), 17, NAVY, bold=True)
    _text(page, 66, 429, f"Weighted estimates with {confidence} confidence intervals", 10, SLATE)
    plotted = rows[:BOARD_CHART_LIMIT]
    axis_upper, step = _axis_scale(
        min(1.0, value) for row in plotted if (value := _published(row, "upper")) is not None
    )
    start_x = 212
    end_x = 427
    chart_bottom = 218
    chart_top = 412

    def x_position(value: float) -> float:
        return start_x + (end_x - start_x) * max(0, min(axis_upper, value)) / axis_upper

    if not plotted:
        _text(page, 306, 320, "This run contains an overall estimate only.", 11, SLATE, align="center")
        return

    for index in range(round(axis_upper / step) + 1):
        value = index * step
        x = x_position(value)
        page.setStrokeColor(_color(LINE))
        page.setLineWidth(0.55)
        page.line(x, chart_bottom, x, chart_top)
        label = f"{value:.1%}" if step == 0.025 else f"{value:.0%}"
        _text(page, x, 204, label, 8, SLATE, align="center")

    spacing = min(44, (chart_top - chart_bottom) / len(plotted))
    top = (chart_top + chart_bottom + spacing * len(plotted)) / 2
    for index, row in enumerate(plotted):
        y = top - (index + 0.5) * spacing
        label, metric, *interval = board_chart_display_row(row)
        _text(page, 66, y - 3, label, 10, INK)
        if not interval:
            _text(page, 545, y - 3, metric, 8, OCHRE, bold=True, align="right")
            continue
        estimate = _published(row, "estimate")
        lower, upper = (_published(row, field) for field in ("lower", "upper"))
        low_x, high_x = (x_position(value) for value in (lower, upper))
        page.setLineWidth(1.4)
        page.setStrokeColor(_color(TEAL))
        page.line(low_x, y, high_x, y)
        for x in (low_x, high_x):
            page.line(x, y - 3, x, y + 3)
        page.setFillColor(_color(TEAL))
        page.circle(x_position(estimate), y, 3.6, fill=1, stroke=0)
        _text(page, 545, y + 1, metric, 10, TEAL, bold=True, align="right")
        _text(page, 545, y - 10, interval[0], 8, SLATE, align="right")

    if len(rows) > len(plotted):
        _text(page, 66, 187, f"First {len(plotted)} of {len(rows)} rows shown. See the crosstabs for all groups.", 8, SLATE)


def _write_board(groups: dict[str, list[dict]], chart_id: str | None, metadata: Mapping, path: Path):
    width, height = letter
    page = canvas.Canvas(str(path), pagesize=letter, invariant=1, pageCompression=1)
    page.setTitle(f"Board brief - {_title(metadata)}")
    page.setAuthor(PRODUCT)
    page.setFillColor(_color(NAVY))
    page.rect(0, 613, width, height - 613, fill=1, stroke=0)
    page.setFillColor(_color(TEAL))
    page.rect(0, 787, width, 5, fill=1, stroke=0)
    _text(page, 48, 754, "BOARD BRIEF", 10, "B6D9D4", bold=True)
    _draw_para(page, _title(metadata), 48, 733, 516, 30, "FFFFFF", bold=True, max_height=95)
    _text(page, 48, 631, _fit(_scope(metadata), 516, 11), 11, "B6D9D4")

    overall = next(iter(groups.get(OVERALL_TABLE_ID, [])), None)
    if overall:
        _headline(page, overall, _confidence(metadata))
    else:
        _text(page, 48, 554, "No overall estimate was supplied for this report.", 12, SLATE)
    chart_rows = groups[chart_id] if chart_id is not None else []
    chart_title = chart_rows[0]["table"] if chart_rows else "Crosstabs"
    _plot_domains(page, chart_title, chart_rows, _confidence(metadata))

    domain_rows = [row for key, group in groups.items() if key != OVERALL_TABLE_ID for row in group]
    withheld = sum(row["status"] != "publishable" for row in domain_rows)
    _text(page, 48, 146, f"{withheld:,} of {len(domain_rows):,} subgroup estimates withheld", 12, NAVY, bold=True)
    _text(page, 48, 127, "Release policy", 9, SLATE, bold=True)
    _text(page, 132, 127, _release_policy(metadata), 9, INK)
    _text(page, 313, 127, "Weighting method", 9, SLATE, bold=True)
    _text(page, 414, 127, _weighting_method(metadata), 9, INK)
    note = metadata.get("board_note") or (
        "Intervals show sampling uncertainty. See the crosstabs for coverage limits and rules for withholding an estimate."
    )
    _draw_para(page, str(note), 48, 113, 516, 10, SLATE, max_height=50)
    page.setStrokeColor(_color(LINE))
    page.line(48, 57, 564, 57)
    sources = " / ".join(value for _, value in _sources(metadata))
    if sources:
        _draw_para(page, sources, 48, 45, 516, 8, SLATE, max_height=37)
    page.showPage()
    page.save()
