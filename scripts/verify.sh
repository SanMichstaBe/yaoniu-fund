#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-${PROJECT_ROOT}/.venv/bin/python}"

cd "${PROJECT_ROOT}"

BUILD_AUDIT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/yaoniu-fund-wheel.XXXXXX")"
TEST_DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/yaoniu-fund-test-data.XXXXXX")"

cleanup() {
  rm -rf "${BUILD_AUDIT_DIR}" "${TEST_DATA_DIR}"
}

trap cleanup EXIT
export YAONIU_DATA_DIR="${TEST_DATA_DIR}"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "缺少可用解释器：${PYTHON_BIN}" >&2
  echo "请先使用 Python 3.10-3.12 创建 .venv 并安装 requirements-dev.txt。" >&2
  exit 1
fi

"${PYTHON_BIN}" -c 'import sys; assert (3, 10) <= sys.version_info[:2] < (3, 13), sys.version'
"${PYTHON_BIN}" -m ruff check src tests
"${PYTHON_BIN}" -m coverage erase
"${PYTHON_BIN}" -m pytest tests/unit tests/integration --cov --cov-report= --cov-fail-under=0
"${PYTHON_BIN}" -m coverage run --append --source=yaoniu_fund.infrastructure.storage tests/legacy/test_regression.py
"${PYTHON_BIN}" -m coverage report --show-missing --fail-under=70
"${PYTHON_BIN}" -m pytest tests/e2e
"${PYTHON_BIN}" -m pip wheel . --no-deps --no-build-isolation --wheel-dir "${BUILD_AUDIT_DIR}"
"${PYTHON_BIN}" -m pip check
