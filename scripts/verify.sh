#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "==> [1/6] scripts/check_integrity.py"
uv run python scripts/check_integrity.py

echo "==> [2/6] ruff check"
uv run ruff check src tests examples

echo "==> [3/6] ruff format --check"
uv run ruff format --check src tests examples

echo "==> [4/6] romarionette audit (examples/warehouse_fleet_sample)"
uv run romarionette audit --path examples/warehouse_fleet_sample

echo "==> [5/6] full pytest suite"
uv run pytest -v

echo "==> [6/6] warehouse_fleet_sample offline tests"
uv run pytest examples/warehouse_fleet_sample/tests -v

echo "==> verify.sh: ALL CHECKS PASSED"
