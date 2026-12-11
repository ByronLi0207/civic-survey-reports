"""Command-line entry points for the public case study and recurring reports."""

from __future__ import annotations

import argparse
import codecs
import csv
import dataclasses
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from .answers import parse_answer_codes
from .disclosure import ESTIMATE_FIELDS, apply_complementary_suppression, redact_confidential_rows
from .reports import write_reports
from .statistics import ReliabilityRules, estimate_crosstabs, rake, table_identity, validate_approved_levels


DESIGN_FIELDS = {"stratum", "psu", "base_weight", "outcome", "weight"}
DISPLAY_FIELDS = ("title", "population", "period", "survey_source")
SETTING_FIELDS = set(DISPLAY_FIELDS) | {
    "domains", "lonely_psu", "reliability", "analysis_notes", "board_note", "chart_table", "disclosure",
    "weighting", "margins_source", "weights_source", "release_profile", "approved_levels", "outcomes",
    "outcome_definitions",
}
CALIBRATION_OPTIONS = {"tolerance": 1e-9, "max_iterations": 1000}
DEFAULT_FORMATS = frozenset({"xlsx", "csv", "pdf", "html"})
GROUPED_NUMBER = re.compile(r"[+-]?[1-9][0-9]{0,2}(?:,[0-9]{3})+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?")
# XLSX uses XML 1.0. Tabs, line feeds and carriage returns are allowed.
XLSX_INVALID_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
XLSX_SETTINGS_FIELDS = {
    *DISPLAY_FIELDS, "margins_source", "weights_source", "analysis_notes", "domains", "approved_levels", "outcomes",
}
JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
# Match the source representation of one decoded character, including surrogate pairs.
JSON_CHAR = re.compile(r"\\u[Dd][89AaBb]..\\u[Dd][CcDdEeFf]..|\\u....|\\.|[^\\]")


def _xlsx_text_error(location: str, character: str) -> ValueError:
    return ValueError(
        f"{location}: U+{ord(character):04X} cannot be written to XLSX; "
        "remove it or replace it with a space or regular line break"
    )


def _validate_xlsx_settings(content: bytes, filename: str) -> None:
    # The JSON has already been parsed. Decode the original text to locate bad values.
    text = content.decode(json.detect_encoding(content), errors="surrogatepass")
    decoder = json.JSONDecoder()
    offset = re.match(r"\s*\{\s*", text).end()
    while text[offset] != "}":
        field, end = decoder.raw_decode(text, offset)
        start = re.compile(r"\s*:\s*").match(text, end).end()
        _, end = decoder.raw_decode(text, start)
        if field in XLSX_SETTINGS_FIELDS:
            for token in JSON_STRING.finditer(text, start, end):
                invalid = XLSX_INVALID_TEXT.search(decoder.decode(token[0]))
                if invalid is not None:
                    characters = JSON_CHAR.finditer(token[0], 1, len(token[0]) - 1)
                    character = next(match for index, match in enumerate(characters) if index == invalid.start())
                    position = token.start() + character.start()
                    lines = re.split(r"\r\n|\r|\n", text[:position])
                    location = (
                        f"settings JSON {filename!r} line {len(lines)}, column {len(lines[-1]) + 1}, field {field!r}"
                    )
                    raise _xlsx_text_error(location, invalid[0])
        separator = re.compile(r"\s*,\s*").match(text, end)
        if separator is None:
            return
        offset = separator.end()


def fingerprint(content: bytes) -> dict:
    return {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def _quote_error_column(stream: io.StringIO, start: int, end: int, delimiter: str) -> int:
    # The CSV reader reports lines only. Count the valid fields before the bad one.
    stream.seek(0)
    for _ in range(start - 1):
        stream.readline()
    record = "".join(stream.readline() for _ in range(end - start + 1))
    column = 1
    offset = 0
    separator = re.escape(delimiter)
    field = re.compile(rf'(?:(?:[^"{separator}\r\n][^{separator}\r\n]*)?|"(?:[^"]|"")*"){separator}')
    while match := field.match(record, offset):
        offset = match.end()
        column += 1
    return column


def _csv_records(stream: io.StringIO, filename: str, delimiter: str):
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    while True:
        line = reader.line_num + 1
        try:
            row = next(reader, None)
        except csv.Error as error:
            if "field larger than field limit" in str(error):
                raise ValueError(f"{filename} line {line}: a field exceeds the CSV size limit; shorten it") from error
            column = _quote_error_column(stream, line, reader.line_num, delimiter)
            raise ValueError(
                f"{filename} line {line}, column {column}: malformed CSV record ({error}); "
                "close quoted fields and double any quotes inside them"
            ) from error
        if row is None:
            return
        if row and (len(row) > 1 or row[0].strip()):
            yield line, row


def _check_semicolon_header(text: str, filename: str) -> None:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=";", strict=True)
    line = 1
    try:
        for fields in reader:
            named_fields = sum(bool(field.strip()) for field in fields)
            if named_fields > 1:
                raise ValueError(
                    f"{filename} line {line}: semicolon-separated header. "
                    "Re-export as UTF-8 CSV with a comma as the field separator "
                    "and a decimal point in numeric fields."
                )
            if named_fields:
                return
            line = reader.line_num + 1
    except csv.Error:
        return


def _skip_qualtrics_headers(records, filename: str, line: int, fields: list[str], named_width: int) -> None:
    hint = "Use the original three-header Qualtrics export or set export_format to flat."
    for label in ("question text", "ImportId"):
        record = next(records, None)
        if record is None:
            raise ValueError(f"{filename} line {line}: missing the Qualtrics {label} record. {hint}")
        line, row = record
        if not named_width <= len(row) <= len(fields) or any(value.strip() for value in row[named_width:]):
            raise ValueError(f"{filename} line {line}: the Qualtrics {label} record must match the headers. {hint}")
    for field, value in zip(fields[:named_width], row):
        try:
            metadata = json.loads(value)
        except (ValueError, RecursionError):
            metadata = None
        import_id = metadata.get("ImportId") if isinstance(metadata, dict) else None
        if not isinstance(import_id, str) or not import_id.strip():
            raise ValueError(f"{filename} line {line}, column {field!r}: expected a Qualtrics ImportId. {hint}")


