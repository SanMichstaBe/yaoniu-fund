"""Streamlit 五页面无异常冒烟测试。"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PAGE_MARKERS = {
    "操作台": "AI 今日决策单",
    "我的组合": "持仓维护（数据录入）",
    "基金研究": "研究入口（个人）",
    "工具箱": "复盘与提醒",
    "设置": "本机设置",
}
PAGE_CASES = [
    (page, page, marker, "all")
    for page, marker in PAGE_MARKERS.items()
] + [
    ("设置", "设置", "本机设置", "daily"),
    ("基金研究", "基金研究", "研究入口（个人）", "daily"),
    ("工具箱", "工具箱", "复盘与提醒", "daily"),
]


@pytest.mark.e2e
@pytest.mark.parametrize("requested_page, expected_page, marker, preset_name", PAGE_CASES)
def test_streamlit_page_renders_without_exception(
    tmp_path,
    requested_page,
    expected_page,
    marker,
    preset_name,
):
    """空数据状态下，每个页面应在独立会话中完成无异常渲染。"""
    project_root = Path(__file__).resolve().parents[2]
    script = textwrap.dedent(
        """
        from pathlib import Path
        import os
        from unittest.mock import patch

        import pandas as pd

        from yaoniu_fund.infrastructure.storage.json_store import save_json_file
        from yaoniu_fund.ui.preferences import PRESET_ALL, PRESET_DAILY

        data_dir = Path(os.environ["YAONIU_DATA_DIR"])
        save_json_file(data_dir / "ai_config.json", {"provider": "local", "remote_enabled": False})
        presets = {"all": PRESET_ALL, "daily": PRESET_DAILY}
        save_json_file(
            data_dir / "ui_prefs.json",
            {"modules": presets[os.environ["YAONIU_TEST_PRESET"]]},
        )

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
        ]
        for external_patch in external_patches:
            external_patch.start()

        try:
            app = AppTest.from_file("app.py", default_timeout=45)
            app.session_state["main_nav"] = os.environ["YAONIU_TEST_REQUESTED_PAGE"]
            app.run()
            if app.exception:
                raise AssertionError([str(item.value) for item in app.exception])

            requested_page = os.environ["YAONIU_TEST_REQUESTED_PAGE"]
            expected_page = os.environ["YAONIU_TEST_EXPECTED_PAGE"]
            marker = os.environ["YAONIU_TEST_MARKER"]
            markdown = chr(10).join(str(item.value) for item in app.markdown)
            if app.session_state["main_nav"] != expected_page:
                raise AssertionError(
                    f"目标页面不一致: {app.session_state['main_nav']} != {expected_page}"
                )
            if marker not in markdown:
                raise AssertionError(f"目标页面标识缺失: {marker}")
            print("PAGE_OK", requested_page, expected_page, marker, len(app.exception))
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
        "YAONIU_DATA_DIR": str(tmp_path / requested_page / preset_name / "data"),
        "YAONIU_TEST_REQUESTED_PAGE": requested_page,
        "YAONIU_TEST_EXPECTED_PAGE": expected_page,
        "YAONIU_TEST_MARKER": marker,
        "YAONIU_TEST_PRESET": preset_name,
    })

    completed = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=project_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    assert f"PAGE_OK {requested_page} {expected_page} {marker} 0" in completed.stdout
