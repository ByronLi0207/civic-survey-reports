# Contributing

Start from the repository root with uv. Keep code, fixtures, charts and commits in English. Use small synthetic examples or released aggregate statistics for fixtures, and leave respondent data and source caches outside version control.

```bash
uv sync --locked --python 3.13
CIVIC_PYTHON=3.13 bash scripts/ci.sh
```

The CI command runs the test suite, executes the synthetic custom-survey example, verifies the committed bundle and preview, scans public content and builds the package. GitHub Actions runs it on Ubuntu with Python 3.11 and 3.13. The standard job uses local data fixtures. Dispatch the workflow with `washington` enabled for a hash-pinned Washington rebuild, the full R survey cell comparison and the CDC benchmark. The manual job retains `washington-validation.json` with the numerical comparisons, tool versions and input hashes.

For changes to the estimator, see [Statistical method and validation](docs/statistical-method.md) for the independent R procedures. If reported values or schema change, regenerate the [sample bundle](deliverables/demo/) with the commands in the [analyst runbook](deliverables/runbook.md) and inspect the rendered PDFs.

## Regenerate the Washington release

Install uv. To refresh the validation evidence, also install R and the [R survey package](https://cran.r-project.org/package=survey). Run from the repository root. Use an unused output path if `output/washington` already exists.

```bash
uv run --locked --python 3.13 civic-survey demo --output output/washington
cp output/washington/{board-summary.pdf,crosstabs.pdf,crosstabs.xlsx,estimates.csv,manifest.json} deliverables/demo/
uv run --offline --locked --python 3.13 python scripts/build_preview.py \
  deliverables/demo/board-summary.pdf deliverables/demo/board-preview.png
uv run --offline --locked --python 3.13 python scripts/build_handoff.py \
  deliverables/demo deliverables/executive-summary.pdf
uv run --offline --locked --python 3.13 python scripts/verify_bundle.py deliverables/demo \
  --preview deliverables/demo/board-preview.png --handoff deliverables/executive-summary.pdf
uv run --offline --locked --python 3.13 python tests/reference/check_washington.py \
  --cache .survey-cache --evidence deliverables/washington-validation.json
```

Inspect the rendered board and crosstabs and update the README if data values change. The download command reuses complete, hash-verified cached files.

Use `CIVIC_SURVEY_PRIVATE_TERMS` with newline-separated release-specific identifiers when running `scripts/check_public.py` to check private names without committing them. The scanner reads public text, PDF text and metadata, workbook XML, PNG and font metadata, staged blobs and optional Git history. Credential signature matches are reported without printing their values. Visually inspect added images.
