# civic-survey-reports

Weights a survey to known population totals and writes the tables a public-sector team needs from it: weighted percentages with confidence intervals for the whole sample and for each subgroup, with unreliable cells withheld and the reason stated.

It handles one yes/no outcome per run, for example the share of adults reporting fair or poor health.

![Crosstabs page for the bundled example: for each group, the valid responses, the weighted estimate, its margin of error and confidence interval, and whether the cell is published.](docs/crosstabs-example.png)

## Try it

Needs [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/ByronLi0207/civic-survey-reports.git
cd civic-survey-reports
uv run --python 3.13 civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report.json --output output/quarter
```

```text
Processed 96 respondents. Released 6/11 cells. Calibration residual 3.52e-10.
```

followed by the list of files written. The example data are simulated.

## Report several outcomes in one wave

List the outcome columns under `outcomes` in the settings file. The weights are raked once and every table covers each outcome.

```sh
uv run --python 3.13 civic-survey run-wave \
  --input examples/wave.csv --margins examples/wave-margins.csv \
  --config examples/wave.json --output wave
```

```text
Processed 32 respondents. Released 6/6 cells across 2 outcomes. Calibration residual 1.30e-16.
  wave/board-summary.html
  wave/board-summary.pdf
  wave/crosstabs.html
  wave/crosstabs.pdf
  wave/crosstabs.xlsx
  wave/estimates.csv
  wave/manifest.json
```

List the binary columns in `outcomes` in the settings file. Calibration uses the whole sample once, and each estimate uses the nonblank responses for its outcome. The crosstabs, workbook and CSV include every outcome. The board brief uses the first outcome.

## Input

The respondent file has one row per person, with the design columns and the variables to tabulate:

```csv
stratum,psu,base_weight,age_group,sex,outcome,service_area
S1,P1,78,18-39,Male,1,Small service area
S1,P1,82,40+,Female,0,Main service area
```

The margins file gives the population total for each level of each weighting variable:

```csv
factor,level,target
age_group,18-39,4000
age_group,40+,6000
sex,Female,5200
```

The settings file names the report, lists the groups to tabulate and sets the release policy. See [examples/report.json](examples/report.json).

## Output

| File | Contents |
| --- | --- |
| `crosstabs.html`, `crosstabs.pdf`, `crosstabs.xlsx` | every estimate with its sample size, margin of error and interval; the workbook also shows the weighting targets and what was achieved |
| `estimates.csv` | the same numbers, one row per cell |
| `board-summary.html`, `board-summary.pdf` | a one-page summary with the headline estimate and one breakdown |
| `manifest.json` | the inputs, settings and a checksum of every file |

## Method

- Weights are raked (iterative proportional fitting) to the supplied margins. Final weights that have already been approved can be used unchanged instead.
- Standard errors use Taylor linearization for a stratified, clustered sample and take the calibration into account. Intervals are 95% t-based Wald intervals.
- A cell is withheld when its estimate is too imprecise or its sample too small. An optional stricter setting also withholds cells that could be worked out from the published ones.

The estimator and its numerical checks against the R `survey` package are described in [docs/statistical-method.md](docs/statistical-method.md).

## A real example

`deliverables/demo/` holds the output for the 2024 Washington state sample of the CDC Behavioral Risk Factor Surveillance System, weighted to Census population estimates: 16.1% of adults reported fair or poor health (95% interval 15.6% to 16.6%, from 25,743 valid responses). `civic-survey demo` downloads the public files and rebuilds it. Details are in [docs/details.md](docs/details.md).

## Limits

- One binary outcome per run.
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
