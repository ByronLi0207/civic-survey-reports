"""Compare published estimates from two survey waves."""

import csv
import json
import math
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .cli import XLSX_INVALID_TEXT, _column_indices, _xlsx_text_error, read_csv, spreadsheet_text
from .reports import MonthlySummary, RELEASE_LABEL, STATUS, WEIGHTING_LABEL, write_comparison_workbook
from .statistics import OVERALL_CELL_ID, OVERALL_TABLE_ID, ReliabilityRules, cell_identity, table_identity


HEADERS = (
    "Outcome", "Table", "Group",
    "Earlier estimate (%)", "Earlier interval low (%)", "Earlier interval high (%)", "Earlier screening",
    "Later estimate (%)", "Later interval low (%)", "Later interval high (%)", "Later screening",
    "Change (percentage points)", "Cell ID",
)
CSV_HEADERS = (
    *HEADERS[:3], "Earlier period", *HEADERS[3:7], "Later period", *HEADERS[7:],
    "Earlier confidence level (%)", "Later confidence level (%)", "Earlier weighting", "Later weighting",
    "Earlier screening settings", "Later screening settings",
)
ESTIMATE_COLUMNS = ("estimate", "lower", "upper")
NOT_IN_WAVE = (None, None, None, "Not in this wave")


@dataclass(frozen=True)
class Cell:
    table: str
    group: str
    estimate: float | None
    lower: float | None
    upper: float | None
    status: str
    n: int | None

    def display(self) -> tuple:
        points = tuple(value * 100 if value is not None else None for value in (self.estimate, self.lower, self.upper))
        return (*points, STATUS[self.status])


@dataclass(frozen=True)
class Wave:
    period: str
    confidence: float
    weighting: str
    screening: str
    outcomes: tuple[str, ...]
    cells: dict[tuple[str, str], Cell]
    source: str
    population: str


