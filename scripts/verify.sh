#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "==> [1/8] scripts/check_integrity.py"
uv run python scripts/check_integrity.py

echo "==> [2/8] ruff check"
uv run ruff check src tests examples

echo "==> [3/8] ruff format --check"
uv run ruff format --check src tests examples

echo "==> [4/8] romarionette audit (examples/warehouse_fleet_sample)"
uv run romarionette audit --path examples/warehouse_fleet_sample

echo "==> [5/8] full pytest suite"
uv run pytest -v

echo "==> [6/8] warehouse_fleet_sample offline tests"
uv run pytest examples/warehouse_fleet_sample/tests -v

echo "==> [7/8] isolated hardware export check (bundle + docker)"
uv run romarionette export --path examples/warehouse_fleet_sample --all --format bundle --verify --output .marionette/verify_export_bundle
uv run romarionette export --path examples/warehouse_fleet_sample --all --format docker --verify --output .marionette/verify_export_docker

echo "==> [8/8] continuous Sim->HIL->Export->Deploy pipeline check (preflight,hil,export,deploy)"
uv run romarionette pipeline --path examples/warehouse_fleet_sample --stages preflight,hil,export,deploy --format bundle --output .marionette/verify_pipeline

echo "==> verify.sh: ALL CHECKS PASSED"
