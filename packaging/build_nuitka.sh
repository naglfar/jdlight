#!/usr/bin/env bash
# Build a standalone jdlite distribution with Nuitka.
# Usage: packaging/build_nuitka.sh [output dir]   (default: build/nuitka)
#
# On Linux the development environment uses the distribution's PySide6 (system Qt, native
# desktop style). Nuitka does not bundle the system Qt, so a binary built from it would only
# run where exactly that Qt is installed. The portable build therefore uses a separate build
# environment with the PySide6 wheel from PyPI, which brings its own Qt (Fusion style).
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-build/nuitka}"

if [[ "$(uname -s)" == "Linux" ]]; then
    BUILD_VENV=build/venv-nuitka
    uv venv -q --allow-existing --python 3.14 "$BUILD_VENV"
    uv pip install -q --python "$BUILD_VENV/bin/python" . "pyside6>=6.6" nuitka
    PYTHON=("$BUILD_VENV/bin/python")
else
    PYTHON=(uv run python)
fi

"${PYTHON[@]}" -m nuitka \
    --standalone \
    --enable-plugin=pyside6 \
    --include-package=jdlite \
    --include-package-data=jdlite.plugins \
    --include-data-dir=jdlite/locale=jdlite/locale \
    --nofollow-import-to=tests \
    --output-dir="$OUT" \
    --output-filename=jdlite.bin \
    --assume-yes-for-downloads \
    --jobs="$(nproc)" \
    packaging/launcher.py
