#!/bin/bash
# Cloud setup for research sessions (Claude Code on the web). Safe to re-run.
pip install -q -r requirements.txt
python -m playwright install --with-deps chromium >/dev/null 2>&1 || python -m playwright install chromium
echo "setup done"
