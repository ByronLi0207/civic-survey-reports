# Analyst runbook

Use `run` for one binary question and `run-wave` for several questions from the same wave. Keep the input files for each wave in a protected location with access appropriate for the respondent data.

## 1. Prepare the survey files

| File | Required contents |
| --- | --- |
| Respondents CSV | `stratum` and `psu` as text identifiers, `base_weight` as a positive numeric weight, and each outcome as 0, 1 or an empty field. Name the outcome column `outcome` for `run`. Include a column for each control and reporting dimension. Use one row per sampled record and preserve the nested design. |
| Controls CSV | Raking adjusts survey weights to match known population totals for each category. Provide `factor,level,target`. Give each control category one row with a positive target. Each control's targets must add up to the same population total. Category values are case-sensitive. |
| Report settings JSON | Supply `title`, `population`, `period`, `survey_source` and an explicit `disclosure` choice. Set `margins_source` for raking. Optional settings include `weighting`, `weights_source`, `domains`, `chart_table`, `lonely_psu`, `reliability`, `release_profile`, `analysis_notes`, and `board_note`. |

Export UTF-8 CSVs with headers and a comma as the field separator. Convert decimal commas to points before export, for example `1,25` to `1.25`. A quoted `"1,250"` is read as 1250. Named unused columns can stay in the files. Filter to the intended wave before exporting. The `period` setting labels the report. For `run`, match the factor names in the settings and controls. Fill in design and required category fields. Give missing categorical labels an explicit level when you intend to include them. Match category labels exactly across files, including spaces. If labels differ only in surrounding spaces, use one spelling for the same group or give distinct groups distinct names. Each cluster ID is nested within its stratum, so repeated PSU labels in different strata are allowed.

Recode rating scales before running the tool. Clear refusals, don't-know answers and missing-value codes such as `N/A` in the outcome columns. Record how the recoding affects the denominator.

