# Civic Survey Reports: details

Start with the [synthetic example](../README.md#try-it) or use the [analyst runbook](../deliverables/runbook.md) for your own survey.

The runbook shows how to [use approved final weights](../deliverables/runbook.md#use-approved-final-weights)
and [check the report bundle](../deliverables/runbook.md#3-verify-before-circulating).
A report bundle is the folder that holds the exported files. The
[NHANES example](case-nhanes-insurance.md#prepare-the-nhanes-inputs) shows how to
estimate the share without health insurance by age.
Another worked case, [California schools](case-california-schools.md#prepare-the-input),
estimates the share of schools that met their growth target by school type.
The [Puget Sound travel case](case-psrc-vehicles.md) estimates the share of households with no vehicles by county.

## Hide rates that can be worked out from other cells

Start with the [single-outcome example](../README.md#try-it). Run this
version from the repository root with the same simulated data.

For internal review, use `"disclosure": "precision"` in the report settings.
It hides rates that fail the reliability checks. A weighted base is the sum of
the weights for all valid answers in a group.

In this example, multiply the overall and main service area rates by their
weighted bases to get the weighted counts of yes answers. Subtract the main
area's count and base from the overall count and base. Divide the remaining
count by the remaining base to get the small area's hidden rate (32.50%). The
example below sets `"disclosure": "complementary"` to hide the main area's rate
as well.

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

Use the [confidential release settings and review steps](../deliverables/runbook.md#prepare-a-confidential-export) before sharing this report.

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

### Read coded tenant service answers

In `run-wave`, key `outcome_answers` by the configured outcome name and list
`yes`, `no` and optional `exclude` codes as strings. Codes ignore case and
surrounding spaces. Blank answers stay missing, and an unlisted code stops the import.

```sh
uv run --locked --python 3.13 civic-survey run-wave \
  --input examples/tenant-services.csv --config examples/tenant-services.json \
  --formats xlsx,csv --output output/tenant-services
```

```text
Precision screening kept 5 of 6 cells across 2 outcomes.
Open output/tenant-services/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/tenant-services/manifest.json for the file list.
```

## Compare two survey waves

From the repository root, run the preparation and `run-wave` commands below to
create `output/boarding/report-10` and `output/boarding/report-11` for both
comparison formats.

For other surveys, keep the original `manifest.json` and `estimates.csv` together
in each report folder from `run-wave` or `run`. The `format_version` field in
`manifest.json` must be `4` or `5`.
Add `--verify-estimates` to check each original CSV against the byte count and
SHA-256 in its manifest. The check needs only these two files from each report.

Check that the waves cover comparable populations, outcome definitions, group
boundaries and methods before passing `--confirm-comparable`. Keep outcome labels
and raw group keys consistent. For `run`, the report title is the outcome label.

The [synthetic boarding interviews](../examples/boarding-interviews.csv) have
240 rows across October and November 2026. Wards are sampled separately using
route shifts. The script keeps ward codes such as `02` and uses the supplied
rider-trip weights. It marks waits over 15 minutes and ratings of 4 or 5 as yes,
and keeps blank answers blank.

```sh
python3 examples/prepare_transit.py examples/boarding-interviews.csv output/boarding --stratify-by-ward
for month in 10 11; do
  uv run --locked --python 3.13 civic-survey run-wave \
    --input "output/boarding/transit-2026-$month.csv" \
    --config "output/boarding/transit-2026-$month.json" \
    --formats csv --output "output/boarding/report-$month"
done
```

```sh
uv run --locked --python 3.13 civic-survey compare-waves \
  --earlier output/boarding/report-10 --later output/boarding/report-11 \
  --confirm-comparable --verify-estimates --output output/boarding/comparison.csv
```

```text
Verified both estimate CSVs against their manifests.
Compared 5 of 6 cells across 2 outcomes.
Wrote output/boarding/comparison.csv.
```

The UTF-8 CSV includes the original cell ID, each wave's screening status and
its settings. It omits columns that would be entirely blank. For example, the
service rating row with cell ID `[["ward"],["01"]]` has `Suppressed` for November
and a blank change. Change is blank when either estimate is screened out or
absent. Use a design-based contrast for inference on the change.

### Estimate the change interval for independent waves

Use the two synthetic boarding CSVs created in the [preparation step above](#compare-two-survey-waves).
With the [R survey package](https://r-survey.r-forge.r-project.org/pkgdown/docs/)
installed, run this example from the repository root.

```sh
Rscript --vanilla examples/compare_transit_intervals.R \
  output/boarding/transit-2026-10.csv output/boarding/transit-2026-11.csv \
  output/boarding/wait-change.md
```

```text
95% intervals excluded zero in 0 of 2 wards.
Wrote output/boarding/wait-change.md.
```

For the share of rider trips with a wait over 15 minutes, the file reports
November minus October. Change and both interval bounds are in percentage
points.

| Ward code | Change (percentage points) | 95% interval lower | 95% interval upper |
| --- | ---: | ---: | ---: |
| 01 | -1.5 | -10.4 | 7.5 |
| 02 | +7.3 | -3.2 | 17.9 |

Use a `.csv` output path for a spreadsheet. Import the ward code as text in
Excel to keep leading zeros. Use a new file path in an existing folder. Choose
Markdown for ward codes that start with `=`, `+`, `-`, or `@`.
To use your own data, supply one CSV per wave with
`stratum`, `psu`, `base_weight`, `Ward` and `Waited more than 15 minutes`.
Use final rider-trip weights and code the answer as 0, 1 or blank. Blank answers
stay in the design and leave the denominator. Each ward needs valid answers
from at least two PSUs in a stratum and a positive variance in each wave.

Use this example for comparable, independently drawn probability samples.
For overlapping samples, estimate the covariance between waves. The script
adds the two stratified Taylor variances, treats final weights as fixed, and
uses an approximate t interval with Welch-Satterthwaite degrees of freedom.
It assumes at least two sampled PSUs per stratum and no finite-population
correction. Apply your release rules before sharing the intervals.

## Make a monthly comparison workbook

Follow the [boarding interview setup](#compare-two-survey-waves) to create
`output/boarding/report-10` and `output/boarding/report-11`.

An `.xlsx` comparison opens with `Monthly summary`, a five-column table. Copy
the table with its population and notes for an internal report. The wave columns
show the estimate, confidence interval and valid response count when the
estimate passed screening and the source report released the count. The change
is descriptive. The filterable `Wave comparison` sheet keeps group keys as text
and includes the original cell IDs and screening statuses. `Notes` lists source
reports and each wave's settings.

```sh
uv run --locked --python 3.13 civic-survey compare-waves \
  --earlier output/boarding/report-10 --later output/boarding/report-11 \
  --confirm-comparable --output output/boarding/comparison.xlsx
```

```text
Compared 5 of 6 cells across 2 outcomes.
Wrote output/boarding/comparison.xlsx.
```

The first sheet shows the population, rider trips on municipal buses. Estimates
and 95% confidence intervals are percentages. Change is November minus October,
calculated before rounding.

| Outcome | Group | October 2026 | November 2026 | Change (percentage points) |
| --- | --- | --- | --- | ---: |
| Waited more than 15 minutes | 02 | 27.5 (19.0 to 35.9); n=58 | 34.8 (26.0 to 43.6); n=58 | +7.3 |
| Rated service 4 or 5 of 5 | 01 | 75.7 (69.3 to 82.2); n=60 | Suppressed | |
| Rated service 4 or 5 of 5 | 02 | 72.2 (64.7 to 79.8); n=58 | 59.7 (50.9 to 68.5); n=58 | -12.6 |

## Run a vendor month

The simulated garbage collection survey has 480 households per month, with
eight sampled blocks in each of four wards. The [October export](../examples/collection-vendor-oct.csv)
and [November export](../examples/collection-vendor-nov.csv) contain dates,
household and ward codes, survey design columns and final weights in represented
households. The [reusable settings](../examples/collection-month.json) map these
columns and define two outcomes. The [ward names](../examples/collection-wards.csv)
are fictional.

From the repository root, prepare the first report once. Omit `--earlier` for
the first month. Open `output/collection-oct/report/crosstabs.xlsx` for the
first month's screened estimates, including the 76.4% overall on-time pickup rate.

```sh
uv run --locked --python 3.13 civic-survey run-month \
  --input examples/collection-vendor-oct.csv --config examples/collection-month.json \
  --month 2026-10 --output output/collection-oct
```

```text
On-time pickup had 464 valid responses in 2026-10.
311 resolved within five business days had 222 valid responses in 2026-10.
Wrote output/collection-oct/respondents.csv and the report in output/collection-oct/report.
```

Use the same settings with the next vendor export and the previous `report`
folder. Check that the populations, outcomes, groups and methods match before
passing `--confirm-comparable`.

```sh
uv run --locked --python 3.13 civic-survey run-month \
  --input examples/collection-vendor-nov.csv --config examples/collection-month.json \
  --month 2026-11 --earlier output/collection-oct/report --confirm-comparable \
  --group-labels examples/collection-wards.csv --output output/collection-nov
```

```text
Compared 2 of 10 cells across 2 outcomes.
On-time pickup had 464 valid responses in 2026-11.
311 resolved within five business days had 216 valid responses in 2026-11.
Wrote output/collection-nov/comparison.xlsx.
Wrote output/collection-nov/respondents.csv and the report in output/collection-nov/report.
```

The workbook starts with `Monthly summary`. Estimates and 95% confidence
intervals are percentages. `n` is the unweighted number of valid responses.
Change is November minus October, calculated before rounding.

| Outcome | Group | Earlier wave<br>2026-10 | Later wave<br>2026-11 | Change (percentage points) |
| --- | --- | --- | --- | ---: |
| On-time pickup | All respondents | 76.4 (72.0 to 80.8); n=464 | 72.2 (66.9 to 77.6); n=464 | -4.2 |
| On-time pickup | 02 - East Grove | Suppressed | Suppressed | |
| 311 resolved within five business days | All respondents | 72.5 (67.3 to 77.6); n=222 | 72.1 (64.8 to 79.3); n=216 | -0.4 |

Both waves have only seven design degrees of freedom in each ward. The settings
require eight. `Wave comparison` shows the reason and keeps the original cell ID,
such as `[["ward"],["02"]]`. `Notes` gives the outcome definitions, valid totals,
survey sources and weight sources. Keep `respondents.csv` with the analyst files.
Use `report` as `--earlier` next month.

### Set up your export once

Use `init-config` to save a draft vendor JSON and list every column's distinct
values on standard error. It reports the headers it selected, prefers exact
names over aliases, and accepts repeated `--yes`, `--no` and `--exclude` options
to classify the selected question's answers.

```sh
uv run --locked --python 3.13 civic-survey init-config \
  --input examples/park-vendor.csv --outcome park_cleanliness_rating --output park-draft.json
```

```text
Selected columns: date_column="SURVEY_DATE", stratum="Sample_Stratum", psu="sample_block_id", base_weight="FINAL_HOUSEHOLD_WEIGHT", ward="ward_code", outcome="Park_Cleanliness_Rating".
Classify the answers for 'Park_Cleanliness_Rating' with --yes, --no and, if needed, --exclude.
"Park_Cleanliness_Rating": ["", " VERY SATISFIED ", "Don't know", "Neither satisfied nor dissatisfied", "Not applicable", "Somewhat dissatisfied", "Somewhat satisfied", "Very dissatisfied"]
```

- Save the vendor export as a local UTF-8 CSV, with or without a BOM.
  Empty rows and fully blank trailing columns are skipped. Use four-digit
  years in ISO dates or dates such as `11/07/2026`. Set `date_order` to `dmy` for
  day-first dates. The command keeps the month named by `--month`.
- In `columns`, map `stratum`, `psu`, `base_weight` and your reporting domains
  to their source headers. Case and surrounding spaces are ignored. If a vendor
  renames a header, update the mapped source name in the settings. Add keys such
  as `household_id` to carry them through as text. Use supplied final weights
  and record their source and units in `report.weights_source`. In the default
  decimal-point mode, quote weights with thousands commas, such as `"1,250"`.
- In `outcomes`, give each outcome a label, source `column`, `at_most` cutoff,
  `unit` and `definition`. A value at or below the cutoff becomes `1`. A higher
  value becomes `0`. Use `minimum` to reject impossible values. The optional
  `eligible` rule names a flag column and its `yes` and `no` codes.
- In the example, days late at or below zero count as on time. The 311 outcome
  includes households that filed a request and reported a duration. Five
  business days counts as within the target. Ineligible and blank answers stay
  blank. If a column has no valid answers, the report still shows the outcome
  and `respondents.csv` omits the empty column.

The output CSV uses UTF-8 with a BOM. If Excel would convert a code such as `02`
to a number, import the code column as Text. [Excel import settings](https://support.microsoft.com/en-us/excel/data-import-and-analysis-options-in-excel)

### Report a Qualtrics export by gallery

Pass `--export-format qualtrics` to `init-config` or set `"export_format": "qualtrics"`
in the vendor JSON. The import maps the first-record field IDs and checks the
two metadata records before counting responses, including when a question spans lines.

```sh
uv run --locked --python 3.13 civic-survey run-week \
  --input examples/museum-qualtrics.csv --config examples/museum-week.json \
  --week-of 2026-11-30 --output output/museum-week
```

```text
Satisfied with the gallery visit had 180 valid responses in 2026-11-30 through 2026-12-06.
Wrote output/museum-week/respondents.csv and the report in output/museum-week/report.
```

### Report spreadsheet timestamps

Numeric dates can include a 12-hour time such as `11/30/2026 4:05 PM` or a
24-hour time such as `11/30/2026 16:05:00`. The report uses the written date,
with `date_order` specifying the order of the month and day.

```sh
uv run --locked --python 3.13 civic-survey run-week \
  --input examples/park-week-timestamps.csv --config examples/park-week-timestamps.json \
  --week-of 2026-11-30 --output output/park-cleanliness-week
```

```text
Satisfied with park cleanliness had 120 valid responses in 2026-11-30 through 2026-12-06.
Wrote output/park-cleanliness-week/respondents.csv and the report in output/park-cleanliness-week/report.
```

### Read semicolon exports and decimal commas

Vendor settings default to comma-delimited fields and decimal points. To keep
a localized export as delivered, pass `--delimiter semicolon --decimal comma`
to `init-config`, or set `"delimiter": "semicolon"` and `"decimal": "comma"`
independently in the vendor JSON.

Decimal-comma mode reads weights and numeric outcome values such as `1 250,50`,
including nonbreaking grouping spaces. Quote values containing the delimiter.
Keep decimal points in JSON cutoffs, such as `"at_most": 12.5`.

The simulated [cooling site export](../examples/cooling-access.csv) uses
semicolon fields, day-first dates and decimal commas. Its
[settings](../examples/cooling-access.json) count trips of 12.5 minutes or less.

```sh
uv run --locked --python 3.13 civic-survey run-week \
  --input examples/cooling-access.csv --config examples/cooling-access.json \
  --week-of 2026-11-30 --output output/cooling-week
```

```text
Reached the site within 12.5 minutes had 136 valid responses in 2026-11-30 through 2026-12-06.
Wrote output/cooling-week/respondents.csv and the report in output/cooling-week/report.
```

The overall weighted rate in `Crosstabs` is 60.7% (95% interval 53.6% to 67.8%).

### Report a week by branch

Pass `--domain` the source header for the breakdown, such as `Branch` or
`"Branch Code"`, to use it in place of the automatic ward breakdown. The
[simulated library export](../examples/library-visits.csv) has final visit
weights and exit interviews from randomly sampled time blocks in two branches.

```sh
uv run --locked --python 3.13 civic-survey init-config \
  --input examples/library-visits.csv --domain Branch \
  --outcome 'Satisfied with library service' \
  --yes 'Very satisfied' --yes 'Somewhat satisfied' \
  --no 'Neither satisfied nor dissatisfied' --no 'Somewhat dissatisfied' --no 'Very dissatisfied' \
  --exclude 'Not applicable' --output output/library-draft.json
```

Set the report title, population, survey source and weight source in the draft
once. Reuse those settings with `run-week`, which keeps the `--week-of` date
and the next six calendar dates, including across month boundaries. The mapped
date column needs a day on every row. A timestamp uses its written calendar date.

```sh
uv run --locked --python 3.13 civic-survey run-week \
  --input examples/library-visits.csv --config output/library-draft.json \
  --week-of 2026-11-30 --output output/library-week
```

```text
Satisfied with library service had 116 valid responses in 2026-11-30 through 2026-12-06.
Wrote output/library-week/respondents.csv and the report in output/library-week/report.
```

Open `output/library-week/report/crosstabs.xlsx` for the counts and screened
satisfaction estimates. Valid responses exclude blanks and "Not applicable".

| Group | Valid n | Weighted satisfaction | 95% confidence interval |
| --- | ---: | ---: | ---: |
| All respondents | 116 | 74.8% | 69.0% to 80.5% |
| Central | 58 | 78.2% | 70.3% to 86.1% |
| Harbor | 58 | 71.4% | 62.1% to 80.8% |

### Compare school breakfast pickup weeks

Use a seven-day report ending before the current week for `--earlier`, and
pass `--confirm-comparable` after checking the populations, outcomes, groups
and methods. The simulated pickup sample below counts waits of five minutes
or less and writes a `Weekly summary` in `comparison.xlsx` alongside the new
`report` folder for next week.

```sh
uv run --locked --python 3.13 civic-survey run-week \
  --input examples/breakfast-pickups.csv --config examples/breakfast-settings.json \
  --week-of 2026-11-23 --output output/breakfast-prior

uv run --locked --python 3.13 civic-survey run-week \
  --input examples/breakfast-pickups.csv --config examples/breakfast-settings.json \
  --week-of 2026-11-30 --earlier output/breakfast-prior/report --confirm-comparable \
  --group-labels examples/breakfast-sites.csv --output output/breakfast-current
```

```text
Compared 3 of 3 cells across 1 outcome.
Breakfast pickup within five minutes had 116 valid responses in 2026-11-30 through 2026-12-06.
Wrote output/breakfast-current/comparison.xlsx.
Wrote output/breakfast-current/respondents.csv and the report in output/breakfast-current/report.
```

| Group | Nov 23–29 | Nov 30–Dec 6 | Change (percentage points) |
| --- | ---: | ---: | ---: |
| All respondents | 66.1% | 74.6% | +8.5 |
| 01 - East Breakfast Hall | 60.6% | 70.0% | +9.4 |
| 02 - West Breakfast Hall | 71.7% | 79.2% | +7.5 |

### Map vendor answer choices

The [simulated park survey CSV](../examples/park-vendor.csv) contains 96
households per month in two wards. The [park settings](../examples/park-month.json)
use `answers.yes` for very or somewhat satisfied and `answers.no` for the
neutral and dissatisfied choices. These map to `1` and `0`. Blanks and the
optional `answers.exclude` choices stay blank and do not count in the
denominator. Matching ignores case and surrounding spaces. Put each choice
in only one list. For an unlisted choice, fix the CSV or add the choice to
the appropriate list in the settings. An outcome can use either answer lists
or a numeric cutoff. The optional `eligible` filter works with both.

From the repository root, keep the first month's prepared CSV and report.
The CSV keeps household, ward and sampling keys as text.

```sh
uv run --locked --python 3.13 civic-survey run-month \
  --input examples/park-vendor.csv --config examples/park-month.json \
  --month 2026-10 --output output/park-oct
```

```text
Satisfied with park cleanliness had 89 valid responses in 2026-10.
Wrote output/park-oct/respondents.csv and the report in output/park-oct/report.
```

For a handoff with one file, use `--comparison-only` with an earlier report.
Use the normal monthly folder when you also need the prepared data and a
report folder to carry forward to the next month.

```sh
uv run --locked --python 3.13 civic-survey run-month \
  --input examples/park-vendor.csv --config examples/park-month.json \
  --month 2026-11 --earlier output/park-oct/report --confirm-comparable \
  --comparison-only --output output/park-comparison.xlsx
```

```text
Compared 2 of 3 cells across 1 outcome.
Satisfied with park cleanliness had 88 valid responses in 2026-11.
Wrote output/park-comparison.xlsx.
```

These rows are from `Monthly summary`. The rates and 95% interval endpoints are
percentages. Weights count represented households. `Notes` records the answer
lists, denominator, settings and input file.

| Outcome | Group | Earlier wave<br>2026-10 | Later wave<br>2026-11 | Change (percentage points) |
| --- | --- | --- | --- | ---: |
| Satisfied with park cleanliness | All respondents | 74.1 (65.6 to 82.6); n=89 | 62.6 (54.0 to 71.1); n=88 | -11.5 |
| Satisfied with park cleanliness | 02 | 75.8 (61.0 to 90.7); n=44 | Suppressed | |

### Add names and reasons to an existing comparison

If you already have two report folders, use `compare-waves` with `--group-labels`.
The UTF-8 CSV has `field,code,name` columns and may have fully blank trailing columns.
Use the reporting field and the original code, including any leading zeros.
Codes without a match keep their original labels. Use `--handoff` on its own to
include notes and reasons with no lookup.

```sh
uv run --locked --python 3.13 civic-survey compare-waves \
  --earlier output/collection-oct/report --later output/collection-nov/report \
  --confirm-comparable --group-labels examples/collection-wards.csv \
  --output output/collection-review.xlsx
```

```text
Compared 2 of 10 cells across 2 outcomes.
Wrote output/collection-review.xlsx.
```

For waves made with `run-wave`, add an `outcome_definitions` object to the report
settings to record definitions by outcome label. Older reports can leave some
details unrecorded. A confidential report keeps the release-policy reason and
omits support counts.

## Prepare the input files

Follow the [survey file requirements](../deliverables/runbook.md#1-prepare-the-survey-files). Here are the design and report columns in the example respondent CSV.

```csv
stratum,psu,base_weight,age_group,sex,outcome,service_area
S1,P1,78,18-39,Male,1,Small service area
S1,P1,82,40+,Female,0,Main service area
S1,P2,83,18-39,Female,,Main service area
S1,P2,86,40+,Male,1,Main service area
```

Use the [example margins](../examples/margins.csv) and [report settings](../examples/report.json) as templates.

## Read the report files

The first line of output counts the cells that passed screening. Open the workbook to review the estimates and the status for each cell.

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
- Use the confidence intervals only for probability samples. Weights and design columns alone cannot establish sampling error for an open-link or other volunteer survey. [AAPOR disclosure standards](https://aapor.org/standards-and-ethics/disclosure-standards/)
- Review the [screening policies and disclosure limits](../deliverables/runbook.md#precision-and-disclosure) before sharing estimates.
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

```text
Precision screening kept 55 of 60 cells.
Open output/demo/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/demo/manifest.json for the file list.
```

### Rebuild the Washington report from cached files

Run the [public case study](#run-the-public-case-study) first to cache both source files and install the dependencies. Then run offline from the same repository root with a fresh output directory.

```bash
uv run --offline --locked --python 3.13 civic-survey demo --offline --output output/demo-rerun
```

```text
Precision screening kept 55 of 60 cells.
Open output/demo-rerun/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/demo-rerun/manifest.json for the file list.
```

The workflow runs on CPU and needs no account or API key. It validates both input hashes and streams the BRFSS archive without unpacking the national file. The raw survey inputs are retrieved from the agencies. See attribution, reuse guidance and the field map in [Data sources](data-sources.md).
