import csv
import os
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pytest

from surveykit.sources import SourceError, load_demo, read_brfss_2024, read_population_2024


def _brfss_record(*, state, psu, health, age, race):
    record = bytearray(b" " * 2061)
    values = {
        1: state,
        36: psu,
        101: health,
        1410: b"531001",
        1691: b" 34.125000",
        1749: b" 59.300000",
        1972: race,
        1976: b"2",
        1980: age,
    }
    for start, value in values.items():
        record[start - 1 : start - 1 + len(value)] = value
    return bytes(record) + b"\r\n"


def test_brfss_keeps_missing_health_in_the_sample_design(tmp_path):
    archive_path = tmp_path / "survey.zip"
    content = b"".join(
        [
            _brfss_record(state=b"41", psu=b"2024000001", health=b"1", age=b"34", race=b"1"),
            _brfss_record(state=b"53", psu=b"2024000002", health=b"4", age=b"34", race=b"8"),
            _brfss_record(state=b"53", psu=b"2024000003", health=b"5", age=b"35", race=b"1"),
            _brfss_record(state=b"53", psu=b"2024000004", health=b"3", age=b"64", race=b"5"),
            _brfss_record(state=b"53", psu=b"2024000005", health=b"7", age=b"65", race=b"9"),
        ]
    )
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("LLCP2024.ASC ", content)

    rows = read_brfss_2024(archive_path)
    assert list(rows["psu"]) == ["2024000002", "2024000003", "2024000004", "2024000005"]
    assert list(rows["stratum"]) == ["531001"] * 4
    assert rows["base_weight"].tolist() == [34.125] * 4
    assert rows["official_weight"].tolist() == [59.3] * 4
    assert rows["age_group"].tolist() == ["18-34", "35-49", "50-64", "65+"]
    assert rows["sex"].tolist() == ["Female"] * 4
    assert rows["race_ethnicity"].tolist() == [
        "Hispanic",
        "White alone, non-Hispanic",
        "Native Hawaiian or other Pacific Islander alone, non-Hispanic",
        "Unknown",
    ]
    assert rows["outcome"].iloc[:3].tolist() == [1.0, 1.0, 0.0]
    assert pd.isna(rows["outcome"].iloc[3])


def test_population_counts_only_adult_state_rows_by_sex(tmp_path):
    path = tmp_path / "population.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["SUMLEV", "STATE", "SEX", "AGE", "POPEST2024_CIV"])
        writer.writerow(["010", "00", 1, 18, 99])
        for sex in (1, 2):
            writer.writerow(["040", "53", sex, 17, 90])
            writer.writerow(["040", "53", sex, 999, 91])
            for age in range(18, 86):
                writer.writerow(["040", "53", sex, age, sex])
        writer.writerow(["040", "53", 0, 18, 92])
        writer.writerow(["040", "41", 1, 18, 93])

    assert read_population_2024(path) == {
        "age_group": {"18-34": 51, "35-49": 45, "50-64": 45, "65+": 63},
        "sex": {"Male": 68, "Female": 136},
    }


def test_offline_mode_reports_missing_archive(tmp_path):
    with pytest.raises(SourceError, match="Offline cache is missing LLCP2024ASC.zip"):
        load_demo(tmp_path, offline=True)


def test_offline_mode_rejects_corrupted_archive(tmp_path):
    (tmp_path / "LLCP2024ASC.zip").write_bytes(b"incomplete")
    with pytest.raises(SourceError, match="Checksum mismatch for LLCP2024ASC.zip"):
        load_demo(tmp_path, offline=True)


def test_real_brfss_matches_cdc_published_prevalence():
    from surveykit.statistics import estimate_crosstabs

    cache = os.environ.get("CIVIC_SURVEY_PUBLIC_CACHE")
    if cache is None:
        pytest.skip("set CIVIC_SURVEY_PUBLIC_CACHE to check the pinned public-data release")
    rows, _, _ = load_demo(Path(cache), offline=True)
    rows["weight"] = rows["official_weight"]
    estimate, = estimate_crosstabs(rows, domains=(), lonely_psu="average")

    # CDC dttw-5yxu, Washington, 2024, Overall, _RFHLTH.
    assert int(rows["outcome"].eq(1).sum()) == 4_479
    assert int(rows["outcome"].eq(0).sum()) == 21_264
    assert estimate.n == 25_743
    assert round(100 * estimate.estimate, 2) == 17.23
