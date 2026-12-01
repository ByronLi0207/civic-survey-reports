# Demo data and provenance

The demo estimates the share of surveyed Washington adults who reported fair or poor general health in the 2024 Behavioral Risk Factor Surveillance System (BRFSS). It starts with the CDC's public design weights and calibrates to two external Census population margins.

## CDC 2024 BRFSS

The 2024 BRFSS annual release publishes combined landline and cellular records. The pipeline downloads the fixed-width ASCII archive, streams its member in place, and selects Washington State (FIPS 53). [Annual release](https://www.cdc.gov/brfss/annual_data/annual_2024.html) · [ASCII archive](https://www.cdc.gov/brfss/annual_data/2024/files/LLCP2024ASC.zip) · [Record layout](https://www.cdc.gov/brfss/annual_data/2024/llcp_varlayout_24_onecolumn.html) · [Calculated variables guide](https://www.cdc.gov/brfss/annual_data/2024/pdf/2024-calculated-variables-version4-508.pdf)

| CDC field | Use |
| --- | --- |
| `_STSTR`, `_PSU` | Design stratum and primary sampling unit |
| `_LLCPWT2` | Pre-raking design weight, adjusted for overlapping phone frames and truncated by CDC |
| `_LLCPWT` | CDC's published final weight, for an optional same-file sensitivity comparison |
| `_AGE80` | CDC-imputed age, top-coded at 80, mapped to 18-34, 35-49, 50-64, and 65+ |
| `_SEX` | CDC calculated sex category, recorded as Male or Female |
| `_RACE` | CDC race and ethnicity grouping, with missing and nonresponse codes shown as Unknown |
| `GENHLTH` | Codes 4-5 are fair or poor. Codes 1-3 are excellent, very good, or good. Missing, uncertain, and refused responses remain in the design and are excluded from outcome denominators. |

The demo calibrates the design weight to Census age and sex totals separately. The published CDC weights also incorporate joint and additional margins, including race and ethnicity, marital status, education, housing tenure, and phone ownership, and use different population controls. The demo estimates therefore use the same survey file and a different weighting specification. [CDC weighting documentation](https://www.cdc.gov/brfss/annual_data/2024/pdf/2024-Weightning-Description-508.pdf)

## U.S. Census Bureau Vintage 2024 population estimates

The Vintage 2024 Population Estimates release publishes SC-EST2024-AGESEX-CIV, a public CSV of civilian population by state, single year of age, and sex. The loader aggregates the July 1, 2024 column (`POPEST2024_CIV`) for Washington residents aged 18 and older. It excludes total rows to avoid double-counting and includes the open-ended 85+ cell. [Vintage 2024 release](https://www.census.gov/newsroom/press-kits/2025/2024-population-estimates-characteristics.html) · [Population CSV](https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/state/asrh/sc-est2024-agesex-civ.csv) · [Census file layout](https://www2.census.gov/programs-surveys/popest/technical-documentation/file-layouts/2020-2024/SC-EST2024-AGESEX-CIV.pdf)

These controls exclude military personnel but can include institutionalized residents. BRFSS samples noninstitutionalized adults via telephone. The Census counts are approximate calibration controls for that survey frame. Race and ethnicity estimates are descriptive subgroups and are only calibrated on age and sex. [CDC complex-sampling guide](https://www.cdc.gov/brfss/annual_data/2024/pdf/Complex-Sampling-Weights-and-Preparing-Module-Data-for-Analysis-2024-508.pdf)

## Retrieval and reuse

Both inputs are direct public downloads requiring no account or key. The loader checks each site's robots rules, allows no more than two requests per second, and writes completed downloads atomically to a local cache. If acquisition fails, rerunning reuses any completed entries. Offline mode reads only that cache. SHA-256 checks protect the pinned release and the run metadata records each source URL, digest, and byte count. The two pinned downloads total 54,244,186 bytes.

Raw inputs are downloaded from the agencies and stay out of the repository. CDC asks that derivative analyses credit BRFSS as the original source and describes federal data as generally public domain. The Census Bureau provides attribution guidance for its public statistical products. The MIT license applies to the project code and documentation. [CDC BRFSS reuse FAQ](https://www.cdc.gov/brfss/about/brfss_faq.htm) · [Census Bureau citation guidance](https://www.census.gov/about/policies/citation.html) · [Census Bureau public access policy](https://www2.census.gov/foia/ds_policies/ds027.pdf#page=9)

## Published CDC benchmark

An optional integration test analyzes the same Washington records using CDC's published final weight (`_LLCPWT`). It matches CDC's published 17.23% at displayed precision and the two category counts of 4,479 (fair or poor health) and 21,264 (good or better health), totaling 25,743 valid responses. The reference is the crude, overall Washington 2024 result for question `_RFHLTH`. [Filtered CDC prevalence records](https://data.cdc.gov/resource/dttw-5yxu.json?%24where=locationabbr%3D%27WA%27%20AND%20year%3D2024%20AND%20break_out_category%3D%27Overall%27%20AND%20questionid%3D%27_RFHLTH%27) · [Prevalence dataset](https://data.cdc.gov/Behavioral-Risk-Factors/Behavioral-Risk-Factor-Surveillance-System-BRFSS-P/dttw-5yxu)

CDC publishes a 95% interval of 16.64%-17.82%. The package returns 16.63%-17.84% with the published weights, a Taylor standard error of 0.308 percentage points, average variance for three singleton strata, and a Student interval. The integration test asserts the count and prevalence match. The R `survey` tests separately check the package's Taylor standard errors under matched design conventions. The main demo uses its own independently calibrated weights.

After downloading the two demo files, run the check with the cache path. It requires no network access.

```sh
CIVIC_SURVEY_PUBLIC_CACHE=.survey-cache uv run --offline --locked --python 3.13 pytest -q \
  tests/test_sources.py::test_real_brfss_matches_cdc_published_prevalence
```

The manually dispatched Washington job also checks all 60 analysis cells with pinned R 4.3.3 and survey 4.2.1. The checked-in evidence was generated on local Ubuntu. Hosted runs add their CI identifiers. Evidence binds the results to the code revision, implementation tree and report manifest. It includes both input hashes, the CDC observation date and the aggregate reference fields retained for offline inspection. [Validation evidence](../deliverables/washington-validation.json) · [CDC reference rows](../tests/reference/washington-cdc-reference.json)
