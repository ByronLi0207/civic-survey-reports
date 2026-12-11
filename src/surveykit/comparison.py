"""Compare published estimates from two survey waves."""

import csv
import json
import math
import os
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .cli import XLSX_INVALID_TEXT, _column_indices, _xlsx_text_error, fingerprint, read_csv, spreadsheet_text
from .disclosure import CONFIDENTIAL_WITHHELD_REASON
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
    reason: str = ""

    def display(self, *, handoff: bool = False) -> tuple:
        points = tuple(value * 100 if value is not None else None for value in (self.estimate, self.lower, self.upper))
        screening = STATUS[self.status]
        if handoff and self.reason:
            screening += f"\n{self.reason}"
        return (*points, screening)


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
    notes: dict[str, str | int]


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


def _read_group_labels(path: Path) -> dict[tuple[str, str], str]:
    try:
        content = path.read_bytes()
    except FileNotFoundError as error:
        raise ValueError(f"{path}: group name file not found. Supply a CSV with field, code and name columns.") from error
    header_line, header, rows = read_csv(content, str(path), fold_columns=True, allow_empty_tail=True)
    columns = _column_indices(header, {name: name for name in ("field", "code", "name")}, f"{path} line {header_line}")
    labels = {}
    for line, record in rows:
        if not any(value.strip() for value in record):
            continue
        location = f"{path} line {line}"
        row = {name: record[index].strip() for name, index in columns.items()}
        for column, value in row.items():
            if not value:
                raise ValueError(f"{location}, column {column!r}: enter a value for the group lookup.")
            _validate_excel_text(value, f"{location}, column {column!r}")
        key = (row["field"].casefold(), row["code"])
        if key in labels:
            raise ValueError(f"{location}, column 'code': use only one name for each field and code.")
        labels[key] = row["name"]
    if not labels:
        raise ValueError(f"{path} line {header_line}, column 'code': add at least one field, code and name.")
    return labels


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


def _verify_estimates_artifact(content: bytes, estimates: Path, manifest: Path, artifacts: object) -> None:
    entries = [
        entry for entry in artifacts if isinstance(entry, dict) and entry.get("file") == estimates.name
    ] if isinstance(artifacts, list) else []
    if len(entries) != 1:
        raise ValueError(f"{manifest}: expected one fingerprint for {estimates.name}. Export the wave with --formats csv.")
    expected = {key: entries[0].get(key) for key in ("bytes", "sha256")}
    if fingerprint(content) != expected:
        raise ValueError(f"{estimates}: fingerprint does not match {manifest}. Use the original files from the same wave export.")


def _read_cells(
    path: Path, content: bytes, outcomes: tuple[str, ...], *,
    multi: bool, tables: set[str], xlsx: bool, profile: str, handoff: bool,
) -> dict:
    filename = str(path)
    header_line, header, rows = read_csv(content, filename, fold_columns=True)
    required = ["table", "domain", "table_id", "cell_id", "status", *ESTIMATE_COLUMNS]
    if multi:
        required.append("outcome")
    columns = _column_indices(header, {name: name for name in required}, f"{filename} line {header_line}")
    n_index = header.index("n") if xlsx and profile == "standard" and "n" in header else None
    reasons_index = header.index("reasons") if handoff and profile == "standard" and "reasons" in header else None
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
        reason = ""
        if handoff and status != "publishable":
            if profile == "confidential":
                reason = CONFIDENTIAL_WITHHELD_REASON
            else:
                recorded = record[reasons_index].strip() if reasons_index is not None else ""
                reason = recorded.replace(" | ", "\n") or "Reason not recorded in source report."
            _validate_excel_text(f"{STATUS[status]}\n{reason}", f"{location}, column 'reasons'")
        cells[key] = Cell(row["table"], group, *_published_values(row, location), status, n, reason)
    return cells


