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

Use UTF-8 CSVs and quote numbers containing thousands commas. Named extra columns are allowed. Leave missing outcomes blank and fill in design and required category fields. Keep category labels consistent across files.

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

- Weights are raked (iterative proportional fitting) to the supplied margins. Final weights that have already been approved can be used unchanged instead.
- Standard errors use Taylor linearization for a stratified, clustered sample and take the calibration into account. Intervals are 95% t-based Wald intervals.
- A cell is withheld when its estimate is too imprecise or its sample too small. An optional stricter setting also withholds cells that could be worked out from the published ones.

The estimator and its numerical checks against the R `survey` package are described in [docs/statistical-method.md](statistical-method.md).

## Washington case study

See the [board brief PDF](../deliverables/demo/board-summary.pdf), [Excel crosstabs](../deliverables/demo/crosstabs.xlsx) or [HTML crosstabs](../deliverables/demo/crosstabs.html) for the 2024 Washington survey.

Among the same 25,743 valid responses, the estimate for fair or poor health was 16.06% after calibration to Census age and sex totals and 17.23% with CDC's published final weights. The difference was 1.17 percentage points. [Case study and rebuild instructions](#run-the-public-case-study)

![Washington crosstabs showing response counts, estimates, confidence intervals and cell statuses.](crosstabs-example.png)

The 2024 Behavioral Risk Factor Surveillance System (BRFSS) telephone survey covers noninstitutionalized Washington adults. Of 25,800 design records, 25,743 had valid health responses. The other 57 records stayed in the design and calibration. Precision screening withheld 5 of 60 table cells. The Census civilian controls can include adults in institutions. [Data sources and survey coverage](data-sources.md)

| Weights applied to the same 25,743 responses | Fair or poor health |
| --- | ---: |
| Custom calibration to Census age and sex totals | 16.06% |
| CDC published final weights | 17.23% |

The estimates differ by 1.17 percentage points. The custom estimate has a 95% confidence interval of 15.6% to 16.6%. CDC uses additional calibration controls. [CDC benchmark and verification](data-sources.md#published-cdc-benchmark)

The board chart uses the age-group estimates and intervals below.

| Age group | Estimate | 95% confidence interval |
| --- | ---: | ---: |
| 18–34 | 13.6% | 12.5%–14.7% |
| 35–49 | 14.8% | 13.8%–15.8% |
| 50–64 | 18.5% | 17.5%–19.5% |
| 65+ | 18.4% | 17.5%–19.3% |

| Sample deliverable | Use |
| --- | --- |
| [Board brief PDF](../deliverables/demo/board-summary.pdf) and [HTML](../deliverables/demo/board-summary.html) | Headline estimate, uncertainty and age-group results |
| [Crosstab PDF](../deliverables/demo/crosstabs.pdf) and [HTML](../deliverables/demo/crosstabs.html) | Overall, age, sex, race and ethnicity breakdowns and crossed cells |
| [Excel workbook](../deliverables/demo/crosstabs.xlsx) | Filterable numeric cells, release flags, calibration checks and methods |
| [Aggregate CSV](../deliverables/demo/estimates.csv) and [run manifest](../deliverables/demo/manifest.json) | Analysis-ready release values, data provenance, input hashes and artifact hashes |

The [numeric checks](statistical-method.md#independent-reference) compare the sample with R survey and the published CDC result.

## Run the public case study

The first run downloads about 54 MB from CDC and the U.S. Census Bureau and writes the bundle to `output/demo/`.

```bash
uv run --locked --python 3.13 civic-survey demo
```

### Rebuild the Washington report from cached files

Once both source files are cached, the analysis can run without accessing CDC or Census. Dependencies should already be installed. Each run uses a fresh output directory.

```bash
uv run --offline --locked --python 3.13 civic-survey demo --offline --output output/demo-rerun
```

The workflow runs on CPU and needs no account or API key. It validates both input hashes and streams the BRFSS archive without unpacking the national file. The raw survey inputs are retrieved from the agencies. See attribution, reuse guidance and the field map in [Data sources](data-sources.md).

## Methods and scope

- Iterative proportional fitting aligns the weights to positive categorical population margins. The workbook shows the starting, target and achieved totals for each level and summarizes individual weight adjustments. A separate supplied-final-weights mode preserves previously approved weights.
- Calibrated weighted proportions use a binary outcome. Variance uses Taylor linearization for a stratified, clustered design and projects the ratio score on the calibration controls. Reported intervals are pointwise 95% t-Wald intervals. A domain's variance calculation retains the full design.
- Precision flags screen unreliable or unavailable estimates and explain withheld cells. The explicit `"disclosure": "complementary"` setting checks exact linear recovery from weighted rates and bases and withholds additional cells. The confidential export profile also omits support diagnostics and detailed reasons. Confidential releases require a separate assessment of side information, linked releases and nonlinear inference. [Runbook disclosure guidance](../deliverables/runbook.md#precision-and-disclosure)
- The variance model assumes first-stage sampling with replacement. It treats controls as fixed and reports sampling uncertainty. For finite population corrections, replicate weights or other outcome types, use an appropriate design workflow such as [R survey](https://cran.r-project.org/package=survey).
- Weighting adjusts observed composition on the supplied margins. Coverage differences, item nonresponse and other sources of bias require separate assessment. Confidence intervals in this report describe individual estimates. Formal subgroup comparisons need a separate contrast.

The [statistical method and validation](statistical-method.md) describe the estimator, singleton-stratum policies and numeric checks against R survey.
