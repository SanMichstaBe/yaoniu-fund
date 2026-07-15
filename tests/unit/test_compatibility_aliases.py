"""正式包依赖方向与根目录边界测试。"""

import ast
from pathlib import Path

LEGACY_MODULES = {
    "app_paths",
    "backup_restore",
    "capital_allocator",
    "dca_confirmation_service",
    "decision_execution_service",
    "ledger_math",
    "opportunity_radar",
    "portfolio_manager",
    "portfolio_rebalancer",
    "portfolio_risk_manager",
    "risk_budget",
    "sell_discipline",
    "storage_utils",
    "ui_components",
}


def test_root_keeps_only_stable_python_entry():
    """根目录只保留稳定启动入口，业务实现与维护脚本必须归档。"""
    # Arrange
    root_modules = sorted(path.name for path in Path(".").glob("*.py"))

    # Act / Assert
    assert root_modules == ["app.py"]


def test_streamlit_entry_runs_packaged_ui_module():
    """稳定入口必须执行正式 UI 模块，不能在根目录维护第二份实现。"""
    # Arrange
    source = Path("app.py").read_text(encoding="utf-8")

    # Act / Assert
    assert 'runpy.run_module("yaoniu_fund.ui.app", run_name="__main__")' in source


def test_local_and_ci_verification_use_archived_regression_path():
    """本地与 CI 必须执行同一个旧回归入口，避免移动后只在 CI 失效。"""
    # Arrange
    expected = "tests/legacy/test_regression.py"
    local_verify = Path("scripts/verify.sh").read_text(encoding="utf-8")
    ci_verify = Path(".github/workflows/quality.yml").read_text(encoding="utf-8")

    # Act / Assert
    assert expected in local_verify
    assert expected in ci_verify
    assert " test_regression.py" not in local_verify
    assert " test_regression.py" not in ci_verify


def test_verification_isolates_runtime_data_and_builds_wheel_in_ci():
    """本地与 CI 验证必须隔离运行数据，并在双版本任务中真实构建 wheel。"""
    # Arrange
    local_verify = Path("scripts/verify.sh").read_text(encoding="utf-8")
    ci_verify = Path(".github/workflows/quality.yml").read_text(encoding="utf-8")

    # Act / Assert
    assert 'TEST_DATA_DIR="$(mktemp -d ' in local_verify
    assert 'export YAONIU_DATA_DIR="${TEST_DATA_DIR}"' in local_verify
    assert 'rm -rf "${BUILD_AUDIT_DIR}" "${TEST_DATA_DIR}"' in local_verify
    assert "YAONIU_DATA_DIR: /tmp/yaoniu-fund-test-data" in ci_verify
    assert 'python -m pip wheel . --no-deps --no-build-isolation --wheel-dir "${RUNNER_TEMP}"' in ci_verify


def test_money_writeback_ui_uses_structured_results_and_stable_intents():
    """资金写回 UI 必须传递稳定交易意图，定投保存失败也不能被布尔值伪装。"""
    # Arrange
    source = Path("src/yaoniu_fund/ui/app.py").read_text(encoding="utf-8")
    dca_section = source.split('with st.expander("定投计划"', 1)[1].split("open_pending =", 1)[0]

    # Act / Assert
    assert "build_decision_execution_intent" in source
    assert 'transaction_id=(writeback_intent or {}).get("transaction_id")' in source
    assert 'decision_id=advisor.get("generated_at") or ""' in source
    assert "save_dca_plan(" in dca_section
    assert "build_dca_plan_save_feedback(" in dca_section
    assert "add_or_update_dca_plan(" not in dca_section


def test_packaged_modules_do_not_import_legacy_aliases():
    """正式包不得反向依赖已删除的根目录兼容模块。"""
    # Arrange
    violations = []

    # Act
    for path in sorted(Path("src/yaoniu_fund").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = {alias.name.split(".", 1)[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported = {node.module.split(".", 1)[0]}
            else:
                continue
            for module_name in sorted(imported & LEGACY_MODULES):
                violations.append(f"{path}:{node.lineno} -> {module_name}")

    # Assert
    assert violations == []
