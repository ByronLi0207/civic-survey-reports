# Civic Survey Reports

Calibrate survey weights and report one binary question from one survey wave, with design-based crosstabs and a one-page brief for the board.

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run from the repository root. The included synthetic survey runs without agency downloads and uses the checked-in dependency lock with Python 3.13.

```bash
uv run --locked --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report.json --output output/quarter
```

```text
Processed 96 respondents. Released 6/11 cells. Calibration residual 3.52e-10.
```

Use a respondent CSV with stratum, PSU, positive starting weight and binary outcome, a population-control CSV with matching totals, and a report JSON with an explicit disclosure policy. Keep records with a missing outcome in the input. The [analyst runbook](deliverables/runbook.md) specifies the formats and quarterly checks.

The quick start writes these files under `output/quarter/`. Each name links to the corresponding Washington sample.

| Files |
| --- |
| [`board-summary.pdf`](deliverables/demo/board-summary.pdf) and [`board-summary.html`](deliverables/demo/board-summary.html) |
| [`crosstabs.pdf`](deliverables/demo/crosstabs.pdf), [`crosstabs.html`](deliverables/demo/crosstabs.html) and [`crosstabs.xlsx`](deliverables/demo/crosstabs.xlsx) |
| [`estimates.csv`](deliverables/demo/estimates.csv) and [`manifest.json`](deliverables/demo/manifest.json) |

The synthetic quick start uses precision screening. Published margins and overlapping cells can reveal a withheld estimate. Run the same inputs with `--config examples/report-complementary.json --output output/quarter-complementary` to release 5 of the same 11 cells. See the confidential export profile and separate approval step before releasing client data. [Disclosure and release profiles](deliverables/runbook.md#precision-and-disclosure)

Use a fresh output directory for another run, such as `--output output/quarter-next`. Analysts who already have approved final weights can use the [supplied-weights example](examples/report-supplied.json). The [runbook](deliverables/runbook.md#use-approved-final-weights) shows the command.

## Washington case study

[![Board brief from the real Washington case study showing the statewide estimate and age-group confidence intervals](deliverables/demo/board-preview.png)](deliverables/demo/board-summary.pdf)

An estimated **16.1%** of Washington noninstitutionalized adults reported fair or poor health in the 2024 Behavioral Risk Factor Surveillance System (BRFSS) telephone survey after calibration to Census age and sex controls. The 95% confidence interval was **15.6%–16.6%**. The pipeline started with 25,800 respondents, retained 25,743 valid health responses, and withheld 5 of 60 table cells under its precision policy. The Census civilian controls can include adults in institutions. CDC's published series uses additional calibration controls and a different weighting specification. [Data sources and survey coverage](docs/data-sources.md)

The board chart uses the age-group estimates and intervals below.

| Age group | Estimate | 95% confidence interval |
| --- | ---: | ---: |
| 18–34 | 13.6% | 12.5%–14.7% |
| 35–49 | 14.8% | 13.8%–15.8% |
| 50–64 | 18.5% | 17.5%–19.5% |
| 65+ | 18.4% | 17.5%–19.3% |

Using the same 25,743 valid responses, the custom weights produced **16.06%** and the published CDC final weights produced **17.23%**, a difference of **1.17 percentage points** attributable to the weighting specification. [CDC benchmark and verification](docs/data-sources.md#published-cdc-benchmark)

| Sample deliverable | Use |
| --- | --- |
| [Board brief PDF](deliverables/demo/board-summary.pdf) and [HTML](deliverables/demo/board-summary.html) | Headline estimate, uncertainty and age-group results |
| [Executive delivery brief PDF](deliverables/executive-summary.pdf) and [HTML](deliverables/executive-summary.html) | Delivery result, operating limits and release checks |
| [Crosstab PDF](deliverables/demo/crosstabs.pdf) and [HTML](deliverables/demo/crosstabs.html) | Overall, age, sex, race and ethnicity breakdowns and crossed cells |
| [Excel workbook](deliverables/demo/crosstabs.xlsx) | Filterable numeric cells, release flags, calibration checks and methods |
| [Aggregate CSV](deliverables/demo/estimates.csv) and [run manifest](deliverables/demo/manifest.json) | Analysis-ready release values, data provenance, input hashes and artifact hashes |
| [R and CDC validation evidence](deliverables/washington-validation.json) | Independent numerical comparisons, software versions and pinned source hashes |
| [Analyst runbook](deliverables/runbook.md) and [acceptance checklist](deliverables/acceptance.md) | Steps for refreshing reports and checking them before circulation |

## Run the public case study

The first run downloads about 54 MB from CDC and the U.S. Census Bureau and writes the bundle to `output/demo/`.

```bash
uv run --locked --python 3.13 civic-survey demo
```

Once both source files are cached, the analysis can run without accessing CDC or Census. Dependencies should already be installed. Each run uses a fresh output directory.

```bash
uv run --offline --locked --python 3.13 civic-survey demo --offline --output output/demo-rerun
```

The workflow runs on CPU and needs no account or API key. It validates both input hashes and streams the BRFSS archive without unpacking the national file. The raw survey inputs are retrieved from the agencies. See attribution, reuse guidance and the field map in [Data sources](docs/data-sources.md).

## Methods and scope

- Iterative proportional fitting aligns the weights to positive categorical population margins. The workbook shows the starting, target and achieved totals for each level and summarizes individual weight adjustments. A separate supplied-final-weights mode preserves previously approved weights.
- Calibrated weighted proportions use a binary outcome. Variance uses Taylor linearization for a stratified, clustered design and projects the ratio score on the calibration controls. Reported intervals are pointwise 95% t-Wald intervals. A domain's variance calculation retains the full design.
- Precision flags screen unreliable or unavailable estimates and explain withheld cells. The explicit `"disclosure": "complementary"` setting checks exact linear recovery from weighted rates and bases and withholds additional cells. The confidential export profile also omits support diagnostics and detailed reasons. Confidential releases require a separate assessment of side information, linked releases and nonlinear inference. [Runbook disclosure guidance](deliverables/runbook.md#precision-and-disclosure)
- The variance model assumes first-stage sampling with replacement. It treats controls as fixed and reports sampling uncertainty. For finite population corrections, replicate weights or other outcome types, use an appropriate design workflow such as [R survey](https://cran.r-project.org/package=survey).
- Weighting adjusts observed composition on the supplied margins. Coverage differences, item nonresponse and other sources of bias require separate assessment. Confidence intervals in this report describe individual estimates. Formal subgroup comparisons need a separate contrast.

The [statistical method and validation](docs/statistical-method.md) describe the estimator, singleton-stratum policies and numeric checks against R survey.

## Verify and cite

```bash
uv run --locked --python 3.13 pytest -q
uv run --locked --python 3.13 python scripts/verify_bundle.py deliverables/demo \
  --preview deliverables/demo/board-preview.png --handoff deliverables/executive-summary.pdf \
  --evidence deliverables/washington-validation.json
```

See [CONTRIBUTING.md](CONTRIBUTING.md#regenerate-the-washington-release) for the exact Washington regeneration sequence, Linux CI check and R reference. Cite the software using [CITATION.cff](CITATION.cff). Cite CDC BRFSS and the Census Vintage 2024 Population Estimates when using the Washington case study. Agency data use and links do not imply endorsement by CDC, HHS or the U.S. Government. [CDC agency materials policy](https://www.cdc.gov/other/agencymaterials.html)

## Development note

This project was developed with AI coding assistants under the author's direction; the author reviewed the code, tests and documentation.
