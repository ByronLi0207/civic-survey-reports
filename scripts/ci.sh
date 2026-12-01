#!/usr/bin/env bash
set -euo pipefail

python_version="${CIVIC_PYTHON:-3.13}"
work="$(mktemp -d "${TMPDIR:-/tmp}/civic-survey-ci.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT

uv sync --locked --python "$python_version"
uv run --locked --python "$python_version" python --version
uv run --locked --python "$python_version" pytest -q
uv run --locked --python "$python_version" civic-survey run \
  --input examples/quarter.csv --margins examples/margins.csv \
  --config examples/report.json --output "$work/quarter"
uv run --locked --python "$python_version" python scripts/verify_bundle.py "$work/quarter"
uv run --locked --python "$python_version" python scripts/verify_bundle.py deliverables/demo \
  --preview deliverables/demo/board-preview.png --handoff deliverables/executive-summary.pdf \
  --evidence deliverables/washington-validation.json
uv run --locked --python "$python_version" python scripts/build_handoff.py deliverables/demo "$work/executive-summary.pdf" \
  --html "$work/executive-summary.html"
cmp "$work/executive-summary.html" deliverables/executive-summary.html
uv run --locked --python "$python_version" python -c \
  'import sys; from pypdf import PdfReader; assert all(len(PdfReader(path).pages) == 2 for path in sys.argv[1:])' \
  "$work/executive-summary.pdf" deliverables/executive-summary.pdf
uv run --locked --python "$python_version" python scripts/check_public.py --history
uv build --no-sources --python "$python_version" --out-dir "$work/dist"
