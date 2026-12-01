"""Command-line entry points for the public case study and recurring reports."""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import io
import json
import math
import sys
import tempfile
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd

from .reports import write_reports
from .statistics import ReliabilityRules, estimate_crosstabs, rake, table_identity


DESIGN_FIELDS = {"stratum", "psu", "base_weight", "outcome", "weight"}
DISPLAY_FIELDS = ("title", "population", "period", "survey_source", "margins_source")
SETTING_FIELDS = set(DISPLAY_FIELDS) | {
    "domains", "lonely_psu", "reliability", "analysis_notes", "board_note", "chart_table", "disclosure",
}
CALIBRATION_OPTIONS = {"tolerance": 1e-9, "max_iterations": 1000}
PUBLIC_STATISTICS = {
    "estimate", "standard_error", "margin_of_error", "lower", "upper",
}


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


def parse_settings(raw: dict, margins: dict) -> tuple[dict, tuple, str, ReliabilityRules]:
    if not isinstance(raw, dict):
        raise ValueError("report settings must be a JSON object")
    unknown = set(raw) - SETTING_FIELDS
    if unknown:
        raise ValueError(f"unsupported report settings: {', '.join(sorted(unknown))}")
    metadata = {}
    for name in DISPLAY_FIELDS:
        value = raw.get(name)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
            raise ValueError(f"report setting {name} must be text of 1 to 160 characters")
        metadata[name] = value.strip()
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
    raw_domains = raw.get("domains", list(margins))
    if not isinstance(raw_domains, list) or not raw_domains:
        raise ValueError("domains must be a nonempty array of column names or arrays of column names")
    domains = [_domain(entry) for entry in raw_domains]
    if len(domains) != len(set(domains)):
        raise ValueError("report settings contain duplicate domains")
    chart = _domain(raw["chart_table"]) if "chart_table" in raw else (
        ("age_group",) if ("age_group",) in domains else domains[0]
    )
    if chart not in domains:
        raise ValueError("chart_table must match a requested domain in the same factor order")
    metadata["chart_table_id"] = table_identity(chart)
    disclosure = raw.get("disclosure", "precision")
    if disclosure not in ("precision", "complementary"):
        raise ValueError("disclosure must be precision or complementary")
    metadata["disclosure"] = disclosure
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
        "domains": [
            "age_group", "sex", ["age_group", "sex"],
            "race_ethnicity", ["age_group", "race_ethnicity"],
        ],
        "lonely_psu": "average",
        "board_note": (
            "The interviews cover noninstitutionalized adults. The Census civilian controls can include "
            "adults in institutions. Intervals show sampling uncertainty. Use the crosstabs to check "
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
    fields = [field.name for field in dataclasses.fields(rows[0])]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            record = dataclasses.asdict(row)
            record["reasons"] = " | ".join(record["reasons"])
            if record["status"] != "publishable":
                record.update(dict.fromkeys(PUBLIC_STATISTICS))
            writer.writerow({
                key: spreadsheet_text(value) if isinstance(value, str) else value
                for key, value in record.items()
            })


def build_bundle(frame: pd.DataFrame, margins: dict, settings: dict, inputs: dict, output: Path) -> dict:
    metadata, domains, lonely, rules = parse_settings(settings, margins)
    calibration = rake(frame, margins, **CALIBRATION_OPTIONS)
    rows = estimate_crosstabs(calibration.data, domains=domains, margins=margins, rules=rules, lonely_psu=lonely)
    disclosure = metadata["disclosure"]
    if disclosure == "complementary":
        from .disclosure import apply_complementary_suppression

        rows = apply_complementary_suppression(calibration.data, rows)
        disclosure_note = (
            "Complementary suppression screens exact recovery of withheld weighted numerators from "
            "rates and bases in this bundle. Confidential releases require a separate disclosure review."
        )
    else:
        disclosure_note = (
            "Precision flags screen statistical reliability. Overlapping published cells can reveal "
            "some withheld estimates by differencing."
        )
    with np.errstate(over="ignore"):
        factors = calibration.data["weight"] / calibration.data["base_weight"]
    if not np.isfinite(factors).all():
        raise ValueError("Some weight adjustment factors exceed the numeric range. Check starting weights.")
    adjustments = {
        name: float(value) for name, value in zip(
            ("min", "p05", "median", "p95", "max"),
            factors.quantile([0, 0.05, 0.5, 0.95, 1]),
        )
    }
    balance = []
    for item in calibration.balance:
        record = dataclasses.asdict(item)
        record["calibrated"] = record["after"]
        balance.append(record)
    sizes = frame[["stratum", "psu"]].drop_duplicates().groupby("stratum").size()
    rule_values = dataclasses.asdict(rules)
    metadata.update(
        confidence_level=0.95,
        calibration=balance,
        weight_adjustments=adjustments,
        analysis_notes=[
            *metadata["analysis_notes"],
            (
                f"Singleton PSU policy is {lonely}. The input design has "
                f"{int(sizes.eq(1).sum())} singleton strata."
            ),
            (
                "Publication requires at least "
                f"{rule_values['min_n']} responses, {rule_values['min_effective_n']:g} effective responses "
                f"and {rule_values['min_degrees_of_freedom']} domain design degrees of freedom. "
                f"The maximum untrimmed interval width is {rule_values['max_ci_width']:.0%}."
            ),
            disclosure_note,
        ],
    )
    counts = Counter(row.status for row in rows)
    manifest = {
        "format_version": 2,
        "software": {"name": "civic-survey-reports", "version": version("civic-survey-reports")},
        "analysis": {
            "domains": [[domain] if isinstance(domain, str) else list(domain) for domain in domains],
            "chart_table": json.loads(metadata["chart_table_id"]),
            "disclosure": disclosure,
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
        "calibration": {
            "method": "raking",
            **CALIBRATION_OPTIONS,
            "iterations": calibration.iterations,
            "max_relative_error": calibration.max_relative_error,
            "adjustment_factors": adjustments,
        },
        "release_rules": rule_values,
        "cell_counts": dict(sorted(counts.items())),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".survey-", dir=output.parent) as staging:
        bundle = Path(staging) / "report"
        bundle.mkdir()
        report_paths = write_reports(rows, metadata, bundle)
        estimates = bundle / "estimates.csv"
        write_estimates(rows, estimates)
        artifacts = sorted([*report_paths.values(), estimates], key=lambda path: path.name)
        manifest["artifacts"] = [
            {"file": path.name, **fingerprint(path.read_bytes())}
            for path in artifacts
        ]
        (bundle / "manifest.json").write_text(
            json.dumps(manifest, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        if output.exists():
            raise ValueError("output directory already exists; choose a new directory")
        bundle.rename(output)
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
    custom.add_argument("--margins", required=True, type=Path, help="population control CSV")
    custom.add_argument("--config", required=True, type=Path, help="report settings JSON")
    custom.add_argument("--output", required=True, type=Path, help="new report bundle directory")
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise ValueError("output directory already exists; choose a new directory")
        if args.command == "demo":
            from .sources import load_demo

            frame, margins, inputs = load_demo(args.cache, offline=args.offline)
            settings = demo_settings(inputs)
        else:
            respondents, controls, config = [path.read_bytes() for path in (args.input, args.margins, args.config)]
            frame = read_respondents(respondents)
            margins = read_margins(args.margins, content=controls)
            settings = json.loads(config)
            inputs = {
                "respondents": {**fingerprint(respondents), "rows": len(frame)},
                "controls": fingerprint(controls),
                "settings": fingerprint(config),
            }
        manifest = build_bundle(frame, margins, settings, inputs, args.output)
    except (csv.Error, OSError, RuntimeError, ValueError) as error:
        print(f"civic-survey: {error}", file=sys.stderr)
        return 2
    published = manifest["cell_counts"].get("publishable", 0)
    total = sum(manifest["cell_counts"].values())
    print(
        f"Processed {len(frame):,} respondents. Released {published}/{total} cells. "
        f"Calibration residual {manifest['calibration']['max_relative_error']:.2e}."
    )
    for artifact in manifest["artifacts"]:
        print(f"  {args.output / artifact['file']}")
    print(f"  {args.output / 'manifest.json'}")
    return 0
