#!/usr/bin/env bash
set -euo pipefail

python_version="${CIVIC_PYTHON:-3.13}"

uv run --locked --python "$python_version" python --version
uv run --locked --python "$python_version" pytest -q

# The committed sample only needs one cross-format check in the Linux matrix.
if [[ "$python_version" == "3.13" ]]; then
  uv run --locked --python "$python_version" python scripts/verify_bundle.py deliverables/demo
fi
