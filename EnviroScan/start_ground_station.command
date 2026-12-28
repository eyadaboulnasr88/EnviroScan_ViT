#!/bin/sh
# Double-click to start the EnviroScan website on this laptop.
cd "$(dirname "$0")" || exit 1
# Finder does not always know about Homebrew programs such as ffmpeg.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if [ ! -x .venv/bin/python ]; then
  echo "First start: installing packages. This can take several minutes."
  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
fi
.venv/bin/python -m enviroscan.server --open "$@" && exit
echo
echo "EnviroScan stopped because of the problem shown above."
printf "Press Return to close. "; read -r _