def read_csv(
    content: bytes, filename: str, *, fold_columns: bool = False, allow_empty_tail: bool = False,
    skip_blank_rows: bool = False, delimiter: str = ",", qualtrics_headers: bool = False,
):
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        prefix = error.object[:error.start].decode("utf-8")
        lines = re.split(r"\r\n|\r|\n", prefix)
        raise ValueError(
            f"{filename} line {len(lines)}, text column {len(lines[-1]) + 1}: "
            "invalid UTF-8; export the file as UTF-8 CSV"
        ) from error
    records = _csv_records(io.StringIO(text, newline=""), filename, delimiter)
    try:
        header_line, fields = next(records, (1, []))
    except ValueError:
        if delimiter == ",":
            _check_semicolon_header(text, filename)
        raise
    if not fields:
        raise ValueError(f"{filename} line {header_line}, column 1: missing header")
    if delimiter == "," and len(fields) == 1 and ";" in fields[0]:
        _check_semicolon_header(text, filename)
    fields = [field.strip() for field in fields]
    named_width = len(fields)
    if allow_empty_tail:
        while named_width > 1 and not fields[named_width - 1]:
            named_width -= 1
    header = []
    seen = set()
    for index, field in enumerate(fields[:named_width], 1):
        name = field.casefold() if fold_columns else field
        if not name:
            raise ValueError(f"{filename} line {header_line}, column {index}: name the header or remove the column")
        if name in seen:
            raise ValueError(
                f"{filename} line {header_line}, column {field!r}: duplicate column name; rename or remove it"
            )
        header.append(name)
        seen.add(name)
    if qualtrics_headers:
        _skip_qualtrics_headers(records, filename, header_line, fields, named_width)
    rows = []
    first_blank = None
    for line, row in records:
        if skip_blank_rows and not any(value.strip() for value in row):
            if first_blank is None:
                first_blank = line
            continue
        if len(row) < len(header):
            separator = "comma" if delimiter == "," else "semicolon"
            raise ValueError(
                f"{filename} line {line}, column {fields[len(row)]!r}: missing field; "
                f"keep a {separator}-delimited field for every header"
            )
        if len(row) > len(fields):
            hint = (
                'quote numbers that contain commas (for example, "1,250")' if delimiter == ","
                else 'quote values that contain semicolons (for example, "North; East")'
            )
            raise ValueError(
                f"{filename} line {line}, column {len(fields) + 1}: unexpected field; "
                f"remove surplus fields and {hint}"
            )
        if len(row) > named_width:
            for index, value in enumerate(row[named_width:], named_width + 1):
                if value.strip():
                    raise ValueError(f"{filename} line {line}, column {index}: name the header or clear the unnamed column")
            row = row[:named_width]
        rows.append((line, row))
    if not rows:
        if skip_blank_rows:
            line = first_blank if first_blank is not None else header_line
            raise ValueError(
                f"{filename} line {line}, column {fields[0]!r}: no data rows; re-export with at least one survey record"
            )
        raise ValueError(f"{filename} contains no data rows")
    return header_line, header, rows


def _column_indices(header, required, location: str) -> dict[str, int]:
    exact = {name: index for index, name in enumerate(header)}
    indices = {name: exact[name] for name in required if name in exact}
    claimed = set(indices.values())
    for name, label in required.items():
        if name in indices:
            continue
        matches = [index for index, field in enumerate(header) if field.casefold() == name.casefold()]
        if not matches:
            expected = ", ".join(map(repr, required.values()))
            found = ", ".join(map(repr, header))
            raise ValueError(
                f"{location}, column {label!r}: missing required column; add or rename a header. "
                f"Expected headers: {expected}. Found headers: {found}."
            )
        if len(matches) != 1 or matches[0] in claimed:
            raise ValueError(
                f"{location}, column {label!r}: ambiguous header; use distinct column names and exact spelling "
                "in the CSV headers, margins and settings"
            )
        indices[name] = matches[0]
        claimed.add(matches[0])
    return indices


def _check_label_spacing(spellings, scope, label: str, line: int, location: str) -> None:
    previous, previous_line = spellings.setdefault((*scope, label.strip()), (label, line))
    if previous != label:
        raise ValueError(
            f"{location}: {label!r} and {previous!r} (line {previous_line}) differ only in surrounding spaces; "
            "use identical labels for the same group and distinctly named labels for different groups"
        )


def _positive_csv_number(text: str, location: str, *, show_format_hint: bool = True) -> float:
    text = text.strip()
    if GROUPED_NUMBER.fullmatch(text):
        text = text.replace(",", "")
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if 0 <= value < sys.float_info.min:
        try:
            too_small = Decimal(text) > 0
        except InvalidOperation:
            too_small = False
        if too_small:
            raise ValueError(
                f"{location}: number is too small to calculate reliably; "
                "rescale the column by a common factor to use larger numbers"
            )
    if not math.isfinite(value) or value <= 0:
        hint = (
            ' and use a decimal point (write 1.25 for a decimal comma of 1,25). '
            'Quote numbers with thousands commas as in "1,250".'
            if show_format_hint else "."
        )
        raise ValueError(f"{location}: enter a finite positive number{hint}")
    return value


