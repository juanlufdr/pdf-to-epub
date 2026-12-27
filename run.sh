#!/bin/zsh
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
(sleep 1; open http://127.0.0.1:5057) &
.venv/bin/python app.py
