# Civic Survey Reports: details

Start with the [synthetic example](../README.md#try-it) or use the [analyst runbook](../deliverables/runbook.md) for your own survey.

## Hide rates that can be worked out from other cells

Start with the [single-outcome example](../README.md#try-it). Run this
version from the repository root with the same simulated data.

Use `precision` for internal review. The overall rate and the main service area's rate and weighted bases together reveal the withheld small area's rate (32.50%). With the same inputs, `--config examples/report-complementary.json --output output/quarter-complementary` also withholds the main area's rate and keeps 5 of 11 cells.

```sh
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report-complementary.json --output output/quarter-complementary
```

```text
Precision and disclosure screening kept 5 of 11 cells.
Open output/quarter-complementary/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/quarter-complementary/manifest.json for the file list.
```

## Prepare a confidential export

To prepare a confidential export, use complementary suppression and an approved list of groups. This example leaves out counts, weighted bases and detailed reasons. Have the release owner review any bundle against prior releases and other available information before sharing it. [Disclosure guidance](../deliverables/runbook.md#precision-and-disclosure)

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

### Save private diagnostics

Use a new file outside the public bundle. Keep it in a directory with access
limited to authorized analysts. [Runbook guidance](../deliverables/runbook.md#prepare-a-confidential-export)

```sh
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report-confidential.json --output output/quarter-confidential-debug \
  --analyst-diagnostics output/private/quarter-diagnostics.json
```

```text
Confidential screening kept 1 of 3 cells.
Open output/quarter-confidential-debug/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/quarter-confidential-debug/manifest.json for the file list.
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

## Compare two survey waves

From the repository root, run the preparation and `run-wave` commands below to
create `output/transit/report-10` and `output/transit/report-11`.

For other surveys, keep each `run-wave` or `run` bundle's original
`manifest.json` and `estimates.csv` together. The command accepts format 4 and 5
bundles. Check that the waves cover comparable populations, outcome definitions,
group boundaries and methods before passing `--confirm-comparable`. Keep outcome
labels and raw group keys consistent. For `run`, the report title is the
outcome label.

The [synthetic transit fieldwork](../examples/transit-fieldwork.csv) has 64
interviews each for October and November 2026. Final weights represent rider
trips. The example script keeps the ward and sampled shift keys. It codes waits
over 15 minutes and service ratings of 4 or 5 as yes and leaves blank answers
blank.

```sh
python3 examples/prepare_transit.py examples/transit-fieldwork.csv output/transit
for month in 10 11; do
  uv run --locked --python 3.13 civic-survey run-wave \
    --input "output/transit/transit-2026-$month.csv" \
    --config "output/transit/transit-2026-$month.json" \
    --formats csv --output "output/transit/report-$month"
done
uv run --locked --python 3.13 civic-survey compare-waves \
  --earlier output/transit/report-10 --later output/transit/report-11 \
  --confirm-comparable --output output/transit/comparison.csv
```

```text
Compared 6 of 10 cells across 2 outcomes.
Wrote output/transit/comparison.csv.
```

Estimates and 95% confidence intervals are percentages. Change is later minus
earlier, calculated before rounding the estimates.

| Outcome | Group | October 2026 | November 2026 | Change (percentage points) |
| --- | --- | --- | --- | ---: |
| Waited more than 15 minutes | All respondents | 42.2 (21.9 to 62.6) | 28.6 (9.2 to 47.9) | -13.6 |
| Waited more than 15 minutes | East | 35.3 (0.0 to 71.0) | Suppressed | |
| Rated service 4 or 5 of 5 | All respondents | 60.6 (33.9 to 87.2) | 70.3 (41.6 to 99.0) | +9.8 |

Use `--output output/transit/comparison.xlsx` for a filterable Excel workbook
with group keys stored as text. Its Notes sheet lists each wave's period,
confidence level, weighting method and screening settings. The UTF-8 CSV keeps
those fields in each row and omits columns that would be entirely blank. Both
files include the original cell ID and each wave's screening status. Change is
blank when either estimate is screened out or absent. Use a design-based
contrast for inference on the change.

## Make a monthly comparison workbook

Use `compare-waves --monthly-summary` with an `.xlsx` output to put a five-column
table on the first sheet. Copy the table with its notes for an internal report.
The wave columns show the estimate, confidence interval and valid response
count when the estimate passed screening and the source report released the
count. The change is descriptive. The Wave comparison sheet holds the original
cell IDs and screening status. Notes holds the wave settings.

The [synthetic boarding interviews](../examples/boarding-interviews.csv) have
240 rows across two months. Wards are sampled separately using route shifts.
The script keeps ward codes such as `02` and uses the supplied rider-trip weights.
It marks waits over 15 minutes and ratings of 4 or 5 as yes, and keeps blank
answers blank.

```sh
python3 examples/prepare_transit.py examples/boarding-interviews.csv output/boarding --stratify-by-ward
for month in 10 11; do
  uv run --locked --python 3.13 civic-survey run-wave \
    --input "output/boarding/transit-2026-$month.csv" \
    --config "output/boarding/transit-2026-$month.json" \
    --formats csv --output "output/boarding/report-$month"
done
uv run --locked --python 3.13 civic-survey compare-waves \
  --earlier output/boarding/report-10 --later output/boarding/report-11 \
  --confirm-comparable --monthly-summary --output output/boarding/comparison.xlsx
```

```text
Compared 5 of 6 cells across 2 outcomes.
Wrote output/boarding/comparison.xlsx.
```

These rows are from the first sheet. Estimates and 95% confidence intervals
are percentages. Change is November minus October, calculated before rounding.

| Outcome | Group | October 2026 | November 2026 | Change (percentage points) |
| --- | --- | --- | --- | ---: |
| Waited more than 15 minutes | 02 | 27.5 (19.0 to 35.9); n=58 | 34.8 (26.0 to 43.6); n=58 | +7.3 |
| Rated service 4 or 5 of 5 | 01 | 75.7 (69.3 to 82.2); n=60 | Suppressed | |
| Rated service 4 or 5 of 5 | 02 | 72.2 (64.7 to 79.8); n=58 | 59.7 (50.9 to 68.5); n=58 | -12.6 |

## Prepare the input files

The respondent CSV has one row per person. Include the design columns and the columns used in the report.

```csv
stratum,psu,base_weight,age_group,sex,outcome,service_area
S1,P1,78,18-39,Male,1,Small service area
S1,P1,82,40+,Female,0,Main service area
S1,P2,83,18-39,Female,,Main service area
S1,P2,86,40+,Male,1,Main service area
```

The margins CSV uses `factor,level,target` with a positive target for each level of each weighting factor. Every factor must add up to the same population total. [Example margins](../examples/margins.csv)

Use UTF-8 CSVs. Write decimal fractions with a point and quote numbers that contain thousands commas. Named extra columns are allowed. Leave missing outcomes blank and fill in design and required category fields. Match category labels exactly across files, including spaces. If labels differ only in surrounding spaces, use one spelling for the same group or give distinct groups distinct names.

The settings file names the report, lists the groups to tabulate and sets the screening policy. See [examples/report.json](../examples/report.json) for the full settings.

## Read the report files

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

## Understand the estimates

- Raking uses iterative proportional fitting to match categorical population totals. The workbook shows the starting, target and achieved totals for each level and summarizes weight adjustments. The supplied-final-weights option keeps approved weights as given.
- Taylor linearization estimates sampling variance for a stratified, clustered design and accounts for calibration when raking. Each subgroup calculation retains the full design. The 95% t-Wald intervals describe individual estimates. Formal subgroup comparisons need a separate contrast.
- Screening withholds imprecise or unavailable estimates. Set `"disclosure": "complementary"` to check whether displayed weighted rates and bases reveal withheld rates through exact linear combinations. The confidential export also omits support counts and detailed reasons. Review linked releases, other available information and nonlinear inference before sharing. [Runbook disclosure guidance](../deliverables/runbook.md#precision-and-disclosure)
- The variance calculation assumes first-stage sampling with replacement and treats control totals as fixed. Use a design method that supports finite population corrections, replicate weights or other outcome types when needed. [R survey](https://cran.r-project.org/package=survey)
- Weighting adjusts the sample composition on the supplied margins. Assess coverage and nonresponse bias separately.

The [statistical method](statistical-method.md) covers the estimator, singleton-stratum policies and numerical checks against the R `survey` package.

## Washington case study

The 2024 Behavioral Risk Factor Surveillance System (BRFSS) telephone survey covers noninstitutionalized Washington adults. Of 25,800 design records, 25,743 had valid health responses. The other 57 records stayed in the design and calibration. Precision screening withheld 5 of 60 table cells. The Census civilian controls can include adults in institutions. [Data sources and survey coverage](data-sources.md)

| Weights applied to the same 25,743 responses | Fair or poor health |
| --- | ---: |
| Custom calibration to Census age and sex totals | 16.06% |
| CDC published final weights | 17.23% |

The estimates differ by 1.17 percentage points. The custom estimate has a 95% confidence interval of 15.6% to 16.6%. CDC uses additional calibration controls. [CDC benchmark and verification](data-sources.md#published-cdc-benchmark)

| Sample deliverable | Use |
| --- | --- |
| [Board brief PDF](../deliverables/demo/board-summary.pdf) and [HTML (download and open)](../deliverables/demo/board-summary.html) | Headline estimate, uncertainty and age-group results |
| [Crosstab PDF](../deliverables/demo/crosstabs.pdf) and [HTML (download and open)](../deliverables/demo/crosstabs.html) | Overall, age, sex, race and ethnicity breakdowns and crossed cells |
| [Excel workbook](../deliverables/demo/crosstabs.xlsx) | Filterable numeric cells, screening statuses, calibration checks and methods |
| [Aggregate CSV](../deliverables/demo/estimates.csv) and [run manifest](../deliverables/demo/manifest.json) | Screened estimates, data provenance, input hashes and artifact hashes |

On GitHub, use **Download raw file** for each HTML file. Save both in the same folder and open either one in a browser to follow the links between them.

The [numeric checks](statistical-method.md#independent-reference) compare the sample with R survey and the published CDC result.

## Run the public case study

The first run downloads about 54 MB from CDC and the U.S. Census Bureau and writes the bundle to `output/demo/`.

```bash
uv run --locked --python 3.13 civic-survey demo
```

### Rebuild the Washington report from cached files

Run the [public case study](#run-the-public-case-study) first to cache both source files and install the dependencies. Then run offline from the same repository root with a fresh output directory.

```bash
uv run --offline --locked --python 3.13 civic-survey demo --offline --output output/demo-rerun
```

The workflow runs on CPU and needs no account or API key. It validates both input hashes and streams the BRFSS archive without unpacking the national file. The raw survey inputs are retrieved from the agencies. See attribution, reuse guidance and the field map in [Data sources](data-sources.md).
