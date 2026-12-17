#!/bin/zsh
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv || exit 1
  .venv/bin/python -m pip install -e '.[desktop]' || exit 1
fi
exec .venv/bin/python -m unicalisator.desktop
