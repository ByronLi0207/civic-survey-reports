# Contributing

Start from the repository root with uv. Keep code, fixtures, charts and commits in English. Use small synthetic examples or released aggregate statistics for fixtures, and leave respondent data and source caches outside version control.

```bash
uv sync --locked --python 3.13
CIVIC_PYTHON=3.13 bash scripts/ci.sh
```

The CI command runs the test suite, executes the synthetic custom-survey example, verifies the committed bundle and preview, scans public content and builds the package. GitHub Actions runs it on Ubuntu with Python 3.11 through 3.14. The macOS and Windows jobs install the built wheel and run the quick start. Dispatch the workflow with `washington` enabled for the hash-pinned rebuild, full R survey cell comparison and CDC benchmark. The manual job retains `washington-validation.json` with the code revision, release-manifest hash, CI run information, tool versions and input hashes.

For changes to the estimator, see [Statistical method and validation](docs/statistical-method.md) for the independent R procedures. If reported values or schema change, regenerate the [sample bundle](deliverables/demo/) with the commands in the [analyst runbook](deliverables/runbook.md) and inspect the rendered PDFs.

## Regenerate the Washington release

Install uv. Refresh release evidence on Ubuntu 24.04 with R 4.3.3 and survey 4.2.1. The Ubuntu package versions are `r-base-core=4.3.3-2build2` and `r-cran-survey=4.2-1-1`. Run from the repository root. Use an unused output path if `output/washington` already exists. [Ubuntu R package](https://packages.ubuntu.com/noble/r-base-core)

```bash
uv run --locked --python 3.13 civic-survey demo --output output/washington
cp output/washington/{board-summary.pdf,board-summary.html,crosstabs.pdf,crosstabs.html,crosstabs.xlsx,estimates.csv,manifest.json} deliverables/demo/
uv run --offline --locked --python 3.13 python scripts/build_preview.py \
  deliverables/demo/board-summary.pdf deliverables/demo/board-preview.png
uv run --offline --locked --python 3.13 python scripts/build_handoff.py \
  deliverables/demo deliverables/executive-summary.pdf --html deliverables/executive-summary.html
uv run --offline --locked --python 3.13 python tests/reference/check_washington.py \
  --cache .survey-cache --manifest deliverables/demo/manifest.json \
  --evidence deliverables/washington-validation.json
uv run --offline --locked --python 3.13 python scripts/verify_bundle.py deliverables/demo \
  --preview deliverables/demo/board-preview.png --handoff deliverables/executive-summary.pdf \
  --evidence deliverables/washington-validation.json
```

Run the comparison from the committed implementation used to generate the bundle. The evidence records the implementation tree and release manifest hashes. Commit the regenerated files and evidence together afterward. The download command reuses complete, hash-verified cached files.

Use `CIVIC_SURVEY_PRIVATE_TERMS` with newline-separated release-specific identifiers when running `scripts/check_public.py` to check private names without committing them. The scanner reads public text, PDF text and metadata, workbook XML, PNG and font metadata, staged blobs and optional Git history. Credential signatures, literal credential assignments and authenticated URLs are counted without printing their values. Open each added preview and inspect its pixels for private text, file paths and credentials. OCR can supplement the visual check for images containing text.
