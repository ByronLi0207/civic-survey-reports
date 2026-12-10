# civic-survey-reports

For municipal and public health survey analysts who need to answer a yes/no question about a population or its subgroups. Use a survey with a known sampling design to calculate weighted percentages and confidence intervals and see which estimates are too imprecise to report.

Use `run` for one yes/no outcome, such as fair or poor self-rated health. Use `run-wave` for several outcomes from the same survey wave.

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

Use `precision` for internal review. The overall rate and the main service area's rate and weighted bases together reveal the withheld small area's rate (32.50%). With the same inputs, `--config examples/report-complementary.json --output output/quarter-complementary` also withholds the main area's rate and keeps 5 of 11 cells.

To prepare a confidential export, use complementary suppression and an approved list of groups. This example leaves out counts, weighted bases and detailed reasons. Have the release owner review any bundle against prior releases and other available information before sharing it. [Disclosure guidance](deliverables/runbook.md#precision-and-disclosure)

```sh
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report-confidential.json --output output/quarter-confidential
```

```text
Confidential screening kept 1 of 3 cells.
Open output/quarter-confidential/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/quarter-confidential/manifest.json for the file list.
```

## Report several outcomes in one wave

```sh
uv run --locked --python 3.13 civic-survey run-wave \
  --input examples/wave.csv --margins examples/wave-margins.csv \
  --config examples/wave.json --output output/wave
```

```text
Precision screening kept 6 of 6 cells across 2 outcomes.
Open output/wave/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
The board brief covers only the first outcome, 'Service satisfaction'.
See output/wave/manifest.json for the file list.
```

List the binary columns in `outcomes` in the settings file. Calibration uses the whole sample once. Each estimate uses the nonblank responses for its outcome. The crosstabs, workbook and CSV include every outcome. The board brief uses the first outcome.

## Input

The respondent CSV has one row per person. Include the design columns and the columns used in the report.

```csv
stratum,psu,base_weight,age_group,sex,outcome,service_area
S1,P1,78,18-39,Male,1,Small service area
S1,P1,82,40+,Female,0,Main service area
S1,P2,83,18-39,Female,,Main service area
S1,P2,86,40+,Male,1,Main service area
```

The margins CSV uses `factor,level,target` with a positive target for each level of each weighting factor. Every factor must add up to the same population total. [Example margins](examples/margins.csv)

Use UTF-8 CSVs and quote numbers containing thousands commas. Named extra columns are allowed. Leave missing outcomes blank and fill in design and required category fields. Keep category labels consistent across files.

The settings file names the report, lists the groups to tabulate and sets the screening policy. See [examples/report.json](examples/report.json) for the full settings.

## Output

| File | Contents |
| --- | --- |
| `crosstabs.html`, `crosstabs.pdf`, `crosstabs.xlsx` | estimates and intervals that passed screening, with a status for each cell. The standard workbook also shows calibration results when raking. |
| `estimates.csv` | report values and screening statuses, one row per cell |
| `board-summary.html`, `board-summary.pdf` | a one-page summary with the headline estimate and a selected breakdown when available |
| `manifest.json` | report settings and checksums of the output files. Standard bundles also record input checksums. |

### Choose output formats

`run` and `run-wave` accept a comma-separated list of `xlsx`, `csv`, `pdf` and `html`. By default they write all four formats. The manifest always lists the files produced.

From the root of a cloned repository, export tables for a simulated survey with a bilingual report title.

```sh
uv run --locked --python 3.13 civic-survey run \
  --input examples/service-area-tables.csv --config examples/report-tables.json \
  --formats xlsx,csv --output output/service-area-tables
```

```text
Precision screening kept 7 of 8 cells.
Open output/service-area-tables/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/service-area-tables/manifest.json for the file list.
```

## Method

- Weights are raked (iterative proportional fitting) to the supplied margins. Final weights that have already been approved can be used unchanged instead.
- Standard errors use Taylor linearization for a stratified, clustered sample and take the calibration into account. Intervals are 95% t-based Wald intervals.
- A cell is withheld when its estimate is too imprecise or its sample too small. An optional stricter setting also withholds cells that could be worked out from the published ones.

The estimator and its numerical checks against the R `survey` package are described in [docs/statistical-method.md](docs/statistical-method.md).

## A real example

See the [board brief PDF](deliverables/demo/board-summary.pdf), [Excel crosstabs](deliverables/demo/crosstabs.xlsx) or [HTML crosstabs](deliverables/demo/crosstabs.html) for the 2024 Washington survey.

Among the same 25,743 valid responses, the estimate for fair or poor health was 16.06% after calibration to Census age and sex totals and 17.23% with CDC's published final weights. The difference was 1.17 percentage points. [Case study and rebuild instructions](docs/details.md#washington-case-study)

![Washington crosstabs showing response counts, estimates, confidence intervals and cell statuses.](docs/crosstabs-example.png)

The survey source is CDC's 2024 Behavioral Risk Factor Surveillance System (BRFSS). The controls come from the U.S. Census Bureau's Vintage 2024 population estimates. CDC asks for attribution to BRFSS and describes federal data as generally public domain. Census provides attribution guidance for its public statistics. [CDC release](https://www.cdc.gov/brfss/annual_data/annual_2024.html) · [Census release](https://www.census.gov/newsroom/press-kits/2025/2024-population-estimates-characteristics.html) · [Reuse terms](docs/data-sources.md#retrieval-and-reuse)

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

MIT license.

Developed with AI coding assistants under the author's direction.
