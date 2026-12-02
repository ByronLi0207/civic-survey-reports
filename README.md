# Civic Survey Reports: Survey weighting and reports for public-sector teams

<img src="docs/portfolio/cover.png" width="540" alt="Weighted estimates of fair or poor self-rated health in Washington, overall and by age group, with 95% confidence intervals">

<sub>Figure 1. Weighted estimates and 95% confidence intervals from the 2024 Washington BRFSS.</sub>

Civic Survey Reports calibrates a survey wave to population totals and produces a one-page board brief, Excel crosstabs and an aggregate CSV. The 2024 Washington case study estimates that **16.1%** of noninstitutionalized adults reported fair or poor health (95% CI **15.6%–16.6%**, based on **25,743** valid responses). [Generated board brief](deliverables/demo/board-summary.html)

## Installation and use

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. From the repository root, run the synthetic example.

   ```bash
   uv run --locked --python 3.13 civic-survey run \
     --input examples/quarter.csv --margins examples/margins.csv \
     --config examples/report.json --output output/quarter
   ```

3. Open `output/quarter/board-summary.html` to view the board brief.

## Methods and reproducibility

The analysis uses iterative proportional fitting to calibrate weights and Taylor linearization to estimate sampling uncertainty for a stratified, clustered design. [Statistical method](docs/statistical-method.md)

The Washington release was checked against an independent R survey reference and the published CDC estimate with CDC's final weights. [Validation evidence](deliverables/washington-validation.json) · [CDC benchmark](docs/data-sources.md#published-cdc-benchmark)

The confidence intervals describe sampling uncertainty for individual estimates. Coverage and nonresponse can still bias the results. [Methods and scope](#methods-and-scope)

Cite the software and the public data separately. [Software citation](CITATION.cff) · [Data sources](docs/data-sources.md)

Regenerate the figure from the [published estimates](deliverables/demo/estimates.csv) at the repository root.

```bash
uv run --no-project --python 3.13 --with matplotlib python docs/portfolio/make_cover.py
```

## Project overview

Calibrate survey weights and report one binary question from one survey wave, with design-based crosstabs and a one-page brief for the board.

[Board brief PDF](deliverables/demo/board-summary.pdf) · [Analyst workbook XLSX](deliverables/demo/crosstabs.xlsx) · [Board brief HTML](deliverables/demo/board-summary.html)

[![Washington board brief showing the overall estimate, sample size and four age-group confidence intervals](deliverables/demo/board-preview.png)](deliverables/demo/board-summary.pdf)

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

The quick start writes a board brief in PDF and HTML, a crosstab report in PDF, HTML and XLSX, an estimates CSV, and a JSON manifest under `output/quarter/`.

| Quick-start files |
| --- |
| `board-summary.pdf` and `board-summary.html` |
| `crosstabs.pdf`, `crosstabs.html` and `crosstabs.xlsx` |
| `estimates.csv` and `manifest.json` |

The synthetic quick start uses precision screening. Published margins and overlapping cells can reveal a withheld estimate. Run the same inputs with `--config examples/report-complementary.json --output output/quarter-complementary` to release 5 of the same 11 cells. See the confidential export profile and separate approval step before releasing client data. [Disclosure and release profiles](deliverables/runbook.md#precision-and-disclosure)

Use a fresh output directory for another run, such as `--output output/quarter-next`. Analysts who already have approved final weights can use the [supplied-weights example](examples/report-supplied.json). The [runbook](deliverables/runbook.md#use-approved-final-weights) shows the command.

## Washington case study

An estimated **16.1%** of Washington noninstitutionalized adults reported fair or poor health in the 2024 Behavioral Risk Factor Surveillance System (BRFSS) telephone survey after calibration to Census age and sex controls. The 95% confidence interval was **15.6%–16.6%**. Of 25,800 design records, 25,743 had valid health responses. The other 57 records stayed in the design and calibration. Under precision screening, 5 of 60 table cells were withheld. The Census civilian controls can include adults in institutions. [Data sources and survey coverage](docs/data-sources.md)

The board chart uses the age-group estimates and intervals below.

| Age group | Estimate | 95% confidence interval |
| --- | ---: | ---: |
| 18–34 | 13.6% | 12.5%–14.7% |
| 35–49 | 14.8% | 13.8%–15.8% |
| 50–64 | 18.5% | 17.5%–19.5% |
| 65+ | 18.4% | 17.5%–19.3% |

In a weighting sensitivity check using the same 25,743 valid responses, the custom weights produced **16.06%** and the published CDC final weights produced **17.23%**, a difference of **1.17 percentage points**. CDC's weighting specification uses additional calibration controls. [CDC benchmark and verification](docs/data-sources.md#published-cdc-benchmark)

| Sample deliverable | Use |
| --- | --- |
| [Board brief PDF](deliverables/demo/board-summary.pdf) and [HTML](deliverables/demo/board-summary.html) | Headline estimate, uncertainty and age-group results |
| [Executive delivery brief PDF](deliverables/executive-summary.pdf) and [HTML](deliverables/executive-summary.html) | Delivery result, operating limits and release checks |
| [Crosstab PDF](deliverables/demo/crosstabs.pdf) and [HTML](deliverables/demo/crosstabs.html) | Overall, age, sex, race and ethnicity breakdowns and crossed cells |
| [Excel workbook](deliverables/demo/crosstabs.xlsx) | Filterable numeric cells, release flags, calibration checks and methods |
| [Aggregate CSV](deliverables/demo/estimates.csv) and [run manifest](deliverables/demo/manifest.json) | Analysis-ready release values, data provenance, input hashes and artifact hashes |
| [R and CDC validation evidence](deliverables/washington-validation.json) | Local Ubuntu release verification with R and survey versions, implementation and manifest hashes, and pinned source hashes |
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

The default test run skips the one CDC comparison that requires the public-data cache. To include it, first populate `.survey-cache/`, then set `CIVIC_SURVEY_PUBLIC_CACHE=.survey-cache` for the test command. [Cache instructions](#run-the-public-case-study)

See [CONTRIBUTING.md](CONTRIBUTING.md#regenerate-the-washington-release) for the exact Washington regeneration sequence, Linux CI check and R reference. Cite the software using [CITATION.cff](CITATION.cff). Cite CDC BRFSS and the Census Vintage 2024 Population Estimates when using the Washington case study. Agency data use and links do not imply endorsement by CDC, HHS or the U.S. Government. [CDC agency materials policy](https://www.cdc.gov/other/agencymaterials.html)

## Development note

This project was developed with AI coding assistants under the author's direction; the author reviewed the code, tests and documentation.
