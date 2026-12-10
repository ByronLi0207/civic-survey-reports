# civic-survey-reports

Weights a survey to known population totals and reports weighted percentages and confidence intervals for the full sample and each subgroup. It withholds unreliable estimates and gives the reason in standard reports.

Use `run` for one yes/no outcome, such as fair or poor self-rated health. Use `run-wave` for several outcomes from the same survey wave.

![Crosstabs page for the bundled example: for each group, the valid responses, the weighted estimate, its margin of error and confidence interval, and whether the cell is published.](docs/crosstabs-example.png)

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
Processed 96 respondents. Released 6/11 cells. Calibration residual 3.52e-10.
```

The command also lists the files it writes. The example data are simulated. Choose a new output directory on each run.

## Report several outcomes in one wave

```sh
uv run --locked --python 3.13 civic-survey run-wave \
  --input examples/wave.csv --margins examples/wave-margins.csv \
  --config examples/wave.json --output output/wave
```

```text
Processed 32 respondents. Released 6/6 cells across 2 outcomes. Calibration residual 1.30e-16.
  output/wave/board-summary.html
  output/wave/board-summary.pdf
  output/wave/crosstabs.html
  output/wave/crosstabs.pdf
  output/wave/crosstabs.xlsx
  output/wave/estimates.csv
  output/wave/manifest.json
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

The margins CSV lists a positive target for each level of each weighting factor. Every factor must add up to the same population total.

```csv
factor,level,target
age_group,18-39,4000
age_group,40+,6000
sex,Female,5200
sex,Male,4800
```

Use UTF-8 CSVs and quote numbers containing thousands commas. Named extra columns are allowed. Leave missing outcomes blank and fill in design and required category fields. Keep category labels consistent across files.

The settings file names the report, lists the groups to tabulate and sets the release policy. These CSVs work with [examples/report.json](examples/report.json). Their sample is too small to release estimates.

## Output

| File | Contents |
| --- | --- |
| `crosstabs.html`, `crosstabs.pdf`, `crosstabs.xlsx` | released estimates and intervals, with a status for each cell. The standard workbook also shows calibration results when raking. |
| `estimates.csv` | published values and release statuses, one row per cell |
| `board-summary.html`, `board-summary.pdf` | a one-page summary with the headline estimate and a selected breakdown when available |
| `manifest.json` | report settings and checksums of the output files. Standard bundles also record input checksums. |

## Method

- Weights are raked (iterative proportional fitting) to the supplied margins. Final weights that have already been approved can be used unchanged instead.
- Standard errors use Taylor linearization for a stratified, clustered sample and take the calibration into account. Intervals are 95% t-based Wald intervals.
- A cell is withheld when its estimate is too imprecise or its sample too small. An optional stricter setting also withholds cells that could be worked out from the published ones.

The estimator and its numerical checks against the R `survey` package are described in [docs/statistical-method.md](docs/statistical-method.md).

## A real example

`deliverables/demo/` holds the report for the 2024 Washington state sample of the CDC Behavioral Risk Factor Surveillance System. After weighting to Census population estimates, 16.1% of adults reported fair or poor health (95% interval 15.6% to 16.6%, from 25,743 valid responses). See [how to rebuild the demo](docs/details.md#run-the-public-case-study) from the public files.

## Limits

- Outcomes must be binary.
- Variance assumes the first-stage sample was drawn with replacement, with no finite population correction or replicate weights.
- Weighting corrects the sample's composition on the chosen margins only. Coverage and nonresponse bias need separate thought.
- Intervals are for single estimates. Comparing two groups needs a separate test.

## More

- [deliverables/runbook.md](deliverables/runbook.md): running it each survey wave, and the disclosure settings.
- [docs/data-sources.md](docs/data-sources.md): the public data used in the Washington example.

## Tests

```sh
bash scripts/ci.sh
```

MIT license.

Developed with AI coding assistants under the author's direction.
