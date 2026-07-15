"""
Clean local runtime data before packaging this project for distribution.
"""

import shutil
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from yaoniu_fund.infrastructure.storage.json_store import save_json_file
from yaoniu_fund.infrastructure.storage.paths import resolve_data_dir


PROJECT_MARKERS = ("app.py", "requirements.txt")


DEFAULT_AI_CONFIG = {
    "provider": "local",
    "remote_enabled": False,
    "openai_api_key": "",
    "openai_model": "gpt-5.5",
    "deepseek_api_key": "",
    "deepseek_model": "deepseek-v4-flash",
    "mimo_api_key": "",
    "mimo_model": "mimo-v2.5-pro",
    "custom_base_url": "",
    "custom_api_key": "",
    "custom_model": "",
}


REMOVE_PATTERNS = [
    "portfolio.json",
    "pending_orders.json",
    "notifications.json",
    "analysis_history.json",
    "valuation_history.json",
    "alert_rules.json",
    "ai_decision_plans.json",
    "decision_action_history.json",
    "review_workflow_history.json",
    "portfolio_snapshot_history.json",
    "news_fetch_status.json",
    "risk_budget.json",
    "fund_flow_cache.json",
    "sell_discipline.json",
    "news_attribution_cache.json",
    "email_config.json",
    "ui_prefs.json",
    "review_question_resolved.json",
    "email_send_state.json",
    "*.bak",
    "*.backup.json",
    "*.corrupt-*",
    "*.log",
    "fund_flow_indiv_*.json",
    "earnings_*.json",
    "local_backups",
    "logs",
    ".tmp",
    ".omc",
    ".pytest_cache",
    ".ruff_cache",
    ".coverage",
    "coverage.xml",
    "htmlcov",
]


def cleanup_project(project_root=None):
    """Remove publish-only runtime data from an explicitly validated project root."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    missing = [name for name in PROJECT_MARKERS if not (root / name).is_file()]
    if missing:
        raise RuntimeError("拒绝清理：目标目录不是完整项目，缺少 " + "、".join(missing))

    removed = []
    runtime_root = resolve_data_dir(root)
    roots = [root]
    if runtime_root != root:
        roots.append(runtime_root)
    for pattern in REMOVE_PATTERNS:
        for candidate_root in roots:
            for path in candidate_root.glob(pattern):
                if path.is_symlink() or path.is_file():
                    path.unlink()
                    removed.append(str(path.relative_to(root)) if path.is_relative_to(root) else str(path))
                elif path.is_dir():
                    shutil.rmtree(path)
                    removed.append(str(path.relative_to(root)) if path.is_relative_to(root) else str(path))

    runtime_root.mkdir(parents=True, exist_ok=True)
    ai_config_path = runtime_root / "ai_config.json"
    backup_path = runtime_root / "ai_config.json.bak"
    if backup_path.exists():
        backup_path.unlink()
    if ai_config_path.is_symlink() or ai_config_path.is_file():
        ai_config_path.unlink()
    elif ai_config_path.exists():
        raise RuntimeError("拒绝重置：ai_config.json 不是普通文件")
    save_json_file(str(ai_config_path), DEFAULT_AI_CONFIG)
    if backup_path.exists():
        backup_path.unlink()
    return removed


def main():
    removed = cleanup_project()

    print("Cleaned runtime files:")
    if removed:
        for path in removed:
            print("  - " + path)
    else:
        print("  none")
    print("Reset ai_config.json to local mode with empty keys.")
    print("Reminder: do not include .venv when packaging the release.")


if __name__ == "__main__":
    main()
