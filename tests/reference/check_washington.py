"""Run an optional R survey check once the Washington source files are cached."""

import argparse
import csv
from dataclasses import asdict
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import pandas as pd

from surveykit.cli import demo_settings, parse_settings
from surveykit.sources import load_demo
from surveykit.statistics import estimate_crosstabs, rake


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".survey-cache"))
    args = parser.parse_args()
    data, margins, provenance = load_demo(args.cache, offline=True)
    _, domains, lonely_psu, rules = parse_settings(demo_settings(provenance), margins)
    weights = rake(data, margins).data["weight"]
    crosstabs = estimate_crosstabs(
        data.assign(weight=weights), domains=domains, margins=margins,
        lonely_psu=lonely_psu, rules=rules,
    )

    with TemporaryDirectory(prefix="r-survey-check-", dir=args.cache) as temporary:
        work = Path(temporary)
        data.to_csv(work / "respondents.csv", index=False)
        weights.to_csv(work / "python-weights.csv", index=False)
        pd.DataFrame(asdict(row) for row in crosstabs).to_csv(
            work / "python-estimates.csv", index=False,
        )
        with (work / "controls.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["factor", "level", "target"])
            for factor, controls in margins.items():
                writer.writerows((factor, level, target) for level, target in controls.items())
        script = Path(__file__).with_suffix(".R")
        subprocess.run(
            ["Rscript", "--vanilla", str(script), str(work)],
            env={**os.environ, "TMPDIR": str(work.resolve())},
            check=True,
        )


if __name__ == "__main__":
    main()
