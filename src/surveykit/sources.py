"""Acquire and decode the pinned public inputs for the Washington demo."""

import csv
import hashlib
import math
import sys
import time
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zipfile import BadZipFile, ZipFile

import pandas as pd


class SourceError(ValueError):
    """A public input is unavailable, corrupted, or inconsistent."""


@dataclass(frozen=True)
class _Source:
    filename: str
    label: str
    url: str
    documentation_url: str
    sha256: str
    size: int


_BRFSS = _Source(
    "LLCP2024ASC.zip",
    "CDC 2024 Behavioral Risk Factor Surveillance System",
    "https://www.cdc.gov/brfss/annual_data/2024/files/LLCP2024ASC.zip",
    "https://www.cdc.gov/brfss/annual_data/annual_2024.html",
    "2f00750dfe3bdb53251eda0557476b119d24b8b502d3b6d8559fbcb5997562e3",
    53_411_907,
)
_POPULATION = _Source(
    "sc-est2024-agesex-civ.csv",
    "U.S. Census Bureau Vintage 2024 civilian population estimates",
    "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/state/asrh/"
    "sc-est2024-agesex-civ.csv",
    "https://www.census.gov/newsroom/press-kits/2025/2024-population-estimates-characteristics.html",
    "46e3881e3bcfa92a58d595ddde127e12cba556235c2afee2b72bcb7f02d5f73d",
    832_279,
)
# Match urllib's normal HTTP user agent when evaluating the publishers' rules.
_USER_AGENT = f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}"
_AGE_GROUPS = ("18-34", "35-49", "50-64", "65+")
_SEX = {1: "Male", 2: "Female"}
_RACE = {
    b"1": "White alone, non-Hispanic",
    b"2": "Black alone, non-Hispanic",
    b"3": "American Indian or Alaska Native alone, non-Hispanic",
    b"4": "Asian alone, non-Hispanic",
    b"5": "Native Hawaiian or other Pacific Islander alone, non-Hispanic",
    b"6": "Other race alone, non-Hispanic",
    b"7": "Multiracial, non-Hispanic",
    b"8": "Hispanic",
}
_HEALTH = {b"1": 0.0, b"2": 0.0, b"3": 0.0, b"4": 1.0, b"5": 1.0}
# CDC publishes one-based start columns. These slices use zero-based offsets.
_PSU = slice(35, 45)
_GENHLTH = slice(100, 101)
_STRATUM = slice(1409, 1415)
_DESIGN_WEIGHT = slice(1690, 1700)
_FINAL_WEIGHT = slice(1748, 1758)
_RACE_CODE = slice(1971, 1972)
_SEX_CODE = slice(1975, 1976)
_AGE80 = slice(1979, 1981)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A moved endpoint needs a fresh permission, rate, and checksum check.
        return None


class _Downloader:
    def __init__(self):
        self._opener = build_opener(_NoRedirect())
        self._next_request_time = 0.0

    def _open(self, url: str, *, delay: float = 0.5):
        time.sleep(max(0.0, self._next_request_time - time.monotonic()))
        self._next_request_time = time.monotonic() + delay
        return self._opener.open(Request(url, headers={"User-Agent": _USER_AGENT}), timeout=60)

    def fetch(self, source: _Source, cache_dir: Path) -> Path:
        host = urlsplit(source.url).netloc
        robots_url = f"https://{host}/robots.txt"
        robots = RobotFileParser(robots_url)
        try:
            with self._open(robots_url) as response:
                robots.parse(response.read().decode("utf-8", errors="replace").splitlines())
        except HTTPError as exc:
            if exc.code != 404:
                raise SourceError(f"Could not check robots.txt for {host}: HTTP {exc.code}") from exc
            robots.parse([])
        except (OSError, HTTPException) as exc:
            raise SourceError(f"Could not check robots.txt for {host}: {exc}") from exc
        if not robots.can_fetch(_USER_AGENT, source.url):
            raise SourceError(f"robots.txt does not allow fetching {source.filename} from {host}")
        delay = max(0.5, robots.crawl_delay(_USER_AGENT) or 0.0)
        rate = robots.request_rate(_USER_AGENT)
        if rate and rate.requests > 0:
            delay = max(delay, rate.seconds / rate.requests)
        self._next_request_time = max(self._next_request_time, time.monotonic() + delay)

        cache_dir.mkdir(parents=True, exist_ok=True)
        destination = cache_dir / source.filename
        temp_path = None
        try:
            with NamedTemporaryFile(dir=cache_dir, prefix=f".{source.filename}.", delete=False) as temp:
                temp_path = Path(temp.name)
                digest = hashlib.sha256()
                size = 0
                with self._open(source.url, delay=delay) as response:
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        size += len(chunk)
                        if size > source.size:
                            raise SourceError(f"Unexpected download size for {source.filename}")
                        temp.write(chunk)
                        digest.update(chunk)
            if digest.hexdigest() != source.sha256:
                raise SourceError(
                    f"Checksum mismatch for {source.filename}. "
                    "The endpoint may have changed; check the official release documentation."
                )
            temp_path.replace(destination)
        except (OSError, HTTPException) as exc:
            raise SourceError(
                f"Could not download {source.filename} from {host}: {exc}. "
                "Rerun to reuse completed cache entries."
            ) from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return destination


