# Analyst runbook

Use `run` for one binary question and `run-wave` for several questions from the same wave. Keep the input files for each wave in a protected location with access appropriate for the respondent data.

## 1. Prepare the survey files

| File | Required contents |
| --- | --- |
| Respondents CSV | `stratum` and `psu` as text identifiers, `base_weight` as a positive numeric weight, and each outcome as 0, 1 or an empty field. Name the outcome column `outcome` for `run`. Include a column for each control and reporting dimension. Use one row per sampled record and preserve the nested design. |
| Controls CSV | For raking, provide `factor,level,target`. Supply one row for each level of each control with a positive target. Every control factor's totals must add to the same population total. Category values are case-sensitive. |
| Report settings JSON | Supply `title`, `population`, `period`, `survey_source` and an explicit `disclosure` choice. Set `margins_source` for raking. Optional settings include `weighting`, `weights_source`, `domains`, `chart_table`, `lonely_psu`, `reliability`, `release_profile`, `analysis_notes`, and `board_note`. |

Use UTF-8 CSVs with a header. Quote numbers with thousands separators, such as `"1,250"`. Named unused columns can stay in the files. For `run`, match the factor names in the settings and controls. Give missing categorical labels an explicit level when you intend to include them. Match all calibration levels to controls and preserve missing outcome records. Each cluster ID is nested within its stratum, so repeated PSU labels in different strata are allowed.

For `run-wave`, list the binary outcome columns in `outcomes`. See the [bundled example](../README.md#report-several-outcomes-in-one-wave). The board brief covers the first outcome.

Use unique keys in the report JSON, including nested objects. Displayed crosstab table, category and calibration labels can contain up to 240 characters. The limit covers joined labels in crossed tables. The board accepts titles, populations and reporting periods up to 160 characters and notes up to 325. Shorten a field if its measured wrapping exceeds the available space.

The embedded PDF fonts cover Latin, Greek and Cyrillic characters in their glyph sets, including Polish accents. An unsupported graphic character produces a message identifying its Unicode code point. Use a display label with supported glyphs for PDF output. [Font provenance and license](../src/surveykit/fonts/)

In `domains`, a name creates a one-way table and an array of names creates a crossed table. For example, `["age_group", "sex", ["age_group", "sex"]]` requests both single-factor panels and their cross. Without the setting, the report creates a single-factor panel for each control. The population and source labels appear in the reports. Use concise display labels and keep source notes helpful to the board.

Set `chart_table` to a requested column name or crossed array in the same factor order, such as `"sex"` or `["age_group", "sex"]`. The board shows the first eight rows from that table. The default selects the one-way `age_group` table when present, then the first requested table. The HTML versions retain the full category names.

### Intake limits

| Operation | Maximum size |
| --- | --- |
| Reporting | 500 requested cells including the aggregate and empty Cartesian cells. The number of cells multiplied by the number of design records must be at most 100 million. |
| Calibration variance | 256 projection columns and 10 million matrix elements. The matrix has one row per record and one column for the intercept plus one per nonreference level of each control. |
| Complementary suppression | When the check is needed, 256 nonempty cells and 32 million cell-by-record memberships. Count all design records when estimating the product. |

## 2. Produce a new bundle

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run from the repository root. Swap the example paths for the new wave and point the output to a directory that does not yet exist.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv \
  --margins examples/margins.csv \
  --config examples/report.json \
  --output output/quarter-one
```

A successful run writes `board-summary.pdf`, `board-summary.html`, `crosstabs.pdf`, `crosstabs.html`, `crosstabs.xlsx`, `estimates.csv`, and `manifest.json`. The standard manifest includes the software version, ordered reporting tables, selected chart, effective analysis settings and prepared input checksums. The workbook and CSV share stable IDs derived from the raw columns and category values. A fresh destination preserves each earlier wave.

### Use approved final weights

Place the approved weights in the respondent file's `base_weight` column. Set `"weighting": "supplied"`, optionally label them with `weights_source`, and omit both the population control CSV and `margins_source`. List `domains` when the report needs subgroup estimates. Without them the bundle contains the aggregate only.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --config examples/report-supplied.json \
  --output output/quarter-supplied
```

The report treats these as fixed weights and uses stratified cluster Taylor variance without a calibration residual adjustment. Use a design-specific procedure if inference must account for the original calibration.

## 3. Verify before circulating

1. Confirm the survey frame, population controls and numerator coding, including changed question wording or department definitions.
2. For raking, review the workbook's Calibration sheet. Check starting, target and achieved totals. Inspect the minimum, 5th percentile, median, 95th percentile and maximum ratios of calibrated to starting weight. For approved final weights, confirm the weight source in the report notes and manifest.
3. Review the missing counts, publication statuses and reasons in Crosstabs. Check whether the defaults match your organization's precision and disclosure rules. For labeled subgroup estimates, review the intervals before making comparisons.
4. Read the board and crosstab PDFs at normal page size. Verify that the population, period and source wording are accurate, and archive the manifest with the approved outputs.

```bash
uv run --locked --python 3.13 python scripts/verify_bundle.py output/quarter-one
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

The standard precision thresholds require valid n of at least 30, Kish effective n of at least 30, domain design df of at least 8, and an unclipped 95% confidence interval no wider than 30 percentage points. The JSON `reliability` object accepts `min_n`, `min_effective_n`, `min_degrees_of_freedom` and `max_ci_width` (a proportion). Boundary cells and cells with zero estimated variance remain subject to explicit checks.

Marginals and overlapping tables can disclose a withheld weighted rate by differencing under the precision policy. Set `"disclosure": "complementary"` to check whether released rates and denominators from this bundle determine a withheld weighted numerator through exact linear combinations. The tool follows report order and adds suppressions as needed. Place higher-priority tables earlier in `domains`. See [statistical disclosure guidance](https://www150.statcan.gc.ca/n1/pub/12-539-x/steps-etapes/4058325-eng.htm).

The example below uses the same synthetic wave with a service-area split. The small-area estimate fails the precision rules. The complementary check also withholds the main-area estimate because the two released values would otherwise reveal the small-area estimate.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report-complementary.json --output output/quarter-complementary
```

### Prepare a confidential export

Set `"release_profile": "confidential"` and `"disclosure": "complementary"`. For each field used in `domains`, include an ordered list of approved category labels in `approved_levels`. The example approves the two service areas. The report follows the approved order and includes absent approved categories as withheld rows. An input value outside the approved list stops export, including when its outcome is missing.

The public bundle omits cell counts used for estimation, weighted bases, effective sample sizes, design degrees of freedom, input fingerprints, calibration diagnostics and detailed suppression reasons. Public estimates that pass screening retain their uncertainty measures. Add `--analyst-diagnostics` with a new path outside the public bundle to preserve detailed aggregate diagnostics for the analyst. Use a directory with access limited to authorized analysts. The diagnostics file may contain suppressed estimates and should stay out of circulation and version control. The verifier rejects files and subdirectories outside the confidential manifest's file list.

```bash
mkdir -p output/private
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report-confidential.json --output output/quarter-confidential \
  --analyst-diagnostics output/private/quarter-diagnostics.json
```

Before sharing the public bundle, have the release owner approve the visible groups, metadata, estimates and uncertainty measures against previous waves and other available information. Complementary suppression checks linear weighted numerators within one bundle. The approval should also address reconstruction across releases, small groups, outcome bounds and nonlinear inference.
