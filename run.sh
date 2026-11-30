#!/usr/bin/env bash
# Crea el entorno la primera vez e inicia Tagger en http://127.0.0.1:8765
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python -m tagger.app "$@"
