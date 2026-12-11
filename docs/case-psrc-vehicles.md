# Households with no vehicles in Puget Sound

A transit planner wants to know what share of households have no vehicle, overall and by county.
The Puget Sound Regional Council (PSRC) drew a random sample of addresses across four counties. This example uses data from 2,772 households that completed the survey from March to June 2025. [Survey guide](https://www.psrc.org/depts/data/website_data/hts/index.html)
The households table is public, with no use constraints listed. Credit PSRC. [Source metadata](https://www.arcgis.com/sharing/rest/content/items/7482a3f923894de687ee184256e72013/info/metadata/metadata.xml?format=default&output=html)

## Prepare the input

From the repository root, download the five columns in three pages (about 473 KB total).

```sh
mkdir -p output/psrc-vehicles
query=https://services6.arcgis.com/GWxg6t7KXELn1thE/arcgis/rest/services/Household_Travel_Survey_Households/FeatureServer/0/query
(for offset in 0 1000 2000; do
  curl -fsSG "$query" --data-urlencode 'where=survey_year = 2025' \
    --data 'outFields=household_id,sample_segment,hh_weight,vehicle_count,home_county' \
    --data "orderByFields=ObjectId&resultRecordCount=1000&resultOffset=$offset&f=json" \
    -o "output/psrc-vehicles/households-$offset.json" || exit 1
done) &&
uv run --locked --python 3.13 python - <<'PY'
import json
from pathlib import Path
import pandas as pd
folder = Path("output/psrc-vehicles")
pages = [json.loads((folder / f"households-{offset}.json").read_text()) for offset in (0, 1000, 2000)]
hh = pd.DataFrame(row["attributes"] for page in pages for row in page["features"])
assert len(hh) == hh.household_id.nunique() == 2772 and hh.vehicle_count.notna().all()
hh["outcome"] = hh.pop("vehicle_count").eq("0 (no vehicles)").astype(int)
hh.rename(columns={"sample_segment": "stratum", "household_id": "psu", "hh_weight": "base_weight", "home_county": "county"}).to_csv(folder / "households.csv", index=False)
PY
```

Use sample segments as strata and households as sampling units. Save this as `output/psrc-vehicles/report.json`.

```json
{
  "title": "Households with no vehicles",
  "population": "Households in the central Puget Sound region",
  "period": "March-June 2025", "survey_source": "PSRC Household Travel Survey",
  "weighting": "supplied", "weights_source": "PSRC household weights (hh_weight)",
  "disclosure": "precision", "domains": ["county"]
}
```

Use a fresh `--output` path for each run.
```sh
uv run --locked --python 3.13 civic-survey run --input output/psrc-vehicles/households.csv \
  --config output/psrc-vehicles/report.json --output output/psrc-vehicles/report
```

```text
Precision screening kept 4 of 5 cells.
Open output/psrc-vehicles/report/crosstabs.xlsx to review the estimates.
Public sharing requires a separate disclosure review.
See output/psrc-vehicles/report/manifest.json for the file list.
```

The workbook estimates 8.7% overall (95% interval 6.9% to 10.4%). King County is at 11.9%, Pierce at 5.0% and Snohomish at 4.5%.
Kitsap has 134 responses. Uneven weights bring its effective sample size to 29.6, below the screen's minimum of 30, so the county estimate is withheld.
The intervals use the supplied weights and describe sampling uncertainty. These results cannot tell a planner which routes households use or where to add service.
