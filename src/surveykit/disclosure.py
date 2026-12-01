"""Guard against exact linear recovery of withheld weighted numerators."""

import json
from dataclasses import asdict, replace
from math import gcd
from typing import Sequence

import numpy as np
import pandas as pd

from .statistics import Estimate


_MAX_NONEMPTY_CELLS = 256
_MAX_MEMBERSHIPS = 32_000_000
_COMPLEMENTARY_REASON = "Complementary suppression to prevent exact linear recovery"
ESTIMATE_FIELDS = ("estimate", "standard_error", "margin_of_error", "lower", "upper")
CONFIDENTIAL_SUPPORT_FIELDS = ("n", "n_missing", "weighted_base", "effective_n", "degrees_of_freedom")
CONFIDENTIAL_WITHHELD_REASON = "Estimate withheld under the release policy"


def redact_confidential_rows(rows: Sequence[Estimate]) -> list[dict]:
    """Make the public representation independent of held-cell diagnostic reasons."""
    records = []
    for row in rows:
        record = asdict(row)
        for field in CONFIDENTIAL_SUPPORT_FIELDS:
            record[field] = None
        if row.status != "publishable":
            record.update(dict.fromkeys(ESTIMATE_FIELDS))
            record.update(status="unreliable", reasons=(CONFIDENTIAL_WITHHELD_REASON,))
        records.append(record)
    return records


def _membership_masks(data: pd.DataFrame, rows: Sequence[Estimate]) -> list[int]:
    selections = [json.loads(row.cell_id) for row in rows]
    valid = data["outcome"].notna()
    all_entries = (1 << int(valid.sum())) - 1
    factors = {factor for names, _ in selections for factor in names}
    values = {factor: data.loc[valid, factor].astype(str).to_numpy() for factor in factors}
    level_masks: dict[tuple[str, str], int] = {}
    masks = []
    for row, (names, levels) in zip(rows, selections):
        mask = all_entries
        for factor, level in zip(names, levels):
            key = factor, level
            if key not in level_masks:
                packed = np.packbits(values[factor] == level, bitorder="little")
                level_masks[key] = int.from_bytes(packed.tobytes(), "little")
            mask &= level_masks[key]
        if mask.bit_count() != row.n:
            raise ValueError("A release cell's valid count does not match the respondent data")
        masks.append(mask)
    return masks


def _primitive(vector: tuple[int, ...]) -> tuple[int, ...]:
    divisor = gcd(*vector)
    if divisor == 0:
        return vector
    if next(value for value in vector if value) < 0:
        divisor = -divisor
    if divisor == 1:
        return vector
    return tuple(value // divisor for value in vector)


def _eliminate(vector: tuple[int, ...], pivot: int, basis: tuple[int, ...]) -> tuple[int, ...]:
    value = vector[pivot]
    if value == 0:
        return vector
    common = gcd(value, basis[pivot])
    left = basis[pivot] // common
    right = value // common
    return _primitive(tuple(left * x - right * y for x, y in zip(vector, basis)))


def _hide(row: Estimate, reasons: tuple[str, ...]) -> Estimate:
    return replace(
        row,
        estimate=None,
        standard_error=None,
        margin_of_error=None,
        lower=None,
        upper=None,
        status="unreliable",
        reasons=reasons,
    )


def apply_complementary_suppression(
    data: pd.DataFrame, rows: Sequence[Estimate],
) -> list[Estimate]:
    """Preserve feasible releases in report order while protecting positive-base held cells.

    The check treats each valid respondent's weighted outcome as an unknown.
    It covers exact linear recovery from the rates and bases of this one
    release. Side information, outcomes' bounds, uncertainty measures,
    and other releases require separate disclosure review.
    """
    result = [_hide(row, row.reasons) if row.status == "unreliable" else row for row in rows]
    active = [(index, row) for index, row in enumerate(rows) if row.n > 0]
    primary = [index for index, (_, row) in enumerate(active) if row.status == "unreliable"]
    publishable = [index for index, (_, row) in enumerate(active) if row.status == "publishable"]
    if not primary or not publishable:
        return result
    if len(active) > _MAX_NONEMPTY_CELLS or len(data) * len(active) > _MAX_MEMBERSHIPS:
        raise ValueError(
            "Complementary suppression supports up to 256 nonempty cells and 32 million "
            "cell-by-record memberships. Use fewer reporting domains for this release."
        )

    # Overlaps are an exact Gram matrix. Taking a cell's inner products with
    # all cells preserves linear dependencies among their membership vectors.
    masks = _membership_masks(data, [row for _, row in active])
    overlaps = [
        _primitive(tuple((left & right).bit_count() for right in masks))
        for left in masks
    ]
    targets = [overlaps[index] for index in primary]
    basis: list[tuple[int, tuple[int, ...]]] = []

    # Adding one independent release would reveal a protected target precisely
    # when their nonzero residuals are proportional. Primitive integer rows
    # make this an exact equality check, including the sign.
    for index in publishable:
        candidate = overlaps[index]
        for pivot, vector in basis:
            candidate = _eliminate(candidate, pivot, vector)
        if not any(candidate):
            continue
        if candidate in targets:
            position, row = active[index]
            result[position] = _hide(row, (_COMPLEMENTARY_REASON,))
            continue
        pivot = next(i for i, value in enumerate(candidate) if value)
        basis.append((pivot, candidate))
        targets = [_eliminate(target, pivot, candidate) for target in targets]
    return result
