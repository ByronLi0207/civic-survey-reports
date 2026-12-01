# Contributing

Start from the repository root with uv. Keep code, fixtures, charts and commits in English. Use small synthetic examples or released aggregate statistics for fixtures, and leave respondent data and source caches outside version control.

```bash
uv sync --locked --python 3.13
CIVIC_PYTHON=3.13 bash scripts/ci.sh
```

The CI command runs the test suite, executes the custom-survey example, verifies bundle integrity and release flags, scans public content and builds the package. GitHub Actions runs it on Ubuntu with Python 3.11 and 3.13. The live demo uses separately retrievable federal data, so the automated tests exercise the public file parsers with local fixtures.

For changes to the estimator, see [Statistical method and validation](docs/statistical-method.md) for the independent R procedures. If reported values or schema change, regenerate the [sample bundle](deliverables/demo/) with the commands in the [analyst runbook](deliverables/runbook.md) and inspect the rendered PDFs.

After regenerating the Washington bundle, rebuild the executive handoff with `uv run --locked --python 3.13 python scripts/build_handoff.py output/demo deliverables/executive-summary.pdf`. Refresh the README preview from the board PDF and verify its layout before committing.

Use `CIVIC_SURVEY_PRIVATE_TERMS` with newline-separated release-specific identifiers when running `scripts/check_public.py` to check private names without putting them in the repository. The scanner reads public text, PDF text and metadata, workbook XML, PNG metadata and optional Git history. Visually inspect the pixels of added images.
