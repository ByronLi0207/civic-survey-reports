# California schools that met their growth target

A school district analyst wants to know what share of California schools met their schoolwide growth target, overall and by school type.
The data are the `apistrat` sample in the R `survey` package. It holds 200 schools from the California Department of Education's Academic Performance Index for 1999-2000.
The sample is stratified by school type: 100 elementary, 50 middle and 50 high schools. Each school has a sampling weight. [Package page](https://cran.r-project.org/package=survey) (GPL-2 or GPL-3, version 4.5 used). Prepared on December 11, 2026.

## Prepare the input

You need R with the `survey` package. Install it once with `Rscript -e 'install.packages("survey")'`. From the repository root, save this as `output/api-schools/prepare-api.R`. Each school is its own PSU. The outcome is 1 when the school met its target.

```r
suppressMessages(library(survey))
data(api)
types <- c(E = "Elementary", M = "Middle", H = "High")
out <- data.frame(stratum = apistrat$stype, psu = apistrat$snum,
  base_weight = round(apistrat$pw, 2), outcome = as.integer(apistrat$sch.wide == "Yes"),
  school_type = types[as.character(apistrat$stype)])
write.csv(out, "output/api-schools/api-schools.csv", row.names = FALSE)
```

Save this as `output/api-schools/api-schools.json`.

```json
{
  "title": "Met the schoolwide growth target",
  "population": "California schools with at least 100 students",
  "period": "1999-2000 school year", "survey_source": "R survey package, apistrat",
  "weighting": "supplied", "weights_source": "Stratified sample weights (pw)",
  "disclosure": "precision", "domains": ["school_type"]
}
```

```sh
Rscript output/api-schools/prepare-api.R
uv run --locked --python 3.13 civic-survey run \
  --input output/api-schools/api-schools.csv \
  --config output/api-schools/api-schools.json --output output/api-schools/report
cut -d, -f2-4,6,9,10 output/api-schools/report/estimates.csv
```

```text
Precision screening kept 4 of 4 cells.
Open output/api-schools/report/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/api-schools/report/manifest.json for the file list.
domain,n,n_missing,estimate,lower,upper
All respondents,200,0,0.8279480142072974,0.7791256423774938,0.8767703860371009
Elementary,100,0,0.91,0.8529292592958191,0.967070740704181
High,50,0,0.52,0.37657379047425055,0.6634262095257495
Middle,50,0,0.7000000000000001,0.5684424194449491,0.831557580555051
```

## Read the result

An estimated 82.8% of schools met the target (95% confidence interval 77.9% to 87.7%). Elementary schools did best at 91.0%. High schools were lowest at 52.0%. The overall estimate is weighted. Elementary schools are most of the population, so they pull it up.
The R `survey` package gives the same overall estimate and interval with `svymean` and `confint(df = degf(design))`.
The tool uses no finite-population correction. With about 6,200 schools in the population, its intervals are slightly wider than a design with the correction.

The sample cannot show why schools missed the target, how a single district did, or how the rates changed in later years.