Rename export headers for strata, clusters and input weights to `stratum`, `psu` and `base_weight`. For `run-wave`, use the existing outcome headers in `outcomes` and reporting headers in `domains`. Header matching ignores case. See the [bundled example](../docs/details.md#report-several-outcomes-in-one-wave). The board brief covers the first outcome.

Use unique keys in the report JSON, including nested objects. Displayed crosstab table, category and calibration labels can contain up to 240 characters. The limit covers joined labels in crossed tables. The board accepts titles, populations and reporting periods up to 160 characters and notes up to 325. Shorten a field if its measured wrapping exceeds the available space.

The embedded PDF fonts cover Latin, Greek and Cyrillic characters in their glyph sets, including Polish accents. When PDF is selected and a label has an unsupported character, the command names the report field and Unicode code point and exits with code `2` before writing the report. Replace the display text for PDF or use `--formats xlsx,csv` to keep the original labels in the tables. [Font provenance and license](../src/surveykit/fonts/)
For XLSX, replace any invalid control character at the input location named in the error with a space or a regular line break.

In `domains`, a name creates a one-way table and an array of names creates a crossed table. For example, `["age_group", "sex", ["age_group", "sex"]]` requests both single-factor panels and their cross. Without the setting, the report creates a single-factor panel for each control. The population and source labels appear in the reports. Use concise display labels and keep source notes helpful to the board.

Set `chart_table` to a requested column name or crossed array in the same factor order, such as `"sex"` or `["age_group", "sex"]`. The board shows the first eight rows from that table. The default selects the one-way `age_group` table when present, then the first requested table. The HTML versions retain the full category names.

### Intake limits

| Operation | Maximum size |
| --- | --- |
| Reporting | 500 requested cells including the aggregate and empty Cartesian cells. The number of cells multiplied by the number of design records must be at most 100 million. |
| Uncertainty estimates with raked weights | Start at 1 and add one less than the number of categories for each control. The total must be at most 256. Multiply the total by the number of records in the respondent CSV, including records with blank answers. The result must be at most 10 million. |
| Complementary suppression | This check hides rates that would let readers work out a withheld rate. If screening keeps some rates for a question and withholds others, count the report rows with at least one valid answer. The limit is 256 such rows. Multiply that count by all records in the respondent CSV, including records with blank answers. The result must be at most 32 million. |

## 2. Produce a new bundle

Follow the [README example](../README.md#try-it) from the repository root. Use the new wave's input paths. Choose an output folder that does not yet exist. That folder is the report bundle.

In a standard report, `manifest.json` lists the report files, the software version, the settings used and fingerprints that identify the input files. Each estimate row has the same ID in the workbook's hidden `Cell ID` column and the `cell_id` column in `estimates.csv`. For reports with several questions, the question and ID together identify each row.

### Use approved final weights

Place the approved weights in the respondent file's `base_weight` column. Set `"weighting": "supplied"`, optionally label them with `weights_source`, and omit both the population control CSV and `margins_source`. List `domains` when the report needs subgroup estimates. Without them the bundle contains the aggregate only.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --config examples/report-supplied.json \
  --output output/quarter-supplied
```

```text
Precision screening kept 5 of 5 cells.
Open output/quarter-supplied/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/quarter-supplied/manifest.json for the file list.
```

The report treats these as fixed weights and uses stratified cluster Taylor variance without a calibration residual adjustment. Use a design-specific procedure if inference must account for the original calibration.

## 3. Verify before circulating

Run the [main example](../README.md#try-it) to create `output/quarter` with all formats.

1. Confirm the survey frame, population controls and numerator coding, including changed question wording or department definitions.
2. For raking, review the workbook's Calibration sheet. Check starting, target and achieved totals. Inspect the minimum, 5th percentile, median, 95th percentile and maximum ratios of calibrated to starting weight. For approved final weights, confirm the weight source in the report notes and manifest.
3. Review the missing counts, screening statuses and reasons in Crosstabs. Check whether the defaults match your organization's precision and disclosure rules. For labeled subgroup estimates, review the intervals before making comparisons.
4. When exporting PDF, read the board and crosstab PDFs at normal page size. Verify that the population, period and source wording are accurate, and archive the manifest with the approved outputs.

The verifier checks the files listed in `manifest.json`, including bundles made with `--formats`. Include `csv` to compare estimates across the exported formats.

```bash
uv run --locked --python 3.13 python scripts/verify_bundle.py output/quarter
```

```text
Verified bundle quarter: six artifacts, 11 cells, one-page board summary.
```

## Troubleshooting

| Symptom | Action |
| --- | --- |
| A control total or level fails validation | Check for an omitted level, incompatible frame or mismatched label. Use population totals from the same universe. |
| Raking reaches the iteration limit | Check for conflicting controls and sparse support. Consider consolidating categories transparently before rerunning. |
| A stratum has only one PSU | Verify the stratum and PSU export. If approved for the design, set `"lonely_psu": "average"` and document the policy. This uses the mean variance contribution from the other strata. The default `"fail"` requires an explicit decision. |
| A subgroup is suppressed | Check the stated reason and the [statistical method](../docs/statistical-method.md). Combine categories only when the survey definition and use case justify it. |
| A report exceeds the table or calibration size limit | Request fewer crossed categories, aggregate sparse classifications where appropriate, or reduce the number of calibration levels. |
| The public-data cache is missing or corrupt | Run `civic-survey demo` online or replace the named corrupt cache entry with the pinned official file. Reuse complete cached files with `demo --offline`. |

## Precision and disclosure

The tool's default thresholds and other checks are documented in the [precision screening method](../docs/statistical-method.md#precision-screening). For an NCHS release, apply the agency's proportion standards separately. To set thresholds in the report settings, use `min_n`, `min_effective_n`, `min_degrees_of_freedom` and `max_ci_width` (a proportion) in the JSON `reliability` object.

Set `"disclosure": "complementary"` to check for [exact recovery of withheld rates](../docs/statistical-method.md#complementary-suppression) within a bundle. Place higher-priority tables earlier in `domains`.

The [complementary example](../docs/details.md#hide-rates-that-can-be-worked-out-from-other-cells) shows what complementary suppression changes in the service-area split.

### Prepare a confidential export

Set `"release_profile": "confidential"` and `"disclosure": "complementary"`. For each field used in `domains`, include an ordered list of approved category labels in `approved_levels`. The example approves the two service areas. The report follows the approved order and includes absent approved categories as withheld rows. An input value outside the approved list stops export, including when its outcome is missing.

The public bundle omits cell counts used for estimation, weighted bases, effective sample sizes, design degrees of freedom, input fingerprints, calibration diagnostics and detailed suppression reasons. Estimates that pass screening retain their uncertainty measures. You can [save detailed aggregate diagnostics](../docs/details.md#save-private-diagnostics) in a private directory. The diagnostics file may contain suppressed estimates. Keep it out of circulation and version control. The verifier rejects files and subdirectories outside the confidential manifest's file list.

Before sharing the public bundle, have the release owner approve the visible groups, metadata, estimates and uncertainty measures against previous waves and other available information. Complementary suppression checks linear weighted numerators within one bundle. The approval should also address reconstruction across releases, small groups, outcome bounds and nonlinear inference.