def read_margins(
    path: Path, *, content: bytes | None = None, fold_columns: bool = False, xlsx_labels: bool = False,
) -> dict[str, dict[str, float]]:
    filename = f"margins CSV {path.name!r}"
    header_line, header, rows = read_csv(
        path.read_bytes() if content is None else content, filename, fold_columns=True,
    )
    location = f"{filename} line {header_line}"
    required = {name: name for name in ("factor", "level", "target")}
    indices = _column_indices(header, required, location)
    margins: dict[str, dict[str, float]] = {}
    spellings = {}
    for line, row in rows:
        location = f"{filename} line {line}"
        raw_factor, level = row[indices["factor"]], row[indices["level"]]
        factor = raw_factor.strip()
        if fold_columns:
            factor = factor.casefold()
        if not factor or factor in DESIGN_FIELDS:
            raise ValueError(f"{location}, column 'factor': expected a categorical column name")
        if not level.strip():
            raise ValueError(f"{location}, column 'level': enter a category label that matches the respondent data")
        _check_label_spacing(spellings, ("factor",), raw_factor, line, f"{location}, column 'factor'")
        _check_label_spacing(spellings, ("level", factor), level, line, f"{location}, column 'level'")
        if xlsx_labels:
            for column, label in (("factor", factor), ("level", level)):
                if invalid := XLSX_INVALID_TEXT.search(label):
                    raise _xlsx_text_error(f"{location}, column {column!r}", invalid[0])
        levels = margins.setdefault(factor, {})
        if level in levels:
            raise ValueError(f"{location}, column 'level': duplicate margin for {factor} / {level}")
        levels[level] = _positive_csv_number(row[indices["target"]], f"{location}, column 'target'")
    return margins


def read_respondents(
    content: bytes, *, outcomes: list[str] | None = None, factors=(), path: Path | None = None,
    xlsx_labels=(), approved_fields=(), outcome_answers: dict[str, dict[str, str]] | None = None,
) -> pd.DataFrame:
    filename = f"respondents CSV {path.name!r}" if path is not None else "respondents CSV"
    header_line, header, rows = read_csv(content, filename, fold_columns=outcomes is not None)
    location = f"{filename} line {header_line}"
    if "weight" in header:
        raise ValueError(
            f"{location}, column 'weight': reserved for calibrated weights. "
            "Rename this column to 'base_weight' to use it as the input weight. "
            "If 'base_weight' already exists, remove or rename the extra 'weight' column."
        )
    names = {"outcome": "outcome"} if outcomes is None else {name.casefold(): name for name in outcomes}
    answer_codes = outcome_answers or {}
    categorical = ("stratum", "psu", *factors)
    required = {**{name: name for name in (*categorical, "base_weight")}, **names}
    indices = _column_indices(header, required, location)
    for name, index in indices.items():
        header[index] = name
    base = indices["base_weight"]
    stratum = indices["stratum"]
    spellings = {}
    for line, row in rows:
        location = f"{filename} line {line}"
        row[base] = _positive_csv_number(row[base], f"{location}, column 'base_weight'")
        for name in categorical:
            label = row[indices[name]]
            if not label.strip():
                raise ValueError(f"{location}, column {name!r}: enter a category label using the source data")
            if name in approved_fields and label != label.strip():
                raise ValueError(
                    f"{location}, column {name!r}: match an approved_levels label exactly, including spaces"
                )
            scope = (name, row[stratum]) if name == "psu" else (name,)
            _check_label_spacing(spellings, scope, label, line, f"{location}, column {name!r}")
        for name in xlsx_labels:
            if invalid := XLSX_INVALID_TEXT.search(row[indices[name]]):
                raise _xlsx_text_error(f"{location}, column {name!r}", invalid[0])
        for name, label in names.items():
            index = indices[name]
            value = row[index].strip()
            if not value:
                row[index] = math.nan
                continue
            if label in answer_codes:
                decoded = answer_codes[label].get(value.casefold())
                if decoded is None:
                    raise ValueError(
                        f"{location}, column {label!r}: answer code {value!r} is missing from outcome_answers. "
                        "Check the source codebook and add it to yes, no or exclude."
                    )
                row[index] = float(decoded) if decoded else math.nan
                continue
            try:
                exact = Decimal(value)
                if exact.is_finite() and exact in (0, 1):
                    row[index] = float(value)
                    continue
            except (InvalidOperation, ValueError):
                pass
            raise ValueError(
                f"{location}, column {label!r}: enter exactly 0 or 1 or leave the field blank. "
                "For Yes/No responses, recode Yes as 1 and No as 0. "
                "Clear any missing-answer codes before exporting."
            )
    return pd.DataFrame([row for _, row in rows], columns=header)


def _domain(entry, *, fold_columns: bool = False) -> tuple[str, ...]:
    names = [entry] if isinstance(entry, str) else entry
    if fold_columns and isinstance(names, list):
        names = [name.strip().casefold() if isinstance(name, str) else name for name in names]
    if (
        not isinstance(names, list) or not names
        or any(not isinstance(name, str) or not name.strip() or name in DESIGN_FIELDS for name in names)
        or len(names) != len(set(names))
    ):
        raise ValueError("each domain must use distinct categorical column names")
    return tuple(names)


def _weighting(raw: dict) -> str:
    if not isinstance(raw, dict):
        raise ValueError("report settings must be a JSON object")
    mode = raw.get("weighting", "raking")
    if mode not in ("raking", "supplied"):
        raise ValueError("weighting must be raking or supplied")
    return mode


def _unique_settings_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    settings = {}
    for key, value in pairs:
        if key in settings:
            raise ValueError(f"Duplicate report settings key {key!r}. Use it once per JSON object.")
        settings[key] = value
    return settings


def _display_value(raw: dict, name: str, default: str | None = None) -> str:
    value = raw.get(name, default)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
        raise ValueError(f"report setting {name} must be text of 1 to 160 characters")
    return value.strip()


