"""Command-line entry points for the public case study and recurring reports."""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import io
import json
import math
import os
import sys
import tempfile
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from .disclosure import ESTIMATE_FIELDS, apply_complementary_suppression, redact_confidential_rows
from .reports import write_reports
from .statistics import ReliabilityRules, estimate_crosstabs, rake, table_identity, validate_approved_levels


DESIGN_FIELDS = {"stratum", "psu", "base_weight", "outcome", "weight"}
DISPLAY_FIELDS = ("title", "population", "period", "survey_source")
SETTING_FIELDS = set(DISPLAY_FIELDS) | {
    "domains", "lonely_psu", "reliability", "analysis_notes", "board_note", "chart_table", "disclosure",
    "weighting", "margins_source", "weights_source", "release_profile", "approved_levels",
}
CALIBRATION_OPTIONS = {"tolerance": 1e-9, "max_iterations": 1000}


def fingerprint(content: bytes) -> dict:
    return {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def read_csv(content: bytes, filename: str) -> tuple[list[str], list[list[str]]]:
    stream = io.StringIO(content.decode("utf-8-sig"), newline="")
    reader = csv.reader(stream, strict=True)
    header = [field.strip() for field in next(reader, [])]
    if not header or "" in header or len(header) != len(set(header)):
        raise ValueError(f"{filename} needs unique, nonempty column names")
    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(header):
            raise ValueError(f"{filename} line {reader.line_num} has the wrong number of fields")
        rows.append([field.strip() for field in row])
    if not rows:
        raise ValueError(f"{filename} contains no data rows")
    return header, rows


def read_margins(path: Path, *, content: bytes | None = None) -> dict[str, dict[str, float]]:
    header, rows = read_csv(path.read_bytes() if content is None else content, "margins CSV")
    if set(header) != {"factor", "level", "target"}:
        raise ValueError("margins CSV columns must be factor, level, target")
    margins: dict[str, dict[str, float]] = {}
    for row in rows:
        record = dict(zip(header, row))
        factor, level = record["factor"], record["level"]
        if not factor or not level or factor in DESIGN_FIELDS:
            raise ValueError("margins must use nonempty categorical factors and levels")
        levels = margins.setdefault(factor, {})
        if level in levels:
            raise ValueError(f"duplicate margin for {factor} / {level}")
        target = float(record["target"])
        if not math.isfinite(target) or target <= 0:
            raise ValueError("population targets must be finite and positive")
        levels[level] = target
    return margins


def read_respondents(content: bytes) -> pd.DataFrame:
    header, rows = read_csv(content, "respondents CSV")
    required = DESIGN_FIELDS - {"weight"}
    if not required.issubset(header) or "weight" in header:
        raise ValueError("respondents CSV needs stratum, psu, base_weight and outcome; weight is reserved")
    frame = pd.DataFrame(rows, columns=header)
    for name in ("base_weight", "outcome"):
        frame[name] = pd.to_numeric(frame[name], errors="raise")
    return frame


def _domain(entry) -> tuple[str, ...]:
    names = [entry] if isinstance(entry, str) else entry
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


def parse_settings(raw: dict, margins: dict | None) -> tuple[dict, tuple, str, ReliabilityRules]:
    weighting = _weighting(raw)
    unknown = set(raw) - SETTING_FIELDS
    if unknown:
        raise ValueError(f"unsupported report settings: {', '.join(sorted(unknown))}")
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
    domains = [_domain(entry) for entry in raw_domains]
    if len(domains) != len(set(domains)):
        raise ValueError("report settings contain duplicate domains")
    chart = None
    if "chart_table" in raw:
        chart = _domain(raw["chart_table"])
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
        factors = {factor for domain in domains for factor in domain}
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


def build_bundle(
    frame: pd.DataFrame,
    margins: dict | None,
    settings: dict,
    inputs: dict,
    output: Path,
    *,
    analyst_diagnostics: Path | None = None,
) -> dict:
    metadata, domains, lonely, rules = parse_settings(settings, margins)
    profile = metadata["release_profile"]
    approved_levels = metadata.pop("approved_levels", None)
    if analyst_diagnostics is not None:
        _validate_diagnostics_destination(analyst_diagnostics, output, profile)
    # Raking can report unmatched target levels. Run the non-disclosing approval
    # check first when a reporting dimension is also a calibration control.
    if approved_levels is not None and margins is not None:
        validate_approved_levels(frame, approved_levels)
    weighted, calibration = _calibrate(frame, margins, metadata) if margins is not None else (frame, None)
    raw_rows = estimate_crosstabs(
        weighted, domains=domains, margins=margins, rules=rules, lonely_psu=lonely,
        approved_levels=approved_levels,
    )
    rows = raw_rows
    disclosure = metadata["disclosure"]
    if disclosure == "complementary":
        rows = apply_complementary_suppression(weighted, rows)
        disclosure_note = (
            "Complementary suppression screens exact recovery of withheld weighted numerators assuming "
            "the released rates and their weighted bases are known. Confidential releases require a separate disclosure review."
        )
    else:
        disclosure_note = (
            "Precision flags screen statistical reliability. Overlapping published cells can reveal "
            "some withheld estimates by differencing."
        )
    sizes = frame[["stratum", "psu"]].drop_duplicates().groupby("stratum").size()
    rule_values = dataclasses.asdict(rules)
    public_notes = [
        *metadata["analysis_notes"],
        (
            "Publication requires at least "
            f"{rule_values['min_n']} responses, {rule_values['min_effective_n']:g} effective responses "
            f"and {rule_values['min_degrees_of_freedom']} domain design degrees of freedom. "
            f"The maximum untrimmed interval width is {100 * rule_values['max_ci_width']:g}%."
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
        "format_version": 4,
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
    diagnostics = None
    if analyst_diagnostics is not None:
        diagnostics = {
            **manifest,
            "format_version": 1,
            "artifact_type": "private_analyst_diagnostics",
            "analysis": {**manifest["analysis"], "approved_levels": approved_levels},
            "cells": [
                {**dataclasses.asdict(raw), "release_status": screened.status, "release_reasons": screened.reasons}
                for raw, screened in zip(raw_rows, rows)
            ],
        }
    if profile == "confidential":
        public_rows = redact_confidential_rows(rows)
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
    else:
        public_rows = [dataclasses.asdict(row) for row in rows]
    counts = Counter(row["status"] for row in public_rows)
    manifest["cell_counts"] = dict(sorted(counts.items()))

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".survey-", dir=output.parent) as staging:
        bundle = Path(staging) / "report"
        bundle.mkdir()
        report_paths = write_reports(public_rows, metadata, bundle, include_html=True)
        estimates = bundle / "estimates.csv"
        write_estimates(public_rows, estimates)
        artifacts = sorted([*report_paths.values(), estimates], key=lambda path: path.name)
        manifest["artifacts"] = [
            {"file": path.name, **fingerprint(path.read_bytes())}
            for path in artifacts
        ]
        (bundle / "manifest.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        if os.path.lexists(output):
            raise ValueError("output directory already exists; choose a new directory")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="run the official-data Washington case study")
    demo.add_argument("--cache", type=Path, default=Path(".survey-cache"), help="public input cache")
    demo.add_argument("--offline", action="store_true", help="use complete cached source files")
    demo.add_argument("--output", type=Path, default=Path("output/demo"))
    custom = commands.add_parser("run", help="run a survey wave from local CSV files")
    custom.add_argument("--input", required=True, type=Path, help="respondent CSV")
    custom.add_argument("--margins", type=Path, help="population control CSV (required for raking)")
    custom.add_argument("--config", required=True, type=Path, help="report settings JSON")
    custom.add_argument("--output", required=True, type=Path, help="new report bundle directory")
    custom.add_argument("--analyst-diagnostics", type=Path, help="new private JSON file outside the public bundle")
    args = parser.parse_args(argv)
    try:
        if os.path.lexists(args.output):
            raise ValueError("output directory already exists; choose a new directory")
        if args.command == "demo":
            from .sources import load_demo

            frame, margins, inputs = load_demo(args.cache, offline=args.offline)
            settings = demo_settings(inputs)
        else:
            config = args.config.read_bytes()
            settings = json.loads(config, object_pairs_hook=_unique_settings_object)
            weighting = _weighting(settings)
            if weighting == "raking" and args.margins is None:
                raise ValueError("--margins is required with raking")
            if weighting == "supplied" and args.margins is not None:
                raise ValueError("--margins is only used with raking")
            respondents = args.input.read_bytes()
            frame = read_respondents(respondents)
            inputs = {
                "respondents": {**fingerprint(respondents), "rows": len(frame)},
                "settings": fingerprint(config),
            }
            margins = None
            if args.margins is not None:
                controls = args.margins.read_bytes()
                margins = read_margins(args.margins, content=controls)
                inputs["controls"] = fingerprint(controls)
        manifest = build_bundle(
            frame, margins, settings, inputs, args.output,
            analyst_diagnostics=getattr(args, "analyst_diagnostics", None),
        )
    except (csv.Error, OSError, RuntimeError, ValueError) as error:
        print(f"civic-survey: {error}", file=sys.stderr)
        return 2
    published = manifest["cell_counts"].get("publishable", 0)
    total = sum(manifest["cell_counts"].values())
    calibration = manifest["calibration"]
    if manifest["analysis"]["release_profile"] == "confidential":
        print(f"Released {published}/{total} cells. Confidential release profile.")
    else:
        weight_summary = (
            f"Calibration residual {calibration['max_relative_error']:.2e}."
            if calibration is not None else "Supplied final weights."
        )
        print(f"Processed {len(frame):,} respondents. Released {published}/{total} cells. {weight_summary}")
    for artifact in manifest["artifacts"]:
        print(f"  {args.output / artifact['file']}")
    print(f"  {args.output / 'manifest.json'}")
    return 0
