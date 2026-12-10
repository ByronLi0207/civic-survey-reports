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

The first line counts the cells that passed the precision checks. The workbook
shows weighted estimates and intervals for those cells and a screening status for
each cell. The manifest lists the files in the report.

## More commands

Run these commands from the repository root. Follow the example links for setup.

| Task | Command | Example |
| --- | --- | --- |
| Hide rates that can be worked out from other cells | `uv run --locked --python 3.13 civic-survey run --input examples/quarter.csv --margins examples/margins.csv --config examples/report-complementary.json --output output/quarter-complementary` | [Hide related rates](docs/details.md#hide-rates-that-can-be-worked-out-from-other-cells) |
| Prepare a confidential export | `uv run --locked --python 3.13 civic-survey run --input examples/quarter.csv --margins examples/margins.csv --config examples/report-confidential.json --output output/quarter-confidential` | [Confidential export](docs/details.md#prepare-a-confidential-export) |
| Save private diagnostics | `uv run --locked --python 3.13 civic-survey run --input examples/quarter.csv --margins examples/margins.csv --config examples/report-confidential.json --output output/quarter-confidential-debug --analyst-diagnostics output/private/quarter-diagnostics.json` | [Private diagnostics](docs/details.md#save-private-diagnostics) |
| Report several outcomes from one survey wave | `uv run --locked --python 3.13 civic-survey run-wave --input examples/wave.csv --margins examples/wave-margins.csv --config examples/wave.json --output output/wave` | [Several outcomes](docs/details.md#report-several-outcomes-in-one-wave) |
| Compare estimates from two survey waves | `uv run --locked --python 3.13 civic-survey compare-waves --earlier output/transit/report-10 --later output/transit/report-11 --confirm-comparable --output output/transit/comparison.csv` | [Prepare the waves](docs/details.md#compare-two-survey-waves) |
| Put a five-column monthly summary first in Excel | `uv run --locked --python 3.13 civic-survey compare-waves --earlier output/boarding/report-10 --later output/boarding/report-11 --confirm-comparable --monthly-summary --output output/boarding/comparison.xlsx` | [Build the two sample reports](docs/details.md#make-a-monthly-comparison-workbook) |
| Choose which files to write | `uv run --locked --python 3.13 civic-survey run --input examples/service-area-tables.csv --config examples/report-tables.json --formats xlsx,csv --output output/service-area-tables` | [Output formats](docs/details.md#choose-output-formats) |
| Use approved final weights | `uv run --locked --python 3.13 civic-survey run --input examples/quarter.csv --config examples/report-supplied.json --output output/quarter-supplied` | [Final weights](deliverables/runbook.md#use-approved-final-weights) |
| Check the bundle from Try it (all formats by default) | `uv run --locked --python 3.13 python scripts/verify_bundle.py output/quarter` | [Check the bundle](deliverables/runbook.md#3-verify-before-circulating) |
| Rebuild the report from the public Washington survey | `uv run --locked --python 3.13 civic-survey demo` | [Rebuild the case study](docs/details.md#run-the-public-case-study) |
| Rebuild the Washington report from cached files | `uv run --offline --locked --python 3.13 civic-survey demo --offline --output output/demo-rerun` | [Use cached files](docs/details.md#rebuild-the-washington-report-from-cached-files) |
| Estimate the share without health insurance by age | `uv run --locked --python 3.13 civic-survey run --input output/nhanes-insurance/nhanes-insurance.csv --config output/nhanes-insurance/nhanes-insurance.json --output output/nhanes-insurance/report` | [Prepare the NHANES inputs](docs/case-nhanes-insurance.md#prepare-the-nhanes-inputs) |

## Input

- The respondent CSV has one row per person and includes the design and report columns.
- The margins CSV uses `factor,level,target` with positive targets and equal totals across factors.
- Use UTF-8, quote numbers with thousands commas and keep category labels consistent.
- Use a JSON settings file to name the report, list the groups and choose screening.

See the [input examples](docs/details.md#prepare-the-input-files) and the
[list of report files](docs/details.md#read-the-report-files).

## Limits

- Outcomes must be coded `0`, `1` or blank. Recode rating scales, refusals and don't-know answers before running the tool and document how they affect the denominator.
- Use the confidence intervals only for probability samples. Adding weights and design columns to an open-link or other volunteer survey cannot establish its sampling error. [AAPOR disclosure standards](https://aapor.org/standards-and-ethics/disclosure-standards/)
- PDF export checks display labels against the bundled fonts. An unsupported character stops the run with exit code `2` before any report files are written. [PDF font limits](deliverables/runbook.md#1-prepare-the-survey-files)
- Variance assumes the first-stage sample was drawn with replacement, with no finite population correction or replicate weights.
- Weighting corrects the sample's composition on the chosen margins only. Coverage and nonresponse bias need separate thought.
- Intervals are for single estimates. Comparing two groups needs a separate test.

The [analyst runbook](deliverables/runbook.md) covers quarterly runs and disclosure settings.

## Tests

```sh
bash scripts/ci.sh
```

## License and sources

MIT license.

The survey source is CDC's 2024 Behavioral Risk Factor Surveillance System (BRFSS). The controls come from the U.S. Census Bureau's Vintage 2024 population estimates. CDC asks for attribution to BRFSS and describes federal data as generally public domain. Census provides attribution guidance for its public statistics. [CDC release](https://www.cdc.gov/brfss/annual_data/annual_2024.html) · [Census release](https://www.census.gov/newsroom/press-kits/2025/2024-population-estimates-characteristics.html) · [Reuse terms](docs/data-sources.md#retrieval-and-reuse)

Developed with AI coding assistants under the author's direction.