def _cached(
    source: _Source, cache_dir: Path, *, downloader: _Downloader | None
) -> Path:
    path = cache_dir / source.filename
    if not path.exists():
        if downloader is None:
            raise SourceError(
                f"Offline cache is missing {source.filename}. Run once without offline mode."
            )
        return downloader.fetch(source, cache_dir)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != source.sha256:
        raise SourceError(
            f"Checksum mismatch for {source.filename}. Remove this cache entry and rerun."
        )
    return path


def _age_group(age: int) -> str:
    for label, upper in zip(_AGE_GROUPS, (34, 49, 64, 85)):
        if age <= upper:
            return label
    raise SourceError(f"Age {age} is outside the demo source range")


def read_brfss_2024(path: Path) -> pd.DataFrame:
    """Read the Washington subset of the CDC's fixed-width ASCII archive."""
    rows = []
    try:
        with ZipFile(path) as archive:
            members = [item for item in archive.infolist() if item.filename.strip() == "LLCP2024.ASC"]
            if len(members) != 1:
                raise SourceError("The BRFSS archive must contain a single LLCP2024.ASC member")
            with archive.open(members[0]) as stream:
                for number, line in enumerate(stream, start=1):
                    if line[:2] != b"53":
                        continue
                    try:
                        age = int(line[_AGE80])
                        sex = _SEX[int(line[_SEX_CODE])]
                        base_weight = float(line[_DESIGN_WEIGHT])
                        official_weight = float(line[_FINAL_WEIGHT])
                        stratum = line[_STRATUM].strip().decode("ascii")
                        psu = line[_PSU].strip().decode("ascii")
                        if not (
                            18 <= age <= 80
                            and math.isfinite(base_weight)
                            and base_weight > 0
                            and math.isfinite(official_weight)
                            and official_weight > 0
                            and stratum.isdigit()
                            and psu.isdigit()
                        ):
                            raise ValueError("invalid required demographic or design field")
                    except (ValueError, KeyError) as exc:
                        raise SourceError(f"Invalid Washington BRFSS record at line {number}") from exc
                    rows.append(
                        (
                            stratum,
                            psu,
                            base_weight,
                            _age_group(age),
                            sex,
                            _HEALTH.get(line[_GENHLTH]),
                            _RACE.get(line[_RACE_CODE], "Unknown"),
                            official_weight,
                        )
                    )
    except BadZipFile as exc:
        raise SourceError("Invalid CDC BRFSS ZIP archive") from exc
    if not rows:
        raise SourceError("No Washington BRFSS records were found")
    frame = pd.DataFrame(
        rows,
        columns=[
            "stratum",
            "psu",
            "base_weight",
            "age_group",
            "sex",
            "outcome",
            "race_ethnicity",
            "official_weight",
        ],
    )
    frame["outcome"] = frame["outcome"].astype(float)
    return frame


def read_population_2024(path: Path) -> dict[str, dict[str, int]]:
    """Aggregate Census July 1, 2024 civilian counts for Washington adults."""
    by_age = dict.fromkeys(_AGE_GROUPS, 0)
    by_sex = dict.fromkeys(_SEX.values(), 0)
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"SUMLEV", "STATE", "SEX", "AGE", "POPEST2024_CIV"}
        if not required.issubset(reader.fieldnames or ()):
            raise SourceError("Census population CSV is missing required columns")
        for row in reader:
            if row["SUMLEV"] != "040" or row["STATE"] != "53" or row["SEX"] not in ("1", "2"):
                continue
            try:
                age = int(row["AGE"])
                if not 18 <= age <= 85:  # Age 85 is the 85+ bin; 999 is the all-ages total.
                    continue
                sex = _SEX[int(row["SEX"])]
                population = int(row["POPEST2024_CIV"])
                if population <= 0 or (sex, age) in seen:
                    raise ValueError("invalid or duplicate age-by-sex count")
            except (TypeError, ValueError) as exc:
                raise SourceError(f"Invalid Census count at CSV line {reader.line_num}") from exc
            seen.add((sex, age))
            by_age[_age_group(age)] += population
            by_sex[sex] += population
    if len(seen) != len(_SEX) * (85 - 18 + 1):
        raise SourceError("Census population CSV is missing adult age-by-sex cells for Washington")
    return {"age_group": by_age, "sex": by_sex}


def load_demo(cache_dir: Path, *, offline: bool = False) -> tuple[pd.DataFrame, dict, dict]:
    """Return normalized rows, population margins, and JSON-serializable provenance."""
    cache_dir = Path(cache_dir)
    downloader = None if offline else _Downloader()
    inputs = [
        (source, _cached(source, cache_dir, downloader=downloader))
        for source in (_BRFSS, _POPULATION)
    ]
    rows = read_brfss_2024(inputs[0][1])
    margins = read_population_2024(inputs[1][1])
    metadata = {
        "year": 2024,
        "geography": "Washington State",
        "population_label": "Washington noninstitutionalized adults age 18 or older in a telephone survey",
        "outcome_label": "Fair or poor self-rated health",
        "base_weight_variable": "_LLCPWT2",
        "source_rows": len(rows),
        "missing_outcome_rows": int(rows["outcome"].isna().sum()),
        "sources": [
            {
                "label": source.label,
                "url": source.url,
                "documentation_url": source.documentation_url,
                "sha256": source.sha256,
                "bytes": path.stat().st_size,
            }
            for source, path in inputs
        ],
    }
    return rows, margins, metadata
