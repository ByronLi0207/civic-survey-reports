# Analyst runbook

Each run produces a report for one binary question and one survey wave. Keep the input files for each wave in a protected location with access appropriate for the respondent data.

## 1. Prepare the survey files

| File | Required contents |
| --- | --- |
| Respondents CSV | `stratum` and `psu` as text identifiers, `base_weight` as a positive numeric starting weight, and `outcome` as 0, 1 or an empty field. Include a column for each control and reporting dimension. Use one row per sampled record and preserve the nested design. |
| Controls CSV | `factor,level,target`. Supply a unique row for each level of each control, with a positive target. Every control factor's totals must add to the same population total. Survey and control labels are case-sensitive. |
| Report settings JSON | Supply `title`, `population`, `period`, `survey_source`, and `margins_source`. Optional settings include `domains`, `chart_table`, `lonely_psu`, `reliability`, `disclosure`, `analysis_notes`, and `board_note`. |

Use UTF-8 CSVs with a header. Give missing categorical labels an explicit level when you intend to include them. Match all calibration levels to controls and preserve missing outcome records. Each cluster ID is nested within its stratum, so repeated PSU labels in different strata are allowed.

In `domains`, a name creates a one-way table and an array of names creates a crossed table. For example, `["age_group", "sex", ["age_group", "sex"]]` requests both single-factor panels and their cross. Without the setting, the report creates a single-factor panel for each control. The population and source labels appear in the reports. Use concise display labels and keep source notes helpful to the board.

Set `chart_table` to a requested column name or crossed array in the same factor order, such as `"sex"` or `["age_group", "sex"]`. The board shows the first eight rows from that table. The default selects the one-way `age_group` table when present, then the first requested table.

## 2. Produce a new bundle

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run from the repository root. Swap the example paths for the new wave and point the output to a directory that does not yet exist.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv \
  --margins examples/margins.csv \
  --config examples/report.json \
  --output output/quarter-one
```

A successful run writes `board-summary.pdf`, `crosstabs.pdf`, `crosstabs.xlsx`, `estimates.csv`, and `manifest.json`. The manifest includes the software version, ordered reporting tables, selected chart, effective analysis settings and prepared input checksums. The workbook and CSV share stable IDs derived from the raw columns and category values. The output is assembled in a temporary sibling directory before publication. A fresh destination preserves each earlier wave.

## 3. Verify before circulating

1. Confirm the survey frame, population controls and numerator coding, including changed question wording or department definitions.
2. Review the workbook's Calibration sheet. Check starting, target and achieved totals. Inspect the minimum, 5th percentile, median, 95th percentile and maximum ratios of calibrated to starting weight.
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

The default `"disclosure": "precision"` policy requires valid n of at least 30, Kish effective n of at least 30, domain design df of at least 8, and an unclipped 95% confidence interval no wider than 30 percentage points. The JSON `reliability` object accepts `min_n`, `min_effective_n`, `min_degrees_of_freedom` and `max_ci_width` (a proportion). Boundary cells and cells with zero estimated variance remain subject to explicit checks.

Marginals and overlapping tables can disclose a withheld weighted rate by differencing under the precision policy. Set `"disclosure": "complementary"` to check whether released rates and denominators from this bundle determine a withheld weighted numerator through exact linear combinations. The tool follows report order and adds suppressions as needed. Place higher-priority tables earlier in `domains`. See [statistical disclosure guidance](https://www150.statcan.gc.ca/n1/pub/12-539-x/steps-etapes/4058325-eng.htm).

Apply a separate disclosure review for confidential releases. That review should cover repeated waves, other published data, support counts, outcome bounds and inferences from uncertainty measures. Complementary suppression applies to the linear weighted numerators in one bundle.