def _parse_outcomes(raw) -> list[str]:
    if not isinstance(raw, list) or not raw or any(
        not isinstance(name, str) or not name.strip() or len(name.strip()) > 160 for name in raw
    ):
        raise ValueError("outcomes must be a nonempty array of column names up to 160 characters")
    names = [name.strip() for name in raw]
    columns = [name.casefold() for name in names]
    if set(columns) & (DESIGN_FIELDS - {"outcome"}):
        raise ValueError("outcomes cannot use reserved survey design columns")
    if len(set(columns)) != len(names) or len({spreadsheet_text(name) for name in names}) != len(names):
        raise ValueError("outcomes must identify distinct columns and CSV labels")
    return names


def parse_settings(raw: dict, margins: dict | None) -> tuple[dict, tuple, str, ReliabilityRules]:
    weighting = _weighting(raw)
    unknown = set(raw) - SETTING_FIELDS
    if unknown:
        raise ValueError(f"unsupported report settings: {', '.join(sorted(unknown))}")
    wave = "outcomes" in raw
    metadata = {name: _display_value(raw, name) for name in DISPLAY_FIELDS}
    metadata["weighting"] = weighting
    if weighting == "raking":
        if not margins:
            raise ValueError("raking requires population margins")
        metadata["margins_source"] = _display_value(raw, "margins_source")
        if "weights_source" in raw:
            metadata["weights_source"] = _display_value(raw, "weights_source")
    else:
        if margins is not None or "margins_source" in raw:
            raise ValueError("population margins and margins_source are only used with raking")
        metadata["weights_source"] = _display_value(raw, "weights_source", "Client-supplied final weights")
    notes = raw.get("analysis_notes", [])
    if not isinstance(notes, list) or any(
        not isinstance(note, str) or not note.strip() or len(note) > 400 for note in notes
    ):
        raise ValueError("analysis_notes must be an array of nonempty strings up to 400 characters")
    metadata["analysis_notes"] = notes
    board_note = raw.get("board_note")
    if board_note is not None:
        if not isinstance(board_note, str) or not board_note.strip() or len(board_note) > 325:
            raise ValueError("board_note must be nonempty text up to 325 characters")
        metadata["board_note"] = board_note.strip()
    raw_domains = raw.get("domains", list(margins or {}))
    if not isinstance(raw_domains, list) or (weighting == "raking" and not raw_domains):
        raise ValueError("domains must be an array of column names or arrays and cannot be empty with raking")
    domains = [_domain(entry, fold_columns=wave) for entry in raw_domains]
    if len(domains) != len(set(domains)):
        raise ValueError("report settings contain duplicate domains")
    factors = {factor for domain in domains for factor in domain}
    if wave:
        outcomes = _parse_outcomes(raw["outcomes"])
        if {name.casefold() for name in outcomes} & (factors | set(margins or {})):
            raise ValueError("outcome columns cannot also be reporting domains or calibration factors")
        metadata["outcomes"] = outcomes
    if "outcome_definitions" in raw:
        definitions = raw["outcome_definitions"]
        names = set(metadata.get("outcomes", [metadata["title"]]))
        if not isinstance(definitions, dict) or definitions.keys() - names:
            raise ValueError("outcome_definitions must be an object keyed by the configured outcome names.")
        if any(not isinstance(value, str) or not value.strip() or len(value.strip()) > 400 for value in definitions.values()):
            raise ValueError("outcome_definitions values must be text of 1 to 400 characters.")
        metadata["outcome_definitions"] = {name: value.strip() for name, value in definitions.items()}
    chart = None
    if "chart_table" in raw:
        chart = _domain(raw["chart_table"], fold_columns=wave)
        if chart not in domains:
            raise ValueError("chart_table must match a requested domain in the same factor order")
    elif domains:
        chart = ("age_group",) if ("age_group",) in domains else domains[0]
    if chart is not None:
        metadata["chart_table_id"] = table_identity(chart)
    disclosure = raw.get("disclosure")
    if disclosure not in ("precision", "complementary"):
        raise ValueError("Choose a disclosure policy explicitly by specifying precision or complementary.")
    metadata["disclosure"] = disclosure
    profile = raw.get("release_profile", "standard")
    if profile not in ("standard", "confidential"):
        raise ValueError("release_profile must be standard or confidential")
    if profile == "confidential" and disclosure != "complementary":
        raise ValueError("The confidential release profile requires complementary disclosure.")
    metadata["release_profile"] = profile
    if profile == "confidential":
        approved = raw.get("approved_levels", {})
        if wave and isinstance(approved, dict):
            normalized = {key.strip().casefold(): value for key, value in approved.items()}
            if len(normalized) != len(approved):
                raise ValueError("approved_levels contains duplicate reporting dimensions")
            approved = normalized
        if not isinstance(approved, dict) or set(approved) != factors:
            raise ValueError("approved_levels must be an object covering each confidential reporting dimension exactly.")
        metadata["approved_levels"] = approved
    elif "approved_levels" in raw:
        raise ValueError("approved_levels is available with the confidential release profile.")
    lonely = raw.get("lonely_psu", "fail")
    if lonely not in ("fail", "average"):
        raise ValueError("lonely_psu must be fail or average")
    values = raw.get("reliability", {})
    available = {field.name for field in dataclasses.fields(ReliabilityRules)}
    if not isinstance(values, dict) or set(values) - available:
        raise ValueError(f"unsupported reliability settings; use {', '.join(sorted(available))}")
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in values.values()):
        raise ValueError("reliability thresholds must be numbers")
    groups = tuple(domain[0] if len(domain) == 1 else domain for domain in domains)
    return metadata, groups, lonely, ReliabilityRules(**values)


