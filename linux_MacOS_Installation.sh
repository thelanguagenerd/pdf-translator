#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
if ! command -v pdflatex >/dev/null 2>&1; then
    echo 'Install a TeX distribution providing pdflatex. See README.md.'
fi
echo 'Start: .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000'
echo 'Open http://127.0.0.1:8000 in your browser.'
