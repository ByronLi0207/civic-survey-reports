"""Prepare a survey wave from a local vendor export."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .answers import parse_answer_codes, parse_codes
from .cli import (
    DESIGN_FIELDS,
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
DECIMAL_COMMA_NUMBER = re.compile(
    r"[+-]?(?:(?:[0-9]+|[1-9][0-9]{0,2}(?P<group>[ \u00a0\u202f])[0-9]{3}(?:(?P=group)[0-9]{3})*)"
    r"(?:,[0-9]*)?|,[0-9]+)(?:[eE][+-]?[0-9]+)?"
)
DECIMAL_COMMA_TRANSLATION = str.maketrans(",", ".", " \u00a0\u202f")
VENDOR_DELIMITERS = {"comma": ",", "semicolon": ";"}
MONTH_DAY_DATE = re.compile(r"[0-9]{1,2}([/-])[0-9]{1,2}\1[0-9]{4}(?:[ \t]+[0-9]{1,2}:.*)?")
SPREADSHEET_TIMES = ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p")
VENDOR_HEADER_ALIASES = {
    "date": {"date_column", "survey_date", "interview_date", "response_date"},
    "stratum": {"strata", "sample_stratum", "sampling_stratum"},
    "psu": {"psu_id", "sample_block_id", "collection_block_id", "cluster_id"},
    "base_weight": {"wt_final", "final_weight", "weight_final", "final_household_weight", "final_survey_weight"},
    "ward": {"ward_name", "ward_code"},
}
BINARY_ANSWERS = (("yes", "no"), ("true", "false"), ("pass", "fail"), ("1", "0"))


@dataclass(frozen=True)
class VendorPeriod:
    start: date
    week_end: date | None = None

    @classmethod
    def for_month(cls, month: str) -> VendorPeriod:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ValueError("--month: use YYYY-MM")
        try:
            return cls(date.fromisoformat(month + "-01"))
        except ValueError as error:
            raise ValueError("--month: use a valid month in YYYY-MM format") from error

    @classmethod
    def for_week(cls, week_of: str) -> VendorPeriod:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", week_of):
            raise ValueError("--week-of: use YYYY-MM-DD")
        try:
            start = date.fromisoformat(week_of)
            return cls(start, start + timedelta(days=6))
        except (ValueError, OverflowError) as error:
            raise ValueError("--week-of: use a valid start date with six following days") from error

    @property
    def label(self) -> str:
        if self.week_end is not None:
            return f"{self.start.isoformat()} through {self.week_end.isoformat()}"
        return self.start.isoformat()[:7]

    def includes(self, when: date) -> bool:
        if self.week_end is not None:
            return self.start <= when <= self.week_end
        return when.replace(day=1) == self.start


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


def _threshold(value, field: str) -> Decimal:
    if type(value) in (int, float):
        decimal = Decimal(str(value))
        if decimal.is_finite():
            return decimal
    raise ValueError(f"{field}: use a finite JSON number")


def _answer_rule(column: str, definition: str, value, field: str, eligible: Eligibility | None) -> AnswerRule:
    codes = parse_answer_codes(value, field)
    choices = {
        group: ", ".join(json.dumps(option.strip(), ensure_ascii=False) for option in values)
        for group, values in value.items() if values
    }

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
        yes, no = (parse_codes(flag[key], f"{field}.eligible.{key}") for key in ("yes", "no"))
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


def _vendor_settings(config: Path, period: str):
    raw = json.loads(config.read_bytes(), object_pairs_hook=_unique_settings_object)
    _object(
        raw, "vendor settings", ("date_column", "columns", "outcomes", "report"),
        ("date_order", "delimiter", "decimal", "export_format"),
    )
    date_column = _text(raw["date_column"], "date_column")
    date_order = raw.get("date_order", "mdy")
    if date_order not in ("mdy", "dmy"):
        raise ValueError("date_order: use mdy or dmy for numeric dates that start with a month or day")
    delimiter = raw.get("delimiter", "comma")
    if delimiter not in ("comma", "semicolon"):
        raise ValueError("delimiter: use comma or semicolon for the field separator")
    decimal = raw.get("decimal", "point")
    if decimal not in ("point", "comma"):
        raise ValueError("decimal: use point or comma for the decimal mark")
    export_format = raw.get("export_format", "flat")
    if export_format not in ("flat", "qualtrics"):
        raise ValueError("export_format: use flat or qualtrics for the CSV header layout")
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
        period=period,
        outcomes=labels,
        outcome_definitions={label: rule.description() for label, rule in rules.items()},
    )
    return date_column, date_order, delimiter, decimal, export_format, columns, required, rules, report


def _infer_date_order(values: dict[str, int], filename: str, column: str) -> tuple[str, str]:
    evidence = None
    ambiguous = None
    equal_parts = None
    for value, line in values.items():
        if not MONTH_DAY_DATE.fullmatch(value.strip()):
            continue
        location = f"{filename} line {line}, column {column!r}"
        interpretations = {}
        for order in ("mdy", "dmy"):
            try:
                interpretations[order] = _survey_date(value, location, date_order=order)
            except ValueError:
                continue
        if not interpretations:
            raise ValueError(f"{location}: use a valid date. Correct {value!r} or re-export as YYYY-MM-DD.")
        if len(interpretations) == 2:
            if interpretations["mdy"] != interpretations["dmy"]:
                ambiguous = ambiguous or (value, line)
            else:
                equal_parts = equal_parts or (value, line)
            continue
        order = next(iter(interpretations))
        if evidence is not None and order != evidence[0]:
            _, other_value, other_line = evidence
            return "", (
                f"{location}: {value!r} uses a different date order from {other_value!r} on line {other_line}; "
                "re-export all dates as YYYY-MM-DD or use one order for the whole column."
            )
        evidence = evidence or (order, value, line)
    if evidence is not None:
        return evidence[0], ""
    if undecided := ambiguous or equal_parts:
        value, line = undecided
        return "", (
            f"{filename} line {line}, column {column!r}: {value!r} can use either date order. "
            "Check the export and set date_order to dmy or mdy, or pass --date-order."
        )
    return "mdy", ""


def init_vendor_config(
    source: Path, *, date_order: str | None, outcome: str | None, answers: dict[str, list[str]],
    domain: str | None = None, delimiter: str = "comma", decimal: str = "point", export_format: str = "flat",
) -> tuple[dict, dict[str, list[str]], list[str]]:
    """Draft vendor settings and list the original values in each export column."""
    filename = f"vendor CSV {source.name!r}"
    line, header, rows = read_csv(
        source.read_bytes(), filename, allow_empty_tail=True, skip_blank_rows=True,
        delimiter=VENDOR_DELIMITERS[delimiter], qualtrics_headers=export_format == "qualtrics",
    )
    location = f"{filename} line {line}"
    folded = {}
    for name in header:
        key = name.casefold()
        if key in folded:
            raise ValueError(f"{location}, column {name!r}: duplicates column {folded[key]!r}; rename or remove it")
        folded[key] = name
    inventory = {name: sorted({row[index] for _, row in rows}) for index, name in enumerate(header)}
    notes = []
    roles = {}
    normalized = {name: re.sub(r"[\s_-]+", "_", name.casefold()) for name in header}
    for role, aliases in VENDOR_HEADER_ALIASES.items():
        if role == "ward" and domain is not None:
            continue
        if role in folded:
            roles[role] = folded[role]
            continue
        if role == "date" and export_format == "qualtrics":
            aliases = aliases | {"enddate"}
        matches = [name for name in header if normalized[name] in aliases | {role}]
        if len(matches) == 1:
            roles[role] = matches[0]
        elif len(matches) > 1:
            roles[role] = ""
            field = "date_column" if role == "date" else f"columns.{role}"
            notes.append(
                f"{location}, columns {', '.join(map(repr, matches))}: "
                f"set {field} to the intended source header."
            )
        elif role != "ward":
            field = "date_column" if role == "date" else f"columns.{role}"
            notes.append(f"{location}: set {field} to the correct CSV column name.")

    date_column = roles.pop("date", "")
    if date_order is None:
        if date_column:
            index = header.index(date_column)
            values = {}
            for row_line, row in rows:
                values.setdefault(row[index], row_line)
            date_order, note = _infer_date_order(values, filename, date_column)
            if note:
                notes.append(note)
        else:
            date_order = ""
            notes.append(f"{location}: set date_order after identifying the date column, or pass --date-order.")
    columns = {role: roles.get(role, "") for role in ("stratum", "psu", "base_weight")}
    domains = []
    if "ward" in roles:
        columns["ward"] = roles["ward"]
        domains.append("ward")
    if domain is not None:
        domain = domain.strip()
        index = _column_indices(header, {domain: domain}, location)[domain]
        name = header[index]
        key = name.casefold()
        domain_location = f"{location}, column {name!r}"
        if key in DESIGN_FIELDS or name in (date_column, *columns.values()):
            raise ValueError(f"{domain_location}: choose a categorical column that is separate from the date and design columns")
        if invalid := XLSX_INVALID_TEXT.search(name):
            raise _xlsx_text_error(domain_location, invalid[0])
        if spreadsheet_text(name) != name:
            raise ValueError(f"{domain_location}: rename the header to start with a letter or select another domain")
        columns[key] = name
        domains.append(key)

    if outcome is None:
        outcome = folded.get("outcome")
    else:
        index = _column_indices(header, {outcome: outcome}, location)[outcome]
        outcome = header[index]
    outcomes = {}
    if outcome is not None:
        outcome_location = f"{location}, column {outcome!r}"
        if outcome in (columns[key] for key in domains):
            raise ValueError(f"{outcome_location}: choose a survey question that is separate from the reporting domain")
        if outcome in (date_column, *columns.values()):
            raise ValueError(f"{outcome_location}: choose a survey question for --outcome instead of a design column")
        if invalid := XLSX_INVALID_TEXT.search(outcome):
            raise _xlsx_text_error(outcome_location, invalid[0])
        if spreadsheet_text(outcome) != outcome:
            raise ValueError(f"{outcome_location}: rename the header to start with a letter or select another question")
        try:
            _parse_outcomes([outcome])
        except ValueError as error:
            raise ValueError(f"{outcome_location}: {error}; rename the header or select another question") from error
        if answers:
            if not answers.get("yes") or not answers.get("no"):
                raise ValueError("pass both --yes and --no to set the answer mapping")
        else:
            spellings = {value.strip().casefold(): value.strip() for value in inventory[outcome] if value.strip()}
            answers = {"yes": [], "no": []}
            for yes, no in BINARY_ANSWERS:
                if spellings.keys() == {yes, no}:
                    answers = {"yes": [spellings[yes]], "no": [spellings[no]]}
                    break
            if not answers["yes"]:
                notes.append(f"Classify the answers for {outcome!r} with --yes, --no and, if needed, --exclude.")
        entry = {"column": outcome, "definition": outcome, "answers": answers}
        if answers["yes"]:
            _outcome_rule(outcome, entry)
        outcomes[outcome] = entry
    elif answers:
        raise ValueError("pass --outcome to select the column for these answers")
    else:
        notes.append("Select a survey question with --outcome to add an answer mapping.")

    settings = {
        "date_column": date_column,
        "date_order": date_order,
        "columns": columns,
        "outcomes": outcomes,
        "report": {
            "title": "Vendor survey",
            "population": "Population covered by the vendor survey",
            "survey_source": "Vendor survey export",
            "weighting": "supplied",
            "weights_source": "Vendor-supplied final weights",
            "domains": domains,
            "disclosure": "precision",
        },
    }
    if delimiter != "comma":
        settings["delimiter"] = delimiter
    if decimal != "point":
        settings["decimal"] = decimal
    if export_format != "flat":
        settings["export_format"] = export_format
    return settings, inventory, notes


def _survey_date(value: str, location: str, *, date_order: str, require_day: bool = False) -> date:
    text = value.strip()
    if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            pass
    order = "%m/%d" if date_order == "mdy" else "%d/%m"
    numeric_dates = (order + "/%Y", order.replace("/", "-") + "-%Y")
    patterns = ("%Y/%m/%d", *numeric_dates)
    if ":" in text:
        patterns += tuple(f"{day} {clock}" for day in numeric_dates for clock in SPREADSHEET_TIMES)
    if not require_day:
        patterns = ("%Y-%m", "%m/%Y", *patterns)
    for pattern in patterns:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    example = "MM/DD/YYYY" if date_order == "mdy" else "DD/MM/YYYY"
    date_type = "date with a day for weekly reports" if require_day else "date"
    raise ValueError(
        f"{location}: use a valid {date_type} such as YYYY-MM-DD or {example} with date_order={date_order}. "
        "A numeric date can include a time such as 4:05 PM or 16:05:00. "
        "If the export has a two-digit year, re-export the date column with a four-digit year."
    )


def _numeric_text(value: str, location: str, *, decimal: str) -> str:
    text = value.strip()
    if decimal == "comma":
        if not DECIMAL_COMMA_NUMBER.fullmatch(text):
            raise ValueError(
                f"{location}: enter a number with a decimal comma as in 12,5. "
                "Use groups of three digits separated by spaces as in 1 250,50."
            )
        return text.translate(DECIMAL_COMMA_TRANSLATION)
    if GROUPED_NUMBER.fullmatch(text):
        text = text.replace(",", "")
    if not NUMBER.fullmatch(text):
        raise ValueError(
            f'{location}: enter a number. Use a decimal point as in 12.5 and quote thousands commas as in "1,250".'
        )
    return text


def _encode(rule: OutcomeRule | AnswerRule, value_at, *, decimal: str) -> str:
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
    text = _numeric_text(value, location, decimal=decimal)
    try:
        decimal = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"{location}: the number is too large or small. Check its units and value.") from error
    if rule.minimum is not None and decimal < rule.minimum:
        raise ValueError(f"{location}: enter at least {rule.minimum} {rule.unit} or leave it blank")
    return "1" if decimal <= rule.at_most else "0"


def prepare_vendor_month(source: Path, config: Path, month: str) -> tuple[bytes, dict, dict[str, int]]:
    """Return a standard wave CSV, report settings and valid n by outcome."""
    content, report, counts, _ = _prepare_vendor_wave(source, config, VendorPeriod.for_month(month))
    return content, report, counts


def _prepare_vendor_wave(
    source: Path, config: Path, period: VendorPeriod,
) -> tuple[bytes, dict, dict[str, int], str]:
    try:
        settings = _vendor_settings(config, period.label)
    except (ValueError, OSError) as error:
        raise ValueError(f"vendor settings {config.name!r}: {error}") from error
    date_column, date_order, delimiter, decimal, export_format, columns, required, rules, report = settings

    filename = f"vendor CSV {source.name!r}"
    header_line, header, rows = read_csv(
        source.read_bytes(), filename, fold_columns=True, allow_empty_tail=True, skip_blank_rows=True,
        delimiter=VENDOR_DELIMITERS[delimiter], qualtrics_headers=export_format == "qualtrics",
    )
    sources = [date_column, *columns.values()]
    for rule in rules.values():
        sources.append(rule.column)
        if rule.eligible is not None:
            sources.append(rule.eligible.column)
    location = f"{filename} line {header_line}"
    indices = _column_indices(header, {name.casefold(): name for name in sources}, location)
    stratum_column = next(source_name for name, source_name in columns.items() if name.casefold() == "stratum")
    weight_column = next(source_name for name, source_name in columns.items() if name.casefold() == "base_weight")
    weight_location = f"{location}, column {weight_column!r}"

    data = []
    counts = dict.fromkeys(rules, 0)
    spellings = {}
    for line, row in rows:
        def value_at(name):
            return row[indices[name.casefold()]], f"{filename} line {line}, column {name!r}"

        when = _survey_date(*value_at(date_column), date_order=date_order, require_day=period.week_end is not None)
        if not period.includes(when):
            continue
        record = {}
        stratum = value_at(stratum_column)[0]
        for name, source_name in columns.items():
            value, location = value_at(source_name)
            key = name.casefold()
            if key == "base_weight":
                value = _numeric_text(value, location, decimal=decimal)
                _positive_csv_number(value, location, show_format_hint=decimal == "point")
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
            record[label] = _encode(rule, value_at, decimal=decimal)
            counts[label] += bool(record[label])
        data.append(record)

    if not data:
        unit = "week" if period.week_end is not None else "month"
        raise ValueError(
            f"{filename}, column {date_column!r}: no records for {period.label}. Check the {unit} and date format."
        )
    fields = [name for name in columns if name.casefold() in required or any(row[name].strip() for row in data)]
    fields.extend(label for label in rules if counts[label])
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(data)
    return stream.getvalue().encode("utf-8-sig"), report, counts, weight_location
