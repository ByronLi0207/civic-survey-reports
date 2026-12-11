"""Run a local vendor export through the standard wave and comparison reports."""

import math
import os
import tempfile
from pathlib import Path

from openpyxl.utils.exceptions import IllegalCharacterError

from .cli import build_bundle, fingerprint, parse_settings, read_respondents
from .comparison import compare_waves
from .statistics import WeightRangeError
from .vendor import VendorPeriod, _prepare_vendor_wave


def run_month(
    source: Path, config: Path, month: str, output: Path, *, earlier: Path | None = None,
    confirm_comparable: bool = False, group_labels: Path | None = None, comparison_only: bool = False,
) -> tuple[dict[str, int], tuple[int, int, int] | None]:
    return run_vendor_wave(
        source, config, VendorPeriod.for_month(month), output, earlier=earlier,
        confirm_comparable=confirm_comparable, group_labels=group_labels, comparison_only=comparison_only,
    )


def run_vendor_wave(
    source: Path, config: Path, period: VendorPeriod, output: Path, *, earlier: Path | None = None,
    confirm_comparable: bool = False, group_labels: Path | None = None, comparison_only: bool = False,
) -> tuple[dict[str, int], tuple[int, int, int] | None]:
    if earlier is not None and not confirm_comparable:
        raise ValueError("Use --confirm-comparable after checking the two waves' populations, outcomes, groups and methods.")
    if group_labels is not None and earlier is None:
        raise ValueError("--group-labels requires an earlier report. Add --earlier to make a comparison workbook.")
    if comparison_only and (earlier is None or output.suffix.casefold() != ".xlsx"):
        raise ValueError("--comparison-only requires --earlier and a new .xlsx output file.")
    if os.path.lexists(output):
        kind = "file" if comparison_only else "directory"
        raise ValueError(f"{output}: output {kind} already exists. Choose a new {kind}.")

    respondents, raw, counts, weight_location = _prepare_vendor_wave(source, config, period)
    if raw.get("weighting") != "supplied":
        raise ValueError(f"{config}: set report.weighting to 'supplied' and map base_weight to the final weight column.")
    try:
        settings = parse_settings(raw, None)
    except ValueError as error:
        raise ValueError(f"{config}: invalid report settings ({error}). Correct the report object.") from error
    metadata, domains, _, _ = settings
    factors = dict.fromkeys(factor for group in domains for factor in ((group,) if isinstance(group, str) else group))
    present_outcomes = [outcome for outcome in metadata["outcomes"] if counts[outcome]]
    frame = read_respondents(
        respondents, outcomes=present_outcomes, factors=factors, path=source,
        approved_fields=metadata.get("approved_levels", ()),
    )
    for outcome in metadata["outcomes"]:
        if not counts[outcome]:
            frame[outcome.casefold()] = math.nan
    released_counts = {}
    if metadata["release_profile"] == "standard":
        released_counts = counts
        metadata.update(vendor_input=source.name, vendor_settings=config.name, valid_responses=counts)
    inputs = {"respondents": {**fingerprint(respondents), "rows": len(frame)}}

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".survey-wave-", dir=output.parent) as directory:
        stage = Path(directory) / output.name
        stage.mkdir()
        report = stage / (period.label if comparison_only else "report")
        formats = frozenset({"csv"} if comparison_only else {"csv", "xlsx"})
        try:
            build_bundle(frame, None, settings, inputs, report, formats=formats)
        except WeightRangeError as error:
            raise ValueError(
                f"{weight_location}: {error} If the weights are correct, rescale the column by a common factor."
            ) from error
        except IllegalCharacterError as error:
            raise ValueError(
                f"vendor settings {config.name!r}: remove control characters from report labels and notes for XLSX"
            ) from error
        if comparison_only:
            compared = compare_waves(earlier, report, output, handoff=True, group_labels=group_labels)
            return released_counts, compared

        (stage / "respondents.csv").write_bytes(respondents)
        compared = None
        if earlier is not None:
            compared = compare_waves(
                earlier, report, stage / "comparison.xlsx", handoff=True, group_labels=group_labels,
                weekly=period.week_end is not None,
            )
        if os.path.lexists(output):
            raise ValueError(f"{output}: output directory already exists. Choose a new directory.")
        stage.rename(output)
    return released_counts, compared
