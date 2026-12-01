# Delivery and acceptance checklist

This package demonstrates the reporting workflow for a nonprofit analyst and board. The Washington release is an example of the deliverables the workflow prepares from survey microdata and independent population totals.

| Acceptance item | Evidence |
| --- | --- |
| Raw public microdata and population controls can be acquired without credentials | `civic-survey demo` retrieves and verifies the pinned public releases. See [source provenance](../docs/data-sources.md) and the [run manifest](demo/manifest.json). |
| Weights match supplied totals | The Calibration sheet in the [workbook](demo/crosstabs.xlsx) shows six target levels across two controls, with starting totals, calibrated totals and relative error. |
| Standard errors account for the clustered stratified design | The [statistical verification](../docs/statistical-method.md) records independent R survey references, including estimates within subgroups. |
| Small groups show a release status and explanatory reason | The [PDF crosstabs](demo/crosstabs.pdf), [Excel workbook](demo/crosstabs.xlsx) and [aggregate CSV](demo/estimates.csv) withhold flagged numeric fields. The [runbook](runbook.md#precision-and-disclosure) explains when overlapping cells require complementary suppression. |
| The board receives a single-page summary | The [board brief](demo/board-summary.pdf) puts the statewide estimate, denominator, uncertainty and age-group breakdown on one page. The [HTML brief](demo/board-summary.html) also lists the age estimates and intervals in a table. |
| The sponsor receives a two-page executive handoff | The [executive delivery brief](executive-summary.pdf) records the outcome, operating limits and recurring release checks. The [HTML handoff](executive-summary.html) provides the same content with headings and a text summary of the metrics. |
| The analyst can refresh reports for the next wave | The [runbook](runbook.md) documents compatible inputs, the refresh command, troubleshooting and archive checks. |
| A clean installation can reproduce the workflow | The regular [CI](../.github/workflows/ci.yml) job runs the synthetic example, verifies the committed reports and builds the package. An opt-in manual job downloads the pinned Washington files and checks both the R comparison and CDC benchmark. [Versioned validation evidence](washington-validation.json) |
