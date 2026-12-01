# Changelog

## 0.5.0

- Added ordered, analyst-approved category levels to confidential reports. Reject unexpected input labels before calibration or export and keep absent approved categories in the report structure.
- Rejected duplicate JSON configuration keys, including keys inside nested settings.
- Verified visible HTML tables against the release CSV and manifest. Rejected extra files and nonregular entries in confidential bundles.
- Required complete R and CDC evidence, resolved the implementation revision when available and pinned R 4.3.3 with survey 4.2.1 for release evidence.
- Fit complete board wording or fail with an actionable message. Enforced a 240-character displayed-label limit and adjusted workbook row heights for wrapped table names.
- Moved the Washington deliverables into the README opening and clarified the missing-response and optional CDC cache checks.

## 0.4.0

- Added distinct board chart labels, a separate reporting-period line and a clear Washington telephone survey frame.
- Added semantic HTML versions of the board, crosstabs and executive handoff with text alternatives for plotted results.
- Required an explicit disclosure setting for custom runs. Added a confidential export profile that omits support fields and detailed reasons and can write separate analyst diagnostics.
- Bound Washington R and CDC evidence to its release manifest and code revision. Retained dated, attributed CDC reference rows and included run identifiers when generated in hosted CI.
- Added the offline raked singleton-average R fixture, expanded Ubuntu coverage to Python 3.11 through 3.14, and added installed-wheel checks for macOS and Windows.
- Checked credential assignments and authenticated URLs in the public scan and documented image inspection.

## 0.3.0

- Made Kish effective sample size stable at the release cutoff, including 30 equal weights. Preserved fractional interval-width thresholds in report notes.
- Added a supplied-final-weights mode that preserves approved weights and documents the fixed-weight design variance.
- Embedded licensed Unicode fonts for supported labels and put the weighting method, release policy and readable interval endpoints on the board brief.
- Verified selected board chart rows against the run manifest and CSV. Verified workbook calibration totals and adjustment quantiles against the manifest.
- Added the full R survey comparison to the manually dispatched Washington workflow, with versioned R and CDC evidence and input hashes.
- Documented sizing limits, both weighting modes, complementary suppression and the exact regeneration commands.

## 0.2.0

- Added an opt-in complementary suppression policy for exact linear recovery across a single bundle. Clarified what the default precision policy covers.
- Fixed collisions between custom table headings and the overall result. Added stable table and cell IDs across aggregate exports, report-size checks and a configurable board chart.
- Recorded normalized analysis settings and package version in the manifest. Added adjustment-factor percentiles and extrema to calibration diagnostics.
- Moved the synthetic quick start before the public download. Extended release checks to workbook cell identities, PDF row values, preview rendering and handoff metrics.
- Added a manually dispatched Washington rebuild and CDC comparison to CI. Extended the public scanner to credential signatures in staged content and reachable Git history.

## 0.1.0

- Added a Washington BRFSS case study from pinned CDC and Census public releases with checksum-verified caching.
- Added raking, stratified PSU variance, domain estimates and configurable publication rules, with numerical references from R survey.
- Added a recurring custom survey command that exports PDF crosstabs, an Excel workbook, a one-page board brief and an auditable run manifest.
- Added the sample handover package, independent checks, release scans and Ubuntu CI for Python 3.11 and 3.13.
