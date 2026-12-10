# Civic Survey Reports: details

Start with the [synthetic example](../README.md#try-it) or use the [analyst runbook](../deliverables/runbook.md) for your own survey.

## Washington case study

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
