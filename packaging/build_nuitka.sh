#!/usr/bin/env bash
# Build a standalone jdlite distribution with Nuitka.
# Usage: packaging/build_nuitka.sh [output dir]   (default: build/nuitka)
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:-build/nuitka}"
uv run python -m nuitka \
    --standalone \
    --enable-plugin=pyside6 \
    --include-package=jdlite \
    --include-package-data=jdlite.plugins \
    --nofollow-import-to=tests \
    --output-dir="$OUT" \
    --output-filename=jdlite.bin \
    --assume-yes-for-downloads \
    --jobs="$(nproc)" \
    packaging/launcher.py
