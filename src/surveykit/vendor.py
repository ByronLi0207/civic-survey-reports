"""Prepare one monthly survey wave from a local vendor export."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .cli import (
    GROUPED_NUMBER,
    XLSX_INVALID_TEXT,
    _check_label_spacing,
    _column_indices,
    _domain,
    _parse_outcomes,
    _positive_csv_number,
    _unique_settings_object,
    _xlsx_text_error,
    read_csv,
    spreadsheet_text,
)


NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


@dataclass(frozen=True)
class Eligibility:
    column: str
    yes: tuple[str, ...]
    no: tuple[str, ...]


@dataclass(frozen=True)
class OutcomeRule:
    column: str
    at_most: Decimal
    minimum: Decimal | None
    unit: str
    definition: str
    eligible: Eligibility | None

    def description(self) -> str:
        text = f"{self.definition} Count {self.column} at or below {self.at_most} {self.unit} as yes."
        if self.minimum is not None:
            text += f" Recorded values must be at least {self.minimum} {self.unit}."
        if self.eligible is not None:
            values = " or ".join(self.eligible.yes)
            text += f" Include only rows with {self.eligible.column} equal to {values}."
        return text + " Exclude blank values."


@dataclass(frozen=True)
class AnswerRule:
    column: str
    codes: dict[str, str]
    note: str
    eligible: Eligibility | None

    def description(self) -> str:
        return self.note


def _object(value, field: str, required=(), optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a JSON object")
    missing = set(required) - value.keys()
    if missing:
        raise ValueError(f"{field}: add {', '.join(sorted(missing))}")
    if required or optional:
        unknown = value.keys() - set(required) - set(optional)
        if unknown:
            raise ValueError(f"{field}: remove unsupported settings {', '.join(sorted(unknown))}")
    return value


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: enter nonempty text")
    return value.strip()


def _codes(values, field: str) -> tuple[str, ...]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"{field}: list one or more answer codes")
    codes = tuple(_text(value, field).casefold() for value in values)
    if len(set(codes)) != len(codes):
        raise ValueError(f"{field}: list each answer code once")
    return codes


def _threshold(value, field: str) -> Decimal:
    if type(value) in (int, float):
        decimal = Decimal(str(value))
        if decimal.is_finite():
            return decimal
    raise ValueError(f"{field}: use a finite JSON number")


def _answer_rule(column: str, definition: str, value, field: str, eligible: Eligibility | None) -> AnswerRule:
    groups = _object(value, field, ("yes", "no"), ("exclude",))
    codes = {}
    choices = {}
    for group, result in (("yes", "1"), ("no", "0"), ("exclude", "")):
        values = groups.get(group, [])
        if group == "exclude" and values == []:
            continue
        normalized = _codes(values, f"{field}.{group}")
        if codes.keys() & set(normalized):
            raise ValueError(f"{field}.{group}: put each answer in only one of yes, no and exclude")
        codes.update(dict.fromkeys(normalized, result))
        choices[group] = ", ".join(json.dumps(option.strip(), ensure_ascii=False) for option in values)

    note = (
        f"{definition} Count {choices['yes']} as yes (1) and {choices['no']} as no (0). "
        "The denominator includes only these answers."
    )
    if eligible is not None:
        values = " or ".join(eligible.yes)
        note += f" Include only rows with {eligible.column} equal to {values}."
    note += " Exclude blank answers"
    if "exclude" in choices:
        note += f" and {choices['exclude']}"
    return AnswerRule(column, codes, note + ".", eligible)


def _outcome_rule(label: str, value) -> OutcomeRule | AnswerRule:
    field = f"outcomes.{label}"
    if isinstance(value, dict) and "answers" in value:
        entry = _object(value, field, ("column", "answers", "definition"), ("eligible",))
    else:
        entry = _object(value, field, ("column", "at_most", "unit", "definition"), ("minimum", "eligible"))
    column = _text(entry["column"], f"{field}.column")
    definition = _text(entry["definition"], f"{field}.definition")
    eligible = None
    if "eligible" in entry:
        flag = _object(entry["eligible"], f"{field}.eligible", ("column", "yes", "no"))
        yes, no = (_codes(flag[key], f"{field}.eligible.{key}") for key in ("yes", "no"))
        if set(yes) & set(no):
            raise ValueError(f"{field}.eligible: use distinct yes and no codes")
        eligible = Eligibility(_text(flag["column"], f"{field}.eligible.column"), yes, no)
    if "answers" in entry:
        rule = _answer_rule(column, definition, entry["answers"], f"{field}.answers", eligible)
    else:
        at_most = _threshold(entry["at_most"], f"{field}.at_most")
        minimum = _threshold(entry["minimum"], f"{field}.minimum") if "minimum" in entry else None
        if minimum is not None and minimum > at_most:
            raise ValueError(f"{field}: use a minimum at or below at_most")
        rule = OutcomeRule(column, at_most, minimum, _text(entry["unit"], f"{field}.unit"), definition, eligible)
    if len(rule.description()) > 400:
        raise ValueError(f"{field}: shorten the definition and codes to fit the 400-character report note")
    return rule


def _vendor_settings(config: Path, month: str):
    raw = json.loads(config.read_bytes(), object_pairs_hook=_unique_settings_object)
    _object(raw, "vendor settings", ("date_column", "columns", "outcomes", "report"), ("date_order",))
    date_column = _text(raw["date_column"], "date_column")
    date_order = raw.get("date_order", "mdy")
    if date_order not in ("mdy", "dmy"):
        raise ValueError("date_order: use mdy or dmy for numeric dates that start with a month or day")
    columns = {
        key: _text(value, f"columns.{key}") for key, value in _object(raw["columns"], "columns").items()
    }
    if any(not key.strip() or key != key.strip() for key in columns):
        raise ValueError("columns: use nonempty output names with no surrounding spaces")
    column_names = {key.casefold() for key in columns}
    if len(column_names) != len(columns) or column_names & {"outcome", "weight"}:
        raise ValueError("columns: use distinct output names and avoid the reserved names outcome and weight")

    entries = _object(raw["outcomes"], "outcomes")
    labels = _parse_outcomes(list(entries))
    if column_names & {label.casefold() for label in labels}:
        raise ValueError("columns: use different names for source keys and outcomes")
    if any(spreadsheet_text(name) != name for name in (*columns, *labels)):
        raise ValueError("columns and outcomes: use names without an equals, plus, minus or at-sign prefix")
    rules = {label: _outcome_rule(label, value) for label, value in zip(labels, entries.values())}

    report = _object(raw["report"], "report").copy()
    if report.keys() & {"period", "outcomes", "outcome_definitions"}:
        raise ValueError("report: remove period, outcomes and outcome_definitions. The vendor settings supply them.")
    domains = report.get("domains", [])
    if not isinstance(domains, list):
        raise ValueError("report.domains: list the report domains")
    domain_names = {name for domain in domains for name in _domain(domain, fold_columns=True)}
    required = {"stratum", "psu", "base_weight", *domain_names}
    if missing := required - column_names:
        raise ValueError(f"columns: add a source column for {', '.join(sorted(missing))}")
    report.update(
        period=month,
        outcomes=labels,
        outcome_definitions={label: rule.description() for label, rule in rules.items()},
    )
    return date_column, date_order, columns, required, rules, report


def _survey_date(value: str, location: str, *, date_order: str) -> date:
    text = value.strip()
    if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            pass
    order = "%m/%d" if date_order == "mdy" else "%d/%m"
    for pattern in ("%Y-%m", "%Y/%m/%d", "%m/%Y", order + "/%Y", order.replace("/", "-") + "-%Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    example = "MM/DD/YYYY" if date_order == "mdy" else "DD/MM/YYYY"
    raise ValueError(
        f"{location}: use a valid date such as YYYY-MM-DD or {example} with date_order={date_order}. "
        "If the export has a two-digit year, re-export the date column with a four-digit year."
    )


def _numeric_text(value: str, location: str) -> str:
    text = value.strip()
    if GROUPED_NUMBER.fullmatch(text):
        text = text.replace(",", "")
    if not NUMBER.fullmatch(text):
        raise ValueError(
            f'{location}: enter a number. Use a decimal point as in 12.5 and quote thousands commas as in "1,250".'
        )
    return text


def _encode(rule: OutcomeRule | AnswerRule, value_at) -> str:
    if rule.eligible is not None:
        flag, location = value_at(rule.eligible.column)
        flag = flag.strip().casefold()
        if not flag or flag in rule.eligible.no:
            return ""
        if flag not in rule.eligible.yes:
            codes = ", ".join((*rule.eligible.yes, *rule.eligible.no))
            raise ValueError(f"{location}: use an answer code from the settings ({codes}) or leave it blank")
    value, location = value_at(rule.column)
    if not value.strip():
        return ""
    if isinstance(rule, AnswerRule):
        code = value.strip().casefold()
        if code not in rule.codes:
            raise ValueError(
                f"{location}: unlisted answer {value.strip()!r}. Correct it in the CSV or add it to "
                "answers.yes, answers.no or answers.exclude in the vendor settings."
            )
        return rule.codes[code]
    text = _numeric_text(value, location)
    try:
        decimal = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"{location}: the number is too large or small. Check its units and value.") from error
    if rule.minimum is not None and decimal < rule.minimum:
        raise ValueError(f"{location}: enter at least {rule.minimum} {rule.unit} or leave it blank")
    return "1" if decimal <= rule.at_most else "0"


def prepare_vendor_month(source: Path, config: Path, month: str) -> tuple[bytes, dict, dict[str, int]]:
    """Return a standard wave CSV, report settings and valid n by outcome."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        raise ValueError("--month: use YYYY-MM")
    try:
        target_month = date.fromisoformat(month + "-01")
    except ValueError as error:
        raise ValueError("--month: use a valid month in YYYY-MM format") from error
    try:
        date_column, date_order, columns, required, rules, report = _vendor_settings(config, month)
    except (ValueError, OSError) as error:
        raise ValueError(f"vendor settings {config.name!r}: {error}") from error

    filename = f"vendor CSV {source.name!r}"
    header_line, header, rows = read_csv(source.read_bytes(), filename, fold_columns=True, allow_empty_tail=True)
    sources = [date_column, *columns.values()]
    for rule in rules.values():
        sources.append(rule.column)
        if rule.eligible is not None:
            sources.append(rule.eligible.column)
    indices = _column_indices(header, {name.casefold(): name for name in sources}, f"{filename} line {header_line}")
    stratum_column = next(source_name for name, source_name in columns.items() if name.casefold() == "stratum")

    data = []
    counts = dict.fromkeys(rules, 0)
    spellings = {}
    for line, row in rows:
        if not any(cell.strip() for cell in row):
            continue

        def value_at(name):
            return row[indices[name.casefold()]], f"{filename} line {line}, column {name!r}"

        when = _survey_date(*value_at(date_column), date_order=date_order)
        if when.replace(day=1) != target_month:
            continue
        record = {}
        stratum = value_at(stratum_column)[0]
        for name, source_name in columns.items():
            value, location = value_at(source_name)
            key = name.casefold()
            if key == "base_weight":
                value = _numeric_text(value, location)
                _positive_csv_number(value, location)
            elif key in required:
                if not value.strip():
                    raise ValueError(f"{location}: enter the original group key")
                scope = (key, stratum) if key == "psu" else (key,)
                _check_label_spacing(spellings, scope, value, line, location)
            if key != "base_weight":
                if spreadsheet_text(value) != value:
                    raise ValueError(f"{location}: use a text key without an equals, plus, minus or at-sign prefix")
                if invalid := XLSX_INVALID_TEXT.search(value):
                    raise _xlsx_text_error(location, invalid[0])
            record[name] = value
        for label, rule in rules.items():
            record[label] = _encode(rule, value_at)
            counts[label] += bool(record[label])
        data.append(record)

    if not data:
        raise ValueError(f"{filename}, column {date_column!r}: no records for {month}. Check the month and date format.")
    fields = [name for name in columns if name.casefold() in required or any(row[name].strip() for row in data)]
    fields.extend(label for label in rules if counts[label])
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(data)
    return stream.getvalue().encode("utf-8-sig"), report, counts
