"""Split synthetic transit fieldwork into inputs for civic-survey run-wave."""

import argparse
import csv
import json
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


GROUPED_WEIGHT = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")


def interview_month(value):
    for pattern in ("%Y-%m", "%Y-%m-%d", "%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(value.strip(), pattern).replace(day=1)
        except ValueError:
            continue
    raise ValueError("Interview month: use YYYY-MM, YYYY-MM-DD, MM/YYYY, or MM/DD/YYYY")


def number(value, acceptable, repair):
    try:
        parsed = Decimal(value)
        if parsed.is_finite() and acceptable(parsed):
            return parsed
    except InvalidOperation:
        pass
    raise ValueError(repair)


def wave_record(values, fields):
    month, stratum, shift, ward, weight, wait, rating = values
    for label, key in zip(fields[1:4], (stratum, shift, ward)):
        if not key.strip():
            raise ValueError(f"{label}: enter the original group label")
    weight, wait, rating = weight.strip(), wait.strip(), rating.strip()
    if GROUPED_WEIGHT.fullmatch(weight):
        weight = weight.replace(",", "")
    number(weight, lambda value: value > 0, f'{fields[4]}: enter a positive weight such as "1,250.50"')
    if wait:
        wait = int(number(wait, lambda value: value >= 0, (
            "Wait at boarding (minutes): enter a nonnegative number or leave it blank"
        )) > 15)
    if rating:
        rating = int(number(rating, lambda value: value in range(1, 6), (
            "Overall service rating (1-5): enter a whole number from 1 to 5 or leave it blank"
        )) >= 4)
    return interview_month(month), [stratum, shift, weight, ward, wait, rating]


def fieldwork_rows(source, stream):
    reader = csv.reader(stream, strict=True)
    try:
        for row in reader:
            if any(field.strip() for field in row):
                yield reader.line_num, row
    except csv.Error as error:
        raise ValueError(f"{source}:{reader.line_num}: CSV row: check commas and double quotes ({error})") from error


def prepare(source, output, *, stratify_by_ward=False):
    settings = json.loads(Path(__file__).with_name("transit.json").read_text(encoding="utf-8"))
    columns = ["stratum", "psu", "base_weight", "Ward", *settings["outcomes"]]
    ward_field = "Ward code" if stratify_by_ward else "Ward"
    fields = (
        "Interview month",
        ward_field if stratify_by_ward else "Service period",
        "Sampled route shift",
        ward_field,
        "Final rider-trip weight" if stratify_by_ward else "Final survey weight",
        "Wait at boarding (minutes)",
        "Overall service rating (1-5)",
    )
    waves = defaultdict(list)
    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = fieldwork_rows(source, stream)
        header_line, header = next(rows, (1, []))
        names = [field.strip().casefold() for field in header]
        indices = []
        for label in fields:
            name = label.casefold()
            if name not in names:
                raise ValueError(f"{source}:{header_line}: {label}: add this column to the fieldwork CSV")
            if names.count(name) > 1:
                raise ValueError(f"{source}:{header_line}: {label}: use this column name only once")
            indices.append(names.index(name))
        for line, row in rows:
            location = f"{source}:{line}"
            if len(row) < len(header):
                raise ValueError(f"{location}: {header[len(row)].strip()}: keep a field even when the answer is blank")
            if len(row) > len(header):
                raise ValueError(f'{location}: extra CSV field. Quote weights such as "1,250.50"')
            try:
                month, record = wave_record((row[index] for index in indices), fields)
            except ValueError as error:
                raise ValueError(f"{location}: {error}") from error
            waves[month].append(record)

    if not waves:
        raise ValueError(f"{source}: no interviews")
    output.mkdir(parents=True, exist_ok=True)
    for month, records in sorted(waves.items()):
        stem = output / f"transit-{month:%Y-%m}"
        with stem.with_suffix(".csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(columns)
            writer.writerows(records)
        config = {**settings, "period": month.strftime("%B %Y")}
        stem.with_suffix(".json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stratify-by-ward", action="store_true", help="use Ward code as the sample stratum")
    args = parser.parse_args()
    try:
        prepare(args.source, args.output, stratify_by_ward=args.stratify_by_ward)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
