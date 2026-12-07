#!/usr/bin/env bash
# Disposable, isolated environment for the lab. Creates VENV_DIR (default ./.venv-chronos3), downloads the pinned
# chronos-forecasting wheel, refuses to continue unless its SHA-256 matches, then installs it with its dependencies.
# Nothing global is changed. Remove the environment with: rm -rf "$VENV_DIR"
set -euo pipefail
VENV_DIR=${VENV_DIR:-./.venv-chronos3}
WHEEL_SHA256=8d0fada954b4823477ecfe5d06672183083bb6081751541cdc0184afe3894119
WORK=$(mktemp -d)
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" download --no-deps chronos-forecasting==3.0.0 -d "$WORK"
WHEEL="$WORK/chronos_forecasting-3.0.0-py3-none-any.whl"
echo "$WHEEL_SHA256  $WHEEL" | sha256sum -c -
# torch from PyPI (the CPU-only index download.pytorch.org may be blocked); pins match the lab run, see requirements.lock.txt
"$VENV_DIR/bin/pip" install "$WHEEL" -r "$(dirname "$0")/requirements.lock.txt"
"$VENV_DIR/bin/python" -I -c "import chronos, torch, transformers; print('chronos', chronos.__about__.__version__, 'torch', torch.__version__, 'transformers', transformers.__version__)"
