# civic-survey-reports

For municipal and public health survey analysts who need to answer a yes/no
question about a population or its subgroups. Use a survey with a known sampling
design to calculate weighted percentages and confidence intervals and see which
estimates are too imprecise to report.

Use `run` for one yes/no outcome, such as fair or poor self-rated health. Use
`run-wave` for several outcomes from the same survey wave.

![Quarterly example crosstabs showing response counts, estimates, confidence intervals and screening statuses.](docs/crosstabs-example.png)

[Download the Washington Excel sample](deliverables/demo/crosstabs.xlsx?raw=1).

## Try it

Needs [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/ByronLi0207/civic-survey-reports.git
cd civic-survey-reports
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report.json --output output/quarter
```

```text
Precision screening kept 6 of 11 cells.
Open output/quarter/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/quarter/manifest.json for the file list.
```

The example data are simulated. Use a new output directory for each run.

See the [report file guide](docs/details.md#read-the-report-files).

## More commands

Run the commands below from the repository folder you cloned in [Try it](#try-it).
Use that example to create the report folder before running the check.

| Task | Command |
| --- | --- |
| [Report several outcomes](docs/details.md#report-several-outcomes-in-one-wave) | `uv run --locked --python 3.13 civic-survey run-wave --input examples/wave.csv --margins examples/wave-margins.csv --config examples/wave.json --output output/wave` |
| [Check the example report folder](deliverables/runbook.md#3-verify-before-circulating) | `uv run --locked --python 3.13 python scripts/verify_bundle.py output/quarter` |
| [Compare two waves](docs/details.md#compare-two-survey-waves) | Prepare two monthly reports from `examples/boarding-interviews.csv`, then run `civic-survey compare-waves` (three steps in the guide) |
| [Rebuild the Washington report](docs/details.md#run-the-public-case-study) | `uv run --locked --python 3.13 civic-survey demo` |
| [Estimate uninsured rates by age](docs/case-nhanes-insurance.md#prepare-the-nhanes-inputs) | Download two CDC files (3 MB), prepare them, then run `civic-survey run` (steps in the case page) |

The [usage guide](docs/details.md) links to full commands and their output.
For a monthly handoff, [make a comparison workbook](docs/details.md#make-a-monthly-comparison-workbook), [run a vendor export](docs/details.md#run-a-vendor-month), or [map vendor answer choices](docs/details.md#map-vendor-answer-choices).

## Input

See the [input examples](docs/details.md#prepare-the-input-files) for respondent
data, weighting targets and report settings.

## Limits

Use confidence intervals only for probability samples. See the [statistical
limits](docs/details.md#understand-the-estimates) and the [analyst runbook](deliverables/runbook.md)
for quarterly runs, disclosure and PDF font limits.

## Tests

```sh
bash scripts/ci.sh
```

## License and sources

MIT license.

The survey source is CDC's 2024 Behavioral Risk Factor Surveillance System (BRFSS). The controls come from the U.S. Census Bureau's Vintage 2024 population estimates. CDC asks for attribution to BRFSS and describes federal data as generally public domain. Census provides attribution guidance for its public statistics. See the [CDC release](https://www.cdc.gov/brfss/annual_data/annual_2024.html), the [Census release](https://www.census.gov/newsroom/press-kits/2025/2024-population-estimates-characteristics.html) and the [reuse terms](docs/data-sources.md#retrieval-and-reuse).

Developed with AI coding assistants under the author's direction.
