"""Streamlit 子页按需渲染与外部跳转冒烟测试。"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SUBPAGE_CASES = (
    ("基金研究", "research_workspace_target_tab", "research_workspace_active_tab", "观察列表", "观察列表（个人）"),
    ("工具箱", "tools_workspace_target_tab", "tools_workspace_active_tab", "提醒收件箱", "系统提醒"),
    ("设置", "settings_workspace_target_tab", "settings_workspace_active_tab", "界面设置", "界面设置"),
)


@pytest.mark.e2e
@pytest.mark.parametrize("page,target_key,active_key,target,marker", SUBPAGE_CASES)
def test_streamlit_external_subpage_jump_only_renders_the_selected_handler(
    tmp_path,
    page,
    target_key,
    active_key,
    target,
    marker,
):
    """外部跳转必须落到目标子页，且隐藏的市场写入与备份生成不能执行。"""
    # Arrange
    project_root = Path(__file__).resolve().parents[2]
    script = textwrap.dedent(
        """
        from pathlib import Path
        import os
        from unittest.mock import patch

        import pandas as pd

        from yaoniu_fund.infrastructure.storage.json_store import save_json_file

        data_dir = Path(os.environ["YAONIU_DATA_DIR"])
        save_json_file(data_dir / "ai_config.json", {"provider": "local", "remote_enabled": False})
        save_json_file(data_dir / "ui_prefs.json", {"modules": {}})

        from streamlit.testing.v1 import AppTest

        empty_frame = pd.DataFrame()
        external_patches = [
            patch("akshare.stock_zh_index_daily", return_value=empty_frame),
            patch("akshare.stock_zh_index_spot_em", return_value=empty_frame),
            patch("akshare.stock_zh_index_spot_sina", return_value=empty_frame),
            patch("akshare.fund_etf_spot_em", return_value=empty_frame),
            patch("akshare.stock_hk_index_daily_sina", return_value=empty_frame),
            patch("akshare.index_us_stock_sina", return_value=empty_frame),
            patch("akshare.fund_open_fund_info_em", return_value=empty_frame),
            patch(
                "requests.sessions.Session.request",
                side_effect=RuntimeError("E2E 禁止访问真实网络"),
            ),
            patch(
                "yaoniu_fund.application.valuation_tracker.ValuationTracker.record_market_valuation",
                side_effect=AssertionError("隐藏的市场温度子页不应写估值历史"),
            ),
            patch(
                "yaoniu_fund.infrastructure.storage.backup.create_backup_bytes",
                side_effect=AssertionError("隐藏的备份子页不应生成 ZIP"),
            ),
        ]
        for external_patch in external_patches:
            external_patch.start()

        try:
            app = AppTest.from_file("app.py", default_timeout=45)
            app.session_state["main_nav"] = os.environ["YAONIU_TEST_PAGE"]
            app.session_state[os.environ["YAONIU_TEST_TARGET_KEY"]] = os.environ["YAONIU_TEST_TARGET"]
            app.run()
            if app.exception:
                raise AssertionError([str(item.value) for item in app.exception])

            active_key = os.environ["YAONIU_TEST_ACTIVE_KEY"]
            target_key = os.environ["YAONIU_TEST_TARGET_KEY"]
            target = os.environ["YAONIU_TEST_TARGET"]
            marker = os.environ["YAONIU_TEST_MARKER"]
            markdown = chr(10).join(str(item.value) for item in app.markdown)
            if app.session_state[active_key] != target:
                raise AssertionError(f"目标子页不一致: {app.session_state[active_key]} != {target}")
            if target_key in app.session_state:
                raise AssertionError("一次性目标子页状态未被消费")
            if marker not in markdown:
                raise AssertionError(f"目标子页标识缺失: {marker}")
            print("SUBPAGE_OK", os.environ["YAONIU_TEST_PAGE"], target, marker)
        finally:
            for external_patch in reversed(external_patches):
                external_patch.stop()
        """
    )
    environment = dict(os.environ)
    environment.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([str(project_root), str(project_root / "src")]),
        "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
        "YAONIU_DATA_DIR": str(tmp_path / page / target / "data"),
        "YAONIU_TEST_PAGE": page,
        "YAONIU_TEST_TARGET_KEY": target_key,
        "YAONIU_TEST_ACTIVE_KEY": active_key,
        "YAONIU_TEST_TARGET": target,
        "YAONIU_TEST_MARKER": marker,
    })

    # Act
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=project_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    # Assert
    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    assert f"SUBPAGE_OK {page} {target} {marker}" in completed.stdout


@pytest.mark.e2e
def test_ai_settings_only_renders_the_selected_provider_fields(tmp_path):
    """AI 设置只应展示当前提供商字段，避免一次堆出所有密钥输入框。"""
    # Arrange
    project_root = Path(__file__).resolve().parents[2]
    script = textwrap.dedent(
        """
        from pathlib import Path
        import os
        from unittest.mock import patch

        from yaoniu_fund.infrastructure.storage.json_store import save_json_file

        data_dir = Path(os.environ["YAONIU_DATA_DIR"])
        save_json_file(
            data_dir / "ai_config.json",
            {"provider": "openai", "remote_enabled": True, "openai_model": "gpt-test"},
        )
        save_json_file(data_dir / "ui_prefs.json", {"modules": {}})

        from streamlit.testing.v1 import AppTest

        with patch(
            "yaoniu_fund.infrastructure.storage.backup.create_backup_bytes",
            side_effect=AssertionError("AI 设置页不应生成备份"),
        ), patch(
            "requests.sessions.Session.request",
            side_effect=RuntimeError("E2E 禁止访问真实网络"),
        ):
            app = AppTest.from_file("app.py", default_timeout=45)
            app.session_state["main_nav"] = "设置"
            app.run()
            if app.exception:
                raise AssertionError([str(item.value) for item in app.exception])

            labels = [item.label for item in app.text_input]
            expected = {"OpenAI 模型", "OpenAI API Key"}
            forbidden = {"Base URL", "模型名", "DeepSeek 模型", "DeepSeek API Key", "MiMo 模型", "MiMo API Key"}
            if not expected.issubset(labels):
                raise AssertionError(f"OpenAI 字段缺失: {labels}")
            if forbidden.intersection(labels):
                raise AssertionError(f"出现非当前提供商字段: {labels}")
            print("AI_FIELDS_OK", labels)
        """
    )
    environment = dict(os.environ)
    environment.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([str(project_root), str(project_root / "src")]),
        "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
        "YAONIU_DATA_DIR": str(tmp_path / "ai-settings" / "data"),
    })

    # Act
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=project_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    # Assert
    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    assert "AI_FIELDS_OK" in completed.stdout