def demo_settings(provenance: dict) -> dict:
    return {
        "title": provenance["outcome_label"],
        "population": provenance["population_label"],
        "period": str(provenance["year"]),
        "survey_source": "CDC Behavioral Risk Factor Surveillance System, 2024",
        "margins_source": "U.S. Census Bureau, Vintage 2024 civilian population estimates",
        "disclosure": "precision",
        "domains": [
            "age_group", "sex", ["age_group", "sex"],
            "race_ethnicity", ["age_group", "race_ethnicity"],
        ],
        "lonely_psu": "average",
        "board_note": (
            "The Census civilian controls can include adults in institutions. "
            "Intervals show sampling uncertainty. Use the crosstabs to check "
            "subgroup coverage and the reasons for withholding estimates."
        ),
        "analysis_notes": [
            "The survey covers noninstitutionalized adults. The civilian population controls can include institutional residents.",
            "The demo rakes the CDC pre-raking design weights to age and sex. CDC uses additional controls for its published weights.",
            "Race and ethnicity are reporting domains. They are excluded from the calibration controls.",
        ],
    }


def spreadsheet_text(value: str) -> str:
    if value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_estimates(rows: list, path: Path) -> None:
    records = [dataclasses.asdict(row) if dataclasses.is_dataclass(row) else dict(row) for row in rows]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        for record in records:
            record["reasons"] = " | ".join(record["reasons"])
            if record["status"] != "publishable":
                record.update(dict.fromkeys(ESTIMATE_FIELDS))
            writer.writerow({
                key: spreadsheet_text(value) if isinstance(value, str) else value
                for key, value in record.items()
            })


def _calibrate(frame: pd.DataFrame, margins: dict, metadata: dict) -> tuple[pd.DataFrame, dict]:
    result = rake(frame, margins, **CALIBRATION_OPTIONS)
    with np.errstate(over="ignore"):
        factors = result.data["weight"] / result.data["base_weight"]
    if not np.isfinite(factors).all() or factors.le(0).any():
        raise ValueError("Some weight adjustment factors exceed the numeric range. Check starting weights.")
    adjustments = {
        name: float(value) for name, value in zip(
            ("min", "p05", "median", "p95", "max"),
            factors.quantile([0, 0.05, 0.5, 0.95, 1]),
        )
    }
    metadata["calibration"] = [
        {**dataclasses.asdict(item), "calibrated": item.after} for item in result.balance
    ]
    metadata["weight_adjustments"] = adjustments
    return result.data, {
        "method": "raking",
        **CALIBRATION_OPTIONS,
        "iterations": result.iterations,
        "max_relative_error": result.max_relative_error,
        "adjustment_factors": adjustments,
    }


def _validate_diagnostics_destination(path: Path, output: Path, profile: str) -> None:
    if profile != "confidential":
        raise ValueError("--analyst-diagnostics requires the confidential release profile.")
    if os.path.lexists(path):
        raise ValueError("The analyst diagnostics path already exists.")
    target, bundle = path.resolve(), output.resolve()
    if target == bundle or target in bundle.parents or bundle in target.parents:
        raise ValueError("The analyst diagnostics file must be outside the public bundle.")


def _write_analyst_diagnostics(path: Path, payload: dict) -> os.stat_result:
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".survey-private-", dir=path.parent, delete=False,
        ) as stream:
            stage = Path(stream.name)
            json.dump(payload, stream, indent=2, allow_nan=False)
            stream.write("\n")
        # A hard link publishes the complete owner-only file and fails if the target exists.
        os.link(stage, path)
        return stage.stat()
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)


def _require_new_output(output: Path) -> None:
    if os.path.lexists(output):
        raise ValueError(f"output directory already exists at {str(output)!r}. Pass --output with a new path.")