def _cell_id(value: str, table: str, tables: set[str], location: str) -> tuple[str, list[str]]:
    try:
        factors, levels = json.loads(value)
        if (
            not isinstance(factors, list) or not isinstance(levels, list)
            or len(factors) != len(levels)
            or any(not isinstance(item, str) for item in factors + levels)
            or table not in tables or table != table_identity(factors)
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(f"{location}, column 'cell_id': invalid cell or table ID. Export the wave again.") from None
    return cell_identity(factors, levels), levels


def _published_values(row: dict[str, str], location: str) -> tuple:
    published = row["status"] == "publishable"
    values = []
    for column in ESTIMATE_COLUMNS:
        text = row[column].strip()
        if not published:
            if text:
                raise ValueError(f"{location}, column {column!r}: screened values must be blank. Export the wave again.")
            values.append(None)
            continue
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not 0 <= value <= 1:
            raise ValueError(
                f"{location}, column {column!r}: enter a proportion from 0 to 1 with a decimal point, "
                "or export the wave again."
            )
        values.append(value)
    if published and not values[1] <= values[0] <= values[2]:
        raise ValueError(f"{location}, columns 'lower' and 'upper': the interval must contain the estimate.")
    return tuple(values)


def _validate_excel_text(text: str, location: str) -> None:
    if invalid := XLSX_INVALID_TEXT.search(text):
        raise _xlsx_text_error(location, invalid[0])
    if len(text) > 32767:
        raise ValueError(f"{location}: Excel limits cell text to 32,767 characters. Use CSV or shorten the label.")


def _valid_count(text: str, location: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    try:
        if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", text):
            count = int(text.replace(",", ""))
            if count > 0:
                return count
    except ValueError:
        pass
    raise ValueError(f"{location}, column 'n': enter a positive whole number or export the wave again.")


def _read_cells(
    path: Path, outcomes: tuple[str, ...], *, multi: bool, tables: set[str], xlsx: bool, include_counts: bool,
) -> dict:
    filename = str(path)
    try:
        content = path.read_bytes()
    except FileNotFoundError as error:
        raise ValueError(f"{path}: missing estimate file. Export the wave with --formats csv.") from error
    header_line, header, rows = read_csv(content, filename, fold_columns=True)
    required = ["table", "domain", "table_id", "cell_id", "status", *ESTIMATE_COLUMNS]
    if multi:
        required.append("outcome")
    columns = _column_indices(header, {name: name for name in required}, f"{filename} line {header_line}")
    n_index = header.index("n") if include_counts and "n" in header else None
    outcome_names = {spreadsheet_text(outcome): outcome for outcome in outcomes}
    cells = {}
    for line, record in rows:
        if not any(value.strip() for value in record):
            continue
        location = f"{filename} line {line}"
        row = {name: record[index] for name, index in columns.items()}
        outcome = outcome_names.get(row["outcome"]) if multi else outcomes[0]
        if outcome is None:
            raise ValueError(f"{location}, column 'outcome': use an outcome named in manifest.json.")
        cell_id, levels = _cell_id(row["cell_id"], row["table_id"].strip(), tables, location)
        key = (outcome, cell_id)
        if key in cells:
            raise ValueError(f"{location}, column 'cell_id': duplicate cell for this outcome. Export the wave again.")
        status = row["status"].strip().casefold()
        if status not in STATUS:
            raise ValueError(f"{location}, column 'status': unknown screening status. Export the wave again.")
        row["status"] = status
        group = levels[0] if len(levels) == 1 else row["domain"]
        if xlsx:
            _validate_excel_text(row["table"], f"{location}, column 'table'")
            _validate_excel_text(cell_id, f"{location}, column 'cell_id'")
            field = "cell_id" if len(levels) == 1 else "domain"
            _validate_excel_text(group, f"{location}, column {field!r}")
        n = _valid_count(record[n_index], location) if n_index is not None and status == "publishable" else None
        cells[key] = Cell(row["table"], group, *_published_values(row, location), status, n)
    return cells


def _read_wave(bundle: Path, *, xlsx: bool, monthly_summary: bool) -> Wave:
    path = bundle / "manifest.json"
    try:
        manifest = json.loads(path.read_bytes())
    except FileNotFoundError as error:
        raise ValueError(f"{path}: missing manifest. Use a report directory from run or run-wave.") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{path} line {error.lineno}, column {error.colno}: invalid JSON. Export the wave again.") from error
    except UnicodeDecodeError as error:
        raise ValueError(f"{path}: invalid text encoding. Export the wave again.") from error
    try:
        if manifest["format_version"] not in (4, 5):
            raise ValueError("use a format 4 or 5 bundle")
        report, analysis = manifest["report"], manifest["analysis"]
        period = report["period"]
        multi = manifest["format_version"] == 5
        outcomes = tuple(analysis["outcomes"]) if multi else (report["title"],)
        if (
            not isinstance(period, str) or not period.strip()
            or (multi and not isinstance(analysis["outcomes"], list))
            or not outcomes or any(not isinstance(name, str) or not name.strip() for name in outcomes)
            or len({spreadsheet_text(name) for name in outcomes}) != len(outcomes)
        ):
            raise ValueError("check the reporting period and outcome labels")
        tables = {OVERALL_TABLE_ID, *(table_identity(group) for group in analysis["domains"])}
        confidence = analysis["confidence_level"]
        if type(confidence) not in (int, float) or not 0 < confidence < 1:
            raise ValueError("check the confidence level")
        weighting = WEIGHTING_LABEL[analysis["weighting"]]
        rules = ReliabilityRules(**manifest["release_rules"])
        policy = RELEASE_LABEL[analysis["disclosure"]]
        profile = analysis["release_profile"]
        lonely = manifest["design"]["lonely_psu"]
        screening = (
            f"{policy} ({profile} profile). Minimum {rules.min_n} responses, "
            f"{rules.min_effective_n:g} effective responses and {rules.min_degrees_of_freedom} "
            f"design degrees of freedom. Maximum untrimmed interval width {100 * rules.max_ci_width:g} "
            f"percentage points. Singleton PSU policy {lonely}."
        )
        counts = manifest["cell_counts"]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"{path}: invalid wave settings ({error}). Export the wave again.") from error

    if xlsx:
        _validate_excel_text(period, f"{path}, field 'report.period'")
        _validate_excel_text(screening, f"{path}, screening settings")
        field = "analysis.outcomes" if multi else "report.title"
        for outcome in outcomes:
            _validate_excel_text(outcome, f"{path}, field {field!r}")
    estimates = bundle / "estimates.csv"
    cells = _read_cells(
        estimates, outcomes, multi=multi, tables=tables, xlsx=xlsx,
        include_counts=monthly_summary and profile == "standard",
    )
    if Counter(cell.status for cell in cells.values()) != counts or any(
        (outcome, OVERALL_CELL_ID) not in cells for outcome in outcomes
    ):
        raise ValueError(f"{estimates}: cells do not match {path}. Use both files from the same wave export.")
    source = population = ""
    if monthly_summary:
        software = manifest.get("software")
        version = software.get("version") if isinstance(software, dict) else None
        version_label = f"version {version}" if isinstance(version, str) and version else "version unknown"
        source = f"{bundle.name or '.'} ({version_label})"
        _validate_excel_text(source, f"{path}, source name and version")
        label = report.get("population")
        if isinstance(label, str):
            population = label.strip()
            _validate_excel_text(population, f"{path}, field 'report.population'")
    return Wave(period, confidence * 100, weighting, screening, outcomes, cells, source, population)


def _summary_value(cell: Cell | None) -> str:
    if cell is None:
        return NOT_IN_WAVE[-1]
    if cell.estimate is None:
        return STATUS[cell.status]
    estimate, lower, upper, _ = cell.display()
    count = f"; n={cell.n:,}" if cell.n is not None else ""
    return f"{estimate:.1f} ({lower:.1f} to {upper:.1f}){count}"


def _write_comparison_csv(path: Path, rows: list[tuple], first: Wave, second: Wave) -> None:
    settings = (first.confidence, second.confidence, first.weighting, second.weighting, first.screening, second.screening)
    # Insert the period labels and settings in the existing CSV column order.
    csv_rows = [
        (*row[:3], first.period, *row[3:7], second.period, *row[7:], *settings)
        for row in rows
    ]
    columns = [
        column for column, values in enumerate(zip(*csv_rows, strict=True))
        if any(value is not None and value != "" for value in values)
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(CSV_HEADERS[column] for column in columns)
        for row in csv_rows:
            values = (row[column] for column in columns)
            writer.writerow(spreadsheet_text(value) if isinstance(value, str) else value for value in values)


def compare_waves(earlier: Path, later: Path, output: Path, *, monthly_summary: bool = False) -> tuple[int, int, int]:
    suffix = output.suffix.casefold()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError(f"{output}: choose a file ending in .csv or .xlsx.")
    xlsx = suffix == ".xlsx"
    if monthly_summary and not xlsx:
        raise ValueError(f"{output}: --monthly-summary requires an .xlsx output.")
    if os.path.lexists(output):
        raise ValueError(f"{output}: output file already exists. Choose a new file.")
    first = _read_wave(earlier, xlsx=xlsx, monthly_summary=monthly_summary)
    second = _read_wave(later, xlsx=xlsx, monthly_summary=monthly_summary)
    order = {outcome: index for index, outcome in enumerate(dict.fromkeys((*first.outcomes, *second.outcomes)))}
    cells = second.cells | first.cells
    keys = sorted(cells, key=lambda key: (
        order[key[0]], key[1] != OVERALL_CELL_ID, cells[key].table, cells[key].group,
    ))
    rows = []
    summary_rows = []
    show_table = monthly_summary and len({cell.table for key, cell in cells.items() if key[1] != OVERALL_CELL_ID}) > 1
    paired = 0
    for key in keys:
        outcome, cell_id = key
        cell = cells[key]
        one = first.cells.get(key)
        two = second.cells.get(key)
        change = None
        if one is not None and two is not None and one.estimate is not None and two.estimate is not None:
            change = (two.estimate - one.estimate) * 100
            paired += 1
        rows.append((
            outcome, cell.table, cell.group,
            *(one.display() if one is not None else NOT_IN_WAVE),
            *(two.display() if two is not None else NOT_IN_WAVE),
            change, cell_id,
        ))
        if monthly_summary:
            group = cell.group
            if cell_id != OVERALL_CELL_ID and (show_table or group == cells[outcome, OVERALL_CELL_ID].group):
                group = f"{cell.table}\n{group}"
                _validate_excel_text(group, f"{output}, monthly summary group")
            summary_rows.append((outcome, group, _summary_value(one), _summary_value(two), change))

    summary = None
    sources = ""
    if monthly_summary:
        first_header, second_header = f"Earlier wave\n{first.period}", f"Later wave\n{second.period}"
        _validate_excel_text(first_header, f"{earlier / 'manifest.json'}, field 'report.period'")
        _validate_excel_text(second_header, f"{later / 'manifest.json'}, field 'report.period'")
        confidence = f"{first.confidence:g}% confidence intervals"
        if first.confidence != second.confidence:
            confidence = f"confidence intervals ({first.confidence:g}% earlier, {second.confidence:g}% later)"
        sources = f"Source reports: {first.source} and {second.source}. Each uses estimates.csv and manifest.json."
        _validate_excel_text(sources, f"{output}, source reports")
        if first.population and first.population == second.population:
            population = f"Population — {first.population}"
        else:
            population = "\n".join(
                f"{label} population — {wave.population}"
                for label, wave in (("Earlier", first), ("Later", second)) if wave.population
            )
        _validate_excel_text(population, f"{output}, monthly summary population")
        summary = MonthlySummary(
            ("Outcome", "Group", first_header, second_header, "Change (percentage points)"),
            f"Estimates and {confidence} are percentages. Change is later minus earlier, "
            "calculated from unrounded estimates.",
            population,
            summary_rows,
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".survey-comparison-", dir=output.parent) as directory:
        stage = Path(directory) / output.name
        if xlsx:
            methods = [
                ("Reporting period", first.period, second.period),
                ("Confidence level (%)", first.confidence, second.confidence),
                ("Weighting method", first.weighting, second.weighting),
                ("Screening settings", first.screening, second.screening),
            ]
            write_comparison_workbook(stage, HEADERS, rows, methods, summary=summary, sources=sources)
        else:
            _write_comparison_csv(stage, rows, first, second)
        try:
            os.link(stage, output)
        except FileExistsError as error:
            raise ValueError(f"{output}: output file already exists. Choose a new file.") from error
    return paired, len(rows), len(order)
