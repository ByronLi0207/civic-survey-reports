# Health insurance in NHANES

A public health analyst wants to know what share of U.S. residents lacked health insurance at their interview, overall and by age. Use CDC/NCHS NHANES from August 2021 to August 2023. The survey covers the civilian noninstitutionalized population. [Demographics codebook](https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2021/DataFiles/DEMO_L.htm) · [Insurance codebook](https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2021/DataFiles/HIQ_L.htm)
Downloaded December 10, 2026. These are federal public-use data. Credit CDC/NCHS and use the records for statistical reporting and analysis. [Public-domain guidance](https://wwwn.cdc.gov/nchs/NHANES/NhanesCitation.aspx) · [Data User Agreement](https://www.cdc.gov/nchs/policy/data-user-agreement.html)

Clone and set up the tool as in [Try it](../README.md#try-it). From the directory containing that clone, start a new analysis directory and download the two SAS transport files.

```sh
mkdir nhanes-insurance
cd nhanes-insurance
curl -fLO https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2021/DataFiles/DEMO_L.xpt
curl -fLO https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2021/DataFiles/HIQ_L.xpt
```

Save this as `prepare-nhanes.py`. Use the published interview weight without raking. Keep refusals, unknown answers and missing answers in the design with a blank outcome. Pandas comes with the tool.

```python
import pandas as pd
demo = pd.read_sas("DEMO_L.xpt")
insurance = pd.read_sas("HIQ_L.xpt")[["SEQN", "HIQ011"]]
sample = demo.merge(insurance, on="SEQN", how="left", validate="one_to_one")
sample = sample.rename(columns={"SDMVSTRA": "stratum", "SDMVPSU": "psu", "WTINT2YR": "base_weight"})
sample["age_group"] = pd.cut(sample["RIDAGEYR"], [-1, 17, 64, float("inf")], labels=["0-17", "18-64", "65+"])
sample["outcome"] = sample["HIQ011"].map({1: 0, 2: 1})
sample[["stratum", "psu", "base_weight", "outcome", "age_group"]].to_csv("nhanes-insurance.csv", index=False)
```

Save `nhanes-insurance.json` in the same directory.

```json
{
  "title": "No current health insurance",
  "population": "U.S. civilian noninstitutionalized population",
  "period": "August 2021-August 2023", "survey_source": "CDC/NCHS NHANES",
  "weighting": "supplied", "weights_source": "NHANES interview weights (WTINT2YR)",
  "disclosure": "precision", "domains": ["age_group"]
}
```

```sh
uv run --project ../civic-survey-reports --locked --python 3.13 python prepare-nhanes.py
uv run --project ../civic-survey-reports --locked --python 3.13 civic-survey run \
  --input nhanes-insurance.csv --config nhanes-insurance.json --output insurance-report
cut -d, -f2-4,6,9,10 insurance-report/estimates.csv
```

```text
Precision screening kept 4 of 4 cells.
Open insurance-report/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See insurance-report/manifest.json for the file list.
domain,n,n_missing,estimate,lower,upper
All respondents,11871,62,0.08328878625216399,0.06396588925982585,0.10261168324450212
0-17,3759,21,0.040579264540629795,0.03129825568416623,0.04986027339709336
18-64,5533,34,0.11939007462941581,0.09055838170104122,0.1482217675577904
65+,2579,7,0.010945772018960681,0.004278495844065345,0.017613048193856017
```

The board brief shows 8.3% overall (95% confidence interval 6.4% to 10.3%). The 62 blank outcomes are outside the estimate denominator. The CSV status `publishable` means the cell passed the tool's screening.
Local rates, trends and tests of age-group differences require other data or methods. For official releases, apply the agency's criteria separately. [NCHS proportion standards](https://stacks.cdc.gov/view/cdc/47786)
