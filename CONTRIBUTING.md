# Contributing

Start from the repository root with uv. Keep code, fixtures, charts and commits in English. Use small synthetic examples or released aggregate statistics for fixtures, and leave respondent data and source caches outside version control.

```bash
uv sync --locked --python 3.13
CIVIC_PYTHON=3.13 bash scripts/ci.sh
```

The CI command runs the test suite, executes the synthetic custom-survey example, verifies the committed bundle and preview, scans public content and builds the package. GitHub Actions runs it on Ubuntu with Python 3.11 and 3.13. The standard job uses local data fixtures. Dispatch the workflow with `washington` enabled to fetch the hash-pinned federal inputs, rebuild the Washington reports, compare released cells with the committed sample, and check the separate CDC benchmark.

For changes to the estimator, see [Statistical method and validation](docs/statistical-method.md) for the independent R procedures. If reported values or schema change, regenerate the [sample bundle](deliverables/demo/) with the commands in the [analyst runbook](deliverables/runbook.md) and inspect the rendered PDFs.

After regenerating the Washington bundle, copy the four artifacts and manifest to `deliverables/demo/`. Rebuild the preview and handoff from that same bundle and inspect the visual output.

```bash
uv run --locked --python 3.13 python scripts/build_preview.py \
  deliverables/demo/board-summary.pdf deliverables/demo/board-preview.png
uv run --locked --python 3.13 python scripts/build_handoff.py \
  deliverables/demo deliverables/executive-summary.pdf
```

Use `CIVIC_SURVEY_PRIVATE_TERMS` with newline-separated release-specific identifiers when running `scripts/check_public.py` to check private names without committing them. The scanner reads public text, PDF text and metadata, workbook XML, PNG metadata, staged blobs and optional Git history. Credential signature matches are reported without printing their values. Visually inspect added images.
