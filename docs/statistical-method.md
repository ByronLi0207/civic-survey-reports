# Statistical method

## Raking and balance

The starting weights describe the supplied sample design. For each categorical
control in turn, multiply every weight in a level by the population target
divided by that level's current weighted total. Repeat full passes until every
absolute relative discrepancy is at most 1e-9. The balance table shows each
target and its weighted totals before and after calibration. Every factor needs
the same population total and exactly the same levels in the sample and control
file. A positive target with no sampled records is an error. Unsupported joint
combinations can also make the controls infeasible. In that case the analysis
stops with the residual discrepancy instead of exporting nonconverged weights.

## Estimates and uncertainty

The prevalence in a domain is the sum of calibrated weights for respondents
with outcome 1 divided by the sum of calibrated weights for all valid 0/1
responses in that domain. Outcome nonresponse stays in the survey design and
calibration. It is excluded from each estimate's numerator and denominator.

Let $w_i$ be a final weight, $p$ the domain estimate, $A$ the set of valid
responses in the domain and $W_A$ their weight sum. The unweighted influence
for observation $i$ is $u_i=1(i\in A)(y_i-p)/W_A$. With additional
calibration, regress $u_i$ on an intercept and the calibration indicators
using weights $w_i$ across the full design. Multiply the residuals by $w_i$.
For a plain weighted design, multiply the original influences by $w_i$.
The projection is the first-order adjustment for fitting the raking factors to
fixed known totals.

Aggregate these scores within each PSU. In a stratum with $m_h\ge2$ sampled
PSUs and PSU scores $z_{hj}$, the variance contribution is
$[m_h/(m_h-1)]\sum_j(z_{hj}-\bar z_h)^2$. Sum over strata and take the square
root. This is the first-stage, with-replacement Taylor variance estimator. The
variance calculation retains the full design when estimating a domain,
including PSUs with no valid domain respondents. Out-of-domain observations
start with zero influence and can have nonzero residuals after calibration.

A stratum with one sampled PSU has no within-stratum variance estimate. The
default policy, `fail`, asks the analyst to resolve the design. The alternative,
`average`, assigns the mean variance contribution across multi-PSU strata to
each singleton. It requires at least one multi-PSU stratum and assumes its
variance contributions are informative for singleton strata. The demo uses
`average` because the Washington public-use extract contains singleton strata.

For each cell, the degrees of freedom are the number of PSUs with at least one
valid domain response minus the number of strata represented by those PSUs.
This is a conservative measure of domain support compared with using full
design degrees of freedom for every cell. The two-sided 95% margin of error
is the 97.5th percentile of the Student t distribution at those degrees of
freedom, times the standard error. Reported interval endpoints are bounded
to [0, 1]. The margin of error is computed before bounding. These Wald
intervals are approximations, especially for rare outcomes. The workflow
uses a single sampling stage with no finite-population correction and does
not propagate uncertainty in the external control totals.

## Precision screening

The release policy suppresses cells with fewer than 30 valid respondents, a
Kish effective sample size below 30, fewer than 8 domain degrees of freedom, or
an unbounded 95% interval wider than 30 percentage points. A cell is also
suppressed if the sample contains no observed events or non-events, or if its
estimated variance is zero. Cells without valid responses are unavailable.
Thresholds can be configured in the report settings.

Kish effective sample size is $(\sum_{i\in A}w_i)^2/\sum_{i\in A}w_i^2$. It measures
the concentration of weights within the cell. Clustering and stratification
are reflected separately in the design-based standard error.

A `publishable` cell has passed this tool's screen. The screen uses the
unbounded t-Wald interval width and has no relative-width check. For complex
surveys, the NCHS standards use design-effect-based effective sample sizes and
Korn–Graubard intervals. They can suppress a proportion when its interval is
wider than 5 percentage points and the width exceeds 130% of the estimate.
Rare outcomes can pass this tool's screen and still require suppression under
the NCHS standards. [NCHS proportion presentation standards](https://stacks.cdc.gov/view/cdc/47786)

## Supplied final weights

The supplied-weight mode keeps the final weights as given and applies the same stratified cluster Taylor variance to the weighted ratio. It treats those weights as fixed and does not estimate the effect of the original weighting or calibration procedure. The report labels the method and includes the supplied weight source.

## Complementary suppression

Choose a `disclosure` setting for custom runs. The `precision` setting hides
rates that fail the reliability checks.

A rate times its weighted base gives the weighted count of yes answers. The
weighted base is the sum of the weights for all valid answers in the cell.
Readers can sometimes work out hidden counts from overlapping groups. If a
total covers two groups, subtracting one group's weighted count from the
total gives the other group's count.

With `complementary`, the tool checks rates that pass precision screening in
report order. It hides a rate if showing it with the rates it has already
cleared would reveal a weighted count hidden by precision screening. All
report formats hide the same rates.

The check covers exact recovery by adding, subtracting or scaling weighted
counts from a single report. For confidential data, also review what readers
could infer from related reports, outside information, limits on possible
answers and the uncertainty measures shown. [Statistics Canada guidance on tabular disclosure](https://www150.statcan.gc.ca/n1/pub/12-539-x/steps-etapes/4058325-eng.htm)

## Independent reference

We checked the Washington demo against the R `survey` package and reproduced
CDC's published Washington prevalence using CDC's final weights.

## For maintainers

### Test reference values

The test reference values were generated with R 4.5.2 and `survey` 4.5. The tests
check individual raking weights and, for 36 cells across four scenarios, the
weighted denominator, point estimate, standard error, degrees of freedom and
margin of error. The reference scenarios are a plain weighted design, a
raked design, a design using the singleton-average policy, and a raked design
using the singleton-average policy. The fixture
includes missing outcomes, repeated PSU labels nested in different strata,
and domains absent from some PSUs.

The R generator uses `survey::rake()` to calculate the weights. For the raked
variance it records the already matched controls through `survey::calibrate()`
on a fresh weighted design. This evaluates R's calibration projection at the
final weights. It calls `survey::svyratio()` on a full-design numerator and
denominator for every cell, with `survey::degf()` on valid cell respondents for
the interval multiplier.

Run the fixture generator from the repository root with the
[R survey package](https://r-survey.r-forge.r-project.org/pkgdown/docs/)
installed.

```sh
Rscript --vanilla tests/fixtures/regenerate-r-survey.R
```

### Washington reference check

The manual Washington job runs on Ubuntu with R 4.3.3 and `survey` 4.2-1. It
checks the input hashes and compares the 2024 analysis with the R results. See the
[Washington CI job](../.github/workflows/ci.yml).

With both official inputs in the local cache, run the numeric checks without
network access.

```sh
uv run --offline --locked --python 3.13 python tests/reference/check_washington.py --cache .survey-cache
```

The release check compares all 60 Washington cells on valid sample size
and design degrees of freedom. It requires relative weight differences
and absolute prevalence and standard-error differences below 1e-9.
Prevalence and standard errors are on the 0-to-1 scale. The check also compares
the estimate using CDC's final weights with the published CDC result. The
command prints both checks in a table. [CDC reference rows](../tests/reference/washington-cdc-reference.json)
