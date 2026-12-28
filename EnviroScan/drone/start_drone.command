#!/bin/sh
# Double-click to start the virtual drone (Mac or Linux). The first start needs internet.
cd "$(dirname "$0")" || exit 1
if [ ! -f .venv/ready ]; then
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && touch .venv/ready || exit 1
fi
exec .venv/bin/python -u drone.py "$@"