def build_bundle(
    frame: pd.DataFrame,
    margins: dict | None,
    settings: tuple[dict, tuple, str, ReliabilityRules],
    inputs: dict,
    output: Path,
    *,
    analyst_diagnostics: Path | None = None,
    formats: frozenset[str] = DEFAULT_FORMATS,
) -> dict:
    metadata, domains, lonely, rules = settings
    profile = metadata["release_profile"]
    approved_levels = metadata.pop("approved_levels", None)
    if analyst_diagnostics is not None:
        _validate_diagnostics_destination(analyst_diagnostics, output, profile)
    # Raking can report unmatched target levels. Run the non-disclosing approval
    # check first when a reporting dimension is also a calibration control.
    if approved_levels is not None and margins is not None:
        validate_approved_levels(frame, approved_levels)
    weighted, calibration = _calibrate(frame, margins, metadata) if margins is not None else (frame, None)
    disclosure = metadata["disclosure"]
    outcomes = metadata.get("outcomes")
    public_rows = []
    diagnostic_cells = []
    for outcome in outcomes or [None]:
        data = weighted if outcome is None else weighted.assign(outcome=weighted[outcome.casefold()])
        raw_rows = estimate_crosstabs(
            data, domains=domains, margins=margins, rules=rules, lonely_psu=lonely,
            approved_levels=approved_levels,
        )
        rows = apply_complementary_suppression(data, raw_rows) if disclosure == "complementary" else raw_rows
        records = (
            redact_confidential_rows(rows) if profile == "confidential" else [dataclasses.asdict(row) for row in rows]
        )
        if outcome is not None:
            for record in records:
                record["outcome"] = outcome
        public_rows.extend(records)
        if analyst_diagnostics is not None:
            for raw, screened in zip(raw_rows, rows):
                record = {**dataclasses.asdict(raw), "release_status": screened.status, "release_reasons": screened.reasons}
                if outcome is not None:
                    record["outcome"] = outcome
                diagnostic_cells.append(record)
    if disclosure == "complementary":
        disclosure_note = (
            "Complementary suppression screens exact recovery of withheld weighted numerators assuming "
            "the displayed rates and their weighted bases are known."
        )
        if outcomes is not None:
            disclosure_note += " The screen is run separately for each outcome."
    else:
        disclosure_note = (
            "Precision flags screen statistical reliability. Overlapping displayed cells can reveal "
            "some withheld estimates by differencing."
        )
    sizes = frame[["stratum", "psu"]].drop_duplicates().groupby("stratum").size()
    rule_values = dataclasses.asdict(rules)
    public_notes = [
        *metadata["analysis_notes"],
        (
            "Screening requires at least "
            f"{rule_values['min_n']} responses, {rule_values['min_effective_n']:g} effective responses "
            f"and {rule_values['min_degrees_of_freedom']} domain design degrees of freedom. "
            "The maximum untrimmed interval width in percentage points is "
            f"{100 * rule_values['max_ci_width']:g}."
        ),
        disclosure_note,
    ]
    metadata.update(
        confidence_level=0.95,
        analysis_notes=[
            *public_notes,
            (
                f"Singleton PSU policy is {lonely}. The input design has "
                f"{int(sizes.eq(1).sum())} singleton strata."
            ),
        ],
    )
    manifest = {
        "format_version": 5 if outcomes is not None else 4,
        "software": {"name": "civic-survey-reports", "version": version("civic-survey-reports")},
        "analysis": {
            "domains": [[domain] if isinstance(domain, str) else list(domain) for domain in domains],
            "chart_table": json.loads(metadata.get("chart_table_id", "null")),
            "weighting": metadata["weighting"],
            "disclosure": disclosure,
            "release_profile": profile,
            "confidence_level": metadata["confidence_level"],
        },
        "report": metadata,
        "inputs": inputs,
        "design": {
            "respondents": len(frame),
            "strata": len(sizes),
            "psus": int(sizes.sum()),
            "singleton_strata": int(sizes.eq(1).sum()),
            "lonely_psu": lonely,
        },
        "calibration": calibration,
        "release_rules": rule_values,
    }
    if outcomes is not None:
        manifest["analysis"]["outcomes"] = outcomes
    diagnostics = None
    if analyst_diagnostics is not None:
        diagnostics = {
            **manifest,
            "format_version": 1,
            "artifact_type": "private_analyst_diagnostics",
            "analysis": {**manifest["analysis"], "approved_levels": approved_levels},
            "cells": diagnostic_cells,
        }
    if profile == "confidential":
        metadata = {key: value for key, value in metadata.items() if key not in ("calibration", "weight_adjustments")}
        metadata["analysis_notes"] = [
            *public_notes,
            "The confidential profile omits support counts and cell-specific diagnostic reasons.",
        ]
        manifest.update(
            report=metadata,
            inputs={},
            design={"lonely_psu": lonely},
            calibration={"method": "raking"} if calibration is not None else None,
        )
    counts = Counter(row["status"] for row in public_rows)
    manifest["cell_counts"] = dict(sorted(counts.items()))

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".survey-", dir=output.parent) as staging:
        bundle = Path(staging) / "report"
        bundle.mkdir()
        artifacts = []
        if formats & {"xlsx", "pdf", "html"}:
            report_paths = write_reports(
                public_rows, metadata, bundle,
                include_html="html" in formats, include_pdf="pdf" in formats, include_xlsx="xlsx" in formats,
            )
            artifacts.extend(report_paths.values())
        if "csv" in formats:
            estimates = bundle / "estimates.csv"
            write_estimates(public_rows, estimates)
            artifacts.append(estimates)
        manifest["artifacts"] = [
            {"file": path.name, **fingerprint(path.read_bytes())}
            for path in sorted(artifacts, key=lambda path: path.name)
        ]
        (bundle / "manifest.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        _require_new_output(output)
        diagnostics_stat = None
        if analyst_diagnostics is not None and diagnostics is not None:
            diagnostics_stat = _write_analyst_diagnostics(analyst_diagnostics, diagnostics)
        try:
            bundle.rename(output)
        except OSError:
            if diagnostics_stat is not None:
                try:
                    if os.path.samestat(analyst_diagnostics.lstat(), diagnostics_stat):
                        analyst_diagnostics.unlink()
                except FileNotFoundError:
                    pass
            raise
    return manifest


def _parse_formats(value: str) -> frozenset[str]:
    formats = frozenset(name.strip().casefold() for name in value.split(","))
    help_text = "use a comma-separated list of xlsx, csv, pdf or html"
    if "" in formats:
        raise argparse.ArgumentTypeError(f"empty format; {help_text}")
    unknown = formats - DEFAULT_FORMATS
    if unknown:
        names = ", ".join(repr(name) for name in sorted(unknown))
        raise argparse.ArgumentTypeError(f"unknown format {names}; {help_text}")
    return formats


def _print_console(message: str, *, file=None) -> None:
    stream = sys.stdout if file is None else file
    if stream.encoding:
        message = message.encode(stream.encoding, errors="backslashreplace").decode(stream.encoding)
    print(message, file=stream)


def _add_vendor_comparison_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--earlier", type=Path, help="earlier report directory with estimates.csv")
    parser.add_argument("--confirm-comparable", action="store_true", help="confirm comparability with the earlier wave")
    parser.add_argument("--group-labels", type=Path, help="CSV of group codes and names for the comparison")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="run the official-data Washington case study")
    demo.add_argument("--cache", type=Path, default=Path(".survey-cache"), help="public input cache")
    demo.add_argument("--offline", action="store_true", help="use complete cached source files")
    demo.add_argument("--output", type=Path, default=Path("output/demo"), help="output directory that does not exist yet")
    comparison = commands.add_parser("compare-waves", help="compare published estimates from two waves")
    comparison.add_argument("--earlier", required=True, type=Path, help="earlier report directory with estimates.csv")
    comparison.add_argument("--later", required=True, type=Path, help="later report directory with estimates.csv")
    comparison.add_argument(
        "--confirm-comparable", action="store_true", required=True,
        help="confirm that the populations, outcomes, groups and methods are comparable",
    )
    comparison.add_argument(
        "--verify-estimates", action="store_true", help="check each estimates.csv against its own manifest",
    )
    # Accept the former option in saved commands. Excel always includes the summary.
    comparison.add_argument("--monthly-summary", action="store_true", help=argparse.SUPPRESS)
    comparison.add_argument("--handoff", action="store_true", help="include source and screening details in Excel")
    comparison.add_argument("--group-labels", type=Path, help="CSV of group codes and names for an Excel handoff")
    comparison.add_argument("--output", required=True, type=Path, help="new .csv or .xlsx file")
    initializer = commands.add_parser("init-config", help="draft vendor JSON and list the CSV's distinct values")
    initializer.add_argument("--input", required=True, type=Path, help="local vendor CSV")
    initializer.add_argument("--output", type=Path, help="new settings JSON file (default: standard output)")
    initializer.add_argument("--date-order", choices=("mdy", "dmy"), help="order for numeric dates")
    initializer.add_argument("--delimiter", choices=("comma", "semicolon"), default="comma", help="CSV field separator")
    initializer.add_argument("--decimal", choices=("point", "comma"), default="point", help="mark in vendor numbers")
    initializer.add_argument("--export-format", choices=("flat", "qualtrics"), default="flat", help="vendor CSV header layout")
    initializer.add_argument("--domain", help="source header for the report breakdown (defaults to a detected ward)")
    initializer.add_argument("--outcome", help="source column to report (defaults to a header named outcome, if present)")
    initializer.add_argument("--yes", action="append", help="answer code to count as yes (repeat for each code)")
    initializer.add_argument("--no", action="append", help="answer code to count as no (repeat for each code)")
    initializer.add_argument("--exclude", action="append", help="answer code to exclude (repeat for each code)")
    monthly = commands.add_parser("run-month", help="prepare and report a month from a vendor export")
    monthly.add_argument("--input", required=True, type=Path, help="local vendor CSV")
    monthly.add_argument("--config", required=True, type=Path, help="reusable vendor mapping and report settings JSON")
    monthly.add_argument("--month", required=True, help="reporting month in YYYY-MM form")
    _add_vendor_comparison_options(monthly)
    monthly.add_argument("--comparison-only", action="store_true", help="write only the comparison workbook")
    monthly.add_argument("--output", required=True, type=Path, help="new output directory or .xlsx file with --comparison-only")
    weekly = commands.add_parser("run-week", help="prepare and report seven days from a vendor export")
    weekly.add_argument("--input", required=True, type=Path, help="local vendor CSV")
    weekly.add_argument("--config", required=True, type=Path, help="reusable vendor mapping and report settings JSON")
    weekly.add_argument("--week-of", required=True, help="first of seven included dates in YYYY-MM-DD form")
    _add_vendor_comparison_options(weekly)
    weekly.add_argument("--output", required=True, type=Path, help="new output directory")
    for command, help_text in (
        ("run", "run a survey wave from local CSV files"),
        ("run-wave", "report multiple binary outcomes from one survey wave"),
    ):
        custom = commands.add_parser(command, help=help_text)
        custom.add_argument("--input", required=True, type=Path, help="respondent CSV")
        custom.add_argument("--margins", type=Path, help="population control CSV (required for raking)")
        custom.add_argument("--config", required=True, type=Path, help="report settings JSON")
        custom.add_argument("--output", required=True, type=Path, help="output directory that does not exist yet")
        custom.add_argument("--analyst-diagnostics", type=Path, help="new private JSON file outside the public bundle")
        custom.add_argument(
            "--formats", type=_parse_formats, metavar="LIST",
            help="comma-separated output formats: xlsx, csv, pdf, html (default: all)",
        )
    args = parser.parse_args(argv)
    formats = getattr(args, "formats", None)
    try:
        if args.command == "compare-waves":
            from .comparison import compare_waves

            paired, total, outcomes = compare_waves(
                args.earlier, args.later, args.output, monthly_summary=args.monthly_summary,
                handoff=args.handoff, group_labels=args.group_labels, verify_estimates=args.verify_estimates,
            )
            if args.verify_estimates:
                print("Verified both estimate CSVs against their manifests.")
            label = "outcome" if outcomes == 1 else "outcomes"
            print(f"Compared {paired} of {total} cells across {outcomes} {label}.")
            _print_console(f"Wrote {args.output}.")
            return 0
        if args.command == "init-config":
            from .vendor import init_vendor_config

            answers = {key: getattr(args, key) for key in ("yes", "no", "exclude") if getattr(args, key)}
            settings, inventory, notes = init_vendor_config(
                args.input, date_order=args.date_order, outcome=args.outcome, answers=answers, domain=args.domain,
                delimiter=args.delimiter, decimal=args.decimal, export_format=args.export_format,
            )
            # Redirected settings must be valid UTF-8 even if stdout uses a legacy code page.
            ascii_only = args.output is None and codecs.lookup(sys.stdout.encoding or "utf-8").name != "utf-8"
            content = json.dumps(settings, ensure_ascii=ascii_only, indent=2) + "\n"
            if args.output is None:
                print(content, end="")
            else:
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(content)
            mapping = {"date_column": settings["date_column"], **settings["columns"]}
            if settings["outcomes"]:
                mapping["outcome"] = next(iter(settings["outcomes"]))
            selected = ", ".join(f"{role}={json.dumps(name, ensure_ascii=False)}" for role, name in mapping.items() if name)
            if selected:
                _print_console(f"Selected columns: {selected}.", file=sys.stderr)
            for note in notes:
                _print_console(note, file=sys.stderr)
            print("Distinct CSV values (including blanks):", file=sys.stderr)
            for name, values in inventory.items():
                _print_console(
                    f"{json.dumps(name, ensure_ascii=False)}: {json.dumps(values, ensure_ascii=False)}", file=sys.stderr,
                )
            return 0
        if args.command in ("run-month", "run-week"):
            from .monthly import run_month, run_vendor_wave
            from .vendor import VendorPeriod

            comparison_only = args.command == "run-month" and args.comparison_only
            comparison_options = {
                "earlier": args.earlier, "confirm_comparable": args.confirm_comparable, "group_labels": args.group_labels,
            }
            if args.command == "run-month":
                period_label = args.month
                counts, compared = run_month(
                    args.input, args.config, args.month, args.output,
                    comparison_only=comparison_only, **comparison_options,
                )
            else:
                period = VendorPeriod.for_week(args.week_of)
                period_label = period.label
                counts, compared = run_vendor_wave(args.input, args.config, period, args.output, **comparison_options)
            if compared is not None:
                paired, total, outcomes = compared
                label = "outcome" if outcomes == 1 else "outcomes"
                print(f"Compared {paired} of {total} cells across {outcomes} {label}.")
            elif not counts:
                print(f"Prepared the {period_label} wave.")
            for outcome, count in counts.items():
                label = "response" if count == 1 else "responses"
                _print_console(f"{outcome} had {count:,} valid {label} in {period_label}.")
            if comparison_only:
                _print_console(f"Wrote {args.output}.")
                return 0
            if compared is not None:
                _print_console(f"Wrote {args.output / 'comparison.xlsx'}.")
            _print_console(f"Wrote {args.output / 'respondents.csv'} and the report in {args.output / 'report'}.")
            return 0
        _require_new_output(args.output)
        if args.command == "demo":
            from .sources import load_demo

            frame, margins, inputs = load_demo(args.cache, offline=args.offline)
            settings = parse_settings(demo_settings(inputs), margins)
        else:
            config = args.config.read_bytes()
            raw = json.loads(config, object_pairs_hook=_unique_settings_object)
            weighting = _weighting(raw)
            wave = args.command == "run-wave"
            if wave and "outcomes" not in raw:
                raise ValueError("run-wave requires the outcomes setting")
            if not wave and "outcomes" in raw:
                raise ValueError("Use run-wave with the outcomes setting")
            if not wave and "outcome_answers" in raw:
                raise ValueError("Use run-wave with the outcome_answers setting")
            declared_answers = raw.pop("outcome_answers", {})
            if weighting == "raking" and args.margins is None:
                raise ValueError("--margins is required with raking")
            if weighting == "supplied" and args.margins is not None:
                raise ValueError("--margins is only used with raking")
            xlsx = "xlsx" in (formats or DEFAULT_FORMATS)
            visible_categories = xlsx and raw.get("release_profile") != "confidential"
            inputs = {"settings": fingerprint(config)}
            margins = None
            if args.margins is not None:
                controls = args.margins.read_bytes()
                margins = read_margins(
                    args.margins, content=controls, fold_columns=wave,
                    xlsx_labels=visible_categories,
                )
                inputs["controls"] = fingerprint(controls)
            settings = parse_settings(raw, margins)
            metadata, domains, _, _ = settings
            if not isinstance(declared_answers, dict) or declared_answers.keys() - set(metadata.get("outcomes", ())):
                raise ValueError("outcome_answers must be an object keyed by the configured outcome names.")
            outcome_answers = {
                name: parse_answer_codes(codes, f"outcome_answers.{name}")
                for name, codes in declared_answers.items()
            }
            if xlsx:
                _validate_xlsx_settings(config, args.config.name)
            factors = dict.fromkeys(margins or {})
            reporting_factors = dict.fromkeys(
                factor for domain in domains for factor in ((domain,) if isinstance(domain, str) else domain)
            )
            xlsx_labels = reporting_factors if visible_categories else ()
            factors.update(reporting_factors)
            respondents = args.input.read_bytes()
            frame = read_respondents(
                respondents, outcomes=metadata.get("outcomes"), factors=factors,
                path=args.input,
                xlsx_labels=xlsx_labels, approved_fields=metadata.get("approved_levels", ()),
                outcome_answers=outcome_answers,
            )
            inputs = {"respondents": {**fingerprint(respondents), "rows": len(frame)}, **inputs}
        manifest = build_bundle(
            frame, margins, settings, inputs, args.output,
            analyst_diagnostics=getattr(args, "analyst_diagnostics", None),
            formats=formats or DEFAULT_FORMATS,
        )
    except (csv.Error, OSError, RuntimeError, ValueError) as error:
        _print_console(f"civic-survey: {error}", file=sys.stderr)
        return 2
    kept = manifest["cell_counts"].get("publishable", 0)
    total = sum(manifest["cell_counts"].values())
    cells = "cell" if total == 1 else "cells"
    analysis = manifest["analysis"]
    outcomes = analysis.get("outcomes", [])
    multi_outcome = len(outcomes) > 1
    scope = f" across {len(outcomes)} outcomes" if multi_outcome else ""
    if analysis["release_profile"] == "confidential":
        screening = "Confidential screening"
    elif analysis["disclosure"] == "complementary":
        screening = "Precision and disclosure screening"
    else:
        screening = "Precision screening"
    artifacts = {item["file"] for item in manifest["artifacts"]}
    estimates = next(
        name for name in ("crosstabs.xlsx", "estimates.csv", "crosstabs.html", "crosstabs.pdf")
        if name in artifacts
    )
    print(f"{screening} kept {kept} of {total} {cells}{scope}.")
    _print_console(f"Open {args.output / estimates} to review the estimates.")
    print("Public sharing requires a separate disclosure review.")
    if multi_outcome and artifacts & {"board-summary.html", "board-summary.pdf"}:
        _print_console(f"The board brief covers only the first outcome, {outcomes[0]!r}.")
    _print_console(f"See {args.output / 'manifest.json'} for the file list.")
    return 0