def _wave_notes(
    path: Path, report: dict, outcomes: tuple[str, ...], cells: dict[tuple[str, str], Cell], profile: str,
) -> dict[str, str | int]:
    notes = {}
    for label, field in (
        ("Survey source", "survey_source"), ("Weight source", "weights_source"),
        ("Population controls", "margins_source"), ("Vendor CSV", "vendor_input"), ("Vendor settings", "vendor_settings"),
    ):
        value = report.get(field)
        if isinstance(value, str) and value.strip():
            _validate_excel_text(value, f"{path}, field 'report.{field}'")
            notes[label] = value.strip()
        elif field in ("survey_source", "weights_source"):
            notes[label] = "Not recorded"

    definitions = report.get("outcome_definitions")
    valid = report.get("valid_responses") if profile == "standard" else None
    for outcome in outcomes:
        definition = definitions.get(outcome) if isinstance(definitions, dict) else None
        definition_label = f"Definition - {outcome}"
        _validate_excel_text(definition_label, f"{path}, outcome definition label")
        if isinstance(definition, str) and definition.strip():
            _validate_excel_text(definition, f"{path}, field 'report.outcome_definitions[{outcome}]'")
            notes[definition_label] = definition.strip()
        else:
            notes[definition_label] = "Not recorded"
        overall = cells[outcome, OVERALL_CELL_ID]
        count = valid.get(outcome) if isinstance(valid, dict) else None
        if type(count) is not int or not 0 <= count <= 999_999_999_999_999:
            count = overall.n if overall.n is not None else "Not released"
        elif overall.n is not None and overall.n != count:
            raise ValueError(
                f"{path}, field 'report.valid_responses[{outcome}]': count differs from estimates.csv. Export the wave again."
            )
        count_label = f"Valid responses - {outcome}"
        _validate_excel_text(count_label, f"{path}, outcome count label")
        notes[count_label] = count
    return notes


def _read_wave(bundle: Path, *, xlsx: bool, handoff: bool, verify_estimates: bool) -> Wave:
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
    try:
        content = estimates.read_bytes()
    except FileNotFoundError as error:
        raise ValueError(f"{estimates}: missing estimate file. Export the wave with --formats csv.") from error
    if verify_estimates:
        _verify_estimates_artifact(content, estimates, path, manifest.get("artifacts"))
    cells = _read_cells(
        estimates, content, outcomes, multi=multi, tables=tables, xlsx=xlsx, profile=profile, handoff=handoff,
    )
    if Counter(cell.status for cell in cells.values()) != counts or any(
        (outcome, OVERALL_CELL_ID) not in cells for outcome in outcomes
    ):
        raise ValueError(f"{estimates}: cells do not match {path}. Use both files from the same wave export.")
    source = population = ""
    notes = {}
    if xlsx:
        software = manifest.get("software")
        version = software.get("version") if isinstance(software, dict) else None
        version = version if isinstance(version, str) and version else None
        source = bundle.name or "."
        if handoff:
            if bundle.name == "report" and bundle.parent.name:
                source = f"{bundle.parent.name}/{source}"
            if version is not None:
                _validate_excel_text(version, f"{path}, field 'software.version'")
            notes["Report version"] = version or "Not recorded"
            notes.update(_wave_notes(path, report, outcomes, cells, profile))
        else:
            version_label = f"version {version}" if version else "version unknown"
            source += f" ({version_label})"
        _validate_excel_text(source, f"{path}, source name and version")
        label = report.get("population")
        if isinstance(label, str):
            population = label.strip()
            _validate_excel_text(population, f"{path}, field 'report.population'")
    return Wave(period, confidence * 100, weighting, screening, outcomes, cells, source, population, notes)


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


def _week_dates(period: str) -> tuple[date, date]:
    start_text, end_text = period.split(" through ")
    start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
    if period != f"{start.isoformat()} through {end.isoformat()}" or (end - start).days != 6:
        raise ValueError("expected a seven-day period")
    return start, end


def compare_waves(
    earlier: Path, later: Path, output: Path, *,
    monthly_summary: bool = False, handoff: bool = False, group_labels: Path | None = None,
    weekly: bool = False, verify_estimates: bool = False,
) -> tuple[int, int, int]:
    suffix = output.suffix.casefold()
    if suffix not in (".csv", ".xlsx"):
        raise ValueError(f"{output}: choose a file ending in .csv or .xlsx.")
    xlsx = suffix == ".xlsx"
    if monthly_summary and not xlsx:
        raise ValueError(f"{output}: --monthly-summary requires an .xlsx output.")
    if (handoff or group_labels is not None) and not xlsx:
        raise ValueError(f"{output}: --handoff and --group-labels require an .xlsx output.")
    if os.path.lexists(output):
        raise ValueError(f"{output}: output file already exists. Choose a new file.")
    handoff = handoff or group_labels is not None
    labels = _read_group_labels(group_labels) if group_labels is not None else {}
    first = _read_wave(earlier, xlsx=xlsx, handoff=handoff, verify_estimates=verify_estimates)
    second = _read_wave(later, xlsx=xlsx, handoff=handoff, verify_estimates=verify_estimates)
    if weekly:
        try:
            _, earlier_end = _week_dates(first.period)
            later_start, _ = _week_dates(second.period)
            if earlier_end >= later_start:
                raise ValueError("periods overlap or are reversed")
        except ValueError:
            raise ValueError(
                "--earlier: choose a seven-day report ending before the new week begins."
            ) from None
    summary_title = "Weekly summary" if weekly else "Monthly summary"
    order = {outcome: index for index, outcome in enumerate(dict.fromkeys((*first.outcomes, *second.outcomes)))}
    cells = second.cells | first.cells
    keys = sorted(cells, key=lambda key: (
        order[key[0]], key[1] != OVERALL_CELL_ID, cells[key].table, cells[key].group,
    ))
    rows = []
    summary_rows = []
    show_table = xlsx and len({cell.table for key, cell in cells.items() if key[1] != OVERALL_CELL_ID}) > 1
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
            *(one.display(handoff=handoff) if one is not None else NOT_IN_WAVE),
            *(two.display(handoff=handoff) if two is not None else NOT_IN_WAVE),
            change, cell_id,
        ))
        if xlsx:
            group = cell.group
            if labels and cell_id != OVERALL_CELL_ID:
                fields, codes = json.loads(cell_id)
                names = [labels.get((field.casefold(), code.strip())) for field, code in zip(fields, codes, strict=True)]
                if any(names):
                    group = " / ".join(
                        f"{code} - {name}" if name else code for code, name in zip(codes, names, strict=True)
                    )
            if cell_id != OVERALL_CELL_ID and (show_table or group == cells[outcome, OVERALL_CELL_ID].group):
                group = f"{cell.table}\n{group}"
            if group != cell.group:
                _validate_excel_text(group, f"{output}, {summary_title.lower()} group")
            summary_rows.append((outcome, group, _summary_value(one), _summary_value(two), change))

    summary = None
    sources = ""
    if xlsx:
        first_header, second_header = f"Earlier wave\n{first.period}", f"Later wave\n{second.period}"
        _validate_excel_text(first_header, f"{earlier / 'manifest.json'}, field 'report.period'")
        _validate_excel_text(second_header, f"{later / 'manifest.json'}, field 'report.period'")
        confidence = f"{first.confidence:g}% confidence intervals"
        if first.confidence != second.confidence:
            confidence = f"confidence intervals ({first.confidence:g}% earlier, {second.confidence:g}% later)"
        sources = f"Source reports: {first.source} and {second.source}. Each uses estimates.csv and manifest.json."
        if group_labels is not None:
            sources += f" Group names use {group_labels.name}. Groups without a name keep their code."
        _validate_excel_text(sources, f"{output}, source reports")
        if first.population and first.population == second.population:
            population = f"Population — {first.population}"
        else:
            population = "\n".join(
                f"{label} population — {wave.population}"
                for label, wave in (("Earlier", first), ("Later", second)) if wave.population
            )
        _validate_excel_text(population, f"{output}, {summary_title.lower()} population")
        summary = MonthlySummary(
            ("Outcome", "Group", first_header, second_header, "Change (percentage points)"),
            f"Estimates and {confidence} are percentages. Change is later minus earlier, "
            "calculated from unrounded estimates.",
            population,
            summary_rows,
            handoff=handoff,
            title=summary_title,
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
            methods.extend(
                (label, first.notes.get(label), second.notes.get(label))
                for label in dict.fromkeys((*first.notes, *second.notes))
            )
            write_comparison_workbook(stage, HEADERS, rows, methods, summary=summary, sources=sources, handoff=handoff)
        else:
            _write_comparison_csv(stage, rows, first, second)
        try:
            os.link(stage, output)
        except FileExistsError as error:
            raise ValueError(f"{output}: output file already exists. Choose a new file.") from error
    return paired, len(rows), len(order)
