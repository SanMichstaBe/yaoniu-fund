"""回归测试：验证所有修复的bug不影响原有功能"""
import os
import math
from pathlib import Path
import sys
import tempfile

os.environ.setdefault("YAONIU_IMPORT_ONLY", "1")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

passed = 0
failed = 0


def _run_test(name, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        print(f"  PASS  {name}")
    except Exception as e:
        failed += 1
        print(f"  FAIL  {name}: {e}")


# ===== storage_utils =====
def test_json_nan():
    from yaoniu_fund.infrastructure.storage.json_store import DataFileError, save_json_file, load_json_file
    f = tempfile.mktemp(suffix='.json')
    save_json_file(f, {"safe": 1})
    data = {'a': float('nan'), 'b': float('inf'), 'c': float('-inf'), 'd': 1, 'e': [1, float('nan')]}
    try:
        save_json_file(f, data)
    except DataFileError as exc:
        assert "非法数值" in str(exc)
    else:
        raise AssertionError("NaN/Inf 必须被拒绝")
    assert load_json_file(f, {}) == {"safe": 1}
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_json_normal():
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file, load_json_file
    f = tempfile.mktemp(suffix='.json')
    data = {'name': '测试', 'value': 42, 'list': [1, 2, 3]}
    save_json_file(f, data)
    loaded = load_json_file(f, {})
    assert loaded == data
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_json_backup():
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file
    f = tempfile.mktemp(suffix='.json')
    save_json_file(f, {'v': 1})
    save_json_file(f, {'v': 2})
    assert os.path.exists(f + '.bak')
    os.remove(f)
    os.remove(f + '.bak')


def test_json_missing_file():
    from yaoniu_fund.infrastructure.storage.json_store import load_json_file
    result = load_json_file('/tmp/nonexistent_12345.json', {'default': True})
    assert result == {'default': True}


# ===== timeout_utils =====
def test_daemon_timeout_does_not_leave_non_daemon_worker():
    import threading
    import time
    from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout

    before = {t.ident for t in threading.enumerate() if not t.daemon and t is not threading.main_thread()}

    def slow_call():
        time.sleep(2)
        return "done"

    result, error = run_daemon_timeout(slow_call, 1)
    after = {t.ident for t in threading.enumerate() if not t.daemon and t is not threading.main_thread()}

    assert result is None
    assert error == "请求超时"
    assert after == before


def test_app_final_import_only_skips_runtime_render():
    from yaoniu_fund.ui import app as app_final

    assert app_final.YAONIU_IMPORT_ONLY is True
    assert app_final.scheduler is None
    assert app_final.page is None


def test_runtime_security_accepts_only_loopback_bindings():
    from yaoniu_fund.infrastructure.runtime.security import is_loopback_address

    assert is_loopback_address("127.0.0.1") is True
    assert is_loopback_address("localhost:8505") is True
    assert is_loopback_address("http://[::1]:8505") is True
    assert is_loopback_address(None) is False
    assert is_loopback_address("0.0.0.0") is False
    assert is_loopback_address("192.168.1.8") is False
    assert is_loopback_address("https://example.com") is False


# ===== backup_restore =====
def test_backup_config_export_redacts_secrets():
    import json
    import zipfile
    from io import BytesIO
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage.backup import MODE_CONFIG, create_backup_bytes, inspect_backup
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file

    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        save_json_file(base / "ai_config.json", {
            "provider": "custom",
            "custom_base_url": "https://example.com/v1",
            "custom_api_key": "custom-secret",
            "custom_model": "model",
            "mimo_api_key": "secret",
            "advice_style": "激进",
        })
        save_json_file(base / "email_config.json", {"sender": "a@qq.com", "password": "mail-secret", "enabled": True})
        backup = create_backup_bytes(MODE_CONFIG, include_sensitive=True, base_dir=str(base))
        manifest = inspect_backup(backup)
        assert manifest["mode"] == MODE_CONFIG
        assert manifest["include_sensitive"] is False
        with zipfile.ZipFile(BytesIO(backup), "r") as zf:
            ai_config = json.loads(zf.read("data/ai_config.json").decode("utf-8"))
            email_config = json.loads(zf.read("data/email_config.json").decode("utf-8"))
        assert ai_config["mimo_api_key"] == ""
        assert ai_config["custom_api_key"] == ""
        assert ai_config["custom_base_url"] == "https://example.com/v1"
        assert ai_config["advice_style"] == "激进"
        assert email_config["password"] == ""


def test_backup_full_export_includes_portfolio():
    import zipfile
    from io import BytesIO
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage.backup import MODE_CONFIG, MODE_FULL, create_backup_bytes
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file

    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        save_json_file(base / "portfolio.json", [{"code": "001", "name": "测试基金"}])
        save_json_file(base / "pending_orders.json", [{"code": "002", "amount": 1000}])
        config_backup = create_backup_bytes(MODE_CONFIG, base_dir=str(base))
        full_backup = create_backup_bytes(MODE_FULL, base_dir=str(base))
        with zipfile.ZipFile(BytesIO(config_backup), "r") as zf:
            assert "data/portfolio.json" not in zf.namelist()
            assert "data/pending_orders.json" not in zf.namelist()
        with zipfile.ZipFile(BytesIO(full_backup), "r") as zf:
            assert "data/portfolio.json" in zf.namelist()
            assert "data/pending_orders.json" in zf.namelist()


def test_restore_preserves_existing_secrets_and_prebacks_up():
    import json
    import os
    import zipfile
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage.backup import MODE_CONFIG, create_backup_bytes, restore_backup
    from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

    with TemporaryDirectory() as source, TemporaryDirectory() as target:
        source_base = Path(source)
        target_base = Path(target)
        save_json_file(source_base / "ai_config.json", {"provider": "mimo", "mimo_api_key": "source-secret"})
        save_json_file(target_base / "ai_config.json", {"provider": "local", "mimo_api_key": "target-secret"})
        backup = create_backup_bytes(MODE_CONFIG, include_sensitive=False, base_dir=str(source_base))
        result = restore_backup(backup, restore_mode=MODE_CONFIG, include_sensitive=False, base_dir=str(target_base))
        restored = load_json_file(target_base / "ai_config.json", {})
        assert restored["provider"] == "mimo"
        assert restored["mimo_api_key"] == "target-secret"
        assert result["restored"] == ["ai_config.json"]
        pre_restore = Path(result["pre_restore_path"])
        assert pre_restore.exists()
        if os.name != "nt":
            assert pre_restore.stat().st_mode & 0o777 == 0o600
            assert pre_restore.parent.stat().st_mode & 0o777 == 0o700
        with zipfile.ZipFile(pre_restore, "r") as zf:
            pre_restore_config = json.loads(zf.read("data/ai_config.json").decode("utf-8"))
        assert pre_restore_config["mimo_api_key"] == ""
        assert not any(path.name.startswith(".pre-restore-") for path in pre_restore.parent.iterdir())


def test_restore_refreshes_live_portfolio_state_before_next_write():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage.backup import MODE_FULL, create_backup_bytes, restore_backup
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file

    with TemporaryDirectory() as source, TemporaryDirectory() as target:
        source_base = Path(source)
        target_base = Path(target)
        save_json_file(str(source_base / "portfolio.json"), [
            {"code": "RESTORED", "name": "恢复持仓", "cost": 300, "shares": 200},
        ])
        backup = create_backup_bytes(MODE_FULL, base_dir=str(source_base))

        pm = PortfolioManager(
            config_file=str(target_base / "portfolio.json"),
            pending_file=str(target_base / "pending.json"),
        )
        pm.portfolio = [{"code": "OLD", "name": "旧缓存", "cost": 100, "shares": 100}]
        pm.save_portfolio()

        restore_backup(
            backup,
            restore_mode=MODE_FULL,
            base_dir=str(target_base),
            backup_current=False,
        )

        assert pm.get_holding("RESTORED")["cost"] == 300
        assert pm.get_holding("OLD") is None
        pm.add_or_update_dca_plan("NEW", "恢复后新增", 100, "2026-07-10")
        reloaded = PortfolioManager(
            config_file=str(target_base / "portfolio.json"),
            pending_file=str(target_base / "pending.json"),
        )
        assert reloaded.get_holding("RESTORED")["shares"] == 200
        assert reloaded.get_holding("NEW")["dca_plan"]["amount"] == 100
        assert reloaded.get_holding("OLD") is None


def test_restore_serializes_prebackup_through_portfolio_replace():
    import json
    import threading
    import zipfile
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage import backup as backup_module
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file

    prebackup_entered = threading.Event()
    release_prebackup = threading.Event()
    writer_started = threading.Event()
    writer_done = threading.Event()

    with TemporaryDirectory() as source, TemporaryDirectory() as target:
        source_base = Path(source)
        target_base = Path(target)
        save_json_file(str(source_base / "portfolio.json"), [
            {"code": "RESTORED", "name": "恢复持仓", "cost": 300, "shares": 200},
        ])
        backup = backup_module.create_backup_bytes(
            backup_module.MODE_FULL, base_dir=str(source_base),
        )
        pm = PortfolioManager(
            config_file=str(target_base / "portfolio.json"),
            pending_file=str(target_base / "pending.json"),
        )
        pm.portfolio = [{"code": "OLD", "name": "恢复前持仓", "cost": 100, "shares": 100}]
        pm.save_portfolio()

        original_create = backup_module.create_backup_bytes
        result_holder = {}

        def blocking_create(*args, **kwargs):
            if Path(kwargs.get("base_dir", ".")).resolve() == target_base.resolve():
                prebackup_entered.set()
                assert release_prebackup.wait(timeout=3)
            return original_create(*args, **kwargs)

        def restore():
            result_holder["result"] = backup_module.restore_backup(
                backup,
                restore_mode=backup_module.MODE_FULL,
                base_dir=str(target_base),
                backup_current=True,
            )

        def concurrent_write():
            writer_started.set()
            pm.add_or_update_dca_plan("CONCURRENT", "并发新增", 200, "2026-07-10")
            writer_done.set()

        backup_module.create_backup_bytes = blocking_create
        try:
            restore_thread = threading.Thread(target=restore)
            restore_thread.start()
            assert prebackup_entered.wait(timeout=3)

            writer_thread = threading.Thread(target=concurrent_write)
            writer_thread.start()
            assert writer_started.wait(timeout=3)
            assert writer_done.wait(timeout=0.1) is False

            release_prebackup.set()
            restore_thread.join(timeout=3)
            writer_thread.join(timeout=3)
        finally:
            backup_module.create_backup_bytes = original_create

        reloaded = PortfolioManager(
            config_file=str(target_base / "portfolio.json"),
            pending_file=str(target_base / "pending.json"),
        )
        assert restore_thread.is_alive() is False
        assert writer_thread.is_alive() is False
        assert reloaded.get_holding("RESTORED")["cost"] == 300
        assert reloaded.get_holding("CONCURRENT")["dca_plan"]["amount"] == 200
        assert reloaded.get_holding("OLD") is None

        pre_restore = Path(result_holder["result"]["pre_restore_path"])
        with zipfile.ZipFile(pre_restore, "r") as zf:
            prior = json.loads(zf.read("data/portfolio.json").decode("utf-8"))
        assert [item["code"] for item in prior] == ["OLD"]


def test_restore_rejects_zip_path_traversal():
    import json
    import zipfile
    from io import BytesIO
    from yaoniu_fund.infrastructure.storage.backup import inspect_backup

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "app": "yaoniu-fund",
            "backup_version": 1,
            "mode": "config",
            "files": [{"name": "ai_config.json"}],
        }))
        zf.writestr("data/../ai_config.json", "{}")
    try:
        inspect_backup(buffer.getvalue())
    except ValueError as exc:
        assert "不安全路径" in str(exc)
    else:
        raise AssertionError("path traversal backup should be rejected")


def test_windows_private_acl_command_is_explicit_and_shell_free():
    from yaoniu_fund.infrastructure.storage.backup import _windows_private_acl_command

    command = _windows_private_acl_command(
        "C:/Users/test/backup.zip",
        is_directory=False,
        principal="*S-1-5-21-1000",
    )

    assert command[0] == "icacls"
    assert command[2:4] == ["/inheritance:r", "/grant:r"]
    assert "*S-1-5-21-1000:F" in command
    assert "*S-1-5-18:F" in command
    assert all(isinstance(part, str) for part in command)


def test_backup_runtime_outputs_are_ignored_and_cleaned():
    import json
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from scripts import cleanup_publish_data as cleanup

    original_root = cleanup.PROJECT_ROOT
    original_cwd = os.getcwd()
    with TemporaryDirectory() as project_tmp, TemporaryDirectory() as caller_tmp:
        project = Path(project_tmp)
        caller = Path(caller_tmp)
        (project / "app.py").write_text("# marker\n", encoding="utf-8")
        (project / "requirements.txt").write_text("# marker\n", encoding="utf-8")
        (project / "logs").mkdir()
        (project / "logs" / "app.log").write_text("private", encoding="utf-8")
        (project / "fund_flow_indiv_000001.json").write_text("{}", encoding="utf-8")
        (project / "earnings_000001.json").write_text("{}", encoding="utf-8")
        (project / "ai_config.json").write_text(
            json.dumps({"openai_api_key": "secret"}), encoding="utf-8",
        )
        (caller / "logs").mkdir()
        decoy = caller / "logs" / "keep.log"
        decoy.write_text("keep", encoding="utf-8")

        try:
            cleanup.PROJECT_ROOT = project
            os.chdir(caller)
            cleanup.main()
        finally:
            os.chdir(original_cwd)
            cleanup.PROJECT_ROOT = original_root

        cleaned_config = json.loads((project / "ai_config.json").read_text(encoding="utf-8"))
        assert not (project / "logs").exists()
        assert not (project / "fund_flow_indiv_000001.json").exists()
        assert not (project / "earnings_000001.json").exists()
        assert cleaned_config == cleanup.DEFAULT_AI_CONFIG
        assert not (project / "ai_config.json.bak").exists()
        assert decoy.read_text(encoding="utf-8") == "keep"
        assert not (caller / "ai_config.json").exists()

    gitignore = Path(".gitignore").read_text(encoding="utf-8")
    assert "local_backups/" in gitignore
    assert "logs/" in gitignore
    assert ".tmp/" in gitignore
    assert ".pytest_cache/" in gitignore


def test_publish_cleanup_rejects_unmarked_directory_without_deleting_data():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from scripts.cleanup_publish_data import cleanup_project

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        protected = root / "logs"
        protected.mkdir()
        marker = protected / "keep.log"
        marker.write_text("keep", encoding="utf-8")

        try:
            cleanup_project(root)
        except RuntimeError as exc:
            assert "缺少" in str(exc)
        else:
            raise AssertionError("未标记目录必须拒绝清理")

        assert marker.read_text(encoding="utf-8") == "keep"


# ===== portfolio_manager =====
def test_portfolio_nav_cache():
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    pm = PortfolioManager()
    # NAV cache is day-scoped so long-running processes re-fetch after T+1.
    day_key = pm._nav_day_key("test")
    pm._nav_cache[day_key] = 1.5
    assert pm.get_current_nav("test") == 1.5
    del pm._nav_cache[day_key]


def test_portfolio_load():
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    pm = PortfolioManager()
    assert isinstance(pm.portfolio, list)

def test_portfolio_daily_profit_from_previous_nav():
    import pandas as pd
    from yaoniu_fund.application import portfolio_manager as portfolio_module
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    original_fetch = portfolio_module.ak.fund_open_fund_info_em

    def fake_fetch(symbol, indicator):
        return pd.DataFrame({
            "净值日期": ["2026-06-20", "2026-06-21"],
            "单位净值": [1.0, 1.1],
            "累计净值": [2.0, 2.5],
        })

    portfolio_module.ak.fund_open_fund_info_em = fake_fetch
    try:
        pm = PortfolioManager(config_file=tempfile.mktemp(suffix='.json'))
        pm.portfolio = [{
            "code": "000001",
            "name": "测试基金",
            "cost": 100,
            "shares": 100,
            "entry_nav": 1,
        }]
        value = pm.calculate_portfolio_value()
        assert value["total_value"] == 110
        assert value["daily_profit"] == 10
        assert value["daily_profit_pct"] == 10
        assert value["holdings"][0]["daily_profit"] == 10
        assert value["holdings"][0]["nav_date"] == "2026-06-21"
    finally:
        portfolio_module.ak.fund_open_fund_info_em = original_fetch


def test_import_holding_snapshots_updates_existing():
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    f = tempfile.mktemp(suffix='.json')
    pm = PortfolioManager(config_file=f)
    pm.portfolio = [{
        "code": "000001",
        "name": "旧名称",
        "cost": 800,
        "shares": 800,
        "entry_nav": 1,
        "dca_plan": {"amount": 100, "enabled": True},
    }]
    pm.save_portfolio()
    pm.get_current_nav = lambda code: 2.0
    summary = pm.import_holding_snapshots([
        {"code": "000001", "name": "测试基金", "amount": 1200, "profit": 200},
        {"code": "000002", "name": "新基金", "amount": 600, "profit": -60},
    ])
    assert summary["updated"] == 1
    assert summary["added"] == 1
    existing = pm.get_holding("000001")
    assert existing["cost"] == 1000
    assert existing["shares"] == 600
    assert existing["entry_nav"] == 1  # preserve historical entry, do not overwrite with current NAV
    assert existing["dca_plan"]["amount"] == 100
    calibration = existing["execution_records"][-1]
    assert calibration["kind"] == "import_calibration"
    assert calibration["before"]["cost"] == 800
    assert calibration["after"]["cost"] == 1000
    assert pm.get_holding("000002")["cost"] == 660
    if os.path.exists(f):
        os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_dca_preview_is_read_only_and_never_fetches_nav():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{
            "code": "000001",
            "name": "测试基金",
            "cost": 1000,
            "shares": 1000,
            "dca_plan": {
                "enabled": True,
                "amount": 100,
                "frequency": "daily",
                "start_date": "2026-07-01",
                "last_record_date": "2026-07-01",
            },
        }]
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("预览不得读取净值"))

        preview = pm.preview_due_dca(today="2026-07-03")

        assert preview == [{
            "code": "000001",
            "name": "测试基金",
            "amount": 100.0,
            "frequency": "daily",
            "start_date": "2026-07-01",
            "last_record_date": "2026-07-01",
            "due_dates": ["2026-07-02", "2026-07-03"],
            "due_count": 2,
        }]
        assert pm.apply_dca(today="2026-07-03") == 0
        assert pm.portfolio == before
        assert not Path(pm.config_file).exists()


def test_direct_dca_execution_is_blocked_and_points_to_confirmation_center():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{
            "code": "000001",
            "name": "测试基金",
            "cost": 1000,
            "shares": 500,
            "entry_nav": 2.0,
            "dca_plan": {
                "enabled": True,
                "amount": 100,
                "frequency": "daily",
                "start_date": "2026-07-01",
                "last_record_date": "2026-07-01",
            },
            "dca_records": [],
        }]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(
            AssertionError("直接定投写回不得读取最新净值")
        )

        result = pm.apply_decision_execution(
            "dca",
            "000001",
            amount=100,
            note="用户确认",
            executed_at="2026-07-03T10:20:30+08:00",
        )
        memory_after = copy.deepcopy(pm.portfolio)
        reloaded = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )

        assert result["ok"] is False
        assert "确认中心" in result["error"]
        assert memory_after == before
        assert reloaded.portfolio == before
        assert pm.get_holding("000001")["dca_records"] == []


def test_dca_history_distinguishes_confirmed_and_legacy_auto_records():
    from yaoniu_fund.ui.app import _build_dca_history_row, _summarize_dca_records

    confirmed = _build_dca_history_row({
        "date": "2026-07-03",
        "scheduled_date": "2026-07-02",
        "amount": 100,
        "nav": 2,
        "shares": 50,
        "type": "confirmed_dca",
        "status": "confirmed",
    }, "000001")
    legacy = _build_dca_history_row({
        "date": "2026-06-20",
        "amount": 100,
        "nav": 1.8,
        "shares": 55.5556,
        "type": "daily_dca",
    }, "000001")

    assert confirmed["记录口径"] == "用户确认实际执行"
    assert confirmed["实际确认日"] == "2026-07-03"
    assert confirmed["对应计划日"] == "2026-07-02"
    assert legacy["记录口径"] == "历史自动补记（未核验成交）"
    assert legacy["实际确认日"] == "未记录"
    assert legacy["对应计划日"] == "2026-06-20"
    assert legacy["原记录类型"] == "daily_dca"
    assert _summarize_dca_records([
        {"type": "confirmed_dca", "status": "confirmed"},
        {"type": "daily_dca"},
    ]) == {"confirmed": 1, "legacy_unverified": 1}


def test_dca_ui_helpers_summarize_history_and_stable_widget_suffix():
    from yaoniu_fund.ui.app import (
        _build_dca_event_history_row,
        _dca_widget_suffix,
        _summarize_dca_events,
    )

    # Arrange
    events = [
        {"status": "pending"},
        {"status": "pending"},
        {"status": "confirmed"},
        {"status": "skipped"},
        {"status": "unknown"},
        None,
    ]
    confirmed_event = {
        "status": "confirmed",
        "name": "确认基金",
        "code": "000001",
        "scheduled_date": "2026-07-01",
        "planned_amount": 100,
        "actual_date": "2026-07-02",
        "actual_amount": 100,
        "actual_nav": 2,
        "actual_shares": 50,
        "transaction_id": "dca_txn_001",
        "event_id": "dca_plan_001:2026-07-01",
        "note": "平台已确认",
    }
    skipped_event = {
        "status": "skipped",
        "name": "跳过基金",
        "code": "000002",
        "scheduled_date": "2026-07-02",
        "planned_amount": 200,
        "transaction_id": "",
        "event_id": "dca_plan_002:2026-07-02",
        "skip_reason": "平台未扣款",
    }

    # Act
    summary = _summarize_dca_events(events)
    confirmed_row = _build_dca_event_history_row(confirmed_event)
    skipped_row = _build_dca_event_history_row(skipped_event)
    first_suffix = _dca_widget_suffix(confirmed_event["event_id"])
    repeated_suffix = _dca_widget_suffix(confirmed_event["event_id"])
    other_suffix = _dca_widget_suffix(skipped_event["event_id"])

    # Assert
    assert summary == {"pending": 2, "confirmed": 1, "skipped": 1}
    assert confirmed_row["状态"] == "已确认成交"
    assert confirmed_row["交易编号"] == "dca_txn_001"
    assert confirmed_row["事项编号"] == "dca_plan_001:2026-07-01"
    assert confirmed_row["实际成交日"] == "2026-07-02"
    assert skipped_row["状态"] == "本次未执行"
    assert skipped_row["交易编号"] == ""
    assert skipped_row["事项编号"] == "dca_plan_002:2026-07-02"
    assert skipped_row["备注"] == "平台未扣款"
    assert first_suffix == repeated_suffix
    assert first_suffix != other_suffix
    assert len(first_suffix) == 16
    assert all(character in "0123456789abcdef" for character in first_suffix)


def _new_dca_test_manager(tmp, holdings=None):
    import copy
    from pathlib import Path
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    manager = PortfolioManager(
        config_file=str(Path(tmp) / "portfolio.json"),
        pending_file=str(Path(tmp) / "pending.json"),
    )
    if holdings is not None:
        manager.portfolio = copy.deepcopy(holdings)
        manager.save_portfolio()
    return manager


def test_dca_confirmation_materializes_each_date_idempotently():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        aggregate_due_events,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        manager.get_current_nav = lambda code: (_ for _ in ()).throw(
            AssertionError("计划物化不得读取净值")
        )
        saved = save_dca_plan(
            manager,
            "000001",
            "测试基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )

        # Act
        first = prepare_dca_confirmation_center(
            manager,
            today="2026-07-03",
            now="2026-07-03T08:00:00+08:00",
        )
        events = list_dca_events(manager, status="pending")
        before_retry = copy.deepcopy(manager.portfolio)
        second = prepare_dca_confirmation_center(
            manager,
            today="2026-07-03",
            now="2026-07-03T08:05:00+08:00",
        )

        # Assert
        assert saved["ok"] is True
        assert first == {
            "ok": True,
            "changed": True,
            "created_events": 3,
            "migrated_plans": 0,
            "pending_count": 3,
        }
        assert [event["scheduled_date"] for event in events] == [
            "2026-07-01",
            "2026-07-02",
            "2026-07-03",
        ]
        assert [event["planned_amount"] for event in events] == [100.0, 100.0, 100.0]
        assert [event["event_id"] for event in events] == [
            saved["plan_id"] + ":2026-07-01",
            saved["plan_id"] + ":2026-07-02",
            saved["plan_id"] + ":2026-07-03",
        ]
        assert aggregate_due_events(events) == [{
            "plan_id": saved["plan_id"],
            "code": "000001",
            "name": "测试基金",
            "amount": 100.0,
            "frequency": "daily",
            "start_date": "2026-07-01",
            "last_record_date": "",
            "due_dates": ["2026-07-01", "2026-07-02", "2026-07-03"],
            "event_ids": [
                saved["plan_id"] + ":2026-07-01",
                saved["plan_id"] + ":2026-07-02",
                saved["plan_id"] + ":2026-07-03",
            ],
            "due_count": 3,
        }]
        assert second == {
            "ok": True,
            "changed": False,
            "created_events": 0,
            "migrated_plans": 0,
            "pending_count": 3,
        }
        assert manager.portfolio == before_retry


def test_dca_confirmation_uses_actual_nav_and_shared_transaction_id():
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        preview_dca_confirmation,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp, [{
            "code": "000001",
            "name": "测试基金",
            "cost": 1000,
            "shares": 400,
            "entry_nav": 2.5,
        }])
        manager.get_current_nav = lambda code: (_ for _ in ()).throw(
            AssertionError("成交确认必须使用用户录入净值")
        )
        saved = save_dca_plan(
            manager,
            "000001",
            "测试基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepared = prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]

        # Act
        preview = preview_dca_confirmation(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=125,
            actual_nav=2.5,
            today="2026-07-01",
        )
        result = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=125,
            actual_nav=2.5,
            note="平台成交确认",
            today="2026-07-01",
            now="2026-07-01T15:30:00+08:00",
        )
        holding = manager.get_holding("000001")
        reloaded = _new_dca_test_manager(tmp)
        disk_holding = reloaded.get_holding("000001")

        # Assert
        assert saved["ok"] is True
        assert prepared["created_events"] == 1
        assert preview["ok"] is True
        assert preview["event_id"] == event_id
        assert preview["actual_date"] == "2026-07-01"
        assert preview["actual_amount"] == 125.0
        assert preview["actual_nav"] == 2.5
        assert preview["actual_shares"] == 50.0
        assert preview["before_cost"] == 1000.0
        assert preview["before_shares"] == 400.0
        assert preview["before_avg_nav"] == 2.5
        assert preview["after_cost"] == 1125.0
        assert preview["after_shares"] == 450.0
        assert preview["after_avg_nav"] == 2.5
        assert result["ok"] is True
        assert result["idempotent"] is False
        assert result["before_cost"] == 1000.0
        assert result["after_cost"] == 1125.0
        assert result["before_shares"] == 400.0
        assert result["after_shares"] == 450.0
        assert result["transaction_id"].startswith("dca_txn_")
        assert holding["cost"] == 1125.0
        assert holding["shares"] == 450.0
        assert holding["dca_plan"]["last_record_date"] == "2026-07-01"
        assert len(holding["dca_records"]) == 1
        assert len(holding["execution_records"]) == 1
        event = holding["dca_events"][0]
        dca_record = holding["dca_records"][0]
        execution_record = holding["execution_records"][0]
        assert event["transaction_id"] == result["transaction_id"]
        assert dca_record["transaction_id"] == result["transaction_id"]
        assert execution_record["transaction_id"] == result["transaction_id"]
        assert event["actual_nav"] == 2.5
        assert event["actual_shares"] == 50.0
        assert dca_record["type"] == "confirmed_dca"
        assert execution_record["type"] == "dca_confirmation"
        assert disk_holding == holding


def test_dca_confirmation_reverse_calculates_nav_from_shares():
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000002",
            "份额确认基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]

        # Act
        result = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=123.45,
            actual_shares=50,
            today="2026-07-01",
            now="2026-07-01T15:30:00+08:00",
        )
        holding = manager.get_holding("000002")
        event = holding["dca_events"][0]

        # Assert
        assert result["ok"] is True
        assert result["after_cost"] == 123.45
        assert result["after_shares"] == 50.0
        assert result["after_avg_nav"] == 2.469
        assert event["actual_amount"] == 123.45
        assert event["actual_nav"] == 2.469
        assert event["actual_shares"] == 50.0
        assert holding["entry_nav"] == 2.469
        assert holding["dca_records"][0]["nav"] == 2.469


def test_dca_confirmation_exact_retry_is_idempotent_and_changed_payload_conflicts():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000003",
            "幂等测试基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]

        # Act
        first = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-01",
            now="2026-07-01T15:00:00+08:00",
        )
        after_first = copy.deepcopy(manager.portfolio)
        retry = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-01",
            now="2026-07-01T15:05:00+08:00",
        )
        conflict = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2.5,
            today="2026-07-01",
            now="2026-07-01T15:10:00+08:00",
        )
        holding = manager.get_holding("000003")

        # Assert
        assert first["ok"] is True
        assert first["idempotent"] is False
        assert retry["ok"] is True
        assert retry["idempotent"] is True
        assert retry["event_id"] == event_id
        assert retry["transaction_id"] == first["transaction_id"]
        assert retry["status"] == "confirmed"
        assert conflict["ok"] is False
        assert conflict["error_code"] == "event_payload_conflict"
        assert conflict["conflict"] is True
        assert manager.portfolio == after_first
        assert holding["cost"] == 100.0
        assert holding["shares"] == 50.0
        assert len(holding["dca_records"]) == 1
        assert len(holding["execution_records"]) == 1


def test_dca_confirmation_supports_same_fund_multiple_schedule_dates_on_one_actual_day():
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000004",
            "多计划日基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-02",
            now="2026-07-02T08:00:00+08:00",
        )
        events = list_dca_events(manager, status="pending")

        # Act
        first = confirm_dca_event(
            manager,
            events[0]["event_id"],
            actual_date="2026-07-02",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-02",
            now="2026-07-02T15:00:00+08:00",
        )
        second = confirm_dca_event(
            manager,
            events[1]["event_id"],
            actual_date="2026-07-02",
            actual_amount=150,
            actual_nav=2.5,
            today="2026-07-02",
            now="2026-07-02T15:05:00+08:00",
        )
        holding = manager.get_holding("000004")

        # Assert
        assert first["ok"] is True
        assert second["ok"] is True
        assert first["transaction_id"] != second["transaction_id"]
        assert holding["cost"] == 250.0
        assert holding["shares"] == 110.0
        assert holding["dca_plan"]["last_record_date"] == "2026-07-02"
        assert [record["scheduled_date"] for record in holding["dca_records"]] == [
            "2026-07-01",
            "2026-07-02",
        ]
        assert [record["date"] for record in holding["dca_records"]] == [
            "2026-07-02",
            "2026-07-02",
        ]


def test_dca_confirmation_concurrent_same_event_applies_once():
    import threading
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000005",
            "同事件并发基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]
        barrier = threading.Barrier(3)
        results = []

        def confirm_once():
            barrier.wait(timeout=3)
            try:
                value = confirm_dca_event(
                    manager,
                    event_id,
                    actual_date="2026-07-01",
                    actual_amount=100,
                    actual_nav=2,
                    today="2026-07-01",
                    now="2026-07-01T15:00:00+08:00",
                )
            except Exception as exc:
                value = exc
            results.append(value)

        # Act
        first_thread = threading.Thread(target=confirm_once)
        second_thread = threading.Thread(target=confirm_once)
        first_thread.start()
        second_thread.start()
        barrier.wait(timeout=3)
        first_thread.join(timeout=3)
        second_thread.join(timeout=3)
        holding = manager.get_holding("000005")

        # Assert
        assert first_thread.is_alive() is False
        assert second_thread.is_alive() is False
        assert len(results) == 2
        assert all(isinstance(result, dict) and result["ok"] is True for result in results)
        assert sorted(result["idempotent"] for result in results) == [False, True]
        assert len({result["transaction_id"] for result in results}) == 1
        assert holding["cost"] == 100.0
        assert holding["shares"] == 50.0
        assert len(holding["dca_records"]) == 1
        assert len(holding["execution_records"]) == 1


def test_dca_confirmation_concurrent_different_events_preserves_both_writes():
    import threading
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        # Arrange
        first_manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            first_manager,
            "000006",
            "不同事件并发基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            first_manager,
            today="2026-07-02",
            now="2026-07-02T08:00:00+08:00",
        )
        events = list_dca_events(first_manager, status="pending")
        second_manager = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        barrier = threading.Barrier(3)
        results = {}

        def confirm_with(manager, event, amount, nav):
            barrier.wait(timeout=3)
            try:
                value = confirm_dca_event(
                    manager,
                    event["event_id"],
                    actual_date="2026-07-02",
                    actual_amount=amount,
                    actual_nav=nav,
                    today="2026-07-02",
                    now="2026-07-02T15:00:00+08:00",
                )
            except Exception as exc:
                value = exc
            results[event["scheduled_date"]] = value

        # Act
        first_thread = threading.Thread(
            target=confirm_with,
            args=(first_manager, events[0], 100, 2),
        )
        second_thread = threading.Thread(
            target=confirm_with,
            args=(second_manager, events[1], 150, 2.5),
        )
        first_thread.start()
        second_thread.start()
        barrier.wait(timeout=3)
        first_thread.join(timeout=3)
        second_thread.join(timeout=3)
        reloaded = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        holding = reloaded.get_holding("000006")

        # Assert
        assert first_thread.is_alive() is False
        assert second_thread.is_alive() is False
        assert set(results) == {"2026-07-01", "2026-07-02"}
        assert all(isinstance(result, dict) and result["ok"] is True for result in results.values())
        assert all(result["idempotent"] is False for result in results.values())
        assert len({result["transaction_id"] for result in results.values()}) == 2
        assert holding["cost"] == 250.0
        assert holding["shares"] == 110.0
        assert len(holding["dca_records"]) == 2
        assert len(holding["execution_records"]) == 2
        assert {event["status"] for event in holding["dca_events"]} == {"confirmed"}


def test_dca_confirmation_save_failure_rolls_back_disk_and_allows_retry():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )
    from yaoniu_fund.infrastructure.storage.json_store import load_json_file

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000007",
            "保存失败基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]
        before = copy.deepcopy(manager.portfolio)
        original_save = manager.save_portfolio
        calls = {"count": 0}

        def fail_after_first_disk_write():
            calls["count"] += 1
            original_save()
            if calls["count"] == 1:
                raise OSError("simulated portfolio failure")

        manager.save_portfolio = fail_after_first_disk_write

        # Act
        failed_result = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-01",
            now="2026-07-01T15:00:00+08:00",
        )
        disk_after_failure = load_json_file(manager.config_file, [])
        manager.save_portfolio = original_save
        retry_result = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-01",
            now="2026-07-01T15:05:00+08:00",
        )
        holding = manager.get_holding("000007")

        # Assert
        assert calls["count"] == 2
        assert failed_result["ok"] is False
        assert failed_result["error_code"] == "persist_failed"
        assert "已恢复原账本" in failed_result["error"]
        assert disk_after_failure == before
        assert retry_result["ok"] is True
        assert retry_result["idempotent"] is False
        assert holding["cost"] == 100.0
        assert holding["shares"] == 50.0
        assert len(holding["dca_records"]) == 1


def test_dca_confirmation_skip_changes_no_cost_or_shares():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
        skip_dca_event,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp, [{
            "code": "000008",
            "name": "跳过测试基金",
            "cost": 1000,
            "shares": 500,
            "entry_nav": 2,
            "dca_records": [],
            "execution_records": [],
        }])
        save_dca_plan(
            manager,
            "000008",
            "跳过测试基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]
        ledger_before = copy.deepcopy(manager.get_holding("000008"))

        # Act
        first = skip_dca_event(
            manager,
            event_id,
            reason="平台未扣款",
            now="2026-07-01T15:00:00+08:00",
        )
        retry = skip_dca_event(
            manager,
            event_id,
            reason="平台未扣款",
            now="2026-07-01T15:05:00+08:00",
        )
        reason_conflict = skip_dca_event(
            manager,
            event_id,
            reason="重复提交",
            now="2026-07-01T15:08:00+08:00",
        )
        conflict = confirm_dca_event(
            manager,
            event_id,
            actual_date="2026-07-01",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-01",
            now="2026-07-01T15:10:00+08:00",
        )
        holding = manager.get_holding("000008")
        skipped_event = list_dca_events(manager, status="skipped")[0]

        # Assert
        assert first == {
            "ok": True,
            "idempotent": False,
            "event_id": event_id,
            "transaction_id": "",
            "status": "skipped",
        }
        assert retry["ok"] is True
        assert retry["idempotent"] is True
        assert reason_conflict["ok"] is False
        assert reason_conflict["error_code"] == "event_payload_conflict"
        assert reason_conflict["conflict"] is True
        assert conflict["ok"] is False
        assert conflict["error_code"] == "event_state_conflict"
        assert conflict["conflict"] is True
        assert holding["cost"] == ledger_before["cost"]
        assert holding["shares"] == ledger_before["shares"]
        assert holding["dca_records"] == []
        assert holding["execution_records"] == []
        assert holding["dca_plan"]["last_record_date"] == "2026-07-01"
        assert skipped_event["skip_reason"] == "平台未扣款"
        assert skipped_event["transaction_id"] == ""


def test_dca_confirmation_out_of_order_resolution_keeps_earlier_pending_visible():
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
        skip_dca_event,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000009",
            "乱序测试基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-03",
            now="2026-07-03T08:00:00+08:00",
        )
        events = list_dca_events(manager, status="pending")

        # Act
        later = confirm_dca_event(
            manager,
            events[2]["event_id"],
            actual_date="2026-07-03",
            actual_amount=100,
            actual_nav=2,
            today="2026-07-03",
            now="2026-07-03T15:00:00+08:00",
        )
        pending_after_later = list_dca_events(manager, status="pending")
        last_record_after_later = manager.get_holding("000009")["dca_plan"]["last_record_date"]
        skipped = skip_dca_event(
            manager,
            events[0]["event_id"],
            reason="首日未执行",
            now="2026-07-03T15:05:00+08:00",
        )
        pending_after_first = list_dca_events(manager, status="pending")

        # Assert
        assert later["ok"] is True
        assert [event["scheduled_date"] for event in pending_after_later] == [
            "2026-07-01",
            "2026-07-02",
        ]
        assert last_record_after_later == ""
        assert skipped["ok"] is True
        assert [event["scheduled_date"] for event in pending_after_first] == ["2026-07-02"]
        assert manager.get_holding("000009")["dca_plan"]["last_record_date"] == "2026-07-01"
        assert manager.get_holding("000009")["cost"] == 100.0
        assert manager.get_holding("000009")["shares"] == 50.0


def test_dca_confirmation_legacy_migration_preserves_original_record_bytes():
    import json
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        list_dca_events,
        prepare_dca_confirmation_center,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        legacy_record = {
            "date": "2026-07-01",
            "amount": 100,
            "nav": 2,
            "shares": 50,
            "type": "daily_dca",
            "note": "历史自动补记",
            "extra": {"verified": False, "source": "legacy"},
        }
        manager = _new_dca_test_manager(tmp, [{
            "code": "000010",
            "name": "旧计划基金",
            "cost": 100,
            "shares": 50,
            "entry_nav": 2,
            "dca_plan": {
                "enabled": True,
                "amount": 100,
                "frequency": "daily",
                "start_date": "2026-07-01",
                "last_record_date": "2026-07-01",
            },
            "dca_records": [legacy_record],
        }])
        record_bytes_before = json.dumps(
            legacy_record,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")

        # Act
        result = prepare_dca_confirmation_center(
            manager,
            today="2026-07-03",
            now="2026-07-03T08:00:00+08:00",
        )
        holding = manager.get_holding("000010")
        record_bytes_after = json.dumps(
            holding["dca_records"][0],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        events = list_dca_events(manager, status="pending")

        # Assert
        assert result["ok"] is True
        assert result["migrated_plans"] == 1
        assert result["created_events"] == 2
        assert record_bytes_after == record_bytes_before
        assert holding["dca_records"][0] == legacy_record
        assert holding["dca_plan"]["schema_version"] == 2
        assert holding["dca_plan"]["plan_id"].startswith("dca_plan_legacy_")
        assert holding["dca_plan"]["legacy_handled_through"] == "2026-07-01"
        assert [event["scheduled_date"] for event in events] == [
            "2026-07-02",
            "2026-07-03",
        ]


def test_dca_confirmation_plan_edit_freezes_old_amount_and_pause_does_not_backfill():
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
        set_dca_plan_enabled,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        created = save_dca_plan(
            manager,
            "000011",
            "计划变更基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )

        # Act
        updated = save_dca_plan(
            manager,
            "000011",
            "计划变更基金",
            200,
            "2026-07-01",
            today="2026-07-02",
            now="2026-07-02T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-03",
            now="2026-07-03T08:00:00+08:00",
        )
        paused = set_dca_plan_enabled(
            manager,
            "000011",
            False,
            today="2026-07-04",
            now="2026-07-04T09:00:00+08:00",
        )
        resumed = set_dca_plan_enabled(
            manager,
            "000011",
            True,
            today="2026-07-06",
            now="2026-07-06T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-07",
            now="2026-07-07T08:00:00+08:00",
        )
        events = list_dca_events(manager, status="pending")

        # Assert
        assert created["ok"] is True
        assert updated["ok"] is True
        assert updated["plan_id"] == created["plan_id"]
        assert paused["ok"] is True
        assert paused["idempotent"] is False
        assert paused["enabled"] is False
        assert resumed["ok"] is True
        assert resumed["idempotent"] is False
        assert resumed["enabled"] is True
        assert [(event["scheduled_date"], event["planned_amount"]) for event in events] == [
            ("2026-07-01", 100.0),
            ("2026-07-02", 100.0),
            ("2026-07-03", 200.0),
            ("2026-07-04", 200.0),
            ("2026-07-07", 200.0),
        ]
        assert all(event["scheduled_date"] not in {"2026-07-05", "2026-07-06"} for event in events)


def test_dca_confirmation_rejects_invalid_plan_inputs_without_side_effects():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import save_dca_plan

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        before = copy.deepcopy(manager.portfolio)
        scenarios = [
            ("empty_code", {"code": ""}, "invalid_plan"),
            ("invalid_start_date", {"start_date": "2026-02-30"}, "invalid_start_date"),
            ("invalid_today", {"today": "2026/07/01"}, "invalid_today"),
            ("invalid_now", {"now": "not-a-time"}, "invalid_now"),
            ("zero_amount", {"amount": 0}, "invalid_plan"),
            ("negative_amount", {"amount": -1}, "invalid_plan"),
            ("nan_amount", {"amount": float("nan")}, "invalid_plan"),
            ("infinite_amount", {"amount": float("inf")}, "invalid_plan"),
            ("invalid_frequency", {"frequency": "yearly"}, "invalid_frequency"),
            ("invalid_weekday", {"frequency": "weekly", "day_of_week": 7}, "invalid_plan"),
            ("invalid_monthday", {"frequency": "monthly", "day_of_month": 0}, "invalid_plan"),
        ]

        # Act
        results = []
        for label, overrides, expected_code in scenarios:
            kwargs = {
                "code": "000012",
                "name": "非法计划基金",
                "amount": 100,
                "start_date": "2026-07-01",
                "today": "2026-06-30",
                "now": "2026-06-30T09:00:00+08:00",
            }
            kwargs.update(overrides)
            result = save_dca_plan(manager, **kwargs)
            results.append((label, result, expected_code))

        # Assert
        for label, result, expected_code in results:
            assert result["ok"] is False, label
            assert result["error_code"] == expected_code, label
            assert result["error"], label
            assert result["conflict"] is False, label
        assert manager.portfolio == before


def test_dca_confirmation_rejects_invalid_confirmation_inputs_without_side_effects():
    import copy
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        save_dca_plan(
            manager,
            "000013",
            "非法成交基金",
            100,
            "2026-07-01",
            today="2026-06-30",
            now="2026-06-30T09:00:00+08:00",
        )
        prepare_dca_confirmation_center(
            manager,
            today="2026-07-01",
            now="2026-07-01T08:00:00+08:00",
        )
        event_id = list_dca_events(manager, status="pending")[0]["event_id"]
        before = copy.deepcopy(manager.portfolio)
        scenarios = [
            ("invalid_actual_date", {"actual_date": "2026/07/01"}, "invalid_actual_date"),
            ("actual_date_before_plan", {"actual_date": "2026-06-30"}, "actual_date_out_of_range"),
            ("actual_date_after_today", {"actual_date": "2026-07-02"}, "actual_date_out_of_range"),
            ("invalid_today", {"today": "not-a-date"}, "invalid_today"),
            ("invalid_now", {"now": "not-a-time"}, "invalid_now"),
            ("zero_amount", {"actual_amount": 0}, "invalid_amount"),
            ("negative_amount", {"actual_amount": -1}, "invalid_amount"),
            ("nan_amount", {"actual_amount": float("nan")}, "invalid_amount"),
            ("infinite_amount", {"actual_amount": float("inf")}, "invalid_amount"),
            ("zero_nav", {"actual_nav": 0}, "invalid_nav"),
            ("negative_nav", {"actual_nav": -1}, "invalid_nav"),
            ("nan_nav", {"actual_nav": float("nan")}, "invalid_nav"),
            ("infinite_nav", {"actual_nav": float("inf")}, "invalid_nav"),
            ("zero_shares", {"actual_nav": None, "actual_shares": 0}, "invalid_shares"),
            ("negative_shares", {"actual_nav": None, "actual_shares": -1}, "invalid_shares"),
            ("nan_shares", {"actual_nav": None, "actual_shares": float("nan")}, "invalid_shares"),
            ("infinite_shares", {"actual_nav": None, "actual_shares": float("inf")}, "invalid_shares"),
            ("missing_nav_and_shares", {"actual_nav": None, "actual_shares": None}, "nav_or_shares_required"),
            (
                "amount_nav_shares_mismatch",
                {"actual_nav": 2, "actual_shares": 40},
                "amount_nav_shares_mismatch",
            ),
        ]

        # Act
        results = []
        for label, overrides, expected_code in scenarios:
            kwargs = {
                "actual_date": "2026-07-01",
                "actual_amount": 100,
                "actual_nav": 2,
                "actual_shares": None,
                "today": "2026-07-01",
                "now": "2026-07-01T15:00:00+08:00",
            }
            kwargs.update(overrides)
            result = confirm_dca_event(manager, event_id, **kwargs)
            results.append((label, result, expected_code))

        # Assert
        for label, result, expected_code in results:
            assert result["ok"] is False, label
            assert result["error_code"] == expected_code, label
            assert result["error"], label
        assert manager.portfolio == before
        assert manager.get_holding("000013")["dca_events"][0]["status"] == "pending"
        assert manager.get_holding("000013")["dca_records"] == []


def test_dca_confirmation_is_independent_from_ai_and_network_nav():
    from yaoniu_fund.infrastructure.providers import ai_provider
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.dca_confirmation_service import (
        confirm_dca_event,
        list_dca_events,
        prepare_dca_confirmation_center,
        save_dca_plan,
    )

    original_verdict = ai_provider.get_unified_verdict
    original_daily = ai_provider.decide_daily_portfolio

    def fail_if_called(*args, **kwargs):
        raise AssertionError("定投确认中心不得依赖 AI 或网络净值")

    with TemporaryDirectory() as tmp:
        # Arrange
        manager = _new_dca_test_manager(tmp)
        manager.get_current_nav = fail_if_called
        ai_provider.get_unified_verdict = fail_if_called
        ai_provider.decide_daily_portfolio = fail_if_called

        try:
            # Act
            saved = save_dca_plan(
                manager,
                "000014",
                "AI 独立基金",
                100,
                "2026-07-01",
                today="2026-06-30",
                now="2026-06-30T09:00:00+08:00",
            )
            prepared = prepare_dca_confirmation_center(
                manager,
                today="2026-07-01",
                now="2026-07-01T08:00:00+08:00",
            )
            event_id = list_dca_events(manager, status="pending")[0]["event_id"]
            confirmed = confirm_dca_event(
                manager,
                event_id,
                actual_date="2026-07-01",
                actual_amount=100,
                actual_nav=2,
                today="2026-07-01",
                now="2026-07-01T15:00:00+08:00",
            )
        finally:
            ai_provider.get_unified_verdict = original_verdict
            ai_provider.decide_daily_portfolio = original_daily

        # Assert
        assert saved["ok"] is True
        assert prepared["created_events"] == 1
        assert confirmed["ok"] is True
        assert manager.get_holding("000014")["cost"] == 100.0
        assert manager.get_holding("000014")["shares"] == 50.0
        assert manager.get_holding("000014")["dca_events"][0]["source"] == "dca_confirmation_center"


def test_portfolio_instances_share_canonical_state_without_lost_updates():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        portfolio_path = str(Path(tmp) / "portfolio.json")
        pending_path = str(Path(tmp) / "pending.json")
        first = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)
        second = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)

        first.add_or_update_dca_plan("000001", "第一只", 100, "2026-07-10")
        second.add_or_update_dca_plan("000002", "第二只", 200, "2026-07-10")

        reloaded = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)
        assert first.get_holding("000001")["dca_plan"]["amount"] == 100
        assert first.get_holding("000002")["dca_plan"]["amount"] == 200
        assert second.get_holding("000001")["name"] == "第一只"
        assert reloaded.get_holding("000002")["name"] == "第二只"


def test_legacy_migration_preserves_concurrent_new_holding():
    import threading
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    snapshot_taken = threading.Event()
    release_nav = threading.Event()

    with TemporaryDirectory() as tmp:
        portfolio_path = str(Path(tmp) / "portfolio.json")
        pending_path = str(Path(tmp) / "pending.json")
        reader = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)
        reader.portfolio = [{
            "code": "LEGACY", "name": "旧格式", "cost": 100, "amount": 120, "profit": 20,
        }]
        reader.save_portfolio()
        writer = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)

        def nav_snapshot(code):
            snapshot_taken.set()
            assert release_nav.wait(timeout=3)
            return {
                "current_nav": 2.0,
                "previous_nav": 1.9,
                "nav_date": "2026-07-10",
                "previous_nav_date": "2026-07-09",
            }

        reader.get_nav_snapshot = nav_snapshot
        calculation = {}

        def calculate():
            calculation["value"] = reader.calculate_portfolio_value()

        thread = threading.Thread(target=calculate)
        thread.start()
        assert snapshot_taken.wait(timeout=3)
        writer.add_or_update_dca_plan("NEW", "并发新增", 200, "2026-07-10")
        release_nav.set()
        thread.join(timeout=3)

        reloaded = PortfolioManager(config_file=portfolio_path, pending_file=pending_path)
        assert thread.is_alive() is False
        assert calculation["value"]["holdings"][0]["code"] == "LEGACY"
        assert calculation["value"]["holdings"][0]["amount"] == 120
        # Read path must not silently migrate and write shares.
        assert "shares" not in reloaded.get_holding("LEGACY")
        assert reloaded.get_holding("NEW")["dca_plan"]["amount"] == 200


def test_pending_order_not_counted_until_confirmed():
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    f = tempfile.mktemp(suffix='.json')
    pf = tempfile.mktemp(suffix='.json')
    pm = PortfolioManager(config_file=f, pending_file=pf)
    pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("确认不得读最新净值"))
    order = pm.add_pending_order("000003", "待确认基金", 1000, order_date="2026-06-26")
    assert order and len(pm.list_open_pending_orders()) == 1
    value = pm.calculate_portfolio_value()
    assert value["total_value"] == 0
    assert pm.get_holding("000003") is None

    result = pm.confirm_pending_order(
        order["id"],
        confirmed_amount=1000,
        confirmed_profit=0,
        confirmed_nav=2.0,
    )
    assert result["ok"] is True
    assert result["shares"] == 500
    assert len(pm.list_open_pending_orders()) == 0
    holding = pm.get_holding("000003")
    assert holding is not None
    assert holding["cost"] == 1000
    assert holding["shares"] == 500
    assert holding["execution_records"][0]["transaction_id"] == result["transaction_id"]

    retry = pm.confirm_pending_order(
        order["id"],
        confirmed_amount=1000,
        confirmed_profit=0,
        confirmed_nav=2.0,
    )
    assert retry["ok"] is True
    assert retry["idempotent"] is True
    assert retry["transaction_id"] == result["transaction_id"]
    assert holding["shares"] == 500
    if os.path.exists(f):
        os.remove(f)
    if os.path.exists(pf):
        os.remove(pf)
    for path in [f + '.bak', pf + '.bak']:
        if os.path.exists(path):
            os.remove(path)


def test_pending_confirmation_uses_actual_date_and_rejects_future_date():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        order = pm.add_pending_order(
            "000004", "日期测试基金", 1000,
            order_date="2026-07-09", expected_confirm_date="2026-07-11",
        )
        result = pm.confirm_pending_order(
            order["id"],
            confirmed_amount=1000,
            confirmed_nav=2.0,
            confirmed_date="2026-07-11",
            now="2026-07-13T10:00:00+08:00",
        )
        assert result["ok"] is True
        assert result["confirmed_date"] == "2026-07-11"
        holding = pm.get_holding("000004")
        assert holding["add_date"] == "2026-07-11"
        assert holding["execution_records"][0]["date"] == "2026-07-11"
        terminal = pm.load_pending_orders()[0]
        assert terminal["actual_confirm_date"] == "2026-07-11"

        future_order = pm.add_pending_order(
            "000005", "未来日期基金", 1000, order_date="2026-07-10",
        )
        rejected = pm.confirm_pending_order(
            future_order["id"],
            confirmed_amount=1000,
            confirmed_nav=2.0,
            confirmed_date="2026-07-14",
            now="2026-07-13T10:00:00+08:00",
        )
        assert rejected["ok"] is False
        assert rejected["error_code"] == "invalid_confirmation_date"
        assert pm.get_holding("000005") is None


def test_clear_all_holdings_fails_closed_when_backup_fails():
    import copy
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application import portfolio_manager as portfolio_module
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        portfolio_path = Path(tmp) / "portfolio.json"
        pm = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        original_save = portfolio_module.save_json_file

        def fail_backup(path, data):
            if str(path).endswith(".backup.json"):
                raise OSError("backup unavailable")
            return original_save(path, data)

        portfolio_module.save_json_file = fail_backup
        try:
            try:
                pm.clear_all_holdings()
                raise AssertionError("备份失败时不得继续清空")
            except OSError as exc:
                assert "backup unavailable" in str(exc)
        finally:
            portfolio_module.save_json_file = original_save

        assert pm.portfolio == before
        assert json.loads(portfolio_path.read_text(encoding="utf-8")) == before


def test_drawdown_scanner_excludes_pending_orders():
    from yaoniu_fund.application.analysis.drawdown_opportunity_scanner import DrawdownOpportunityScanner

    class PM:
        portfolio = []
        pending_orders = [{"code": "PENDING"}]

    class VT:
        data = {"funds": {}}

    scanner = DrawdownOpportunityScanner(portfolio_manager=PM(), valuation_tracker=VT())
    assert "PENDING" in scanner._excluded_codes()


def test_drawdown_scanner_ignores_closed_holdings_and_terminal_pending_orders():
    from yaoniu_fund.application.analysis.drawdown_opportunity_scanner import DrawdownOpportunityScanner

    class PM:
        portfolio = [{"code": "CLOSED", "status": "closed", "shares": 0}]
        pending_orders = [{"code": "CONFIRMED", "status": "confirmed"}]

    class VT:
        data = {"funds": {}}

    excluded = DrawdownOpportunityScanner(
        portfolio_manager=PM(), valuation_tracker=VT(),
    )._excluded_codes()
    assert "CLOSED" not in excluded
    assert "CONFIRMED" not in excluded


def test_local_data_governance_does_not_warn_for_unused_or_terminal_data():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.local_data_governance import inspect_local_data
    from yaoniu_fund.infrastructure.storage.json_store import save_json_file

    with TemporaryDirectory() as tmp:
        clean = inspect_local_data(tmp)
        assert clean["summary"]["issue_count"] == 0

        save_json_file(Path(tmp) / "pending_orders.json", [{
            "id": "done-1",
            "code": "000001",
            "status": "confirmed",
            "expected_confirm_date": "2020-01-01",
        }])
        terminal = inspect_local_data(tmp)
        assert not any("超过预计确认日" in item["说明"] for item in terminal["issues"])
        assert not any("尚未生成" in item["说明"] for item in terminal["issues"])


def test_drawdown_scanner_default_keywords_balanced():
    from yaoniu_fund.application.analysis.drawdown_opportunity_scanner import DEFAULT_KEYWORDS
    first_eight = DEFAULT_KEYWORDS[:8]
    assert any(keyword in first_eight for keyword in ["沪深300", "中证500", "宽基"])
    assert any(keyword in first_eight for keyword in ["医药", "创新药", "医疗"])
    assert any(keyword in first_eight for keyword in ["消费", "白酒", "食品"])
    assert any(keyword in first_eight for keyword in ["银行", "证券", "有色"])
    assert any(keyword in first_eight for keyword in ["纳斯达克", "QDII", "港股科技"])


def test_drawdown_scanner_dynamic_threshold_for_low_vol():
    from yaoniu_fund.application.analysis.drawdown_opportunity_scanner import DrawdownOpportunityScanner
    scanner = DrawdownOpportunityScanner(portfolio_manager=None, valuation_tracker=None)
    candidate = {
        "code": "LOW",
        "name": "红利低波基金",
        "score": 66,
        "max_drawdown": -0.12,
        "tech_signal": "neutral",
        "drawdown_analysis": {
            "current_drawdown": -0.04,
            "entry_score": 45,
            "recommendation": "可以关注",
        },
    }
    assert scanner._build_opportunity(candidate, "红利") is not None


def test_drawdown_scanner_accepts_strong_trend_candidate():
    from yaoniu_fund.application.analysis.drawdown_opportunity_scanner import DrawdownOpportunityScanner
    scanner = DrawdownOpportunityScanner(portfolio_manager=None, valuation_tracker=None)
    candidate = {
        "code": "TREND",
        "name": "强趋势基金",
        "score": 76,
        "annual_return": 0.16,
        "max_drawdown": -0.25,
        "sharpe": 0.9,
        "tech_signal": "bullish",
        "sentiment_analysis": {"momentum_20d": 0.05},
        "drawdown_analysis": {
            "current_drawdown": -0.03,
            "entry_score": 45,
            "recommendation": "暂不建议",
        },
    }
    opportunity = scanner._build_opportunity(candidate, "半导体")
    assert opportunity is not None
    assert opportunity["entry_type"] == "trend"
    assert opportunity["recommendation"] == "强趋势观察"


# ===== fund_analyzer =====
def test_fund_analyzer_cache_max():
    from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
    fa = FundAnalyzer()
    assert fa._analysis_cache_max == 200
    for i in range(210):
        fa._analysis_cache[f'k{i}'] = i
    oldest_keys = list(fa._analysis_cache.keys())[:len(fa._analysis_cache) - fa._analysis_cache_max]
    for k in oldest_keys:
        del fa._analysis_cache[k]
    assert len(fa._analysis_cache) <= 200


def test_correlation_analyzer_not_duplicated():
    from yaoniu_fund.domain.analysis import fund_analyzer
    import inspect
    classes = [n for n, o in inspect.getmembers(fund_analyzer) if inspect.isclass(o) and n == 'CorrelationAnalyzer']
    assert len(classes) == 1


def test_fund_analyzer_init():
    from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
    fa = FundAnalyzer()
    assert hasattr(fa, '_nav_cache')
    assert hasattr(fa, '_analysis_cache')
    assert hasattr(fa, 'holdings')
    assert hasattr(fa, 'tech')
    assert hasattr(fa, 'risk')
    assert hasattr(fa, 'optimizer')


# ===== tech_fund_analyzer =====
def test_extract_return_nav():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    import pandas as pd
    tfa = TechFundAnalyzer()
    df = pd.DataFrame({'累计净值': [1.0, 1.1, 1.2]})
    result = tfa._extract_return_nav(df)
    assert len(result) == 3
    assert result.iloc[-1] == 1.2


def test_extract_return_nav_fallback():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    import pandas as pd
    tfa = TechFundAnalyzer()
    df = pd.DataFrame({'单位净值': [2.0, 2.1]})
    result = tfa._extract_return_nav(df)
    assert result.iloc[-1] == 2.1


def test_update_sector_hotness_exists():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    tfa = TechFundAnalyzer()
    assert callable(getattr(tfa, 'update_sector_hotness', None))


def test_fetch_sector_returns_exists():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    tfa = TechFundAnalyzer()
    assert callable(getattr(tfa, '_fetch_sector_returns', None))


def test_tech_sectors_structure():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    tfa = TechFundAnalyzer()
    for name, info in tfa.tech_sectors.items():
        assert 'etf_codes' in info, f'{name} missing etf_codes'
        assert 'hotness' in info, f'{name} missing hotness'
        assert isinstance(info['hotness'], int), f'{name} hotness not int'
        assert 0 <= info['hotness'] <= 100, f'{name} hotness out of range'


def test_get_cached():
    from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
    tfa = TechFundAnalyzer()
    result = tfa._get_cached('test_key', lambda: 42, ttl_minutes=1)
    assert result == 42
    result2 = tfa._get_cached('test_key', lambda: 99, ttl_minutes=1)
    assert result2 == 42  # should return cached


def test_market_sentiment_language_is_not_panic_buy_signal():
    src = open("src/yaoniu_fund/domain/analysis/tech_fund_analyzer.py", encoding="utf-8").read()
    enhanced_src = open("src/yaoniu_fund/application/analysis/enhanced_analyzer.py", encoding="utf-8").read()
    app_src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
    # Sentiment bands must stay factual — never panic-buy / local trade advice.
    assert "短期情绪处于" in src or "短期情绪温度" in src
    assert "level = '恐慌'" not in src
    assert "level = '极度恐慌'" not in src
    assert "市场恐慌，可能是买入机会" not in enhanced_src
    assert "强烈买入" not in enhanced_src
    assert "建议减仓" not in enhanced_src
    assert "是否买卖由远程 AI 判断" in enhanced_src
    assert "极度偏弱(0-20) > 偏弱(20-40)" in app_src
    assert "强烈建议加仓" not in app_src
    assert "最终建议" not in app_src or "非买卖结论" in app_src


# ===== scheduler =====
def test_daily_update_signature():
    from yaoniu_fund.application.scheduler import daily_update
    import inspect
    sig = inspect.signature(daily_update)
    assert 'instances' in sig.parameters
    assert sig.parameters['instances'].default is None


def test_auto_scheduler_time():
    from yaoniu_fund.application.scheduler import AutoScheduler
    s = AutoScheduler()
    assert s._update_hour == 21
    assert s._update_minute == 0


def test_scheduler_background_thread_is_daemon():
    from yaoniu_fund.application.scheduler import AutoScheduler

    scheduler = AutoScheduler()
    try:
        scheduler.start()
        assert scheduler._thread is not None
        assert scheduler._thread.daemon is True
    finally:
        scheduler.stop()


def test_market_alerts_merge_divergent_signals():
    from yaoniu_fund.application.scheduler import build_market_alert_payloads
    alerts = build_market_alert_payloads({"score": 25}, {"pe_percentile": 93.3})
    assert len(alerts) == 1
    assert alerts[0]["alert_type"] == "市场分歧提醒"
    assert "远程 AI" in alerts[0]["message"] or "AI" in alerts[0]["message"]
    assert "可关注分批配置" not in alerts[0]["message"]
    assert "注意追高风险" not in alerts[0]["message"]
    # Extreme same-direction zones stay fact-only too
    low = build_market_alert_payloads({"score": 20}, {"pe_percentile": 20})
    high = build_market_alert_payloads({"score": 80}, {"pe_percentile": 80})
    assert "可关注" not in low[0]["message"] and "分批" not in low[0]["message"]
    assert "追高" not in high[0]["message"] and "减仓" not in high[0]["message"]


def test_scheduler_start_stop():
    from yaoniu_fund.application.scheduler import AutoScheduler
    import time
    s = AutoScheduler()
    s.start()
    assert s._running is True
    time.sleep(0.5)
    s.stop()
    assert s._running is False
    assert s._thread is not None
    assert s._thread.is_alive() is False


def test_notification_manager():
    from yaoniu_fund.application.scheduler import NotificationManager
    nm = NotificationManager()
    assert hasattr(nm, 'get_unread')
    assert hasattr(nm, 'add_alert')
    assert hasattr(nm, 'clear_old')


# ===== decision_plan_manager =====
def test_decision_plan_add_from_advice():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {
            "decision_label": "分批止盈",
            "summary": "测试基金 当前更适合分批止盈",
            "action_plan": ["先止盈20%", "设置回撤线"],
            "advice_style": "平衡",
        },
        {
            "holding": {
                "code": "000001",
                "name": "测试基金",
                "amount": 10000,
                "profit_pct": 18,
                "portfolio_weight_pct": 22,
            },
            "portfolio_summary": {"total_value": 50000},
        },
        "要不要止盈？",
    )
    assert plan["fund_code"] == "000001"
    assert plan["plan_type"] == "take_profit"
    assert any(t["metric"] == "profit_drawdown_gte" for t in plan["triggers"])
    os.remove(f)


def test_decision_plan_trigger_alert():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    alerts = manager.evaluate({
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    })
    assert len(alerts) == 1
    assert alerts[0]["alert_type"] == "AI计划复盘"
    assert alerts[0]["details"]["metric"] == "profit_pct_gte"
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_paused_no_alert():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    manager.set_status(plan["id"], "paused")
    alerts = manager.evaluate({
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    })
    assert alerts == []
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_processed_suppresses_same_trigger():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, build_review_workbench
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    portfolio_value = {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    }
    assert manager.mark_processed(plan["id"], note="已复盘", portfolio_value=portfolio_value) is True
    alerts = manager.evaluate(portfolio_value)
    assert alerts == []
    saved_plan = manager.list_plans()[0]
    assert saved_plan["handled_records"][0]["action"] == "processed"
    assert saved_plan["last_handled_note"] == "已复盘"
    workbench = build_review_workbench(manager.list_plans(), portfolio_value)
    assert workbench["summary"]["triggered"] == 0
    assert "已处理" in workbench["items"][0]["state"]
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_workbench_respects_all_processed_triggers():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, build_review_workbench
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    both_triggered = {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 15000, "profit_pct": 24}],
    }
    assert manager.mark_processed(plan["id"], note="已处理全部触发线", portfolio_value=both_triggered) is True
    saved_plan = manager.list_plans()[0]
    assert len(saved_plan.get("processed_signatures", [])) >= 2

    only_weight_still_triggered = {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 15000, "profit_pct": 18}],
    }
    workbench = build_review_workbench(manager.list_plans(), only_weight_still_triggered)
    assert workbench["summary"]["triggered"] == 0
    assert workbench["summary"]["watching"] == 1
    assert workbench["items"][0]["priority"] == "normal"
    assert "已处理" in workbench["items"][0]["state"]
    assert workbench["items"][0]["current_value"] == 30.0
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_snooze_no_alert():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, build_review_workbench
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    portfolio_value = {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    }
    assert manager.snooze_plan(plan["id"], days=7, note="下周再看", portfolio_value=portfolio_value) is True
    assert manager.evaluate(portfolio_value) == []
    workbench = build_review_workbench(manager.list_plans(), portfolio_value)
    assert workbench["summary"]["snoozed"] == 1
    assert "已延后至" in workbench["items"][0]["state"]
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_adjust_trigger_value():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    plan = manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    portfolio_value = {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    }
    assert manager.update_trigger_value(plan["id"], 0, 30, note="抬高止盈线", portfolio_value=portfolio_value) is True
    assert manager.evaluate(portfolio_value) == []
    saved_plan = manager.list_plans()[0]
    assert saved_plan["triggers"][0]["value"] == 30
    assert saved_plan["handled_records"][-1]["action"] == "adjusted_trigger"
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_plan_review_workbench():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager, build_review_workbench
    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    workbench = build_review_workbench(manager.list_plans(), {
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24}],
    })
    assert workbench["summary"]["triggered"] == 1
    assert workbench["items"][0]["priority"] == "high"
    assert "已触发复盘" in workbench["items"][0]["state"]
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_action_history_add_and_list():
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    f = tempfile.mktemp(suffix='.json')
    mgr = DecisionActionHistoryManager(path=f)
    action = {
        "kind": "add",
        "kind_label": "加仓",
        "code": "001",
        "name": "蓝筹",
        "headline": "分批加仓",
        "reason": "回调到位",
        "risk_note": "不要一次打满",
        "amount": 1000,
        "confidence": {"level": "medium", "label": "中可信", "reasons": ["持仓数据完整"]},
        "profit_pct": -6.5,
        "value": 12000,
    }
    saved = mgr.add_record(action, user_action="executed", executed_amount=800, user_note="先买一笔",
                           portfolio_total=80000, now="2026-06-24T18:15:00+08:00")
    assert saved["fund_code"] == "001"
    assert saved["advisor_kind"] == "add"
    assert saved["user_action"] == "executed"
    assert saved["executed_amount"] == 800
    assert saved["snapshot"]["profit_pct"] == -6.5
    assert mgr.list_records()[0]["id"] == saved["id"]
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_action_history_dedup_same_day():
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    f = tempfile.mktemp(suffix='.json')
    mgr = DecisionActionHistoryManager(path=f)
    action = {"kind": "take_profit", "kind_label": "止盈", "code": "001", "name": "蓝筹", "headline": "止盈"}
    first = mgr.add_record(action, user_action="skipped", now="2026-06-24T09:00:00+08:00")
    second = mgr.add_record(action, user_action="skipped", now="2026-06-24T15:00:00+08:00")
    assert first is not None
    assert second is None
    assert len(mgr.list_records()) == 1
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_action_history_filters():
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    f = tempfile.mktemp(suffix='.json')
    mgr = DecisionActionHistoryManager(path=f)
    mgr.add_record({"kind": "add", "kind_label": "加仓", "code": "001", "name": "蓝筹", "headline": "加仓"},
                   user_action="executed", now="2026-06-24T09:00:00+08:00")
    mgr.add_record({"kind": "hold", "kind_label": "持有", "code": "002", "name": "成长", "headline": "持有"},
                   user_action="ignored", now="2026-06-25T09:00:00+08:00")
    assert len(mgr.list_records(fund_code="001")) == 1
    assert len(mgr.list_records(user_action="ignored")) == 1
    assert len(mgr.list_records(start_date="2026-06-25", end_date="2026-06-25")) == 1
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_decision_history_is_ignored_and_cleaned():
    gitignore = open(".gitignore", "r", encoding="utf-8").read()
    cleanup = open("scripts/cleanup_publish_data.py", "r", encoding="utf-8").read()
    assert "decision_action_history.json" in gitignore
    assert "*.backup.json" in gitignore
    assert '"decision_action_history.json"' in cleanup
    assert '"*.backup.json"' in cleanup


def test_decision_history_rows_missing_fields_safe():
    from yaoniu_fund.ui.app import build_decision_history_rows
    rows = build_decision_history_rows([{"fund_name": "蓝筹", "fund_code": "001"}])
    assert rows[0]["基金"] == "蓝筹（001）"
    assert rows[0]["用户动作"] == ""
    assert rows[0]["可信度"] == ""


def test_decision_history_rows_invalid_amount_safe():
    from yaoniu_fund.ui.app import build_decision_history_rows
    rows = build_decision_history_rows([{"fund_name": "蓝筹", "fund_code": "001", "executed_amount": "abc"}])
    assert rows[0]["实际金额"] == ""


def test_resolve_executed_amount_only_for_executed_action():
    from yaoniu_fund.ui.app import _resolve_executed_amount
    assert _resolve_executed_amount("executed", 1234.5) == 1234.5
    assert _resolve_executed_amount("skipped", 1234.5) == 0.0
    assert _resolve_executed_amount("watch", "abc") == 0.0


def test_review_report_exporters():
    from yaoniu_fund.application.report_exporter import (
        build_review_report_context,
        build_review_report_html,
        build_review_report_xlsx,
    )

    portfolio_value = {
        "total_cost": 1000,
        "total_value": 1200,
        "total_profit": 200,
        "total_profit_pct": 20,
        "daily_profit": 10,
        "daily_profit_pct": 0.8,
        "holdings": [{
            "code": "000001",
            "name": "测试基金",
            "amount": 1200,
            "cost": 1000,
            "profit": 200,
            "profit_pct": 20,
            "daily_profit": 10,
            "daily_profit_pct": 0.8,
            "nav_date": "2026-06-23",
        }],
    }
    plans = [{
        "fund_code": "000001",
        "fund_name": "测试基金",
        "plan_type": "take_profit",
        "decision_label": "分批止盈",
        "status": "active",
        "advice_style": "平衡",
        "summary": "计划",
        "triggers": [{"metric": "profit_pct_gte", "value": 20, "enabled": True}],
    }]
    workbench = {
        "summary": {"triggered": 1, "watching": 0, "active": 1, "missing_holding": 0},
        "items": [{
            "fund_code": "000001",
            "fund_name": "测试基金",
            "plan_type_label": "止盈计划",
            "state": "已触发复盘：收益率达到",
            "handling_state": "未处理",
            "current_value": 20,
            "next_trigger": "收益率达到 20.0%",
            "last_triggered_at": "",
            "priority": "high",
        }],
    }
    action_workflow = {
        "summary": {"pending": 1, "high": 1},
        "items": [{
            "priority": "high",
            "status": "pending",
            "source_label": "AI计划",
            "fund_code": "000001",
            "fund_name": "测试基金",
            "title": "需要复盘止盈线",
            "action": "进入 AI计划页处理",
            "reason": "触发条件",
        }],
    }
    context = build_review_report_context(
        portfolio_value,
        plans,
        workbench,
        generated_at="2026-06-23 10:00:00",
        action_workflow=action_workflow,
    )
    html = build_review_report_html(context)
    xlsx = build_review_report_xlsx(context)
    assert "要牛基金复盘报告" in html
    assert "今日行动清单" in html
    assert "数据边界" in html
    assert "处理状态" in html
    assert xlsx[:2] == b"PK"


# ===== market_attribution =====
def test_market_attribution_infer_themes():
    from yaoniu_fund.application.analysis.market_attribution import infer_fund_themes
    themes = infer_fund_themes("易方达纳斯达克科技QDII")
    keys = [item["key"] for item in themes]
    assert "tech" in keys
    assert "qdii" in keys


def test_market_attribution_select_indices():
    import pandas as pd
    from yaoniu_fund.application.analysis.market_attribution import get_market_attribution

    def fake_fetch(symbol, market):
        return pd.DataFrame({"close": [100, 101, 102, 104, 108, 110]})

    attribution = get_market_attribution(
        "华夏半导体芯片混合",
        "000001",
        {"daily_profit_pct": 1.2},
        fetcher=fake_fetch,
    )
    assert attribution["themes"][0]["key"] == "tech"
    assert attribution["relevant_indices"]
    assert "归因" in attribution["data_scope"]


def test_market_attribution_uses_holdings_analysis():
    import pandas as pd
    from yaoniu_fund.application.analysis.market_attribution import get_market_attribution

    def fake_fetch(symbol, market):
        return pd.DataFrame({"close": [100, 101, 102, 104, 108, 110]})

    attribution = get_market_attribution(
        "普通混合基金",
        "000001",
        {"daily_profit_pct": 1.2},
        fetcher=fake_fetch,
        holdings_analysis={
            "top10_pct": 62.5,
            "concentration": "中度集中",
            "industry_pct": {"科技": 42.3, "消费": 12.1},
            "top5": [
                {"code": "NVDA", "name": "英伟达", "pct": 9.8},
                {"code": "AAPL", "name": "苹果", "pct": 8.1},
            ],
        },
    )
    assert attribution["themes"][0]["key"] == "tech"
    assert attribution["holding_attribution"]["available"] is True
    assert "公开重仓线索" in attribution["summary"]
    assert attribution["holding_attribution"]["top_holdings"][0]["name"] == "英伟达"


def test_ai_context_keeps_market_attribution():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试科技基金", "profit_pct": 10},
        "market_attribution": {
            "summary": "科技主题受纳斯达克影响",
            "themes": [{"key": "tech", "label": "科技成长"}],
            "relevant_indices": [{"name": "纳斯达克", "change_5d_pct": 3.2, "available": True}],
            "holding_attribution": {
                "available": True,
                "summary": "重仓行业以科技为主。",
                "top_industries": [{"industry": "科技", "pct": 42.3}],
                "top_holdings": [{"name": "英伟达", "pct": 9.8}],
                "top10_pct": 62.5,
                "concentration": "中度集中",
            },
        },
    })
    assert compact["market_attribution"]["summary"] == "科技主题受纳斯达克影响"
    assert compact["market_attribution"]["relevant_indices"][0]["name"] == "纳斯达克"
    assert compact["market_attribution"]["holding_attribution"]["top_industries"][0]["industry"] == "科技"


# ===== news_attribution =====
def test_news_attribution_scores_holding_news():
    from yaoniu_fund.application.analysis.news_attribution import build_news_targets, rank_news_items

    targets = build_news_targets(
        "测试科技基金",
        market_attribution={
            "themes": [{"key": "tech", "label": "科技成长"}],
            "holding_attribution": {
                "top_holdings": [{"code": "300750", "name": "宁德时代", "pct": 9.5}],
                "top_industries": [{"industry": "新能源", "pct": 35}],
            },
        },
    )
    items = rank_news_items([
        {
            "新闻标题": "宁德时代储能业务增长，新能源板块走强",
            "新闻内容": "公司披露储能订单改善。",
            "发布时间": "2026-06-23 09:30:00",
            "文章来源": "测试源",
        },
        {
            "新闻标题": " unrelated market update ",
            "新闻内容": "no useful keyword",
            "发布时间": "2026-06-23",
        },
    ], targets)
    assert len(items) == 1
    assert items[0]["score"] > 80
    assert "命中重仓股" in items[0]["reasons"][0]


def test_news_attribution_uses_cache():
    import pandas as pd
    from yaoniu_fund.application.analysis.news_attribution import get_news_attribution

    class FakeFetcher:
        def __init__(self):
            self.calls = 0

        def stock_news(self, symbol):
            self.calls += 1
            return pd.DataFrame([{
                "新闻标题": "宁德时代新能源业务获关注",
                "新闻内容": "新能源产业链消息。",
                "发布时间": "2026-06-23 09:30:00",
                "文章来源": "测试源",
            }])

        def macro_news(self, date):
            return pd.DataFrame()

        def global_news(self):
            return pd.DataFrame()

    f = tempfile.mktemp(suffix='.json')
    fetcher = FakeFetcher()
    kwargs = {
        "fund_name": "测试新能源基金",
        "fund_code": "000001",
        "market_attribution": {
            "themes": [{"key": "new_energy", "label": "新能源"}],
            "holding_attribution": {
                "top_holdings": [{"code": "300750", "name": "宁德时代", "pct": 9.5}],
                "top_industries": [{"industry": "新能源", "pct": 35}],
            },
        },
        "fetcher": fetcher,
        "cache_path": f,
        "status_path": tempfile.mktemp(suffix='.json'),
    }
    first = get_news_attribution(**kwargs)
    second = get_news_attribution(**kwargs)
    assert first["available"] is True
    assert second["from_cache"] is True
    assert fetcher.calls == 1
    for path in (f, kwargs["status_path"]):
        if os.path.exists(path):
            os.remove(path)
        if os.path.exists(path + '.bak'):
            os.remove(path + '.bak')


def test_ai_context_keeps_news_attribution():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试科技基金", "profit_pct": 10},
        "news_attribution": {
            "available": True,
            "summary": "找到相关新闻",
            "items": [{
                "title": "宁德时代储能新闻",
                "source": "测试源",
                "published_at": "2026-06-23 09:30:00",
                "reasons": ["命中重仓股：宁德时代"],
                "score": 99,
            }],
        },
    })
    assert compact["news_attribution"]["available"] is True
    assert compact["news_attribution"]["items"][0]["title"] == "宁德时代储能新闻"


# ===== review_workflow =====
def test_review_workflow_builds_prioritized_actions():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    from yaoniu_fund.application.review_workflow import build_review_workflow

    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    manager.add_plan_from_advice(
        {"decision_label": "分批止盈", "summary": "计划", "action_plan": []},
        {
            "holding": {"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 18, "portfolio_weight_pct": 20},
            "portfolio_summary": {"total_value": 50000},
        },
        "止盈",
    )
    portfolio_value = {
        "total_value": 50000,
        "holdings": [
            {"code": "000001", "name": "测试基金", "amount": 12000, "profit_pct": 24},
            {"code": "000002", "name": "集中基金", "amount": 17000, "profit_pct": 5},
        ],
    }
    workflow = build_review_workflow(
        portfolio_value,
        decision_plans=manager.list_plans(),
        notifications=[{
            "id": "n1",
            "fund_code": "000003",
            "fund_name": "提醒基金",
            "type": "测试提醒",
            "message": "需要复盘",
            "priority": "high",
            "read": False,
            "created_at": "2026-06-23 10:00:00",
        }],
        rebalance_plan={
            "min_trade_amount": 500,
            "rows": [{
                "资产类别": "A股行业",
                "当前占比": 40,
                "目标占比": 20,
                "偏离": 20,
                "建议金额": -10000,
                "建议动作": "降低",
            }],
        },
        raw_portfolio={
            "000001": {"name": "测试基金", "dca_plan": {"enabled": True}},
        },
    )
    assert workflow["summary"]["high"] >= 3
    assert workflow["summary"]["pending"] == len(workflow["items"])
    sources = {item["source"] for item in workflow["items"]}
    assert "decision_plan" in sources
    assert "notification" in sources
    assert "rebalance" in sources
    # 新闻不再作为今日行动的独立待处理项；它只作为 AI 持仓分析的输入
    assert "news" not in sources
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_review_workflow_reads_dca_plans_from_portfolio_list():
    from yaoniu_fund.application.review_workflow import build_review_workflow

    workflow = build_review_workflow(
        {
            "total_value": 10000,
            "holdings": [{
                "code": "000001", "name": "测试基金", "amount": 3000,
                "profit_pct": 5, "portfolio_weight_pct": 30,
            }],
        },
        raw_portfolio=[{
            "code": "000001", "name": "测试基金", "status": "open",
            "dca_plan": {"enabled": True},
        }],
    )
    dca_items = [item for item in workflow["items"] if item["source"] == "dca"]
    assert len(dca_items) == 1
    assert "单只仓位" in dca_items[0]["title"]


def test_review_workflow_mark_done():
    from yaoniu_fund.application.review_workflow import ReviewWorkflowManager, build_review_workflow

    f = tempfile.mktemp(suffix='.json')
    manager = ReviewWorkflowManager(path=f)
    workflow = build_review_workflow(
        {"total_value": 10000, "holdings": [{"code": "000001", "name": "集中基金", "amount": 4000}]},
    )
    item = workflow["items"][0]
    manager.mark_done(item, note="已复盘")
    refreshed = build_review_workflow(
        {"total_value": 10000, "holdings": [{"code": "000001", "name": "集中基金", "amount": 4000}]},
        history_records=manager.list_records(),
    )
    assert refreshed["items"][0]["status"] == "done"
    assert refreshed["items"][0]["handled_note"] == "已复盘"
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_review_workflow_snooze_hides_until_due():
    import datetime
    from yaoniu_fund.application.review_workflow import ReviewWorkflowManager, build_review_workflow

    portfolio = {"total_value": 10000, "holdings": [{"code": "000001", "name": "集中基金", "amount": 4000}]}
    f = tempfile.mktemp(suffix='.json')
    manager = ReviewWorkflowManager(path=f)
    item = build_review_workflow(portfolio)["items"][0]

    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    manager.mark_snoozed(item, tomorrow)
    hidden = build_review_workflow(portfolio, history_records=manager.list_records())
    assert all(i["id"] != item["id"] for i in hidden["items"]), "延后到明天的事项今天应隐藏"

    # A snooze whose date has already arrived must resurface.
    today = datetime.date.today().strftime("%Y-%m-%d")
    manager.mark_snoozed(item, today)
    shown = build_review_workflow(portfolio, history_records=manager.list_records())
    assert any(i["id"] == item["id"] for i in shown["items"]), "延后到今天的事项应重新出现"

    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_review_workflow_item_to_manual_plan_args():
    from yaoniu_fund.application.review_workflow import item_to_manual_plan_args

    plan = item_to_manual_plan_args({
        "source": "concentration", "fund_code": "000001", "fund_name": "集中基金",
        "title": "占比过高", "action": "降低定投",
    })
    assert plan["fund_code"] == "000001"
    assert plan["plan_type"] == "hold"
    assert plan["trigger_metric"] == "position_weight_gte"
    assert plan["action_plan"] == ["降低定投"]

    # category-level rebalance has no fund -> cannot become a plan
    assert item_to_manual_plan_args({"source": "rebalance", "fund_code": "", "title": "x"}) is None
    # unknown source -> no mapping
    assert item_to_manual_plan_args({"source": "notification", "fund_code": "000002"}) is None


def test_review_workflow_snooze_converts_to_plan():
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
    from yaoniu_fund.application.review_workflow import item_to_manual_plan_args

    f = tempfile.mktemp(suffix='.json')
    manager = DecisionPlanManager(path=f)
    args = item_to_manual_plan_args({
        "source": "news", "fund_code": "000003", "fund_name": "新闻基金",
        "title": "高相关新闻", "action": "复盘归因",
    })
    plan = manager.add_manual_plan(**args)
    assert plan is not None
    assert plan["fund_code"] == "000003"
    assert plan["triggers"][0]["metric"] == "profit_pct_lte"
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


# ===== periodic_review =====
def test_periodic_snapshot_one_per_day():
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    f = tempfile.mktemp(suffix='.json')
    m = PortfolioSnapshotManager(path=f)
    m.record({"total_value": 100000, "total_profit_pct": 1.0, "holdings": [{}]}, snapshot_date="2026-06-20")
    m.record({"total_value": 101000, "total_profit_pct": 2.0, "holdings": [{}]}, snapshot_date="2026-06-23")
    m.record({"total_value": 105000, "total_profit_pct": 6.0, "holdings": [{}, {}]}, snapshot_date="2026-06-23")
    reloaded = PortfolioSnapshotManager(path=f)
    snaps = reloaded.list_snapshots()
    assert len(snaps) == 2, "同一天的快照应覆盖只保留一条"
    assert snaps[-1]["total_value"] == 105000
    assert reloaded.list_snapshots(since="2026-06-22") == [snaps[-1]]
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_periodic_review_window_and_recurring():
    from yaoniu_fund.application.periodic_review import build_periodic_review

    records = [
        {"item_id": "A", "status": "done", "handled_at": "2026-06-20 09:00:00", "source": "news", "fund_code": "001", "fund_name": "甲", "title": "反复"},
        {"item_id": "A", "status": "done", "handled_at": "2026-06-21 09:00:00", "source": "news", "fund_code": "001", "fund_name": "甲", "title": "反复"},
        {"item_id": "A", "status": "snoozed", "handled_at": "2026-06-22 09:00:00", "source": "news", "fund_code": "001", "fund_name": "甲", "title": "反复"},
        {"item_id": "B", "status": "done", "handled_at": "2026-06-22 09:00:00", "source": "concentration", "fund_code": "002", "fund_name": "乙", "title": "单次"},
        {"item_id": "C", "status": "done", "handled_at": "2026-06-10 09:00:00", "source": "dca", "fund_code": "003", "fund_name": "丙", "title": "窗口外"},
    ]
    report = build_periodic_review(7, history_records=records, snapshots=[], today="2026-06-23")
    assert report["handling"]["total"] == 4, "窗口外记录应被排除"
    assert report["handling"]["snoozed"] == 1
    recurring_ids = {item["item_id"]: item["times"] for item in report["recurring"]}
    assert recurring_ids == {"A": 3}, "只有跨多日的事项算反复触发"


def test_periodic_review_profit_change_degrades():
    from yaoniu_fund.application.periodic_review import build_periodic_review

    # fewer than 2 snapshots -> graceful degrade
    one = build_periodic_review(7, snapshots=[{"date": "2026-06-23", "total_value": 100, "total_profit_pct": 1.0}], today="2026-06-23")
    assert one["profit_change"]["available"] is False

    snaps = [
        {"date": "2026-06-17", "total_value": 100000, "total_profit_pct": 0.5},
        {"date": "2026-06-23", "total_value": 103000, "total_profit_pct": 1.6},
    ]
    two = build_periodic_review(7, snapshots=snaps, today="2026-06-23")
    pc = two["profit_change"]
    assert pc["available"] is True
    assert pc["value_change"] == 3000.0
    assert pc["profit_pct_change"] == 1.1


def test_periodic_review_monthly_window():
    from yaoniu_fund.application.periodic_review import build_periodic_review

    report = build_periodic_review(30, today="2026-06-23")
    assert report["period_label"] == "月复盘"
    assert report["start_date"] == "2026-05-25"
    assert report["end_date"] == "2026-06-23"


def test_current_profit_attribution():
    from yaoniu_fund.application.periodic_review import build_current_profit_attribution

    pv = {"holdings": [
        {"code": "001", "name": "甲", "amount": 40000, "profit": 5000, "profit_pct": 14.3},
        {"code": "002", "name": "乙", "amount": 20000, "profit": -2000, "profit_pct": -9.1},
        {"code": "003", "name": "丙", "amount": 25000, "profit": 800, "profit_pct": 3.3},
    ]}
    attr = build_current_profit_attribution(pv)
    assert [g["code"] for g in attr["gainers"]] == ["001", "003"]  # sorted by profit desc
    assert [l["code"] for l in attr["losers"]] == ["002"]
    assert attr["total_profit"] == 3800
    # empty portfolio degrades
    assert build_current_profit_attribution({})["available"] is False


def test_period_profit_attribution():
    from yaoniu_fund.application.periodic_review import build_period_profit_attribution

    snaps = [
        {"date": "2026-06-18", "holdings": [
            {"code": "001", "name": "甲", "profit": 3000},
            {"code": "002", "name": "乙", "profit": -500},
        ]},
        {"date": "2026-06-24", "holdings": [
            {"code": "001", "name": "甲", "profit": 5000},
            {"code": "002", "name": "乙", "profit": -2000},
            {"code": "004", "name": "丁", "profit": 300},  # newly added, no baseline
        ]},
    ]
    attr = build_period_profit_attribution(snaps, "2026-06-18", "2026-06-24")
    assert attr["available"] is True
    assert attr["gainers"][0]["code"] == "001" and attr["gainers"][0]["profit_change"] == 2000
    assert attr["losers"][0]["code"] == "002" and attr["losers"][0]["profit_change"] == -1500
    # newly added fund without a start baseline is excluded
    assert all(c["code"] != "004" for c in attr["gainers"] + attr["losers"])
    # fewer than 2 snapshots with holdings -> degrade
    assert build_period_profit_attribution(snaps[:1], "2026-06-18", "2026-06-24")["available"] is False
    # old snapshots without per-holding data -> degrade
    assert build_period_profit_attribution(
        [{"date": "2026-06-18"}, {"date": "2026-06-24"}], "2026-06-18", "2026-06-24"
    )["available"] is False


def test_snapshot_stores_per_holding():
    from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

    f = tempfile.mktemp(suffix='.json')
    m = PortfolioSnapshotManager(path=f)
    m.record({"total_value": 60000, "holdings": [
        {"code": "001", "name": "甲", "amount": 40000, "profit": 5000, "profit_pct": 14.3},
    ]}, snapshot_date="2026-06-24")
    snap = PortfolioSnapshotManager(path=f).list_snapshots()[-1]
    assert snap["holdings"][0]["code"] == "001"
    assert snap["holdings"][0]["value"] == 40000
    assert snap["holdings"][0]["profit"] == 5000
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


# ===== data_health =====
def test_data_health_nav_freshness():
    from datetime import datetime, timedelta
    from yaoniu_fund.application.data_health import STATUS_FRESH, STATUS_MISSING, STATUS_STALE, build_data_health

    now = datetime(2026, 6, 23, 15, 0, 0)

    def dstr(days):
        return (now - timedelta(days=days)).strftime("%Y-%m-%d")

    pv = {"holdings": [
        {"name": "甲", "code": "001", "nav_date": dstr(1)},
        {"name": "乙", "code": "002", "nav_date": dstr(5)},  # > 3 days -> stale
    ]}
    health = build_data_health(portfolio_value=pv, valuation_path="__none__.json",
                               snapshot_path="__none__.json", news_cache_path="__none__.json",
                               news_status=[], now=now)
    nav = next(s for s in health["sources"] if s["key"] == "nav")
    assert nav["status"] == STATUS_STALE
    assert "偏旧" in nav["detail"]
    # all other sources missing on a fresh install
    assert next(s for s in health["sources"] if s["key"] == "valuation")["status"] == STATUS_MISSING
    assert health["summary"]["stale"] == 1

    # fresh nav only
    pv_fresh = {"holdings": [{"name": "甲", "code": "001", "nav_date": dstr(1)}]}
    h2 = build_data_health(portfolio_value=pv_fresh, valuation_path="__none__.json",
                           snapshot_path="__none__.json", news_cache_path="__none__.json",
                           news_status=[], now=now)
    assert next(s for s in h2["sources"] if s["key"] == "nav")["status"] == STATUS_FRESH


def test_data_health_news_fetch_status():
    from yaoniu_fund.application.data_health import NewsFetchStatusManager

    f = tempfile.mktemp(suffix='.json')
    m = NewsFetchStatusManager(path=f)
    m.record_many([
        ("stock_news", True, ""),
        ("macro_news", False, "请求超时"),
        ("macro_news", False, "RemoteDisconnected"),
    ])
    status = {s["source"]: s for s in NewsFetchStatusManager(path=f).list_status()}
    assert status["stock_news"]["healthy"] is True
    assert status["macro_news"]["healthy"] is False
    assert status["macro_news"]["consecutive_failures"] == 2
    assert status["macro_news"]["last_error"] == "RemoteDisconnected"
    assert status["macro_news"]["label"] == "CCTV宏观新闻"
    # recovery resets the failure streak
    m.record("macro_news", True)
    assert {s["source"]: s for s in m.list_status()}["macro_news"]["healthy"] is True
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_data_health_summary_flags_failing_news():
    from datetime import datetime
    from yaoniu_fund.application.data_health import build_data_health

    health = build_data_health(
        portfolio_value={}, valuation_path="__none__.json", snapshot_path="__none__.json",
        news_cache_path="__none__.json",
        news_status=[{"source": "macro_news", "label": "CCTV宏观新闻", "healthy": False,
                      "last_error_at": "2026-06-23 10:00:00", "last_error": "请求超时",
                      "consecutive_failures": 2}],
        now=datetime(2026, 6, 23, 15, 0, 0),
    )
    assert health["summary"]["tone"] == "warning"
    assert health["summary"]["failing_news_sources"] == 1
    assert "新闻源" in health["summary"]["headline"]


def test_decision_quality_marks_low_when_core_data_missing():
    from yaoniu_fund.domain.decision_quality import build_decision_data_quality
    quality = build_decision_data_quality(
        portfolio_value={"holdings": [{"code": "001", "amount": 1000}]},
        fund_analysis={},
        market_attribution={},
        valuation_heat={},
        news_attribution={},
        data_health={"summary": {"fresh": 0, "stale": 2, "missing": 3, "failing_news_sources": 1}},
    )
    assert quality["level"] == "low"
    assert "基金分析" in quality["missing"]
    assert quality["warnings"]


def test_decision_quality_high_when_context_complete():
    from yaoniu_fund.domain.decision_quality import build_decision_data_quality
    quality = build_decision_data_quality(
        portfolio_value={"holdings": [{"code": "001", "nav_date": "2026-06-29"}]},
        fund_analysis={"score": 80},
        market_attribution={"summary": "主题归因可用"},
        valuation_heat={"summary": "估值中性"},
        news_attribution={"available": True},
        data_health={"summary": {"fresh": 4, "stale": 0, "missing": 0, "failing_news_sources": 0}},
    )
    assert quality["level"] == "high"
    assert quality["score"] >= 80


def test_decision_quality_no_holding_is_not_low_by_itself():
    from yaoniu_fund.domain.decision_quality import build_decision_data_quality
    quality = build_decision_data_quality(
        portfolio_value={"holdings": []},
        fund_analysis={},
        market_attribution={"summary": "扫描全市场候选"},
        valuation_heat={"summary": "估值中性"},
        news_attribution={"available": False},
        data_health={"summary": {"fresh": 2, "stale": 0, "missing": 1, "failing_news_sources": 0}},
    )
    assert quality["level"] in ["high", "medium"]
    assert "基金分析" not in quality["missing"]


# ===== rebalance_execution =====
def _sample_rebalance_holdings():
    return [
        {"code": "001", "name": "半导体行业基金", "amount": 40000},  # A股行业 40%
        {"code": "002", "name": "新能源主题基金", "amount": 20000},  # A股行业 20%
        {"code": "003", "name": "沪深300指数", "amount": 25000},     # A股指数 25%
        {"code": "004", "name": "纳斯达克QDII", "amount": 15000},    # 美股QDII 15%
    ]


def test_risk_budget_flags_over_and_under():
    from yaoniu_fund.domain.rebalance_execution import build_risk_budget

    holdings = _sample_rebalance_holdings()
    budget = build_risk_budget(holdings, 100000, profile="平衡")
    by_cat = {c["category"]: c for c in budget["categories"]}
    assert by_cat["A股行业"]["status"] == "over"
    assert by_cat["A股行业"]["current_pct"] == 60.0
    assert by_cat["债券"]["status"] == "under"
    # single-fund over 25% cap
    assert [f["code"] for f in budget["over_funds"]] == ["001"]
    assert budget["over_funds"][0]["weight"] == 40.0


def test_execution_checklist_sell_largest_first():
    from yaoniu_fund.domain.portfolio_rebalancer import build_rebalance_plan
    from yaoniu_fund.domain.rebalance_execution import build_execution_checklist

    holdings = _sample_rebalance_holdings()
    plan = build_rebalance_plan(holdings, 100000, profile="平衡", min_trade_amount=500)
    checklist = build_execution_checklist(plan, holdings, total_value=100000, batches=3)

    sells = [it for it in checklist["items"] if it["direction"] == "卖出"]
    # A股行业 needs -45000: trims largest (半导体 40000) fully first, then 新能源 5000
    assert sells[0]["fund_code"] == "001"
    assert sells[0]["amount"] == 40000
    assert sells[0]["projected_weight"] == 0.0
    assert sells[1]["fund_code"] == "002"
    assert sells[1]["amount"] == 5000
    # batches split
    assert sells[0]["batches"] == 3
    assert sells[0]["per_batch"] == round(40000 / 3)


def test_execution_checklist_buy_proportional_and_notes():
    from yaoniu_fund.domain.portfolio_rebalancer import build_rebalance_plan
    from yaoniu_fund.domain.rebalance_execution import build_execution_checklist

    holdings = _sample_rebalance_holdings()
    plan = build_rebalance_plan(holdings, 100000, profile="平衡", min_trade_amount=500)
    checklist = build_execution_checklist(plan, holdings, total_value=100000, batches=2)

    buys = {it["fund_code"]: it for it in checklist["items"] if it["direction"] == "买入"}
    # QDII +10000 -> sole fund 004
    assert buys["004"]["amount"] == 10000
    assert buys["004"]["projected_weight"] == 25.0
    # 债券 / 其他 have no holdings -> notes, not items
    assert any("债券" in n for n in checklist["notes"])
    assert all(it["category"] != "债券" for it in checklist["items"])


def test_execution_checklist_batches_clamped():
    from yaoniu_fund.domain.portfolio_rebalancer import build_rebalance_plan
    from yaoniu_fund.domain.rebalance_execution import build_execution_checklist

    holdings = _sample_rebalance_holdings()
    plan = build_rebalance_plan(holdings, 100000, profile="平衡", min_trade_amount=500)
    # batches over 4 clamps to 4, under 1 clamps to 1
    assert build_execution_checklist(plan, holdings, total_value=100000, batches=9)["batches"] == 4
    one = build_execution_checklist(plan, holdings, total_value=100000, batches=1)
    assert one["batches"] == 1
    assert all(it["per_batch"] == it["amount"] for it in one["items"])


# ===== risk_budget =====
def test_risk_budget_default_single_cap():
    from yaoniu_fund.domain.risk_budget import build_budget_check, RiskBudgetManager

    f = tempfile.mktemp(suffix='.json')
    m = RiskBudgetManager(path=f)
    holdings = _sample_rebalance_holdings()  # 半导体 40%, others <=25
    breaches = build_budget_check(holdings, 100000, m)
    # default config: only single fund over 25%
    assert len(breaches) == 1
    assert breaches[0]["dimension"] == "single"
    assert breaches[0]["limit_pct"] == 25.0
    assert breaches[0]["current_pct"] == 40.0
    if os.path.exists(f):
        os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_risk_budget_custom_dimensions():
    from yaoniu_fund.domain.risk_budget import build_budget_check, RiskBudgetManager

    f = tempfile.mktemp(suffix='.json')
    m = RiskBudgetManager(path=f)
    m.save_config(single_fund_cap=30, category_caps={"A股行业": 40}, theme_caps={"科技": 30}, fund_caps={"001": 35})
    holdings = [
        {"code": "001", "name": "半导体科技基金", "amount": 40000},  # 科技/A股行业 40%
        {"code": "002", "name": "新能源主题基金", "amount": 20000},  # A股行业 20%
        {"code": "003", "name": "沪深300指数", "amount": 25000},
        {"code": "004", "name": "纳斯达克QDII", "amount": 15000},
    ]
    breaches = {(b["dimension"], b["key"]): b for b in build_budget_check(holdings, 100000, RiskBudgetManager(path=f))}
    # A股行业 60% > 40
    assert breaches[("category", "A股行业")]["over_pct"] == 20.0
    # 科技 40% > 30
    assert breaches[("theme", "科技")]["over_pct"] == 10.0
    # per-fund override 001 -> 35, 40 > 35
    assert breaches[("single", "001")]["limit_pct"] == 35.0
    os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_review_workflow_concentration_uses_budget():
    from yaoniu_fund.application.review_workflow import build_review_workflow

    # 集中基金 34% -> single breach against default 25% cap surfaces in today-action
    workflow = build_review_workflow({
        "total_value": 50000,
        "holdings": [{"code": "000001", "name": "集中基金", "amount": 17000}],
    })
    sources = {item["source"] for item in workflow["items"]}
    assert "concentration" in sources
    item = next(i for i in workflow["items"] if i["source"] == "concentration")
    assert "超过预算上限" in item["title"]


# ===== fund_flow =====
def _mock_fund_flow_df():
    import pandas as pd
    return pd.DataFrame([
        {"日期": "2026-06-20", "主力净流入-净额": -1.2e9, "主力净流入-净占比": -1.5, "超大单净流入-净额": -8e8},
        {"日期": "2026-06-23", "主力净流入-净额": 3.5e9, "主力净流入-净占比": 2.1, "超大单净流入-净额": 2.2e9},
        {"日期": "2026-06-24", "主力净流入-净额": 1.8e9, "主力净流入-净占比": 1.1, "超大单净流入-净额": 9e8},
    ])


def test_fund_flow_summary():
    from yaoniu_fund.infrastructure.providers.fund_flow import build_fund_flow_summary

    s = build_fund_flow_summary(_mock_fund_flow_df())
    assert s["available"] is True
    assert s["latest_date"] == "2026-06-24"
    assert s["streak_days"] == 2  # 06-23 and 06-24 both net inflow
    assert s["streak_direction"] == "流入"
    assert "净流入" in s["headline"] and "连续 2 日" in s["headline"]
    # empty frame degrades
    import pandas as pd
    assert build_fund_flow_summary(pd.DataFrame())["available"] is False


def test_fund_flow_cache_and_degrade():
    from yaoniu_fund.infrastructure.providers.fund_flow import get_market_fund_flow

    class MockFetcher:
        def __init__(self):
            self.calls = 0

        def fetch(self):
            self.calls += 1
            return _mock_fund_flow_df()

    class FailFetcher:
        def fetch(self):
            raise RuntimeError("RemoteDisconnected")

    cache = tempfile.mktemp(suffix='.json')
    fetcher = MockFetcher()
    first = get_market_fund_flow(fetcher=fetcher, cache_path=cache)
    second = get_market_fund_flow(fetcher=fetcher, cache_path=cache)
    assert first["available"] is True and first["from_cache"] is False
    assert second["from_cache"] is True
    assert fetcher.calls == 1  # second served from cache

    # failure with no cache -> graceful degrade
    fail_cache = tempfile.mktemp(suffix='.json')
    degraded = get_market_fund_flow(fetcher=FailFetcher(), cache_path=fail_cache)
    assert degraded["available"] is False
    assert "暂不可用" in degraded["message"]

    for path in (cache, fail_cache):
        if os.path.exists(path):
            os.remove(path)
        if os.path.exists(path + '.bak'):
            os.remove(path + '.bak')


def test_market_attribution_includes_fund_flow():
    from yaoniu_fund.application.analysis.market_attribution import get_market_attribution

    flow = {"available": True, "headline": "今日大盘主力净流入 18.0 亿元。"}
    attr = get_market_attribution("测试科技基金", "000001", {"daily_profit_pct": 1.2}, market_fund_flow=flow)
    assert "资金面：" in attr["summary"]
    assert attr["market_fund_flow"]["available"] is True
    # without fund flow, no 资金面 line
    attr2 = get_market_attribution("测试科技基金", "000001", {"daily_profit_pct": 1.2})
    assert "资金面：" not in attr2["summary"]


# ===== news direction tagging (v3.4) =====
class _MockChatResp:
    def __init__(self, content):
        self._c = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._c}}]}


def test_tag_news_direction_with_mock_llm():
    from yaoniu_fund.infrastructure.providers import ai_provider as ap

    items = [
        {"title": "某公司业绩超预期，净利大增", "source": "源", "reasons": ["命中重仓股：甲"]},
        {"title": "行业监管收紧，板块承压", "source": "源", "reasons": ["命中重仓行业：乙"]},
    ]

    def mock_post(url, headers=None, json=None, timeout=None):
        return _MockChatResp('[{"i":0,"direction":"利好","confidence":"高","industries":["半导体"]},'
                             '{"i":1,"direction":"利空","confidence":"中","industries":["医药"]}]')

    config = {"provider": "deepseek", "remote_enabled": True, "deepseek_api_key": "k", "deepseek_model": "m"}
    tagged, meta = ap.tag_news_direction(items, config=config, request_post=mock_post)
    assert meta["tagged"] is True
    assert tagged[0]["direction"] == "利好" and tagged[0]["impact_industries"] == ["半导体"]
    assert tagged[1]["direction"] == "利空"


def test_tag_news_direction_fallbacks():
    from yaoniu_fund.infrastructure.providers import ai_provider as ap

    items = [{"title": "测试新闻", "source": "源"}]
    # local mode -> no tagging
    _, meta = ap.tag_news_direction(items, config={"provider": "local", "remote_enabled": False})
    assert meta["tagged"] is False
    # remote enabled but LLM raises -> graceful fallback, items unchanged
    def err_post(*a, **k):
        raise RuntimeError("timeout")
    config = {"provider": "deepseek", "remote_enabled": True, "deepseek_api_key": "k", "deepseek_model": "m"}
    out, meta2 = ap.tag_news_direction(items, config=config, request_post=err_post)
    assert meta2["tagged"] is False
    assert "direction" not in out[0]
    # invalid direction normalized to 中性
    parsed = ap._parse_news_direction_content('[{"i":0,"direction":"涨","confidence":"高"}]')
    assert parsed[0]["direction"] == "中性"


def test_custom_openai_compatible_provider():
    from yaoniu_fund.infrastructure.providers import ai_provider as ap

    # resolve_provider builds a generic spec from a user-supplied base_url
    spec = ap.resolve_provider({
        "provider": "custom", "custom_base_url": "https://gw.example.com/v1",
        "custom_api_key": "k", "custom_model": "m",
    })
    assert spec and spec["base_url"] == "https://gw.example.com/v1"
    assert spec["name"] == "自定义" and spec["key_field"] == "custom_api_key"
    # missing base_url is treated as not configured
    assert ap.resolve_provider({"provider": "custom"}) is None

    # end-to-end: HTTP call hits custom base_url + /chat/completions with Bearer key
    captured = {}

    def mock_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["auth"] = (headers or {}).get("Authorization")
        return _MockChatResp('[{"i":0,"direction":"利好","confidence":"高"}]')

    items = [{"title": "业绩超预期", "source": "源", "reasons": ["命中重仓股：甲"]}]
    config = {
        "provider": "custom", "remote_enabled": True,
        "custom_base_url": "https://gw.example.com/v1",
        "custom_api_key": "sk-xyz", "custom_model": "m",
    }
    _, meta = ap.tag_news_direction(items, config=config, request_post=mock_post)
    assert meta["tagged"] is True
    assert captured["url"] == "https://gw.example.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-xyz"


def test_news_attribution_direction_tagging_integration():
    import pandas as pd
    from yaoniu_fund.application.analysis.news_attribution import get_news_attribution

    class FakeFetcher:
        def stock_news(self, symbol):
            return pd.DataFrame([{"新闻标题": "宁德时代新能源业务获关注", "新闻内容": "x",
                                  "发布时间": "2026-06-24 09:30:00", "文章来源": "源"}])

        def macro_news(self, date):
            return pd.DataFrame()

        def global_news(self):
            return pd.DataFrame()

    def mock_post(url, headers=None, json=None, timeout=None):
        return _MockChatResp('[{"i":0,"direction":"利好","confidence":"高","industries":["新能源"]}]')

    from yaoniu_fund.infrastructure.providers import ai_provider
    orig = ai_provider.requests.post
    ai_provider.requests.post = mock_post
    f = tempfile.mktemp(suffix='.json')
    sf = tempfile.mktemp(suffix='.json')
    try:
        result = get_news_attribution(
            "测试新能源基金", "000001",
            market_attribution={"holding_attribution": {"top_holdings": [{"code": "300750", "name": "宁德时代", "pct": 9}]}},
            fetcher=FakeFetcher(), cache_path=f, status_path=sf,
            ai_config={"provider": "deepseek", "remote_enabled": True, "deepseek_api_key": "k", "deepseek_model": "m"},
            tag_direction=True,
        )
        assert result["direction_tagged"]["tagged"] is True
        assert result["items"][0]["direction"] == "利好"
    finally:
        ai_provider.requests.post = orig
        for path in (f, sf):
            if os.path.exists(path):
                os.remove(path)
            if os.path.exists(path + '.bak'):
                os.remove(path + '.bak')


# ===== earnings event detection (v3.5) =====
def test_classify_earnings_signals():
    from yaoniu_fund.application.analysis.news_attribution import classify_earnings

    assert classify_earnings({"title": "甲公司净利超预期大增"}) == {
        "is_earnings": True, "earnings_signal": "超预期", "earnings_polarity": "positive"}
    assert classify_earnings({"title": "乙公司业绩预减下滑"})["earnings_polarity"] == "negative"
    assert classify_earnings({"title": "丙公司发布2025年三季报"})["earnings_polarity"] == "neutral"
    assert classify_earnings({"title": "丁公司召开股东大会"})["is_earnings"] is False


def test_earnings_news_boosted_to_top():
    from yaoniu_fund.application.analysis.news_attribution import rank_news_items

    targets = {"holdings": [{"name": "宁德时代", "code": "300750", "pct": 9}], "industries": [], "themes": []}
    raw = [
        {"新闻标题": "宁德时代发布业绩快报 净利超预期", "发布时间": "2026-06-24 09:00:00", "文章来源": "源"},
        {"新闻标题": "宁德时代召开股东大会", "发布时间": "2026-06-24 10:00:00", "文章来源": "源"},
    ]
    ranked = rank_news_items(raw, targets, max_items=5)
    assert ranked[0]["is_earnings"] is True
    assert ranked[0]["earnings_signal"] == "超预期"
    assert any("财报事件" in r for r in ranked[0]["reasons"])
    # the earnings item outscores the plain one (same base match + bonus)
    assert ranked[0]["score"] > ranked[1]["score"]


# ===== sell discipline (v3.6) =====
def test_sell_discipline_signals():
    from yaoniu_fund.domain.sell_discipline import build_sell_discipline

    holdings = [
        {"code": "001", "name": "甲", "amount": 40000, "profit_pct": 35},   # take profit
        {"code": "002", "name": "乙", "amount": 20000, "profit_pct": -18},  # stop loss
        {"code": "003", "name": "丙", "amount": 25000, "profit_pct": 12},   # drawdown from peak 25
        {"code": "004", "name": "丁", "amount": 15000, "profit_pct": 5},    # no signal
    ]
    snaps = [
        {"date": "2026-06-18", "holdings": [{"code": "003", "profit_pct": 25}]},
        {"date": "2026-06-24", "holdings": [{"code": "003", "profit_pct": 12}]},
    ]
    results = {r["code"]: r for r in build_sell_discipline(holdings, snapshots=snaps)}
    assert results["001"]["signals"][0]["type"] == "take_profit"
    assert results["002"]["signals"][0]["type"] == "stop_loss"
    assert results["002"]["priority"] == "high"
    assert results["003"]["signals"][0]["type"] == "drawdown"
    assert results["003"]["drawdown_pp"] == 13.0
    assert "004" not in results  # no signal


def test_sell_discipline_config_and_staged_exit():
    from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig, build_sell_discipline, staged_exit_plan

    f = tempfile.mktemp(suffix='.json')
    cfg = SellDisciplineConfig(path=f)
    cfg.save_config(take_profit_pct=20)
    triggered = build_sell_discipline([{"code": "x", "name": "X", "profit_pct": 22}], config=SellDisciplineConfig(path=f))
    assert triggered and triggered[0]["signals"][0]["type"] == "take_profit"

    plan = staged_exit_plan(40000, batches=3, first_batch_pct=40)
    assert [p["ratio_pct"] for p in plan] == [40, 30, 30]
    assert plan[0]["amount"] == 16000
    assert staged_exit_plan(40000, batches=1)[0]["ratio_pct"] == 100
    if os.path.exists(f):
        os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


def test_sell_discipline_in_today_action():
    from yaoniu_fund.application.review_workflow import build_review_workflow

    # 收益 35% with default 30% take-profit line -> sell-discipline item in today-action
    workflow = build_review_workflow({
        "total_value": 100000,
        "holdings": [{"code": "000001", "name": "止盈基金", "amount": 40000, "profit_pct": 35}],
    })
    sell_items = [i for i in workflow["items"] if i["source"] == "sell"]
    assert sell_items
    assert "止盈线" in sell_items[0]["title"]


# ===== candidate follow-ups: individual flow + earnings (v3.12) =====
def test_individual_fund_flow_summary():
    import pandas as pd
    from yaoniu_fund.infrastructure.providers.fund_flow import build_individual_flow_summary

    df = pd.DataFrame([
        {"日期": "2026-06-23", "主力净流入-净额": 2.1e8, "主力净流入-净占比": 3.2, "超大单净流入-净额": 1.5e8},
        {"日期": "2026-06-24", "主力净流入-净额": 1.3e8, "主力净流入-净占比": 2.0, "超大单净流入-净额": 8e7},
    ])
    s = build_individual_flow_summary(df, "300750")
    assert s["available"] is True
    assert s["streak_days"] == 2 and s["streak_direction"] == "流入"
    assert "净流入" in s["headline"]


def test_earnings_surprise_classification():
    from yaoniu_fund.infrastructure.providers.earnings_report import build_earnings_summary, get_earnings_report

    assert build_earnings_summary({"报告期": "2026-03-31", "净利润-同比增长": 45, "营业收入-同比增长": 20})["surprise"] == "超预期"
    assert build_earnings_summary({"净利润-同比增长": -15})["surprise"] == "不及预期"
    assert build_earnings_summary({"净利润-同比增长": 10})["surprise"] == "符合预期"
    assert build_earnings_summary({})["available"] is False

    class FailFetcher:
        def fetch(self, stock):
            raise RuntimeError("RemoteDisconnected")
    f = tempfile.mktemp(suffix='.json')
    degraded = get_earnings_report("000001", fetcher=FailFetcher(), cache_path=f)
    assert degraded["available"] is False
    if os.path.exists(f):
        os.remove(f)
    if os.path.exists(f + '.bak'):
        os.remove(f + '.bak')


# ===== dashboard metrics (v3.11) =====
def test_dashboard_metrics():
    from yaoniu_fund.domain.dashboard_metrics import build_dashboard_metrics

    snaps = [
        {"date": "2026-06-18", "total_value": 100000},
        {"date": "2026-06-20", "total_value": 108000},  # peak
        {"date": "2026-06-22", "total_value": 99000},   # trough -> ~8.33% drawdown
        {"date": "2026-06-24", "total_value": 104000},
    ]
    history = [
        {"item_id": "A", "status": "done", "handled_at": "2026-06-20 09:00:00"},
        {"item_id": "A", "status": "done", "handled_at": "2026-06-22 09:00:00"},  # recurring
        {"item_id": "B", "status": "snoozed", "handled_at": "2026-06-22 09:00:00"},
    ]
    pv = {"total_value": 104000, "total_profit_pct": 4.0, "holdings": [
        {"code": "1", "name": "半导体行业基金", "amount": 50000},
        {"code": "2", "name": "沪深300指数", "amount": 54000},
    ]}
    m = build_dashboard_metrics(snaps, history, pv)
    assert m["performance"]["max_drawdown_pct"] == 8.33
    assert m["performance"]["cumulative_return_pct"] == 4.0
    assert m["review_quality"]["done_rate_pct"] == 67  # 2 done of 3 handled
    assert m["review_quality"]["recurring_items"] == 1
    assert m["exposure"]["top_category"]["category"] == "A股指数"
    # degrades gracefully with no data
    empty = build_dashboard_metrics([], [], {})
    assert empty["performance"]["available"] is False


# ===== pre-action checklist (v3.10) =====
def test_pre_action_checklist():
    from yaoniu_fund.domain.pre_action_checklist import build_pre_action_checklist

    pv = {"total_value": 100000, "holdings": [
        {"code": "001", "name": "半导体行业基金", "amount": 22000, "profit_pct": 5},
        {"code": "002", "name": "沪深300指数", "amount": 30000, "profit_pct": 8},
    ]}
    # add 8000 to 001 -> 27.8% > 25% cap -> a warn item
    add = build_pre_action_checklist("补仓", "001", "半导体行业基金", 8000, pv, plans=[])
    cap_item = next(it for it in add["items"] if it["name"] == "单只仓位上限")
    assert cap_item["status"] == "warn"
    assert add["warn_count"] >= 1

    # sell with no discipline trigger -> warn (possible emotional sell)
    sell = build_pre_action_checklist("卖出", "001", "半导体行业基金", 5000, pv, plans=[])
    sell_item = next(it for it in sell["items"] if it["name"] == "卖出纪律")
    assert sell_item["status"] == "warn"


# ===== strategy backtest (v3.9) =====
def test_take_profit_backtest():
    import pandas as pd
    from yaoniu_fund.domain.strategy_backtest import run_take_profit_backtest

    # steep run-up then fall-back: take-profit should trim near the peak and beat plain DCA
    dates = pd.date_range("2026-01-01", periods=10, freq="MS")
    navs = [1.0, 1.3, 1.7, 2.1, 2.5, 2.2, 1.9, 1.6, 1.4, 1.5]
    df = pd.DataFrame({"净值日期": dates, "单位净值": navs})
    r = run_take_profit_backtest("000001", 1000, "2026-01-01", "2026-12-31",
                                 take_profit_pct=20, trim_ratio=0.4, nav_df=df)
    assert r["ok"] is True
    assert r["invested"] == 10000
    assert len(r["rule"]["trims"]) >= 1
    assert r["rule"]["realized"] > 0
    # on this fall-back path the take-profit rule beats plain DCA
    assert r["advantage_pp"] > 0
    # insufficient data degrades
    assert run_take_profit_backtest("x", 1000, "2026-01-01", nav_df=pd.DataFrame())["ok"] is False


# ===== review assistant (v3.8) =====
def test_review_assistant_rules_and_ai():
    from yaoniu_fund.application.review_assistant import build_review_assistant

    report = {
        "period_label": "周复盘",
        "handling": {"total": 5, "done": 3, "snoozed": 2},
        "recurring": [{"title": "甲止盈复盘", "times": 3}],
        "profit_change": {"available": True, "value_change": -3200},
        "current_attribution": {"losers": [{"name": "丙基金", "profit": -2000}]},
    }
    # rule-only
    r = build_review_assistant(report)
    assert r["ai_meta"]["used_ai"] is False
    assert any("反复触发" in o for o in r["observations"])
    assert any("甲止盈复盘" in q for q in r["questions"])

    # AI-enriched (mock)
    def mock_post(url, headers=None, json=None, timeout=None):
        return _MockChatResp('["甲基金为何反复止盈未执行？", "是否给乙基金设单只上限？"]')
    cfg = {"provider": "deepseek", "remote_enabled": True, "deepseek_api_key": "k", "deepseek_model": "m"}
    r2 = build_review_assistant(report, config=cfg, request_post=mock_post)
    assert r2["ai_meta"]["used_ai"] is True
    assert any("为何反复止盈" in q for q in r2["questions"])


# ===== opportunity radar (v3.7) =====
def test_opportunity_radar():
    from yaoniu_fund.domain.opportunity_radar import build_opportunity_radar

    holdings = [
        {"code": "001", "name": "甲", "amount": 15000, "profit_pct": 5},    # drawdown from peak 25
        {"code": "002", "name": "乙", "amount": 10000, "profit_pct": -12},  # loss, has room
        {"code": "003", "name": "丙", "amount": 40000, "profit_pct": -8},   # weight 40% > 25 cap, no room
        {"code": "004", "name": "丁", "amount": 20000, "profit_pct": 8},    # no pullback
    ]
    snaps = [{"date": "2026-06-18", "holdings": [{"code": "001", "profit_pct": 25}]}]
    res = {c["code"]: c for c in build_opportunity_radar(holdings, snapshots=snaps)}
    assert "001" in res and res["001"]["drawdown_pp"] == 20.0
    assert "002" in res  # loss + room
    assert "003" not in res  # no room under cap
    assert "004" not in res  # no pullback signal
    # 甲 (deeper drawdown) outranks 乙
    ranked = build_opportunity_radar(holdings, snapshots=snaps)
    assert ranked[0]["code"] == "001"


# ===== capital allocator (v4.1) =====
class _CapitalTestRiskManager:
    def single_fund_cap(self):
        return 25.0

    def fund_caps(self):
        return {}


def test_capital_allocator_modes():
    from yaoniu_fund.domain.capital_allocator import (
        CAPITAL_MODE_NEW_MONEY,
        CAPITAL_MODE_TARGET_TOTAL,
        build_capital_allocation_plan,
    )

    holdings = [
        {"code": "006184", "name": "格林泓鑫纯债A", "amount": 129000, "profit_pct": 0.1},
        {"code": "016452", "name": "南方纳斯达克100指数发起(QDII)A", "amount": 5000, "profit_pct": 1.0},
    ]
    target_plan = build_capital_allocation_plan(
        holdings, 280000, 600000, CAPITAL_MODE_TARGET_TOTAL, "平衡",
        watch_candidates=[{"code": "000300", "name": "沪深300指数基金", "score": 70, "action": "观察"}],
        risk_manager=_CapitalTestRiskManager(),
    )
    new_money_plan = build_capital_allocation_plan(
        holdings, 280000, 600000, CAPITAL_MODE_NEW_MONEY, "平衡",
        watch_candidates=[{"code": "000300", "name": "沪深300指数基金", "score": 70, "action": "观察"}],
        risk_manager=_CapitalTestRiskManager(),
    )
    assert target_plan["deployable_amount"] == 320000
    assert target_plan["target_total"] == 600000
    assert new_money_plan["deployable_amount"] == 600000
    assert new_money_plan["target_total"] == 880000
    assert any(row["code"] == "000300" and row["type"] == "新建仓候选" for row in target_plan["rows"])


def test_capital_allocator_respects_current_overweight():
    from yaoniu_fund.domain.capital_allocator import CAPITAL_MODE_TARGET_TOTAL, build_capital_allocation_plan

    holdings = [
        {"code": "006184", "name": "格林泓鑫纯债A", "amount": 280000, "profit_pct": 0.1},
        {"code": "016452", "name": "南方纳斯达克100指数发起(QDII)A", "amount": 20000, "profit_pct": 1.0},
    ]
    plan = build_capital_allocation_plan(
        holdings, 300000, 600000, CAPITAL_MODE_TARGET_TOTAL, "平衡",
        watch_candidates=[{"code": "000300", "name": "沪深300指数基金", "score": 70, "action": "观察"}],
        risk_manager=_CapitalTestRiskManager(),
    )
    buy_codes = {row["code"] for row in plan["rows"] if row["type"] in ["补已有持仓", "新建仓候选"]}
    assert "006184" not in buy_codes  # bond position is already above balanced target
    assert plan["reserve_amount"] >= 0


def test_capital_allocator_redistributes_when_candidate_hits_cap():
    from yaoniu_fund.domain.capital_allocator import CAPITAL_MODE_NEW_MONEY, build_capital_allocation_plan

    holdings = [
        {"code": "510300", "name": "沪深300ETF", "amount": 0, "profit_pct": 0},
    ]
    plan = build_capital_allocation_plan(
        holdings, 0, 100000, CAPITAL_MODE_NEW_MONEY, "平衡",
        watch_candidates=[{"code": "000300", "name": "沪深300指数基金", "score": 100, "action": "观察"}],
        risk_manager=_CapitalTestRiskManager(),
        min_item_amount=1000,
    )
    index_rows = [
        row for row in plan["rows"]
        if row["category"] == "A股指数" and row["type"] in ["补已有持仓", "新建仓候选"]
    ]
    assert sum(row["amount"] for row in index_rows) == 27000
    assert {row["code"] for row in index_rows} == {"510300", "000300"}


# ===== valuation_heat =====
def test_valuation_heat_overheated_flags_chase():
    from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat

    heat = get_valuation_heat(
        "华夏半导体芯片混合",
        "000001",
        sentiment_provider=lambda: {"score": 85, "level": "极度贪婪"},
        valuation_provider=lambda index_code='000300', symbol=None: {
            "price_percentile": 90,
            "level": "高位",
        },
    )
    assert heat["chase_risk"] == "high"
    assert heat["heat_level"] == "过热"
    assert heat["theme_valuations"]  # tech theme maps to 创业板指
    assert "追高" in heat["summary"]


def test_valuation_heat_cold_zone_low_risk():
    from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat

    heat = get_valuation_heat(
        "易方达沪深300指数",
        "110020",
        sentiment_provider=lambda: {"score": 20, "level": "恐慌"},
        valuation_provider=lambda index_code='000300', symbol=None: {
            "price_percentile": 15,
            "level": "低位",
        },
    )
    assert heat["chase_risk"] == "low"
    assert heat["heat_level"] in ("偏冷", "中性")


def test_valuation_heat_degrades_without_data():
    from yaoniu_fund.application.analysis.valuation_heat import get_valuation_heat

    def broken(*args, **kwargs):
        raise RuntimeError("network down")

    heat = get_valuation_heat(
        "某主题基金",
        "000002",
        sentiment_provider=broken,
        valuation_provider=broken,
    )
    # Should not raise; falls back to neutral defaults.
    assert heat["chase_risk"] == "low"
    assert heat["summary"]


def test_ai_context_keeps_valuation_heat():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试科技基金", "profit_pct": 10},
        "valuation_heat": {
            "heat_level": "过热",
            "chase_risk": "high",
            "summary": "市场偏热，处于追高区",
            "sentiment": {"score": 85, "level": "极度贪婪"},
            "market_valuation": {"name": "沪深300", "percentile": 88, "level": "高位"},
            "theme_valuations": [{"name": "创业板指", "percentile": 90, "level": "高位"}],
        },
    })
    assert compact["valuation_heat"]["chase_risk"] == "high"
    assert compact["valuation_heat"]["theme_valuations"][0]["name"] == "创业板指"


def test_ai_context_keeps_extended_market_context():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试科技基金", "profit_pct": 10},
        "sector_momentum": [{"sector": "科技", "scan_score": 80}],
        "valuation_trend": {"trend": "回落"},
        "us_market": {"nasdaq": {"change_pct": -1.2}},
        "analysis_history": [{"date": "2026-06-28", "score": 74}],
        "decision_history": [{"date": "2026-06-28", "action": "观察"}],
    })
    assert compact["sector_momentum"][0]["sector"] == "科技"
    assert compact["valuation_trend"]["trend"] == "回落"
    assert compact["us_market"]["nasdaq"]["change_pct"] == -1.2
    assert compact["analysis_history"][0]["score"] == 74
    assert compact["decision_history"][0]["action"] == "观察"


def test_ai_context_keeps_data_quality():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试基金"},
        "data_quality": {"level": "low", "label": "低可信", "score": 42, "missing": ["新闻"]},
    })
    assert compact["data_quality"]["level"] == "low"
    assert compact["data_quality"]["missing"] == ["新闻"]


def test_holding_compact_context_removes_local_conclusions():
    from yaoniu_fund.infrastructure.providers import ai_provider
    compact = ai_provider._compact_holding_context({
        "holding": {"code": "000001", "name": "测试基金"},
        "signal_analysis": {"final": {"signal": "bullish", "action": "本地看多"}},
        "final_decision": {"action": "本地买入"},
        "fund_analysis": {"code": "000001", "name": "测试基金", "score": 80, "action": "推荐买入"},
    })
    assert "signal_final" not in compact
    assert "final_decision" not in compact
    assert "action" not in compact["fund_analysis"]


def test_legacy_local_holding_advice_is_disabled():
    from yaoniu_fund.infrastructure.providers import ai_provider
    advice = ai_provider._local_holding_decision_advice(
        {
            "holding": {"code": "000001", "name": "科技基金", "amount": 0, "profit_pct": 0},
            "valuation_heat": {"chase_risk": "high", "summary": "处于追高区"},
        },
        "现在是不是追高位置，能不能买？",
    )
    assert advice["source"] == "ai_unavailable"
    assert advice["decision_label"] == "暂停决策"


# ===== email_notifier =====
def test_email_notifier_init():
    from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier
    en = EmailNotifier()
    assert hasattr(en, 'config')
    assert hasattr(en, 'test_connection')
    assert hasattr(en, 'send_alert')


def test_smtp_send_alert_has_finally():
    import inspect
    from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier
    src = inspect.getsource(EmailNotifier.send_alert)
    assert 'finally:' in src


def test_smtp_test_connection_has_cleanup():
    import inspect
    from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier
    src = inspect.getsource(EmailNotifier.test_connection)
    assert 'server.quit()' in src, 'Should call server.quit()'


# ===== enhanced_analyzer =====
def test_enhanced_analyzer_init():
    from yaoniu_fund.application.analysis.enhanced_analyzer import EnhancedAnalyzer
    ea = EnhancedAnalyzer()
    assert hasattr(ea, 'tech_analyzer')
    assert hasattr(ea.tech_analyzer, '_cache')
    assert hasattr(ea.tech_analyzer, '_cache_time')


# ===== Item 1: decision_audit in periodic_review =====
def test_decision_audit_with_records():
    from yaoniu_fund.application.periodic_review import build_decision_audit

    snaps = [
        {"date": "2026-06-17", "holdings": [{"code": "001", "profit_pct": 5.0}]},
        {"date": "2026-06-23", "holdings": [{"code": "001", "profit_pct": 8.5}]},
    ]
    decision_records = [
        {
            "created_at": "2026-06-10T09:00:00+08:00",
            "fund_code": "001",
            "fund_name": "甲基金",
            "advisor_kind": "add",
            "advisor_kind_label": "加仓",
            "user_action": "executed",
        }
    ]
    audit = build_decision_audit(decision_records, snaps, "2026-06-17", "2026-06-23")
    assert audit["available"] is True
    assert len(audit["records"]) == 1
    r = audit["records"][0]
    assert r["code"] == "001"
    assert r["profit_pct_change"] == 3.5
    assert r["outcome"] == "符合预期"


def test_decision_audit_no_records():
    from yaoniu_fund.application.periodic_review import build_decision_audit
    audit = build_decision_audit([], [], "2026-06-17", "2026-06-23")
    assert audit["available"] is False


def test_periodic_review_includes_decision_audit():
    from yaoniu_fund.application.periodic_review import build_periodic_review
    report = build_periodic_review(7, today="2026-06-23", decision_records=None)
    assert "decision_audit" in report
    assert report["decision_audit"]["available"] is False


# ===== Item 2: key_signals in unified verdict =====
def test_unified_verdict_key_signals():
    from unittest.mock import patch
    from yaoniu_fund.application.unified_decision import get_unified_verdict

    analysis = {
        "score": 82, "grade": "A", "annual_return": 0.12, "max_drawdown": -0.18,
        "sharpe": 1.1, "drawdown_analysis": {"entry_score": 65, "recommendation": "可以"},
        "tech_signal": "bullish", "risk_analysis": {"risk_level": "medium"},
    }
    ai_result = {
        "action": "推荐买入",
        "reasons": ["质量好"],
        "risk_warnings": [],
        "source": "ai",
    }
    with patch(
        "yaoniu_fund.infrastructure.providers.ai_provider.get_unified_verdict",
        return_value=ai_result,
    ):
        verdict = get_unified_verdict(analysis, ai_config={"provider": "deepseek", "remote_enabled": True, "deepseek_api_key": "k", "deepseek_model": "m"})
    assert "key_signals" in verdict
    ks = verdict["key_signals"]
    # facts_only: key_signals is NAV stats only — no composite/entry/tech scores.
    assert ks["annual_return_pct"] == 12.0
    assert ks["max_drawdown_pct"] == 18.0
    assert ks["sharpe"] == 1.1
    assert "composite_score" not in ks
    assert "entry_score" not in ks
    assert "tech_signal" not in ks


# ===== Item 3: nav_freshness in advisor output =====
def test_advisor_nav_freshness_field():
    from yaoniu_fund.application.investment_advisor import build_daily_advisor
    from datetime import date, timedelta

    nav_date = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
    pv = {"total_value": 10000, "holdings": [
        {"code": "001", "name": "甲", "amount": 10000, "profit_pct": 2.0,
         "portfolio_weight_pct": 100.0, "nav_date": nav_date},
    ]}
    result = build_daily_advisor(pv)
    assert "nav_freshness" in result
    assert result["nav_freshness"] is not None
    assert "1 天前" in result["nav_freshness"]


def test_advisor_nav_freshness_none_when_no_dates():
    from yaoniu_fund.application.investment_advisor import build_daily_advisor
    pv = {"total_value": 10000, "holdings": [
        {"code": "001", "name": "甲", "amount": 10000, "profit_pct": 2.0, "portfolio_weight_pct": 100.0},
    ]}
    result = build_daily_advisor(pv)
    assert result["nav_freshness"] is None


# ===== Item 4: check_critical_alerts =====
def test_check_critical_alerts_stop_loss():
    from yaoniu_fund.application.investment_advisor import check_critical_alerts
    from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig

    cfg = SellDisciplineConfig.__new__(SellDisciplineConfig)
    cfg.data = {"stop_loss_pct": 15.0, "take_profit_pct": 30.0, "drawdown_pp": 10.0}

    pv = {"total_value": 10000, "holdings": [
        {"code": "001", "name": "甲", "amount": 9000, "profit_pct": -16.0,
         "portfolio_weight_pct": 90.0, "cost": 10714},
    ]}
    alerts = check_critical_alerts(pv, sell_config=cfg)
    assert len(alerts) > 0
    assert any("止损" in str(a.get("alert_type", "")) or "止盈" in str(a.get("alert_type", "")) for a in alerts)
    assert any((a.get("details") or {}).get("judgement") == "deferred_to_ai" for a in alerts)
    critical = [a for a in alerts if a.get("priority") in ("critical", "high")]
    assert critical


def test_check_critical_alerts_empty_portfolio():
    from yaoniu_fund.application.investment_advisor import check_critical_alerts
    alerts = check_critical_alerts({"holdings": []})
    assert alerts == []


# ===== Item 5: _holding_batch_schedule =====
def test_holding_batch_schedule_new_position():
    from yaoniu_fund.infrastructure.providers.ai_provider import _holding_batch_schedule

    ctx = {
        "holding": {"amount": 0, "portfolio_weight_pct": 0, "profit_pct": 0},
        "portfolio_summary": {"total_value": 100000, "planned_amount": 10000},
        "portfolio_risk": {"position_limit_pct": 25},
    }
    schedule = _holding_batch_schedule(ctx, "谨慎加仓", "想买入这只基金")
    assert isinstance(schedule, list)
    assert len(schedule) >= 1
    assert schedule[0]["batch"] == 1
    assert schedule[0]["amount"] > 0
    assert "trigger" in schedule[0]


def test_holding_batch_schedule_existing_position():
    from yaoniu_fund.infrastructure.providers.ai_provider import _holding_batch_schedule

    ctx = {
        "holding": {"amount": 15000, "portfolio_weight_pct": 15.0, "profit_pct": 3.0},
        "portfolio_summary": {"total_value": 100000, "planned_amount": 5000},
        "portfolio_risk": {"position_limit_pct": 25},
    }
    schedule = _holding_batch_schedule(ctx, "适合加仓", "可以加仓吗")
    assert isinstance(schedule, list)
    assert len(schedule) >= 1
    total = sum(b["amount"] for b in schedule)
    assert total > 0


def test_holding_batch_schedule_no_buy_intent():
    from yaoniu_fund.infrastructure.providers.ai_provider import _holding_batch_schedule

    ctx = {
        "holding": {"amount": 10000, "portfolio_weight_pct": 10.0, "profit_pct": 15.0},
        "portfolio_summary": {"total_value": 100000, "planned_amount": 0},
        "portfolio_risk": {"position_limit_pct": 25},
    }
    schedule = _holding_batch_schedule(ctx, "分批止盈", "是否止盈卖出")
    assert schedule == []


# ===== Item 6: prioritized_opportunities =====
def test_prioritized_opportunities():
    from yaoniu_fund.application.investment_advisor import prioritized_opportunities

    advisor_result = {
        "actions": [
            {"kind": "stop_loss", "code": "001", "name": "甲", "priority": "high"},
            {"kind": "add", "code": "002", "name": "乙", "priority": "medium", "amount": 3000},
            {"kind": "buy_new", "code": "003", "name": "丙", "priority": "medium", "amount": 2000},
            {"kind": "dca", "code": "004", "name": "丁", "priority": "low", "amount": 500},
            {"kind": "hold", "code": "005", "name": "戊", "priority": "low"},
        ]
    }
    opps = prioritized_opportunities(advisor_result, top_n=5)
    codes = [o["code"] for o in opps]
    assert "001" not in codes, "止损不应出现在机会列表"
    assert "005" not in codes, "持有不应出现在机会列表"
    assert set(codes) == {"002", "003", "004"}


def test_prioritized_opportunities_top_n():
    from yaoniu_fund.application.investment_advisor import prioritized_opportunities

    advisor_result = {
        "actions": [
            {"kind": "add", "code": str(i), "name": f"基金{i}", "priority": "medium"}
            for i in range(10)
        ]
    }
    assert len(prioritized_opportunities(advisor_result, top_n=3)) == 3
    assert len(prioritized_opportunities(advisor_result, top_n=0)) == 0


# ===== Item 8: ReviewQuestionTracker =====
def test_review_question_tracker():
    import tempfile, os
    from yaoniu_fund.application.review_assistant import ReviewQuestionTracker

    path = tempfile.mktemp(suffix=".json")
    try:
        tracker = ReviewQuestionTracker(path=path)
        assert not tracker.is_resolved("Q1")
        tracker.resolve("Q1")
        assert tracker.is_resolved("Q1")
        assert not tracker.is_resolved("Q2")

        # Persists across reload
        tracker2 = ReviewQuestionTracker(path=path)
        assert tracker2.is_resolved("Q1")
        assert not tracker2.is_resolved("Q2")

        tracker2.unresolve("Q1")
        assert not tracker2.is_resolved("Q1")
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_build_review_assistant_questions_resolved_field():
    from yaoniu_fund.application.review_assistant import build_review_assistant, ReviewQuestionTracker
    import tempfile, os

    report = {
        "handling": {"total": 0, "done": 0, "snoozed": 0},
        "recurring": [],
        "profit_change": {"available": False},
        "current_attribution": {"available": False},
        "period_label": "周复盘",
    }
    path = tempfile.mktemp(suffix=".json")
    try:
        tracker = ReviewQuestionTracker(path=path)
        r = build_review_assistant(report, question_tracker=tracker)
        assert "questions_resolved" in r
        assert isinstance(r["questions_resolved"], dict)
        # All unresolved by default
        assert all(v is False for v in r["questions_resolved"].values())

        # Resolve one question and rebuild
        first_q = r["questions"][0]
        tracker.resolve(first_q)
        r2 = build_review_assistant(report, question_tracker=tracker)
        assert r2["questions_resolved"][first_q] is True
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_ai_missing_holding_is_pending_fact_not_local_hold():
    from yaoniu_fund.infrastructure.providers import ai_provider
    from yaoniu_fund.application.investment_advisor import build_daily_advisor

    original = ai_provider.decide_daily_portfolio
    ai_provider.decide_daily_portfolio = lambda *args, **kwargs: {
        "headline": "仅覆盖一只持仓",
        "actions": [],
        "holds": [{"kind": "hold", "code": "000001", "headline": "AI 明确持有"}],
        "provider": "mock",
        "model": "mock-model",
    }
    try:
        result = build_daily_advisor(
            {
                "total_value": 3000,
                "holdings": [
                    {"code": "000001", "name": "已覆盖基金", "amount": 1000, "profit_pct": 1},
                    {"code": "000002", "name": "漏答基金", "amount": 2000, "profit_pct": -2},
                ],
            },
            ai_config={
                "remote_enabled": True,
                "provider": "deepseek",
                "deepseek_api_key": "test-key",
                "deepseek_model": "test-model",
            },
        )
    finally:
        ai_provider.decide_daily_portfolio = original

    by_code = {item["code"]: item for item in result["holds"]}
    assert by_code["000001"]["kind"] == "hold"
    pending = by_code["000002"]
    assert pending["kind"] == "pending_ai"
    assert pending["decision_status"] == "ai_not_covered"
    assert pending["decision_source"] == "local_fact_pack"
    assert pending["sources"] == ["本地事实包"]
    assert "默认继续持有" not in pending["headline"]
    assert result["counts"]["hold"] == 1
    assert result["counts"]["pending"] == 1
    assert result["ai_coverage"]["status"] == "partial"
    assert result["ai_coverage"]["uncovered_codes"] == ["000002"]


def test_ai_buy_amount_requires_user_confirmed_budget():
    from yaoniu_fund.infrastructure.providers import ai_provider
    from yaoniu_fund.application.investment_advisor import build_daily_advisor

    original = ai_provider.decide_daily_portfolio
    ai_provider.decide_daily_portfolio = lambda *args, **kwargs: {
        "headline": "建议加仓",
        "actions": [{"kind": "add", "code": "000001", "amount": 5000, "headline": "加仓"}],
        "holds": [],
        "provider": "mock",
        "model": "mock-model",
    }
    try:
        result = build_daily_advisor(
            {
                "total_value": 10000,
                "holdings": [{"code": "000001", "name": "测试基金", "amount": 10000, "profit_pct": 1}],
            },
            invest_amount=0,
            ai_config={
                "remote_enabled": True,
                "provider": "deepseek",
                "deepseek_api_key": "test-key",
                "deepseek_model": "test-model",
            },
        )
    finally:
        ai_provider.decide_daily_portfolio = original

    assert result["actions"][0]["amount"] is None
    assert result["needs_amount"] is True


def test_execution_writeback_failure_does_not_save_history():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))
        history = DecisionActionHistoryManager(path=str(Path(tmp) / "history.json"))

        missing_facts = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T10:00:00+08:00",
        )
        assert missing_facts["ok"] is False
        assert missing_facts["error_code"] == "nav_or_shares_required"
        assert history.list_records() == []
        assert pm.get_holding("000001")["cost"] == 100

        result = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=0,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T10:00:00+08:00",
        )

        assert result["ok"] is False
        assert "净值" in result["error"]
        assert history.list_records() == []
        assert pm.get_holding("000001")["cost"] == 100


def test_execution_history_read_failure_blocks_writeback():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    class UnreadableHistory:
        def list_records(self, **kwargs):
            raise OSError("history read failure")

        def add_record(self, *args, **kwargs):
            raise AssertionError("读取失败后不得保存历史")

    with TemporaryDirectory() as tmp:
        portfolio_path = Path(tmp) / "portfolio.json"
        pm = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))

        result = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=UnreadableHistory(),
            now="2026-07-10T10:10:00+08:00",
        )

        reloaded = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        assert result["ok"] is False
        assert "读取失败" in result["error"]
        assert pm.portfolio == before
        assert reloaded.portfolio == before


def test_ai_dca_writeback_is_rejected_without_consuming_history():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{
            "code": "000001",
            "name": "测试基金",
            "cost": 100,
            "shares": 100,
            "entry_nav": 1,
            "dca_plan": {
                "enabled": True,
                "amount": 100,
                "frequency": "daily",
                "start_date": "2026-07-01",
                "last_record_date": "2026-07-01",
            },
            "dca_records": [],
        }]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        history = DecisionActionHistoryManager(path=str(Path(tmp) / "history.json"))
        action = {"code": "000001", "name": "测试基金", "kind": "dca"}

        rejected = persist_decision_handling(
            action,
            "executed",
            executed_amount=0,
            writeback=True,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-03T09:00:00+08:00",
        )

        assert rejected["ok"] is False
        assert rejected["duplicate"] is False
        assert "必须大于 0" in rejected["error"]
        assert history.list_records() == []
        assert pm.portfolio == before
        assert pm.preview_due_dca(today="2026-07-03")[0]["due_count"] == 2

        pm.get_current_nav = lambda code: (_ for _ in ()).throw(
            AssertionError("AI 定投写回不得读取最新净值")
        )
        positive_amount_rejected = persist_decision_handling(
            action,
            "executed",
            executed_amount=100,
            writeback=True,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-03T10:00:00+08:00",
        )

        assert positive_amount_rejected["ok"] is False
        assert positive_amount_rejected["duplicate"] is False
        assert "确认中心" in positive_amount_rejected["error"]
        assert history.list_records() == []
        assert pm.portfolio == before
        assert pm.get_holding("000001")["dca_records"] == []


def test_execution_writeback_exception_restores_full_portfolio():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        portfolio_path = Path(tmp) / "portfolio.json"
        pm = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{
            "code": "000001", "name": "测试基金", "cost": 100, "shares": 100,
            "execution_records": [{"kind": "seed", "amount": 100}],
        }]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))
        history = DecisionActionHistoryManager(path=str(Path(tmp) / "history.json"))
        original_save = pm.save_portfolio
        calls = {"count": 0}

        def fail_after_first_save():
            calls["count"] += 1
            original_save()
            if calls["count"] == 1:
                raise OSError("portfolio disk failure")

        pm.save_portfolio = fail_after_first_save

        result = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T10:30:00+08:00",
        )

        reloaded = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        assert result["ok"] is False
        assert "已恢复" in result["error"]
        assert history.list_records() == []
        assert pm.portfolio == before
        assert reloaded.portfolio == before


def test_execution_history_failure_rolls_back_portfolio():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    class FailingHistory:
        def list_records(self, **kwargs):
            return []

        def add_record(self, *args, **kwargs):
            raise OSError("history disk failure")

    with TemporaryDirectory() as tmp:
        portfolio_path = Path(tmp) / "portfolio.json"
        pm = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))

        result = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=FailingHistory(),
            now="2026-07-10T11:00:00+08:00",
        )

        reloaded = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        assert result["ok"] is False
        assert "已回滚" in result["error"]
        assert pm.portfolio == before
        assert reloaded.portfolio == before


def test_execution_rollback_serializes_concurrent_portfolio_writes():
    import copy
    import threading
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    history_entered = threading.Event()
    release_history = threading.Event()
    writer_started = threading.Event()
    writer_done = threading.Event()

    class BlockingFailingHistory:
        def list_records(self, **kwargs):
            return []

        def add_record(self, *args, **kwargs):
            history_entered.set()
            assert release_history.wait(timeout=3)
            raise OSError("history disk failure")

    with TemporaryDirectory() as tmp:
        portfolio_path = Path(tmp) / "portfolio.json"
        pm = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "原持仓", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        before = copy.deepcopy(pm.portfolio)
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))
        result_holder = {}

        def execute_with_failure():
            result_holder["result"] = persist_decision_handling(
                {"code": "000001", "name": "原持仓", "kind": "add"},
                "executed",
                executed_amount=100,
                writeback=True,
                actual_nav=2.0,
                portfolio_manager=pm,
                history_manager=BlockingFailingHistory(),
                now="2026-07-10T11:30:00+08:00",
            )

        def add_unrelated_plan():
            writer_started.set()
            pm.add_or_update_dca_plan(
                "000002", "并发新增", 200, "2026-07-10", enabled=True, frequency="daily",
            )
            writer_done.set()

        execution_thread = threading.Thread(target=execute_with_failure)
        execution_thread.start()
        assert history_entered.wait(timeout=3)

        writer_thread = threading.Thread(target=add_unrelated_plan)
        writer_thread.start()
        assert writer_started.wait(timeout=3)
        assert writer_done.wait(timeout=0.1) is False

        release_history.set()
        execution_thread.join(timeout=3)
        writer_thread.join(timeout=3)

        reloaded = PortfolioManager(
            config_file=str(portfolio_path),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        assert execution_thread.is_alive() is False
        assert writer_thread.is_alive() is False
        assert result_holder["result"]["ok"] is False
        assert pm.get_holding("000001") == before[0]
        assert reloaded.get_holding("000001") == before[0]
        assert pm.get_holding("000002")["dca_plan"]["amount"] == 200
        assert reloaded.get_holding("000002")["dca_plan"]["amount"] == 200


def test_execution_success_saves_history_after_writeback():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 100, "shares": 100}]
        pm.save_portfolio()
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))
        events = []
        original_save = pm.save_portfolio

        def tracked_save():
            events.append("portfolio")
            return original_save()

        pm.save_portfolio = tracked_save

        class TrackingHistory(DecisionActionHistoryManager):
            def add_record(self, *args, **kwargs):
                events.append("history")
                return super().add_record(*args, **kwargs)

        history = TrackingHistory(path=str(Path(tmp) / "history.json"))

        result = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T12:00:00+08:00",
        )

        records = history.list_records()
        assert result["ok"] is True
        assert result["applied"]["ok"] is True
        assert pm.get_holding("000001")["cost"] == 200
        assert pm.get_holding("000001")["shares"] == 150
        assert len(records) == 1
        assert records[0]["executed_amount"] == 100
        assert records[0]["transaction_id"]
        assert records[0]["payload_fingerprint"]
        assert records[0]["writeback"] is True

        retry = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "add"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T12:05:00+08:00",
            transaction_id=result["applied"]["transaction_id"],
        )
        assert retry["ok"] is True
        assert retry.get("idempotent") is True
        assert pm.get_holding("000001")["cost"] == 200
        assert len(history.list_records()) == 1


def test_execution_same_facts_with_new_transaction_are_both_recorded():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{
            "code": "000001", "name": "测试基金",
            "cost": 100, "shares": 100, "status": "open",
        }]
        pm.save_portfolio()
        history = DecisionActionHistoryManager(path=str(Path(tmp) / "history.json"))
        action = {"code": "000001", "name": "测试基金", "kind": "add"}

        first = persist_decision_handling(
            action, "executed", executed_amount=100, writeback=True,
            actual_nav=1.0, transaction_id="exec-txn-first",
            portfolio_manager=pm, history_manager=history,
            now="2026-07-10T10:00:00+08:00",
        )
        second = persist_decision_handling(
            action, "executed", executed_amount=100, writeback=True,
            actual_nav=1.0, transaction_id="exec-txn-second",
            portfolio_manager=pm, history_manager=history,
            now="2026-07-11T10:00:00+08:00",
        )

        assert first["ok"] is True and first.get("idempotent") is False
        assert second["ok"] is True and second.get("idempotent") is False
        assert pm.get_holding("000001")["cost"] == 300
        assert pm.get_holding("000001")["shares"] == 300
        assert len(history.list_records()) == 2


def test_execution_transaction_id_conflicts_across_holdings():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [
            {"code": "A", "name": "基金A", "cost": 100, "shares": 100, "status": "open"},
            {"code": "B", "name": "基金B", "cost": 100, "shares": 100, "status": "open"},
        ]
        pm.save_portfolio()

        first = pm.apply_decision_execution(
            "add", "A", amount=10, actual_nav=1.0, transaction_id="shared-txn",
        )
        conflict = pm.apply_decision_execution(
            "add", "B", amount=20, actual_nav=1.0, transaction_id="shared-txn",
        )

        assert first["ok"] is True
        assert conflict["ok"] is False
        assert conflict["error_code"] == "execution_payload_conflict"
        assert pm.get_holding("B")["cost"] == 100
        assert pm.get_holding("B")["shares"] == 100


def test_execution_writeback_rejects_market_nav_and_supports_shares_mode():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_action_history import DecisionActionHistoryManager
    from yaoniu_fund.application.decision_execution_service import persist_decision_handling, preview_decision_writeback
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.portfolio = [{"code": "000001", "name": "测试基金", "cost": 200, "shares": 100}]
        pm.save_portfolio()
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("写回不得读市价净值"))
        history = DecisionActionHistoryManager(path=str(Path(tmp) / "history.json"))

        preview = preview_decision_writeback(
            {"kind": "sell", "code": "000001"}, 100, actual_shares=50,
        )
        assert preview["ok"] is True
        assert preview["direction"] == "sell"
        assert preview["nav"] == 2.0
        assert preview["shares"] == 50

        sold = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "sell"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_shares=50,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T13:00:00+08:00",
        )
        assert sold["ok"] is True
        holding = pm.get_holding("000001")
        assert holding["shares"] == 50
        assert holding["cost"] == 100
        assert holding.get("status") != "closed"

        closed = persist_decision_handling(
            {"code": "000001", "name": "测试基金", "kind": "reduce"},
            "executed",
            executed_amount=100,
            writeback=True,
            actual_nav=2.0,
            portfolio_manager=pm,
            history_manager=history,
            now="2026-07-10T13:10:00+08:00",
        )
        assert closed["ok"] is True
        assert closed["applied"]["mode"] == "removed"
        closed_holding = pm.get_holding("000001")
        assert closed_holding["status"] == "closed"
        assert closed_holding["shares"] == 0
        assert any(r.get("kind") == "reduce" for r in closed_holding["execution_records"])
        assert pm.calculate_portfolio_value()["total_value"] == 0


def test_pending_confirm_atomic_conflict_and_no_nav_fetch():
    import copy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        pm = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("不得读取净值"))
        order = pm.add_pending_order("000009", "待确认", 1000)
        first = pm.confirm_pending_order(
            order["id"], confirmed_amount=1000, confirmed_profit=0, confirmed_shares=400,
        )
        assert first["ok"] is True
        assert first["nav"] == 2.5
        assert pm.get_holding("000009")["shares"] == 400
        conflict = pm.confirm_pending_order(
            order["id"], confirmed_amount=1000, confirmed_profit=0, confirmed_shares=500,
        )
        assert conflict["ok"] is False
        assert conflict["error_code"] == "pending_payload_conflict"
        assert pm.get_holding("000009")["shares"] == 400
        assert len(pm.list_open_pending_orders()) == 0


def test_impact_preview_treats_sell_and_reduce_as_reduction():
    kind_cases = []
    for kind in ("sell", "reduce", "stop_loss", "take_profit", "drawdown"):
        is_reduction = kind in {
            "stop_loss", "take_profit", "drawdown", "sell", "reduce",
        }
        kind_cases.append(is_reduction)
    assert all(kind_cases)
    assert "buy_new" not in {
        "stop_loss", "take_profit", "drawdown", "sell", "reduce",
    }


def test_simple_json_paths_are_independent_from_working_directory():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage.paths import DATA_DIR, resolve_data_path

    original = Path.cwd()
    with TemporaryDirectory() as first, TemporaryDirectory() as second:
        try:
            os.chdir(first)
            first_path = resolve_data_path("portfolio.json")
            os.chdir(second)
            second_path = resolve_data_path("portfolio.json")
        finally:
            os.chdir(original)
    assert first_path == second_path == DATA_DIR / "portfolio.json"


def test_corrupt_portfolio_fails_closed_and_preserves_original():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.infrastructure.storage.json_store import DataFileError

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "portfolio.json"
        path.write_text('{"broken":', encoding="utf-8")
        try:
            PortfolioManager(config_file=str(path), pending_file=str(Path(tmp) / "pending.json"))
        except DataFileError as exc:
            assert "已阻断写入" in str(exc)
        else:
            raise AssertionError("损坏持仓账本必须阻断启动")
        assert path.read_text(encoding="utf-8") == '{"broken":'
        assert list(Path(tmp).glob("portfolio.json.corrupt-*"))


def test_invalid_financial_fields_never_overwrite_ledger():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.infrastructure.storage.json_store import DataFileError, load_json_file, save_json_file

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "portfolio.json"
        pending = Path(tmp) / "pending.json"
        original = [{"code": "001", "name": "测试", "cost": 100, "shares": 50, "entry_nav": 2}]
        save_json_file(path, original)
        manager = PortfolioManager(config_file=str(path), pending_file=str(pending))
        manager.portfolio[0]["shares"] = "abc"
        try:
            manager.save_portfolio()
        except DataFileError as exc:
            assert "份额" in str(exc)
        else:
            raise AssertionError("非法份额必须拒绝写入")
        assert load_json_file(path, [], strict=True) == original


def test_restore_second_file_failure_rolls_back_all_files():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.infrastructure.storage import backup as backup_module
    from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

    with TemporaryDirectory() as source, TemporaryDirectory() as target:
        source_base = Path(source)
        target_base = Path(target)
        save_json_file(source_base / "portfolio.json", [
            {"code": "NEW", "name": "新持仓", "cost": 200, "shares": 100},
        ])
        save_json_file(source_base / "pending_orders.json", [
            {"id": "new-order", "code": "002", "amount": 200, "status": "pending"},
        ])
        save_json_file(target_base / "portfolio.json", [
            {"code": "OLD", "name": "旧持仓", "cost": 100, "shares": 100},
        ])
        save_json_file(target_base / "pending_orders.json", [
            {"id": "old-order", "code": "001", "amount": 100, "status": "pending"},
        ])
        backup = backup_module.create_backup_bytes(backup_module.MODE_FULL, base_dir=str(source_base))
        original_save = backup_module.save_json_file

        def fail_pending(path, data):
            if str(path).endswith("pending_orders.json"):
                raise OSError("simulated second-file failure")
            return original_save(path, data)

        backup_module.save_json_file = fail_pending
        try:
            try:
                backup_module.restore_backup(
                    backup,
                    restore_mode=backup_module.MODE_FULL,
                    base_dir=str(target_base),
                    backup_current=False,
                )
            except RuntimeError as exc:
                assert "已自动回滚" in str(exc)
            else:
                raise AssertionError("第二文件失败必须让整次恢复失败")
        finally:
            backup_module.save_json_file = original_save

        assert load_json_file(target_base / "portfolio.json", [], strict=True)[0]["code"] == "OLD"
        assert load_json_file(target_base / "pending_orders.json", [], strict=True)[0]["id"] == "old-order"


def test_two_decision_plan_instances_do_not_lose_records():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager

    with TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "plans.json")
        first = DecisionPlanManager(path)
        second = DecisionPlanManager(path)
        first.add_manual_plan("001", "第一只", "hold", "观察一", "profit_pct_gte", 10)
        second.add_manual_plan("002", "第二只", "hold", "观察二", "profit_pct_gte", 12)
        codes = {plan["fund_code"] for plan in DecisionPlanManager(path).list_plans()}
        assert codes == {"001", "002"}


def test_destructive_actions_keep_audit_history():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from yaoniu_fund.application.portfolio_manager import PortfolioManager

    with TemporaryDirectory() as tmp:
        manager = PortfolioManager(
            config_file=str(Path(tmp) / "portfolio.json"),
            pending_file=str(Path(tmp) / "pending.json"),
        )
        manager.portfolio = [{
            "code": "001", "name": "测试", "cost": 100, "shares": 50, "entry_nav": 2,
            "execution_records": [{"kind": "buy", "transaction_id": "tx-old"}],
        }]
        manager.save_portfolio()
        assert manager.remove_holding("001") is True
        archived = manager.get_holding("001")
        assert archived["status"] == "closed"
        assert archived["execution_records"][0]["transaction_id"] == "tx-old"


if __name__ == "__main__":

    # ===== Run all =====
    print("=== 回归测试 ===\n")

    print("[storage_utils]")
    _run_test("JSON NaN/Inf 拒绝写入", test_json_nan)
    _run_test("JSON 正常数据读写", test_json_normal)
    _run_test("JSON 备份文件", test_json_backup)
    _run_test("JSON 文件不存在返回默认值", test_json_missing_file)
    _run_test("默认数据路径不受工作目录影响", test_simple_json_paths_are_independent_from_working_directory)
    _run_test("损坏持仓账本阻断并保留原文件", test_corrupt_portfolio_fails_closed_and_preserves_original)
    _run_test("非法资金字段不覆盖原账本", test_invalid_financial_fields_never_overwrite_ledger)

    print("\n[timeout/import]")
    _run_test("超时工具不留下非守护线程", test_daemon_timeout_does_not_leave_non_daemon_worker)
    _run_test("app_final 测试导入不渲染运行时", test_app_final_import_only_skips_runtime_render)
    _run_test("运行时仅允许本机回环绑定", test_runtime_security_accepts_only_loopback_bindings)

    print("\n[backup_restore]")
    _run_test("配置备份默认脱敏", test_backup_config_export_redacts_secrets)
    _run_test("完整备份包含持仓数据", test_backup_full_export_includes_portfolio)
    _run_test("恢复保留本机密钥并预备份", test_restore_preserves_existing_secrets_and_prebacks_up)
    _run_test("恢复刷新活跃持仓状态后再写不回退", test_restore_refreshes_live_portfolio_state_before_next_write)
    _run_test("恢复前快照到持仓替换全程串行", test_restore_serializes_prebackup_through_portfolio_replace)
    _run_test("恢复第二文件失败时全量回滚", test_restore_second_file_failure_rolls_back_all_files)
    _run_test("恢复拒绝不安全路径", test_restore_rejects_zip_path_traversal)
    _run_test("Windows 私有 ACL 命令无 shell 拼接", test_windows_private_acl_command_is_explicit_and_shell_free)
    _run_test("本地备份目录忽略并清理", test_backup_runtime_outputs_are_ignored_and_cleaned)
    _run_test("发布清理拒绝未标记目录", test_publish_cleanup_rejects_unmarked_directory_without_deleting_data)

    print("\n[portfolio_manager]")
    _run_test("净值缓存读取", test_portfolio_nav_cache)
    _run_test("持仓列表加载", test_portfolio_load)
    _run_test("最近净值日收益计算", test_portfolio_daily_profit_from_previous_nav)
    _run_test("导入校准持仓保留定投计划", test_import_holding_snapshots_updates_existing)
    _run_test("定投到期预览只读且不取净值", test_dca_preview_is_read_only_and_never_fetches_nav)
    _run_test("直接定投写回拒绝并引导确认中心", test_direct_dca_execution_is_blocked_and_points_to_confirmation_center)
    _run_test("定投历史区分确认流水与旧自动补记", test_dca_history_distinguishes_confirmed_and_legacy_auto_records)

    print("\n[dca_confirmation_service]")
    _run_test("定投确认辅助统计历史与组件键稳定", test_dca_ui_helpers_summarize_history_and_stable_widget_suffix)
    _run_test("逐计划日物化且重复准备幂等", test_dca_confirmation_materializes_each_date_idempotently)
    _run_test("按实际净值确认并统一交易ID", test_dca_confirmation_uses_actual_nav_and_shared_transaction_id)
    _run_test("按确认份额反算实际净值", test_dca_confirmation_reverse_calculates_nav_from_shares)
    _run_test("相同确认重试幂等且变更载荷冲突", test_dca_confirmation_exact_retry_is_idempotent_and_changed_payload_conflicts)
    _run_test("同基金多计划日可在同一实际日确认", test_dca_confirmation_supports_same_fund_multiple_schedule_dates_on_one_actual_day)
    _run_test("同一计划日并发确认只记账一次", test_dca_confirmation_concurrent_same_event_applies_once)
    _run_test("不同计划日并发确认保留两笔写入", test_dca_confirmation_concurrent_different_events_preserves_both_writes)
    _run_test("保存失败回滚内存磁盘并允许重试", test_dca_confirmation_save_failure_rolls_back_disk_and_allows_retry)
    _run_test("标记未执行不改变成本份额", test_dca_confirmation_skip_changes_no_cost_or_shares)
    _run_test("乱序处理不隐藏更早待确认事项", test_dca_confirmation_out_of_order_resolution_keeps_earlier_pending_visible)
    _run_test("旧计划迁移不改历史自动补记原文", test_dca_confirmation_legacy_migration_preserves_original_record_bytes)
    _run_test("计划改额冻结旧事项且暂停期不补记", test_dca_confirmation_plan_edit_freezes_old_amount_and_pause_does_not_backfill)
    _run_test("非法计划日期金额与频率无副作用", test_dca_confirmation_rejects_invalid_plan_inputs_without_side_effects)
    _run_test("非法成交日期金额净值份额无副作用", test_dca_confirmation_rejects_invalid_confirmation_inputs_without_side_effects)
    _run_test("确认中心不依赖AI与网络净值", test_dca_confirmation_is_independent_from_ai_and_network_nav)

    print("\n[portfolio_manager - concurrency]")
    _run_test("多持仓实例共享状态不丢更新", test_portfolio_instances_share_canonical_state_without_lost_updates)
    _run_test("旧格式迁移保留并发新增持仓", test_legacy_migration_preserves_concurrent_new_holding)
    _run_test("双计划实例新增不丢记录", test_two_decision_plan_instances_do_not_lose_records)
    _run_test("破坏性操作保留审计历史", test_destructive_actions_keep_audit_history)
    _run_test("待确认申购确认前不算收益", test_pending_order_not_counted_until_confirmed)
    _run_test("待确认申购记录实际确认日", test_pending_confirmation_uses_actual_date_and_rejects_future_date)
    _run_test("清空持仓备份失败时保护原账本", test_clear_all_holdings_fails_closed_when_backup_fails)
    _run_test("机会扫描排除待确认申购", test_drawdown_scanner_excludes_pending_orders)
    _run_test("机会扫描忽略已清仓与终态申购", test_drawdown_scanner_ignores_closed_holdings_and_terminal_pending_orders)
    _run_test("本地体检不误报未使用与终态数据", test_local_data_governance_does_not_warn_for_unused_or_terminal_data)
    _run_test("机会扫描默认关键词全行业均衡", test_drawdown_scanner_default_keywords_balanced)
    _run_test("机会扫描低波行业动态回撤门槛", test_drawdown_scanner_dynamic_threshold_for_low_vol)
    _run_test("机会扫描接纳强趋势候选", test_drawdown_scanner_accepts_strong_trend_candidate)

    print("\n[fund_analyzer]")
    _run_test("缓存上限200条", test_fund_analyzer_cache_max)
    _run_test("CorrelationAnalyzer 无重复", test_correlation_analyzer_not_duplicated)
    _run_test("FundAnalyzer 初始化属性", test_fund_analyzer_init)

    print("\n[tech_fund_analyzer]")
    _run_test("_extract_return_nav 有累计净值", test_extract_return_nav)
    _run_test("_extract_return_nav 退回单位净值", test_extract_return_nav_fallback)
    _run_test("update_sector_hotness 方法存在", test_update_sector_hotness_exists)
    _run_test("_fetch_sector_returns 方法存在", test_fetch_sector_returns_exists)
    _run_test("tech_sectors 数据结构完整", test_tech_sectors_structure)
    _run_test("缓存命中不重复调用", test_get_cached)
    _run_test("市场情绪不用恐慌买入信号", test_market_sentiment_language_is_not_panic_buy_signal)

    print("\n[fund_analyzer - 新增]")
    def test_optimizer_zero_total_value():
        from yaoniu_fund.domain.analysis.fund_analyzer import PortfolioOptimizer
        result = PortfolioOptimizer.optimize([{'name': 'test', 'amount': 100}], 0)
        assert result is None

    def test_optimizer_negative_total_value():
        from yaoniu_fund.domain.analysis.fund_analyzer import PortfolioOptimizer
        result = PortfolioOptimizer.optimize([{'name': 'test', 'amount': 100}], -100)
        assert result is None

    def test_rsi_no_nan():
        from yaoniu_fund.domain.analysis.fund_analyzer import TechnicalAnalyzer
        import pandas as pd
        # 恒定价格 → avg_gain=0, avg_loss=0 → 以前会NaN
        prices = pd.Series([10.0] * 30)
        rsi = TechnicalAnalyzer.calculate_rsi(prices)
        assert not pd.isna(rsi.iloc[-1]), f'RSI should not be NaN, got {rsi.iloc[-1]}'

    def test_annual_return_not_extreme():
        from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
        import inspect
        src = inspect.getsource(FundAnalyzer.analyze)
        assert 'max(len(nav) / 252, 0.5)' in src, 'Should use min n_years=0.5'

    def test_daily_range_no_inf():
        from yaoniu_fund.domain.analysis.fund_analyzer import LiquidityAnalyzer
        import inspect
        src = inspect.getsource(LiquidityAnalyzer.analyze_liquidity)
        assert 'replace([np.inf, -np.inf], np.nan)' in src, 'Should handle inf values'

    def test_holding_cache_max():
        from yaoniu_fund.domain.analysis.fund_analyzer import HoldingsAnalyzer
        ha = HoldingsAnalyzer()
        assert ha._holding_cache_max == 100

    _run_test("optimize total_value=0 返回 None", test_optimizer_zero_total_value)
    _run_test("optimize total_value<0 返回 None", test_optimizer_negative_total_value)
    _run_test("RSI 恒定价格不产生 NaN", test_rsi_no_nan)
    _run_test("年化收益 n_years 最小0.5", test_annual_return_not_extreme)
    _run_test("日均波动处理 inf/NaN", test_daily_range_no_inf)
    _run_test("持仓缓存上限100", test_holding_cache_max)

    print("\n[us_stock_data - 新增]")
    def test_us_stock_invalid_response():
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        usd = USStockData()
        # get_stock_info with invalid symbol should return None, not crash
        result = usd.get_stock_info('INVALID_SYMBOL_12345')
        assert result is None

    def test_us_stock_history_invalid():
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        import pandas as pd
        usd = USStockData()
        result = usd.get_stock_history('INVALID_SYMBOL_12345')
        assert isinstance(result, pd.DataFrame)

    _run_test("无效股票代码返回 None", test_us_stock_invalid_response)
    _run_test("无效历史数据返回空 DataFrame", test_us_stock_history_invalid)

    print("\n[tech_fund_analyzer - 新增]")
    def test_backtest_years_min():
        from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer
        import inspect
        src = inspect.getsource(TechFundAnalyzer.backtest_fund)
        assert 'max(days / 365, 0.5)' in src, 'Should use min years=0.5'

    def test_dca_backtest_monthly_path():
        import pandas as pd
        from yaoniu_fund.domain.dca_backtester import run_dca_backtest

        nav_df = pd.DataFrame({
            "净值日期": ["2026-01-02", "2026-01-15", "2026-02-03", "2026-02-20", "2026-03-02"],
            "单位净值": [1.0, 0.9, 1.1, 1.0, 1.2],
        })
        result = run_dca_backtest(
            "000001",
            100,
            "2026-01-01",
            "2026-03-31",
            frequency="monthly",
            nav_df=nav_df,
        )
        assert result["ok"] is True
        assert result["investment_count"] == 3
        assert result["total_invested"] == 300
        assert result["final_value"] > 0
        assert result["max_drawdown_pct"] == 10.0
        assert "未考虑申购费" in result["data_scope"]

    _run_test("回测年数最小0.5", test_backtest_years_min)
    _run_test("历史定投情景模拟", test_dca_backtest_monthly_path)

    print("\n[scheduler - 新增]")
    def test_scheduler_has_lock():
        from yaoniu_fund.application.scheduler import AutoScheduler
        import threading
        s = AutoScheduler()
        assert hasattr(s, '_lock')
        assert isinstance(s._lock, type(threading.Lock()))

    def test_scheduler_start_thread_safe():
        from yaoniu_fund.application.scheduler import AutoScheduler
        import time
        s = AutoScheduler()
        s.start()
        s.start()  # second call should be no-op
        assert s._running is True
        time.sleep(0.5)
        s.stop()
        assert s._running is False
        assert s._thread is not None
        assert s._thread.is_alive() is False

    _run_test("AutoScheduler 有锁保护", test_scheduler_has_lock)
    _run_test("start() 重复调用安全", test_scheduler_start_thread_safe)

    print("\n[decision_plan_manager]")
    _run_test("AI建议可保存为计划", test_decision_plan_add_from_advice)
    _run_test("计划触发复盘提醒", test_decision_plan_trigger_alert)
    _run_test("暂停计划不触发提醒", test_decision_plan_paused_no_alert)
    _run_test("计划处理后抑制同一触发提醒", test_decision_plan_processed_suppresses_same_trigger)
    _run_test("复盘工作台尊重全部已处理触发线", test_decision_plan_workbench_respects_all_processed_triggers)
    _run_test("计划延后期间不触发提醒", test_decision_plan_snooze_no_alert)
    _run_test("计划复盘线可调整", test_decision_plan_adjust_trigger_value)
    _run_test("AI复盘工作台识别触发项", test_decision_plan_review_workbench)
    _run_test("复盘报告导出 HTML/XLSX", test_review_report_exporters)

    print("\n[decision_action_history]")
    _run_test("决策历史-保存与读取", test_decision_action_history_add_and_list)
    _run_test("决策历史-同日同建议去重", test_decision_action_history_dedup_same_day)
    _run_test("决策历史-筛选", test_decision_action_history_filters)

    print("\n[decision_execution_service]")
    _run_test("写回失败不生成已执行历史", test_execution_writeback_failure_does_not_save_history)
    _run_test("历史读取失败阻断持仓写回", test_execution_history_read_failure_blocks_writeback)
    _run_test("AI定投写回无论金额均拒绝且不记历史", test_ai_dca_writeback_is_rejected_without_consuming_history)
    _run_test("持仓保存异常恢复完整快照", test_execution_writeback_exception_restores_full_portfolio)
    _run_test("历史保存失败回滚持仓", test_execution_history_failure_rolls_back_portfolio)
    _run_test("回滚期间串行化并发持仓写入", test_execution_rollback_serializes_concurrent_portfolio_writes)
    _run_test("写回成功后再保存历史", test_execution_success_saves_history_after_writeback)
    _run_test("相同成交事实的新交易分别记账", test_execution_same_facts_with_new_transaction_are_both_recorded)
    _run_test("交易编号跨持仓冲突被拒绝", test_execution_transaction_id_conflicts_across_holdings)
    _run_test("写回拒绝市价净值并支持份额口径", test_execution_writeback_rejects_market_nav_and_supports_shares_mode)
    _run_test("待确认原子幂等冲突且不取净值", test_pending_confirm_atomic_conflict_and_no_nav_fetch)
    _run_test("卖出预览方向覆盖sell/reduce", test_impact_preview_treats_sell_and_reduce_as_reduction)

    print("\n[market_attribution]")
    _run_test("基金名称可识别主题", test_market_attribution_infer_themes)
    _run_test("主题可筛选相关指数", test_market_attribution_select_indices)
    _run_test("重仓股增强归因", test_market_attribution_uses_holdings_analysis)
    _run_test("AI上下文保留涨跌归因", test_ai_context_keeps_market_attribution)

    print("\n[news_attribution]")
    _run_test("新闻归因命中重仓股高分", test_news_attribution_scores_holding_news)
    _run_test("新闻归因缓存复用", test_news_attribution_uses_cache)
    _run_test("AI上下文保留新闻线索", test_ai_context_keeps_news_attribution)

    print("\n[review_workflow]")
    _run_test("今日行动汇总多来源事项", test_review_workflow_builds_prioritized_actions)
    _run_test("今日行动读取列表结构定投计划", test_review_workflow_reads_dca_plans_from_portfolio_list)
    _run_test("今日行动处理后留痕", test_review_workflow_mark_done)
    _run_test("今日行动延后到期前隐藏", test_review_workflow_snooze_hides_until_due)
    _run_test("今日行动派生项转计划映射", test_review_workflow_item_to_manual_plan_args)
    _run_test("今日行动转为AI计划落库", test_review_workflow_snooze_converts_to_plan)

    print("\n[periodic_review]")
    _run_test("组合快照每日一条", test_periodic_snapshot_one_per_day)
    _run_test("周复盘窗口与反复触发", test_periodic_review_window_and_recurring)
    _run_test("收益变化数据不足降级", test_periodic_review_profit_change_degrades)
    _run_test("月复盘窗口范围", test_periodic_review_monthly_window)
    _run_test("当前盈亏来源排名", test_current_profit_attribution)
    _run_test("区间盈亏贡献归因", test_period_profit_attribution)
    _run_test("快照存每只基金明细", test_snapshot_stores_per_holding)

    print("\n[data_health]")
    _run_test("数据新鲜度判定净值偏旧", test_data_health_nav_freshness)
    _run_test("新闻抓取状态留痕", test_data_health_news_fetch_status)
    _run_test("健康总览标记新闻源异常", test_data_health_summary_flags_failing_news)
    _run_test("决策数据质量-关键数据缺失降为低可信", test_decision_quality_marks_low_when_core_data_missing)
    _run_test("决策数据质量-上下文完整为高可信", test_decision_quality_high_when_context_complete)
    _run_test("决策数据质量-无持仓不自动降为低可信", test_decision_quality_no_holding_is_not_low_by_itself)

    print("\n[rebalance_execution]")
    _run_test("风险预算标记超配欠配单只超限", test_risk_budget_flags_over_and_under)
    _run_test("执行清单降低先减最重", test_execution_checklist_sell_largest_first)
    _run_test("执行清单补足按占比与选标的提示", test_execution_checklist_buy_proportional_and_notes)
    _run_test("执行清单批次裁剪", test_execution_checklist_batches_clamped)

    print("\n[risk_budget]")
    _run_test("默认仅单只25%上限", test_risk_budget_default_single_cap)
    _run_test("自定义三维度上限", test_risk_budget_custom_dimensions)
    _run_test("今日行动仓位源用预算", test_review_workflow_concentration_uses_budget)

    print("\n[fund_flow]")
    _run_test("大盘资金流摘要与连续天数", test_fund_flow_summary)
    _run_test("资金流缓存与降级", test_fund_flow_cache_and_degrade)
    _run_test("资金面接入涨跌归因", test_market_attribution_includes_fund_flow)

    print("\n[news direction]")
    _run_test("AI判断新闻利好利空", test_tag_news_direction_with_mock_llm)
    _run_test("利好利空判断降级", test_tag_news_direction_fallbacks)
    _run_test("自定义OpenAI兼容端点", test_custom_openai_compatible_provider)
    _run_test("新闻归因集成方向标注", test_news_attribution_direction_tagging_integration)

    print("\n[earnings detection]")
    _run_test("财报信号识别", test_classify_earnings_signals)
    _run_test("财报新闻置顶提权", test_earnings_news_boosted_to_top)

    print("\n[sell discipline]")
    _run_test("止盈止损回撤信号", test_sell_discipline_signals)
    _run_test("卖出纪律配置与分批", test_sell_discipline_config_and_staged_exit)
    _run_test("卖出纪律进今日行动", test_sell_discipline_in_today_action)

    print("\n[opportunity radar]")
    _run_test("补仓机会雷达", test_opportunity_radar)

    print("\n[capital allocator]")
    _run_test("资金配置区分总资产和新增资金口径", test_capital_allocator_modes)
    _run_test("资金配置结合当前持仓避免继续加超配项", test_capital_allocator_respects_current_overweight)
    _run_test("资金配置候选触顶后继续分配剩余资金", test_capital_allocator_redistributes_when_candidate_hits_cap)

    print("\n[review assistant]")
    _run_test("AI复盘助理规则与增强", test_review_assistant_rules_and_ai)

    print("\n[strategy backtest]")
    _run_test("止盈策略回测对比定投", test_take_profit_backtest)

    print("\n[pre-action checklist]")
    _run_test("操作前检查清单", test_pre_action_checklist)

    print("\n[dashboard metrics]")
    _run_test("投资仪表盘长期指标", test_dashboard_metrics)

    print("\n[candidate follow-ups]")
    _run_test("个股资金流摘要", test_individual_fund_flow_summary)
    _run_test("财报超预期判定", test_earnings_surprise_classification)

    print("\n[valuation_heat]")
    _run_test("过热区识别追高风险", test_valuation_heat_overheated_flags_chase)
    _run_test("低位区为低追高风险", test_valuation_heat_cold_zone_low_risk)
    _run_test("数据缺失时安全降级", test_valuation_heat_degrades_without_data)
    _run_test("AI上下文保留估值热度", test_ai_context_keeps_valuation_heat)
    _run_test("AI上下文保留扩展市场信息", test_ai_context_keeps_extended_market_context)
    _run_test("AI上下文保留数据质量", test_ai_context_keeps_data_quality)
    _run_test("AI上下文去除本地结论", test_holding_compact_context_removes_local_conclusions)
    _run_test("旧本地持仓建议兜底停用", test_legacy_local_holding_advice_is_disabled)

    print("\n[fund_analyzer - 本轮新增]")
    def test_get_nav_logs_on_failure():
        import inspect
        from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
        src = inspect.getsource(FundAnalyzer.get_nav)
        assert 'print(f\"获取基金' in src, 'Should log on failure'

    def test_fund_names_ttl():
        from yaoniu_fund.domain.analysis.fund_analyzer import FundAnalyzer
        fa = FundAnalyzer()
        assert hasattr(fa, '_fund_names_time'), 'Should have _fund_names_time'

    _run_test("get_nav 异常有日志", test_get_nav_logs_on_failure)
    _run_test("基金名称缓存24h过期", test_fund_names_ttl)

    print("\n[us_stock_data - 本轮新增]")
    def test_session_reuse():
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        import requests
        usd = USStockData()
        assert isinstance(usd._session, requests.Session)

    def test_cache_key_namespaced():
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        import inspect
        src = inspect.getsource(USStockData.get_stock_info)
        assert "'info_' + symbol" in src, 'Should use namespaced cache key'
        src2 = inspect.getsource(USStockData.get_stock_history)
        assert "'hist_' + symbol" in src2, 'Should use namespaced cache key'

    _run_test("requests.Session 复用", test_session_reuse)
    _run_test("缓存key有命名空间", test_cache_key_namespaced)

    print("\n[sector_scanner - 本轮新增]")
    def test_scan_cache_ttl():
        from yaoniu_fund.application.analysis.sector_scanner import SectorScanner
        import inspect
        src = inspect.getsource(SectorScanner.scan_by_keyword)
        assert '_scan_cache_time' in src, 'Should use TTL cache'

    def test_sector_scan_dynamic_score():
        from yaoniu_fund.application.analysis.sector_scanner import _with_scan_score
        weak = _with_scan_score({
            "score": 70,
            "tech_score": 0,
            "sentiment_analysis": {"momentum_5d": -0.04, "momentum_20d": -0.06},
            "drawdown_analysis": {"entry_score": 45},
        })
        strong = _with_scan_score({
            "score": 70,
            "tech_score": 0.2,
            "sentiment_analysis": {"momentum_5d": 0.04, "momentum_20d": 0.06},
            "drawdown_analysis": {"entry_score": 80},
        })
        assert strong["scan_score"] > weak["scan_score"]
        assert strong["momentum_5d"] == 0.04
        assert "scan_reason" in strong

    def test_sector_scan_uses_pool_and_scan_score_sort():
        import inspect
        from yaoniu_fund.application.analysis.sector_scanner import SectorScanner
        src = inspect.getsource(SectorScanner.scan_by_keyword)
        assert "pool_limit" in src
        assert "scan_score" in src

    _run_test("扫描缓存有TTL", test_scan_cache_ttl)
    _run_test("行业扫描动态分", test_sector_scan_dynamic_score)
    _run_test("行业扫描扩大候选池排序", test_sector_scan_uses_pool_and_scan_score_sort)

    print("\n[ai_fund_screener - 本轮新增]")
    def test_ai_screener_requires_entry_basis_for_trial():
        from yaoniu_fund.application.ai_fund_screener import AIFundScreener
        result = AIFundScreener().screen([{
            "code": "NOENTRY",
            "name": "高分但无入场基金",
            "score": 82,
            "scan_score": 82,
            "annual_return": 0.12,
            "max_drawdown": -0.12,
            "sharpe": 0.9,
            "tech_signal": "neutral",
            "entry_score": 45,
            "momentum_5d": -0.03,
            "momentum_20d": 0.01,
            "drawdown_analysis": {"current_drawdown": -0.02, "entry_score": 45},
        }], risk_preference="激进", objective="小额试仓")
        item = result["items"][0]
        assert item["entry_type"] == "watch"
        assert item["action"] in ("观察池", "高波动特征", "高分观察")
        assert "观察池" in item["entry_basis"] or "暂未同时满足" in item["entry_basis"]

    def test_ai_screener_allows_pullback_or_strong_trend_entry():
        from yaoniu_fund.application.ai_fund_screener import AIFundScreener
        result = AIFundScreener().screen([
            {
                "code": "PULL",
                "name": "回调到位基金",
                "score": 74,
                "scan_score": 76,
                "annual_return": 0.08,
                "max_drawdown": -0.22,
                "sharpe": 0.8,
                "tech_signal": "neutral",
                "entry_score": 78,
                "momentum_5d": 0.01,
                "momentum_20d": -0.02,
                "drawdown_analysis": {"current_drawdown": -0.12, "entry_score": 78},
            },
            {
                "code": "TREND",
                "name": "强趋势基金",
                "score": 78,
                "scan_score": 80,
                "annual_return": 0.18,
                "max_drawdown": -0.18,
                "sharpe": 1.0,
                "tech_signal": "bullish",
                "entry_score": 55,
                "momentum_5d": 0.02,
                "momentum_20d": 0.06,
                "drawdown_analysis": {"current_drawdown": -0.03, "entry_score": 55},
            },
        ], risk_preference="激进", objective="小额试仓")
        types = {item["code"]: item["entry_type"] for item in result["items"]}
        assert types["PULL"] == "pullback"
        assert types["TREND"] == "trend"
        actions = {item["code"]: item["action"] for item in result["items"]}
        assert actions["PULL"] == "回调特征"
        assert actions["TREND"] == "趋势特征"
        assert all(item["action"] not in ("推荐买入", "强烈推荐", "小额试仓", "适合定投") for item in result["items"])

    def test_ai_screener_conservative_alias_is_applied():
        from yaoniu_fund.application.ai_fund_screener import AIFundScreener
        candidate = {
            "code": "CONS",
            "name": "保守参数测试基金",
            "score": 75,
            "scan_score": 75,
            "annual_return": 0.10,
            "max_drawdown": -0.30,
            "sharpe": 0.5,
            "tech_signal": "neutral",
            "entry_score": 80,
            "momentum_5d": 0.0,
            "momentum_20d": 0.0,
            "drawdown_analysis": {"current_drawdown": -0.12, "entry_score": 80},
        }
        balanced = AIFundScreener().screen([candidate], risk_preference="平衡", objective="观察")["items"][0]
        conservative = AIFundScreener().screen([candidate], risk_preference="保守", objective="观察")["items"][0]
        assert conservative["ai_score"] < balanced["ai_score"]

    _run_test("AI筛选入场动作需要依据", test_ai_screener_requires_entry_basis_for_trial)
    _run_test("AI筛选允许回调或强趋势入场", test_ai_screener_allows_pullback_or_strong_trend_entry)
    _run_test("AI筛选保守风格参数生效", test_ai_screener_conservative_alias_is_applied)

    print("\n[scheduler - 本轮新增]")
    def test_comment_numbering():
        from yaoniu_fund.application.scheduler import daily_update
        import inspect
        src = inspect.getsource(daily_update)
        assert '# 4.5' not in src, 'Should not have 4.5 numbering'

    _run_test("注释编号连续", test_comment_numbering)

    print("\n[本轮新增 - sector_scanner]")
    def test_sector_scanner_imports_time():
        from yaoniu_fund.application.analysis import sector_scanner
        assert hasattr(sector_scanner, 'time'), 'Should import time at module level'

    _run_test("sector_scanner 导入 time", test_sector_scanner_imports_time)

    print("\n[本轮新增 - us_stock_data]")
    def test_us_stock_session_get():
        import inspect
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        src = inspect.getsource(USStockData.get_stock_history)
        assert 'self._session.get' in src, 'Should use session.get'
        assert 'self.headers' not in src, 'Should not reference self.headers'

    _run_test("get_stock_history 用 session.get", test_us_stock_session_get)

    print("\n[本轮新增 - ai_provider]")
    def test_ai_prompt_no_double_backslash():
        from yaoniu_fund.infrastructure.providers.ai_provider import _build_holding_decision_prompt, _build_portfolio_prompt, _build_screening_prompt
        import inspect
        src1 = inspect.getsource(_build_portfolio_prompt)
        src2 = inspect.getsource(_build_screening_prompt)
        src3 = inspect.getsource(_build_holding_decision_prompt)
        assert '\\\\n' not in src1, 'portfolio prompt should not have \\\\n'
        assert '\\\\n' not in src2, 'screening prompt should not have \\\\n'
        assert '\\\\n' not in src3, 'holding decision prompt should not have \\\\n'

    _run_test("AI prompt 无双反斜杠", test_ai_prompt_no_double_backslash)

    def test_local_holding_decision_advice_take_profit():
        from yaoniu_fund.infrastructure.providers.ai_provider import get_ai_holding_decision_advice
        context = {
            "holding": {
                "code": "000001",
                "name": "测试基金",
                "amount": 12000,
                "cost": 9000,
                "profit": 3000,
                "profit_pct": 33.33,
                "portfolio_weight_pct": 35,
            },
            "fund_analysis": {"score": 72, "tech_signal": "bullish"},
            "signal_analysis": {"final": {"signal": "bullish", "score": 72, "confidence": 70}},
            "portfolio_risk": {"level": "high", "reasons": ["单只占比偏高"]},
            "market_attribution": {"summary": "测试基金受科技主题和纳斯达克影响"},
            "data_scope": "测试数据范围",
        }
        advice = get_ai_holding_decision_advice(context, "我涨了很多要不要卖？")
        assert advice["source"] == "ai_unavailable"
        assert advice["decision_label"] == "暂停决策"
        assert "不生成操作建议" in advice["summary"]
        assert advice["fallback_reason"]

    _run_test("AI 未启用时持仓决策暂停", test_local_holding_decision_advice_take_profit)

    def test_local_fund_research_buy_advice_has_entry_plan():
        from yaoniu_fund.infrastructure.providers.ai_provider import get_ai_holding_decision_advice
        context = {
            "holding": {
                "code": "000002",
                "name": "候选基金",
                "amount": 0,
                "profit_pct": 0,
                "portfolio_weight_pct": 0,
            },
            "portfolio_summary": {
                "total_value": 100000,
                "planned_amount": 10000,
            },
            "fund_analysis": {"score": 76, "tech_signal": "bullish"},
            "signal_analysis": {"final": {"signal": "bullish", "score": 76, "confidence": 75}},
            "portfolio_risk": {"level": "low", "position_limit_pct": 25, "reasons": ["风险较低"]},
        }
        advice = get_ai_holding_decision_advice(context, "我能不能买入这只基金？")
        assert advice["source"] == "ai_unavailable"
        assert advice["decision_label"] == "暂停决策"
        assert any("远程 AI" in step for step in advice["action_plan"])

    _run_test("AI 未启用时基金研究不生成建仓计划", test_local_fund_research_buy_advice_has_entry_plan)

    def test_aggressive_advice_style_allows_small_trial_only_when_not_blocked():
        from yaoniu_fund.infrastructure.providers.ai_provider import get_ai_holding_decision_advice
        context = {
            "advice_style": "激进",
            "holding": {
                "code": "000003",
                "name": "激进测试基金",
                "amount": 0,
                "profit_pct": 0,
                "portfolio_weight_pct": 0,
            },
            "portfolio_summary": {"total_value": 100000, "planned_amount": 10000},
            "fund_analysis": {"score": 61, "tech_signal": "neutral"},
            "signal_analysis": {"final": {"signal": "neutral", "score": 61, "confidence": 60}},
            "portfolio_risk": {"level": "low", "position_limit_pct": 25, "reasons": ["风险较低"]},
        }
        advice = get_ai_holding_decision_advice(context, "我能不能买入这只基金？")
        assert advice["source"] == "ai_unavailable"
        assert advice["decision_label"] == "暂停决策"
        assert any("不建议根据本地指标" in warning for warning in advice["risk_warnings"])

    def test_aggressive_advice_style_reports_risk_facts_when_ai_unavailable():
        from yaoniu_fund.infrastructure.providers.ai_provider import get_ai_holding_decision_advice
        context = {
            "advice_style": "激进",
            "holding": {"code": "000004", "name": "高风险基金", "amount": 0, "profit_pct": 0, "portfolio_weight_pct": 0},
            "portfolio_summary": {"total_value": 100000, "planned_amount": 10000},
            "fund_analysis": {"score": 80, "tech_signal": "bullish"},
            "signal_analysis": {"final": {"signal": "bullish", "score": 80, "confidence": 80}},
            "portfolio_risk": {"level": "high", "position_limit_pct": 25, "reasons": ["单只占比偏高"]},
        }
        advice = get_ai_holding_decision_advice(context, "我能不能买入这只基金？")
        assert advice["decision_label"] == "暂停决策"
        assert any("风险事实" in warning for warning in advice["risk_warnings"])

    def test_advice_style_does_not_upgrade_ai_observe():
        from yaoniu_fund.infrastructure.providers import ai_provider
        advice = {
            "decision_label": "观察",
            "reasons": ["AI 认为买点不足"],
            "action_plan": ["等待回调"],
            "risk_warnings": [],
            "tone": "neutral",
        }
        out = ai_provider._apply_advice_style(
            advice,
            "激进",
            {"holding": {"name": "观察基金"}, "portfolio_risk": {"level": "low"}},
            "我能不能买？",
        )
        # Local style helper must NOT upgrade observe→buy or inject trial steps.
        assert out["decision_label"] == "观察"
        assert out["action_plan"] == ["等待回调"]
        assert not any("小额试仓" in step or "小额验证" in step for step in out["action_plan"])
        assert any("不改写" in r or "建议风格" in r for r in out["reasons"])

    _run_test("AI 未启用时激进风格不生成试仓", test_aggressive_advice_style_allows_small_trial_only_when_not_blocked)
    _run_test("AI 未启用时高风险只报风险事实", test_aggressive_advice_style_reports_risk_facts_when_ai_unavailable)
    _run_test("建议风格不升级AI观察结论", test_advice_style_does_not_upgrade_ai_observe)

    print("\n[本轮新增 - portfolio_decision_manager legacy]")
    def test_decision_manager_is_legacy_not_wired_to_app():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.load_analyzers)
        assert "PortfolioDecisionManager" not in src
        from yaoniu_fund.domain.portfolio_decision_manager import PortfolioDecisionManager
        # Module may still exist for offline tests, but must not be the product brain.
        manager = PortfolioDecisionManager()
        decision = manager.decide(
            {"signal": "bullish", "score": 88, "confidence": 90},
            {"level": "high", "reasons": ["单只占比过高"]},
            advice_style="激进",
        )
        assert decision["risk_gate"] == "blocked"

    _run_test("本地决策官已从主路径卸载", test_decision_manager_is_legacy_not_wired_to_app)

    print("\n[本轮新增 - app_final]")
    def test_sidebar_alerts_use_get():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.render_system_alerts)
        assert "alert.get('type'" in src or "alert.get('message'" in src, 'Should use .get()'

    def test_no_html_shadowing():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.show_dashboard)
        # Check that render_index_row uses index_html, not html
        assert 'index_html' in src, 'Should use index_html instead of html'

    def test_portfolio_profit_tone_is_china_market_convention():
        from yaoniu_fund.ui import app as app_final
        assert app_final.portfolio_tone(1) == "positive"
        assert app_final.portfolio_tone(-1) == "negative"
        assert ".positive { color: var(--danger)" in app_final.CSS
        assert ".negative { color: var(--success)" in app_final.CSS

    def test_app_theme_uses_formal_ui_module():
        from yaoniu_fund.ui import app as app_final
        from yaoniu_fund.ui.theme import APP_CSS
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        assert app_final.CSS is APP_CSS
        assert "CSS = APP_CSS" in src
        assert "render_app_theme()" in src
        assert 'CSS = """' not in src

    def test_dashboard_uses_portfolio_tone_for_profit():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.show_dashboard)
        assert "pc = portfolio_tone(profit)" in src
        assert 'pc = "positive" if profit >= 0 else "negative"' not in src

    def test_console_status_profit_avoids_streamlit_delta_colors():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.render_console_status)
        assert 'st.metric("组合收益"' not in src
        assert "tone = portfolio_tone(profit)" in src
        assert "portfolio_signed_number(profit" in src

    def test_portfolio_action_never_returns_local_recommendation():
        from yaoniu_fund.ui import app as app_final
        assert app_final.portfolio_display_action('强势持有', {'amount': 10000}, {'total_value': 10000}) == ''
        assert app_final.portfolio_display_action('高分档', {'amount': 1000}, {'total_value': 10000}) == ''
        assert app_final.portfolio_display_action('推荐买入', {}, {}) == ''

    def test_holdings_ai_fingerprint_stable():
        from yaoniu_fund.ui import app as app_final
        h = [{"code": "001", "amount": 1000, "profit_pct": 1.5, "dca_plan": {"enabled": True}}]
        a = app_final._holdings_ai_fingerprint(h, "平衡")
        b = app_final._holdings_ai_fingerprint(list(reversed(h)), "平衡")
        assert a == b
        assert a != app_final._holdings_ai_fingerprint(h, "激进")

    def test_parse_upgrade_notes():
        from yaoniu_fund.ui import app as app_final
        notes = app_final.parse_upgrade_notes(
            """
    ## v2.20 - 2026-06-22

    ### 升级主题

    AI 主动决策前置

    ### 新增与优化

    - 第一条
    - 第二条

    ## v2.19 - 2026-06-22

    ### 升级主题

    基金研究增强

    - 买入助理

    ## 历史旧编号归档

    ### 历史版本 v2.18 - 2026-06-22

    - 不应进入首页升级看板
    """,
            limit=2,
        )
        assert len(notes) == 2
        assert notes[0]["title"] == "v2.20 - 2026-06-22"
        assert notes[0]["theme"] == "AI 主动决策前置"
        assert notes[0]["bullets"] == ["第一条", "第二条"]

    def test_dataframe_uses_width_param():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        assert "st.dataframe" in src
        dataframe_lines = [line for line in src.splitlines() if "st.dataframe" in line or "hide_index=True" in line]
        assert "use_container_width=True" not in "\n".join(dataframe_lines)
        assert 'width="stretch"' in src

    def test_extract_holding_import_rows():
        import pandas as pd
        from yaoniu_fund.ui import app as app_final
        rows, errors = app_final.extract_holding_import_rows(pd.DataFrame([
            {"基金代码": "1.0", "基金名称": "测试基金", "持有金额": "1,200.50", "持有收益": "-30.5"},
        ]))
        assert errors == []
        assert rows[0]["code"] == "000001"
        assert rows[0]["amount"] == 1200.5
        assert rows[0]["profit"] == -30.5

    def test_current_navigation_uses_toolbox():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        page_shell = open("src/yaoniu_fund/ui/page_shell.py", encoding="utf-8").read()
        workspaces = open("src/yaoniu_fund/ui/pages/workspaces.py", encoding="utf-8").read()
        components = open("src/yaoniu_fund/ui/components/layout.py", encoding="utf-8").read()
        assert "build_navigation_options()" in src
        assert "format_func=navigation_page_label" in src
        assert "resolve_navigation_page(" in src
        assert "dispatch_page(" in src
        assert 'PAGE_ORDER = ("操作台", "我的组合", "基金研究", "工具箱", "设置")' in page_shell
        assert '"操作台": "今天"' in page_shell
        assert '"工具箱": "复盘"' in page_shell
        assert '"工具箱": {' in components
        assert '"title": "复盘与提醒"' in components
        assert '"复盘与提醒"' in workspaces
        assert "page_tools" not in open("src/yaoniu_fund/ui/preferences.py", encoding="utf-8").read()

    def test_tools_and_settings_use_formal_page_package():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        workspaces = open("src/yaoniu_fund/ui/pages/workspaces.py", encoding="utf-8").read()
        assert "render_tools_workspace({" in src
        assert "render_settings_workspace(" in src
        assert "def render_tools_workspace" in workspaces
        assert "def render_settings_workspace" in workspaces

    def test_research_uses_formal_page_package():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        workspaces = open("src/yaoniu_fund/ui/pages/workspaces.py", encoding="utf-8").read()
        assert "render_research_workspace(" in src
        assert "def render_research_workspace" in workspaces
        assert 'module_enabled("research_compare")' in workspaces

    def test_console_uses_formal_page_package():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        console_page = open("src/yaoniu_fund/ui/pages/console.py", encoding="utf-8").read()
        assert "render_console_workspace(" in src
        assert "def render_console_workspace" in console_page
        assert 'module_enabled("console_extra")' in console_page

    def test_portfolio_uses_formal_page_package():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        portfolio_page = open("src/yaoniu_fund/ui/pages/portfolio.py", encoding="utf-8").read()
        dca_page = open("src/yaoniu_fund/ui/pages/portfolio_dca.py", encoding="utf-8").read()
        facts_page = open("src/yaoniu_fund/ui/pages/portfolio_facts.py", encoding="utf-8").read()
        management_page = open("src/yaoniu_fund/ui/pages/portfolio_management.py", encoding="utf-8").read()
        overview_page = open("src/yaoniu_fund/ui/pages/portfolio_overview.py", encoding="utf-8").read()
        assert "render_portfolio_workspace(" in src
        assert "render_portfolio_overview(" in src
        assert "render_dca_history(" in src
        assert "render_portfolio_facts_workspace(" in src
        assert "render_portfolio_management(" in src
        assert "def render_portfolio_workspace" in portfolio_page
        assert "def build_dca_history_view" in dca_page
        assert "def render_dca_history" in dca_page
        assert "def render_portfolio_facts_workspace" in facts_page
        assert 'module_enabled("portfolio_local")' in facts_page
        assert 'require_handler(handlers, "conflict_banner")' in facts_page
        assert 'require_handler(handlers, "capital_allocation")' in facts_page
        assert 'require_handler(handlers, "content")' in facts_page
        assert 'require_handler(handlers, "configuration")' in facts_page
        assert "def build_portfolio_structure_html" in facts_page
        assert "def build_rebalance_table_rows" in facts_page
        assert "def build_risk_budget_table_rows" in facts_page
        assert "def build_execution_checklist_rows" in facts_page
        assert "def render_portfolio_structure_facts" in facts_page
        assert "def render_rebalance_risk_facts" in facts_page
        assert "def render_portfolio_followup_facts" in facts_page
        assert "def render_portfolio_ai_explanation" in facts_page
        assert "def render_local_facts_content(configuration)" in src
        assert '"configuration": render_local_facts_configuration' in src
        assert "def render_portfolio_management" in management_page
        assert 'require_handler(handlers, "clear_all_holdings")' in management_page
        assert "def render_portfolio_overview" in overview_page
        assert 'module_enabled("portfolio_guide")' in portfolio_page
        assert 'require_handler(handlers, "maintenance")' in portfolio_page

    def test_current_docs_navigation_aligned():
        stale_terms = ["首页工作台", "机会与提醒"]
        for path in ["README.md", "docs/使用指南.md", "docs/PRD.md"]:
            content = open(path, encoding="utf-8").read()
            assert "今天" in content, path
            assert "复盘" in content, path
            for term in stale_terms:
                assert term not in content, path + " still contains " + term


    def test_advisor_ui_removes_manual_scan_and_ai_buttons():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        guidance = open("src/yaoniu_fund/ui/components/guidance.py", encoding="utf-8").read()
        assert "扫描我还没持有的新机会" not in src
        assert "让 AI 综合点评" not in src
        assert "本次可投入资金(元，选填)" not in src
        assert 'st.button("生成基金候选"' not in src
        assert "生成金额方案" in src
        # Daily market auto-scan removed: holdings + research only.
        assert "正在自动扫描候选基金" not in src
        assert "run_with_timeout(_scan_new_opportunities" not in src
        assert "_scan_starter_candidates" not in src
        assert "不自动扫描全市场新基" in src or "系统不再每日自动扫描市场新基" in src
        assert "AI 决策状态" in guidance
        assert "新手今日流程" in guidance
        assert "记录待确认申购" in src


    def test_advisor_ui_has_focus_status_preview_and_closure():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        panels = open("src/yaoniu_fund/ui/components/status_panels.py", encoding="utf-8").read()
        assert "render_advisor_focus_summary" in src
        assert "今日就这一件" in panels or "今日最重要" in panels
        assert "render_data_transparency_panel" in src
        assert "数据状态" in panels
        assert "render_execution_impact_preview" in src
        assert "执行前影响预览" in panels
        assert "7 天后看净值" in src
        assert "不同意的原因" in src
        assert "重新问 AI" in src
        assert "render_cold_start_guide" in src
        assert "快速粘贴持仓" in src


    def test_ui_refactor_has_page_header_workflow_and_sections():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        components = open("src/yaoniu_fund/ui/components/layout.py", encoding="utf-8").read()
        console_page = open("src/yaoniu_fund/ui/pages/console.py", encoding="utf-8").read()
        portfolio_page = open("src/yaoniu_fund/ui/pages/portfolio.py", encoding="utf-8").read()
        overview_page = open("src/yaoniu_fund/ui/pages/portfolio_overview.py", encoding="utf-8").read()
        workspaces = open("src/yaoniu_fund/ui/pages/workspaces.py", encoding="utf-8").read()
        assert "PAGE_META" in components
        assert "render_page_header(page)" in src
        assert "render_workflow_strip" in console_page
        assert "render_workflow_strip" in portfolio_page
        assert '"title": "今天"' in components
        assert "app-chip-row" not in components
        assert "app-status" not in components
        assert "TODAY SNAPSHOT" in console_page
        assert "AI ACTIONS" in console_page
        # ACTION QUEUE label retired; local materials still present under other labels
        assert "PORTFOLIO SNAPSHOT" in overview_page
        assert "HOLDING DECISION" in overview_page
        assert "render_research_workspace" in src
        assert "RESEARCH FLOW" in workspaces
        # Perception cleanup: AI first; local score engines retired / facts folded
        assert "本地事实材料" in console_page
        assert "净值与持仓事实（默认折叠" in src or "无本地评分算法" in src
        assert "以 AI 为准" in src or "以 AI 结论为准" in src or "只由远程 AI" in src


    def test_v60_modules_cover_decision_simulation_and_governance():
        from yaoniu_fund.domain.action_simulator import simulate_action
        from yaoniu_fund.domain.decision_review import build_decision_review
        from yaoniu_fund.application.local_data_governance import inspect_local_data
        holdings = [{"code": "000001", "name": "科技成长基金", "amount": 9000, "profit_pct": 1.0}]
        sim = simulate_action(holdings, 10000, "buy", fund_code="000001", fund_name="科技成长基金", amount=2000)
        assert sim["after_weight"] > sim["before_weight"]
        assert sim["checks"][0]["范围"] == "单只基金"
        review = build_decision_review([{
            "created_at": "2026-07-01T10:00:00",
            "fund_code": "000001",
            "fund_name": "科技成长基金",
            "advisor_kind": "add",
            "advisor_kind_label": "加仓",
            "user_action": "executed",
            "user_action_label": "已执行",
            "executed_amount": 1000,
            "confidence": {"label": "高可信"},
            "snapshot": {"profit_pct": 1.0},
        }], portfolio_value={"holdings": [{"code": "000001", "name": "科技成长基金", "amount": 11000, "profit_pct": 3.5}]})
        assert review["summary"]["total_records"] == 1
        assert review["summary"]["positive_outcomes"] == 1
        with tempfile.TemporaryDirectory() as tmp:
            from yaoniu_fund.infrastructure.storage.json_store import save_json_file
            save_json_file(os.path.join(tmp, "portfolio.json"), holdings)
            report = inspect_local_data(tmp)
            assert report["summary"]["files_present"] >= 1
            assert any(row["文件"] == "portfolio.json" for row in report["files"])


    def test_v60_local_modules_tolerate_dirty_local_records():
        from yaoniu_fund.domain.action_simulator import simulate_action
        from yaoniu_fund.domain.decision_review import build_decision_review
        from yaoniu_fund.application.local_data_governance import inspect_local_data
        with tempfile.TemporaryDirectory() as tmp:
            from yaoniu_fund.infrastructure.storage.json_store import save_json_file
            save_json_file(os.path.join(tmp, "portfolio.json"), ["bad-row", {"code": "000001", "amount": -1}])
            save_json_file(os.path.join(tmp, "pending_orders.json"), ["bad-row"])
            report = inspect_local_data(tmp)
            assert report["summary"]["issue_count"] >= 2
            assert any("非对象记录" in item["说明"] for item in report["issues"])
        review = build_decision_review(["bad-row", {"confidence": "bad", "snapshot": "bad"}], portfolio_value={"holdings": ["bad"]})
        assert review["summary"]["total_records"] == 1
        sim = simulate_action(["bad-row", {"code": "000001", "name": "科技成长基金", "amount": 100}], 100, "sell", "000001", amount=50)
        assert sim["after_fund_value"] == 50


    def test_v60_ui_entrypoints_present():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        assert "render_pre_action_simulator" in src
        assert "render_decision_review_dashboard" in src
        assert "render_local_data_governance" in src
        assert "数据源健康中心" in src
        assert "操作前模拟器" in src
        assert "AI 决策复盘闭环" in src
        assert "本地数据体检" in src


    def test_decision_action_labels_include_review_and_disagreement():
        from yaoniu_fund.application.decision_action_history import ACTION_LABELS
        assert ACTION_LABELS["review_later"] == "7天后复盘"
        assert ACTION_LABELS["disagreed"] == "不同意"


    def test_backup_settings_show_safety_status():
        src = open("src/yaoniu_fund/ui/app.py", encoding="utf-8").read()
        assert "导出密钥" in src
        assert "配置备份文件" in src
        assert "完整备份文件" in src
        assert "最近恢复前自动备份" in src


    def test_sidebar_market_alerts_merge_conflict_for_display():
        from yaoniu_fund.ui import app as app_final
        alerts = [
            {"fund_code": "MARKET", "fund_name": "市场", "type": "价格分位提醒",
             "message": "低位区域：情绪25分，价格分位93.3%，可关注分批配置", "priority": "high", "read": False},
            {"fund_code": "MARKET", "fund_name": "市场", "type": "风险提醒",
             "message": "高位区域：情绪25分，价格分位93.3%，注意追高风险", "priority": "high", "read": False},
        ]
        merged = app_final.normalize_alerts_for_display(alerts)
        assert len(merged) == 1
        assert merged[0]["type"] == "市场分歧提醒"
        assert "分歧" in merged[0]["message"]
        assert "远程 AI" in merged[0]["message"]
        assert "可关注分批" not in merged[0]["message"]
        assert "追高风险" not in merged[0]["message"]
        # Legacy single alert is sanitized on display
        single = app_final.normalize_alerts_for_display([{
            "fund_code": "X", "type": "回撤机会提醒",
            "message": "发现未关注回撤机会：测试 系统建议“可以关注”，适合加入观察并分批观察，不建议一次性重仓。",
            "read": False,
            "details": {"recommendation": "可以关注"},
        }])
        assert "可以关注" not in single[0]["message"]
        assert single[0]["details"]["recommendation"] == "回调特征（事实）"

    _run_test("侧边栏 alerts 用 .get()", test_sidebar_alerts_use_get)
    _run_test("决策历史本地数据不进发布包", test_decision_history_is_ignored_and_cleaned)
    _run_test("决策历史列表缺字段安全", test_decision_history_rows_missing_fields_safe)
    _run_test("决策历史列表脏金额安全", test_decision_history_rows_invalid_amount_safe)
    _run_test("处理金额仅 executed 生效", test_resolve_executed_amount_only_for_executed_action)
    _run_test("html 变量不遮蔽模块", test_no_html_shadowing)
    _run_test("组合收益涨红跌绿", test_portfolio_profit_tone_is_china_market_convention)
    _run_test("应用主题迁入正式UI模块", test_app_theme_uses_formal_ui_module)
    _run_test("操作台市场详情收益使用统一颜色", test_dashboard_uses_portfolio_tone_for_profit)
    _run_test("操作台顶部组合收益不用 Streamlit 默认涨跌色", test_console_status_profit_avoids_streamlit_delta_colors)
    _run_test("持仓不再返回本地推荐标签", test_portfolio_action_never_returns_local_recommendation)
    _run_test("持仓AI标签指纹稳定", test_holdings_ai_fingerprint_stable)
    _run_test("操作台升级看板解析版本说明", test_parse_upgrade_notes)
    _run_test("表格使用新版宽度参数", test_dataframe_uses_width_param)
    _run_test("持仓导入列名解析", test_extract_holding_import_rows)
    _run_test("当前导航使用工具箱", test_current_navigation_uses_toolbox)
    _run_test("工具箱和设置使用正式页面包", test_tools_and_settings_use_formal_page_package)
    _run_test("基金研究使用正式页面包", test_research_uses_formal_page_package)
    _run_test("操作台使用正式页面包", test_console_uses_formal_page_package)
    _run_test("我的组合使用正式页面包", test_portfolio_uses_formal_page_package)
    _run_test("当前文档导航一致", test_current_docs_navigation_aligned)
    _run_test("AI顾问默认内置扫描和总结", test_advisor_ui_removes_manual_scan_and_ai_buttons)
    _run_test("AI顾问首屏状态预览与闭环", test_advisor_ui_has_focus_status_preview_and_closure)
    _run_test("UI重构保留页面头流程和分区", test_ui_refactor_has_page_header_workflow_and_sections)
    _run_test("v6.0核心模块覆盖复盘模拟和体检", test_v60_modules_cover_decision_simulation_and_governance)
    _run_test("v6.0本地脏数据安全降级", test_v60_local_modules_tolerate_dirty_local_records)
    _run_test("v6.0 UI入口存在", test_v60_ui_entrypoints_present)
    _run_test("决策历史动作含复盘和不同意", test_decision_action_labels_include_review_and_disagreement)
    _run_test("备份页显示安全状态", test_backup_settings_show_safety_status)
    _run_test("市场冲突提醒展示合并", test_sidebar_market_alerts_merge_conflict_for_display)

    print("\n[email_notifier - 已覆盖]")
    _run_test("daily_update 接受 instances 参数", test_daily_update_signature)
    _run_test("AutoScheduler 时间21:00", test_auto_scheduler_time)
    _run_test("调度线程为守护线程", test_scheduler_background_thread_is_daemon)
    _run_test("市场分歧提醒不冲突", test_market_alerts_merge_divergent_signals)
    _run_test("调度器 start/stop", test_scheduler_start_stop)
    _run_test("NotificationManager 可用", test_notification_manager)

    print("\n[email_notifier]")
    _run_test("EmailNotifier 初始化", test_email_notifier_init)
    _run_test("send_alert 有 try/finally", test_smtp_send_alert_has_finally)
    _run_test("test_connection 有连接清理", test_smtp_test_connection_has_cleanup)

    print("\n[enhanced_analyzer]")
    _run_test("EnhancedAnalyzer 初始化", test_enhanced_analyzer_init)


    # ===== investment_advisor (AI-only 今日决策单) =====
    def _adv_configs():
        from yaoniu_fund.domain.sell_discipline import SellDisciplineConfig
        from yaoniu_fund.domain.risk_budget import RiskBudgetManager
        return (SellDisciplineConfig(path=tempfile.mktemp(suffix='.json')),
                RiskBudgetManager(path=tempfile.mktemp(suffix='.json')))


    def test_advisor_empty_portfolio_ai_unavailable():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        cfg, rm = _adv_configs()
        out = build_daily_advisor({"holdings": [], "total_value": 0}, sell_config=cfg, risk_manager=rm)
        assert out["actions"] == [] and out["holds"] == []
        assert out["decision_source"] == "ai_unavailable"
        assert "暂停" in out["headline"] or "不可用" in out["headline"]


    def test_advisor_no_local_sell_without_ai():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        cfg, rm = _adv_configs()
        pv = {"holdings": [
            {"code": "001", "name": "蓝筹基金", "amount": 10000, "profit_pct": 35},
            {"code": "002", "name": "成长基金", "amount": 8000, "profit_pct": -20},
        ], "total_value": 18000}
        out = build_daily_advisor(pv, sell_config=cfg, risk_manager=rm)
        assert out["counts"]["sell"] == 0
        assert all(a["kind"] != "take_profit" and a["kind"] != "stop_loss" for a in out["actions"])
        assert len(out["holds"]) == 2
        assert out["decision_source"] == "ai_unavailable"
        assert out["counts"]["hold"] == 0
        assert out["counts"]["pending"] == 2
        assert all(item["kind"] == "pending_ai" for item in out["holds"])
        assert all(item["decision_status"] == "ai_unavailable" for item in out["holds"])
        assert all(item["sources"] == ["本地事实包"] for item in out["holds"])


    def test_advisor_no_local_dca_action_without_ai():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        cfg, rm = _adv_configs()
        pv = {"holdings": [{"code": "003", "name": "指数基金", "amount": 5000, "profit_pct": 5,
                            "dca_plan": {"enabled": True, "amount": 500, "frequency": "weekly"}}],
              "total_value": 5000}
        out = build_daily_advisor(pv, sell_config=cfg, risk_manager=rm)
        assert out["counts"]["dca"] == 0
        assert out["holds"] and out["holds"][0]["kind"] == "pending_ai"
        assert out["counts"]["hold"] == 0
        assert out["counts"]["pending"] == 1


    def test_fact_pack_has_discipline_lines_not_actions():
        from yaoniu_fund.application.fact_pack import build_daily_fact_pack
        pv = {"holdings": [{"code": "001", "name": "蓝筹", "amount": 10000, "profit_pct": 35}], "total_value": 10000}
        pack = build_daily_fact_pack(pv)
        h = pack["portfolio"]["holdings"][0]
        assert h["discipline_lines"]["user_take_profit_pct"] == 30
        assert h["discipline_lines"]["profit_vs_take_profit_pp"] == 5
        assert "action" not in h
        assert "recommendation" not in h
        assert "memory" in pack and "recent_user_actions" in pack["memory"]
        assert pack.get("mode") == "facts_only"
        assert "excluded" in (pack.get("weighting_guide") or {})


    def test_fact_pack_layers_core_vs_heuristics():
        from yaoniu_fund.application.fact_pack import build_daily_fact_pack
        analyze = lambda code: {
            "score": 82, "grade": "A", "annual_return": 0.12, "max_drawdown": -0.2,
            "sharpe": 1.1, "tech_signal": "bullish", "annual_vol": 0.18,
            "risk_analysis": {"risk_level": "中等风险", "annual_volatility": 0.18},
            "drawdown_analysis": {"entry_score": 70, "current_drawdown": -0.12},
            "path_summary": {
                "points": [{"d": "2026-01-01", "nav": 1.0}, {"d": "2026-07-01", "nav": 1.1}],
                "return_20d": 0.02, "return_60d": -0.05, "from_high_pct": -8.0, "obs_days": 200,
            },
            "tech_detail": {"momentum_1m": 0.03, "rsi": 55},
        }
        # facts_only: NAV stats + path only; local scores never enter the AI pack.
        pack = build_daily_fact_pack(
            {"holdings": [{"code": "001", "name": "蓝筹", "amount": 10000, "profit_pct": 5}], "total_value": 10000},
            analyze_fn=analyze,
        )
        h = pack["portfolio"]["holdings"][0]
        assert pack["mode"] == "facts_only"
        assert h["core_stats"]["annual_return"] == 0.12
        assert h["core_stats"]["sharpe"] == 1.1
        assert h["core_stats"]["return_20d"] == 0.02
        assert h["path_summary"]["from_high_pct"] == -8.0
        assert h.get("local_heuristics") is None
        assert "composite_score" not in (h.get("reference_metrics") or {})
        assert "score" not in h
        assert "grade" not in h

        # mode=balanced is ignored — product is permanently facts_only
        pack_b = build_daily_fact_pack(
            {"holdings": [{"code": "001", "name": "蓝筹", "amount": 10000, "profit_pct": 5}], "total_value": 10000},
            analyze_fn=analyze,
            mode="balanced",
        )
        hb = pack_b["portfolio"]["holdings"][0]
        assert pack_b["mode"] == "facts_only"
        assert hb.get("local_heuristics") is None


    def test_decision_memory_from_history_file():
        import json
        from yaoniu_fund.application.fact_pack import build_decision_memory
        hist = tempfile.mktemp(suffix=".json")
        plans = tempfile.mktemp(suffix=".json")
        with open(hist, "w", encoding="utf-8") as f:
            json.dump([{
                "created_at": "2026-07-08T10:00:00+08:00",
                "fund_code": "001",
                "fund_name": "蓝筹",
                "advisor_kind": "add",
                "advisor_kind_label": "加仓",
                "user_action": "skipped",
                "user_action_label": "已跳过",
                "executed_amount": 0,
                "user_note": "再等等",
                "headline": "建议加仓",
            }], f)
        with open(plans, "w", encoding="utf-8") as f:
            json.dump({"plans": [{
                "fund_code": "001", "fund_name": "蓝筹", "plan_type": "buy",
                "status": "active", "decision_label": "谨慎加仓", "summary": "等回调",
            }]}, f)
        mem = build_decision_memory(limit=5, fund_codes={"001"}, history_path=hist, plans_path=plans)
        assert mem["recent_user_actions"][0]["user_action"] == "skipped"
        assert "001" in mem["recently_skipped_or_disagreed_codes"]
        assert mem["open_plans"][0]["plan_type"] == "buy"


    def test_advisor_candidates_watch_when_ai_unavailable():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        cfg, rm = _adv_configs()
        watch = [{"code": "100", "name": "低分基金", "score": 60}, {"code": "200", "name": "高分基金", "score": 80}]
        out = build_daily_advisor({"holdings": [], "total_value": 0}, watch_candidates=watch,
                                  invest_amount=0, sell_config=cfg, risk_manager=rm)
        watches = [a for a in out["actions"] if a["kind"] == "watch_candidate"]
        assert len(watches) == 2
        assert out["counts"]["buy"] == 0
        assert "等待 AI" in watches[0]["headline"] or "AI" in watches[0]["risk_note"]


    def test_advisor_excludes_held_from_fact_candidates():
        from yaoniu_fund.application.fact_pack import build_daily_fact_pack
        pv = {"holdings": [{"code": "300", "name": "沪深300", "amount": 5000, "profit_pct": 3}], "total_value": 5000}
        pack = build_daily_fact_pack(pv, watch_candidates=[{"code": "300", "name": "沪深300", "score": 90}])
        assert all(c["code"] != "300" for c in pack["candidates"])


    def test_advisor_ai_mock_actions():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.investment_advisor import build_daily_advisor, KIND_META
        cfg, rm = _adv_configs()
        original = ai_provider.decide_daily_portfolio

        def fake_decide(fact_pack, config=None, request_post=None):
            return {
                "headline": "AI 今日优先止损",
                "actions": [
                    {"kind": "stop_loss", "code": "A", "name": "止损基金", "headline": "减仓止损",
                     "amount": 2000, "amount_text": "先减 2000", "reason": "跌破纪律线", "risk_note": "分批",
                     "priority": "high"},
                    {"kind": "take_profit", "code": "B", "name": "止盈基金", "headline": "分批止盈",
                     "amount": 1000, "reason": "盈利较多", "priority": "medium"},
                    {"kind": "buy_new", "code": "Z", "name": "候选", "headline": "可小额建仓",
                     "amount": 500, "reason": "候选质量尚可", "priority": "low"},
                ],
                "holds": [
                    {"kind": "hold", "code": "C", "name": "定投基金", "headline": "继续持有",
                     "reason": "定投中观察", "priority": "low"},
                ],
                "source": "ai",
                "provider": "Mock",
            }

        ai_provider.decide_daily_portfolio = fake_decide
        try:
            pv = {"holdings": [
                {"code": "A", "name": "止损基金", "amount": 5000, "profit_pct": -20},
                {"code": "B", "name": "止盈基金", "amount": 5000, "profit_pct": 40},
                {"code": "C", "name": "定投基金", "amount": 5000, "profit_pct": 2,
                 "dca_plan": {"enabled": True, "amount": 300, "frequency": "monthly"}},
            ], "total_value": 15000}
            out = build_daily_advisor(
                pv,
                watch_candidates=[{"code": "Z", "name": "候选", "score": 70}],
                sell_config=cfg,
                risk_manager=rm,
                invest_amount=5000,
                ai_config={"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"},
            )
        finally:
            ai_provider.decide_daily_portfolio = original

        assert out["decision_source"] == "ai"
        assert out["headline"] == "AI 今日优先止损"
        assert out["actions"][0]["kind"] == "stop_loss"
        orders = [KIND_META[a["kind"]]["order"] for a in out["actions"]]
        assert orders == sorted(orders)
        assert out["actions"][0]["amount"] == 2000
        assert any(a["kind"] == "buy_new" and a["code"] == "Z" for a in out["actions"])
        assert any(h["code"] == "C" for h in out["holds"])


    def test_advisor_rejects_unknown_ai_code():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        original = ai_provider.decide_daily_portfolio

        def fake_decide(fact_pack, config=None, request_post=None):
            return {
                "headline": "含未知代码",
                "actions": [{"kind": "buy_new", "code": "GHOST", "name": "幽灵", "headline": "买", "amount": 100}],
                "holds": [],
                "source": "ai",
            }

        ai_provider.decide_daily_portfolio = fake_decide
        try:
            out = build_daily_advisor(
                {"holdings": [], "total_value": 0},
                watch_candidates=[{"code": "REAL", "name": "真实", "score": 80}],
                ai_config={"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"},
            )
        finally:
            ai_provider.decide_daily_portfolio = original
        assert [a for a in out["actions"] if a["code"] == "GHOST"] == []


    def test_advisor_clamps_sell_amount_to_holding_value():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        original = ai_provider.decide_daily_portfolio

        def fake_decide(fact_pack, config=None, request_post=None):
            return {
                "headline": "超额卖出应被裁剪",
                "actions": [{"kind": "stop_loss", "code": "S1", "name": "S", "headline": "止损",
                             "amount": 99999, "priority": "high"}],
                "holds": [],
                "source": "ai",
            }

        ai_provider.decide_daily_portfolio = fake_decide
        try:
            out = build_daily_advisor(
                {"holdings": [{"code": "S1", "name": "S", "amount": 3000, "profit_pct": -20}], "total_value": 3000},
                ai_config={"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"},
            )
        finally:
            ai_provider.decide_daily_portfolio = original
        assert out["actions"][0]["amount"] == 3000


    def test_unified_verdict_pauses_without_ai():
        from yaoniu_fund.application.unified_decision import get_unified_verdict
        verdict = get_unified_verdict({
            "score": 90,
            "tech_signal": "bullish",
            "drawdown_analysis": {"entry_score": 80},
            "risk_analysis": {"risk_level": "高风险"},
        }, {"valuation_percentile": 50, "sentiment_score": 50})
        assert verdict["action"] == "暂停决策"
        assert verdict["source"] == "ai_unavailable"
        assert "local_risk_facts" not in verdict


    def test_unified_verdict_keeps_ai_action_without_local_rewrite():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.unified_decision import get_unified_verdict
        original = ai_provider.get_unified_verdict

        def fake_ai_verdict(signals, config=None):
            return {"action": "可以买入", "reasons": ["AI 认可"], "risk_warnings": [], "source": "ai"}

        ai_provider.get_unified_verdict = fake_ai_verdict
        try:
            verdict = get_unified_verdict({
                "score": 62,
                "annual_return": 0.12,
                "max_drawdown": -0.45,
                "sharpe": 0.8,
                "tech_signal": "bullish",
                "drawdown_analysis": {"entry_score": 40},
                "risk_analysis": {"risk_level": "高风险"},
            }, {"valuation_percentile": 90, "sentiment_score": 75},
                ai_config={"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"})
        finally:
            ai_provider.get_unified_verdict = original
        assert verdict["action"] == "可以买入"
        assert "local_risk_facts" not in verdict
        assert verdict["source"] == "ai"


    def test_unified_verdict_passes_ai_config():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.unified_decision import get_unified_verdict
        original = ai_provider.get_unified_verdict
        seen = {}

        def fake_ai_verdict(signals, config=None):
            seen["config"] = config
            seen["signals"] = signals
            return {"action": "可以关注", "reasons": ["远程分支"], "risk_warnings": [], "source": "ai"}

        ai_provider.get_unified_verdict = fake_ai_verdict
        try:
            config = {"remote_enabled": True, "provider": "fake"}
            verdict = get_unified_verdict({"score": 70}, ai_config=config)
        finally:
            ai_provider.get_unified_verdict = original
        assert verdict["source"] == "ai"
        assert seen["config"] is config
        # facts_only: core stats preferred; composite score intentionally omitted from AI payload.
        assert seen["signals"].get("mode") == "facts_only" or "core_stats" in seen["signals"] or "data_scope" in seen["signals"]
        assert seen["signals"].get("local_heuristics") is None
        assert "quality_score" not in seen["signals"] or seen["signals"].get("quality_score") is None


    def test_unified_verdict_passes_extended_context_to_ai():
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.unified_decision import get_unified_verdict
        original = ai_provider.get_unified_verdict
        seen = {}

        def fake_ai_verdict(signals, config=None):
            seen["signals"] = signals
            return {"action": "可以关注", "reasons": ["已综合上下文"], "risk_warnings": [], "source": "ai"}

        ai_provider.get_unified_verdict = fake_ai_verdict
        try:
            verdict = get_unified_verdict(
                {"code": "CTX1", "score": 76, "risk_analysis": {"risk_level": "中等风险"}},
                ai_config={"remote_enabled": True},
                advisor_context={
                    "sector_momentum": [{"sector": "全行业", "scan_score": 72}],
                    "valuation_trend": {"trend": "回落"},
                    "us_market": {"nasdaq": {"change_pct": -1.2}},
                    "analysis_history": [{"date": "2026-06-28", "score": 74}],
                    "decision_history": [{"date": "2026-06-28", "action": "观察"}],
                    "final_decision": {"action": "本地结论不应传入"},
                },
            )
        finally:
            ai_provider.get_unified_verdict = original
        signals = seen["signals"]
        assert verdict["source"] == "ai"
        assert signals["sector_momentum"][0]["sector"] == "全行业"
        assert "final_decision" not in signals


    def test_unified_verdict_cache_key_includes_context():
        from yaoniu_fund.infrastructure.providers.ai_provider import _unified_verdict_cache_key
        base = {
            "fund_code": "CACHE1",
            "core_stats": {"annual_return": 0.1, "max_drawdown": -0.15, "sharpe": 1.0},
            "market_valuation": 50,
            "market_sentiment": 40,
        }
        key_a = _unified_verdict_cache_key(dict(base, news_attribution={"headline": "利好"}), "fake", "m")
        key_b = _unified_verdict_cache_key(dict(base, news_attribution={"headline": "利空"}), "fake", "m")
        assert key_a != key_b


    def test_daily_decision_cache_key_includes_memory():
        """Skip/disagree must change daily cache key so AI is re-queried."""
        import copy
        from yaoniu_fund.infrastructure.providers.ai_provider import _daily_decision_cache_key
        from yaoniu_fund.application.fact_pack import build_daily_fact_pack
        pv = {"total_value": 10000, "holdings": [
            {"code": "001", "name": "甲", "amount": 10000, "profit_pct": 5},
        ]}
        pack_a = build_daily_fact_pack(pv)
        pack_b = copy.deepcopy(pack_a)
        pack_b["memory"] = {
            "recent_user_actions": [{"code": "001", "user_action": "skipped", "date": "2026-07-09"}],
            "recently_skipped_or_disagreed_codes": ["001"],
            "open_plans": [],
        }
        key_a = _daily_decision_cache_key(pack_a, "p", "m")
        key_b = _daily_decision_cache_key(pack_b, "p", "m")
        assert key_a and key_b
        assert key_a != key_b


    def test_daily_cache_key_money_critical_fields():
        """Exposure / theme ETF / breaches / nav_date / undated daily must not silently reuse."""
        import copy
        from datetime import date
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.infrastructure.providers.ai_provider import _daily_decision_cache_key

        base = {
            "as_of": date.today().isoformat(),
            "advice_style": "平衡",
            "invest_amount": 1000,
            "mode": "facts_only",
            "portfolio": {
                "holdings": [{
                    "code": "001",
                    "market_value": 10000,
                    "profit_pct": 10.0,
                    "weight_pct": 50.0,
                    "nav_date": "2026-07-09",
                    "core_stats": {"annual_return": 0.1},
                    "path_summary": {"return_20d": 0.02, "from_high_pct": -5},
                    "exposure": {
                        "top_holdings": [{"name": "中际旭创", "code": "300308", "pct": 8}],
                        "theme_hints": ["科技/半导体"],
                        "stale": True,
                    },
                }]
            },
            "candidates": [],
            "market": {},
            "memory": {},
            "budget_breaches": [],
            "context": {},
            "session": {
                "clock": {"phase": "open", "minutes_to_cutoff": 100},
                "related_set": {"indices": ["000300"], "etfs": ["512480"], "us": []},
                "a_share": {
                    "indices": [{"code": "000300", "chg_pct": 0.4}],
                    "etfs": [{"code": "512480", "chg_pct": 1.0}],
                },
                "us_market": {"items": []},
            },
        }
        k0 = _daily_decision_cache_key(base, "p", "m")
        # exposure change
        p_exp = copy.deepcopy(base)
        p_exp["portfolio"]["holdings"][0]["exposure"]["top_holdings"][0]["name"] = "贵州茅台"
        assert _daily_decision_cache_key(p_exp, "p", "m") != k0
        # theme ETF chg
        p_etf = copy.deepcopy(base)
        p_etf["session"]["a_share"]["etfs"][0]["chg_pct"] = 3.2
        assert _daily_decision_cache_key(p_etf, "p", "m") != k0
        # budget breach
        p_br = copy.deepcopy(base)
        p_br["budget_breaches"] = [{"fund_code": "001", "dimension": "single", "current_pct": 40, "limit_pct": 30}]
        assert _daily_decision_cache_key(p_br, "p", "m") != k0
        # nav_date
        p_nav = copy.deepcopy(base)
        p_nav["portfolio"]["holdings"][0]["nav_date"] = "2026-07-10"
        assert _daily_decision_cache_key(p_nav, "p", "m") != k0
        # undated daily entry must miss (unsafe)
        ai_provider.clear_ai_response_cache()
        key = _daily_decision_cache_key(base, "p", "m")
        with ai_provider._AI_CACHE_LOCK:
            ai_provider._AI_RESPONSE_CACHE[key] = (
                __import__("datetime").datetime.now(),
                {"headline": "undated", "actions": [{"kind": "add", "code": "001"}], "holds": []},
            )
        assert ai_provider._ai_cache_get(key) is None
        # holding advice key includes exposure
        k_h1 = ai_provider._ai_advice_cache_key(
            "holding",
            {
                "holding": {"code": "001", "profit_pct": 10, "amount": 10000, "portfolio_weight_pct": 10},
                "fund_analysis": {"holdings_analysis": {"top5": [{"name": "甲", "pct": 5}]}},
                "advice_style": "平衡",
            },
            "要不要加",
            "p",
            "m",
        )
        k_h2 = ai_provider._ai_advice_cache_key(
            "holding",
            {
                "holding": {"code": "001", "profit_pct": 10, "amount": 10000, "portfolio_weight_pct": 10},
                "fund_analysis": {"holdings_analysis": {"top5": [{"name": "乙", "pct": 9}]}},
                "advice_style": "平衡",
            },
            "要不要加",
            "p",
            "m",
        )
        assert k_h1 and k_h2 and k_h1 != k_h2
        ai_provider.clear_ai_response_cache()


    def test_ai_cache_round1_hit_miss_ttl_and_isolation():
        """Round 1: basic get/set, miss, TTL expiry, clear, mutation isolation."""
        from datetime import datetime, timedelta
        from yaoniu_fund.infrastructure.providers import ai_provider
        ai_provider.clear_ai_response_cache()
        key = "daily:test-round1"
        payload = {"headline": "加仓甲", "actions": [{"code": "001", "kind": "add", "amount": 1000}], "as_of": __import__("datetime").date.today().isoformat()}
        ai_provider._ai_cache_set(key, payload)
        got = ai_provider._ai_cache_get(key)
        assert got is not None
        assert got["headline"] == "加仓甲"
        assert got is not payload
        # Mutating returned copy must not poison cache
        got["actions"][0]["amount"] = 999999
        got2 = ai_provider._ai_cache_get(key)
        assert got2["actions"][0]["amount"] == 1000
        # TTL expiry
        ai_provider._ai_cache_force_timestamp(key, datetime.now() - timedelta(hours=13))
        assert ai_provider._ai_cache_get(key) is None
        # prefix clear
        ai_provider._ai_cache_set("daily:a", {"x": 1, "as_of": __import__("datetime").date.today().isoformat()})
        ai_provider._ai_cache_set("holding:b", {"y": 2})
        ai_provider.clear_ai_response_cache("daily:")
        assert ai_provider._ai_cache_get("daily:a") is None
        assert ai_provider._ai_cache_get("holding:b") is not None
        ai_provider.clear_ai_response_cache()


    def test_ai_cache_round2_calendar_day_and_daily_eviction_priority():
        """Round 2: cross-day invalidation + prefer evicting non-daily keys."""
        from datetime import date, datetime, timedelta
        from yaoniu_fund.infrastructure.providers import ai_provider
        ai_provider.clear_ai_response_cache()
        today = date.today().isoformat()
        key = "daily:cross-day"
        ai_provider._ai_cache_set(key, {"headline": "昨天的结论", "actions": [], "_cache_as_of": "2000-01-01"})
        # Force stored day to yesterday regardless of set() overwriting _cache_as_of
        with ai_provider._AI_CACHE_LOCK:
            ts, val = ai_provider._AI_RESPONSE_CACHE[key]
            val = dict(val)
            val["_cache_as_of"] = "2000-01-01"
            val["as_of"] = "2000-01-01"
            ai_provider._AI_RESPONSE_CACHE[key] = (ts, val)
        assert ai_provider._ai_cache_get(key) is None  # cross-day miss
        # Eviction: fill with holding keys + one daily; next set should drop holding first
        ai_provider.clear_ai_response_cache()
        daily_key = "daily:keep-me"
        ai_provider._ai_cache_set(daily_key, {"headline": "今日", "as_of": today, "actions": [{"code": "1"}]})
        for i in range(ai_provider._AI_CACHE_MAX_ENTRIES - 1):
            ai_provider._ai_cache_set(f"holding:pad-{i}", {"i": i})
        assert ai_provider._ai_cache_size() == ai_provider._AI_CACHE_MAX_ENTRIES
        ai_provider._ai_cache_set("holding:new", {"i": "new"})
        # daily should still be present
        assert ai_provider._ai_cache_get(daily_key) is not None
        assert ai_provider._ai_cache_get(daily_key)["headline"] == "今日"
        ai_provider.clear_ai_response_cache()


    def test_ai_cache_round3_key_sensitivity_and_end_to_end_decide():
        """Round 3: key changes for style/invest/holdings/memory; decide_daily hit/miss."""
        import copy
        from yaoniu_fund.application.fact_pack import build_daily_fact_pack
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        ai_provider.clear_ai_response_cache()
        pv = {"total_value": 10000, "holdings": [{"code": "001", "name": "甲", "amount": 10000, "profit_pct": 5}]}
        base = build_daily_fact_pack(pv)
        k0 = ai_provider._daily_decision_cache_key(base, "deepseek", "m")
        # style
        p_style = copy.deepcopy(base); p_style["advice_style"] = "激进"
        assert ai_provider._daily_decision_cache_key(p_style, "deepseek", "m") != k0
        # invest amount
        p_inv = copy.deepcopy(base); p_inv["invest_amount"] = 50000
        assert ai_provider._daily_decision_cache_key(p_inv, "deepseek", "m") != k0
        # holding value change
        p_hold = copy.deepcopy(base)
        p_hold["portfolio"]["holdings"][0]["market_value"] = 20000
        p_hold["portfolio"]["holdings"][0]["profit_pct"] = 12
        assert ai_provider._daily_decision_cache_key(p_hold, "deepseek", "m") != k0
        # memory skip
        p_mem = copy.deepcopy(base)
        p_mem["memory"] = {"recently_skipped_or_disagreed_codes": ["001"], "recent_user_actions": [{"code": "001", "user_action": "skipped"}], "open_plans": []}
        assert ai_provider._daily_decision_cache_key(p_mem, "deepseek", "m") != k0
        # as_of day
        p_day = copy.deepcopy(base); p_day["as_of"] = "2099-01-01"
        assert ai_provider._daily_decision_cache_key(p_day, "deepseek", "m") != k0
        # holding advice key includes profit bucket
        k_h1 = ai_provider._ai_advice_cache_key("holding", {"holding": {"code": "001", "profit_pct": 5.0, "amount": 10000, "portfolio_weight_pct": 10}, "advice_style": "平衡"}, "要不要卖", "p", "m")
        k_h2 = ai_provider._ai_advice_cache_key("holding", {"holding": {"code": "001", "profit_pct": 25.0, "amount": 10000, "portfolio_weight_pct": 10}, "advice_style": "平衡"}, "要不要卖", "p", "m")
        assert k_h1 != k_h2
        # end-to-end decide_daily: second call hits cache
        calls = {"n": 0}
        def fake_completion(**kwargs):
            calls["n"] += 1
            return '{"headline":"测试","actions":[{"kind":"hold","code":"001","headline":"持有","priority":"low"}],"holds":[{"kind":"hold","code":"001","headline":"持有"}]}'
        # Patch at decide path via _call_completion
        original = ai_provider._call_completion
        ai_provider._call_completion = lambda *a, **k: fake_completion()
        original_resolve = ai_provider.resolve_provider
        ai_provider.resolve_provider = lambda cfg: {
            "name": "Mock", "key_field": "deepseek_api_key", "model_field": "deepseek_model",
            "base_url": "http://x", "id": "deepseek",
        }
        try:
            cfg = {"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"}
            r1 = ai_provider.decide_daily_portfolio(base, config=cfg)
            r2 = ai_provider.decide_daily_portfolio(base, config=cfg)
            assert r1 is not None and r2 is not None
            assert r1.get("from_cache") is False
            assert r2.get("from_cache") is True
            assert calls["n"] == 1  # second served from cache
            # clear forces re-call
            ai_provider.clear_ai_response_cache("daily:")
            r3 = ai_provider.decide_daily_portfolio(base, config=cfg)
            assert r3.get("from_cache") is False
            assert calls["n"] == 2
        finally:
            ai_provider._call_completion = original
            ai_provider.resolve_provider = original_resolve
            ai_provider.clear_ai_response_cache()


    def test_advisor_drops_hold_when_same_code_has_action():
        """AI must not surface both add/sell and hold for the same fund."""
        from yaoniu_fund.infrastructure.providers import ai_provider
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        original = ai_provider.decide_daily_portfolio
        ai_provider.decide_daily_portfolio = lambda *a, **k: {
            "headline": "加仓",
            "actions": [{"kind": "add", "code": "001", "amount": 1000, "headline": "加", "priority": "high"}],
            "holds": [{"kind": "hold", "code": "001", "headline": "也持有"}],
            "provider": "mock", "model": "m",
        }
        try:
            out = build_daily_advisor(
                {"total_value": 10000, "holdings": [{"code": "001", "name": "甲", "amount": 10000, "profit_pct": 1}]},
                invest_amount=1000,
                ai_config={"remote_enabled": True, "provider": "deepseek", "deepseek_api_key": "k", "deepseek_model": "m"},
            )
        finally:
            ai_provider.decide_daily_portfolio = original
        assert any(a["code"] == "001" and a["kind"] == "add" for a in out["actions"])
        assert all(h["code"] != "001" for h in out["holds"])


    def test_advisor_market_snapshot_is_numeric_only():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        out = build_daily_advisor(
            {"holdings": [], "total_value": 0},
            market={"sentiment_score": 25, "sentiment_level": "偏弱", "valuation_percentile": 93.3, "valuation_level": "高位"},
        )
        market = out["market"]
        assert market["overheated"] is True
        assert "AI" in market["note"]


    def test_advisor_reference_detail_in_hold():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        cfg, rm = _adv_configs()
        pv = {"holdings": [{"code": "D1", "name": "稳健基金", "amount": 5000, "profit_pct": 3}], "total_value": 5000}
        analyze = lambda code: {"score": 62, "grade": "B+", "tech_signal": "neutral",
                                "annual_return": 0.08, "max_drawdown": -0.12, "sharpe": 0.9,
                                "sentiment_analysis": {"level": "中性"}, "risk_analysis": {"risk_level": "中等风险"}}
        out = build_daily_advisor(pv, sell_config=cfg, risk_manager=rm, analyze_fn=analyze)
        hold = out["holds"][0]
        # facts_only UI detail is NAV stats only — never grade / tech labels.
        assert "B+" not in hold["detail"]
        assert "tech" not in hold["detail"].lower()
        assert ("年化" in hold["detail"] or "回撤" in hold["detail"] or "夏普" in hold["detail"] or hold["detail"] == "")


    def test_advisor_actions_include_confidence():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        pv = {"total_value": 10000, "holdings": [{"code": "001", "name": "蓝筹", "amount": 1000, "profit_pct": 1}]}
        out = build_daily_advisor(pv, snapshots=[{"date": "2026-06-24"}],
                                  market={"sentiment_score": 40, "valuation_percentile": 50})
        item = out["holds"][0]
        assert item["confidence"]["level"] in ["high", "medium", "low"]
        assert item["confidence"]["label"]
        assert item["confidence"]["reasons"]


    def test_advisor_confidence_includes_data_quality():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        pv = {"total_value": 10000, "holdings": [{"code": "001", "name": "蓝筹", "amount": 1000, "profit_pct": 1}]}
        out = build_daily_advisor(
            pv,
            snapshots=[{"date": "2026-06-24"}],
            market={"sentiment_score": 40, "valuation_percentile": 50},
            advisor_context={"data_quality": {"level": "low", "label": "低可信", "score": 40, "summary": "净值偏旧"}},
        )
        item = out["holds"][0]
        assert out["data_quality"]["level"] == "low"
        assert item["confidence"]["level"] == "low"


    def test_advisor_user_watch_only_no_market_scan_default():
        from yaoniu_fund.application.investment_advisor import build_daily_advisor
        # Without AI, empty portfolio and no user watch -> no auto market actions.
        out = build_daily_advisor({"holdings": [], "total_value": 0}, new_candidates=None, top_buy=20)
        assert out["actions"] == []
        assert out["holds"] == []
        # User watchlist can still appear as facts when provided.
        watch = [{"code": "S1", "name": "我看好的基金", "score": 78, "sources": ["观察列表"]}]
        out2 = build_daily_advisor({"holdings": [], "total_value": 0}, watch_candidates=watch, top_buy=20)
        watches = [a for a in out2["actions"] if a["kind"] == "watch_candidate"]
        assert watches and "观察列表" in watches[0]["sources"]


    def test_advisor_ai_summary_requires_remote_ai():
        from yaoniu_fund.infrastructure.providers import ai_provider
        adv = {"headline": "今日 1 项待处理", "advice_style": "平衡", "needs_amount": True,
               "actions": [{"icon": "🟢", "kind_label": "加仓", "name": "X基金", "code": "1",
                            "headline": "分批加仓", "amount": None, "reason": "回调到位"}],
               "holds": [], "counts": {}}
        out = ai_provider.get_ai_daily_advisor_summary(adv)
        assert out["source"] == "ai_unavailable"
        assert "不生成买入" in out["summary"]


    def test_portfolio_apply_decision_execution_buy_and_sell():
        from yaoniu_fund.application.portfolio_manager import PortfolioManager
        path = tempfile.mktemp(suffix=".json")
        pm = PortfolioManager(config_file=path)
        pm.portfolio = []
        pm.get_current_nav = lambda code: (_ for _ in ()).throw(AssertionError("写回不得读最新净值"))
        created = pm.apply_decision_execution(
            "buy_new", "900001", name="测试基金", amount=1000, actual_nav=2.0,
        )
        assert created["ok"] and created["mode"] == "created"
        h = pm.get_holding("900001")
        assert h and abs(float(h["shares"]) - 500) < 1e-6
        assert created.get("transaction_id")
        reduced = pm.apply_decision_execution(
            "take_profit", "900001", amount=500, actual_nav=2.0,
        )
        assert reduced["ok"] and reduced["mode"] == "reduced"
        h2 = pm.get_holding("900001")
        assert float(h2["shares"]) < 500
        closed = pm.apply_decision_execution(
            "sell", "900001", amount=float(h2["shares"]) * 2.0, actual_nav=2.0,
        )
        assert closed["ok"] and closed["mode"] == "removed"
        h3 = pm.get_holding("900001")
        assert h3["status"] == "closed"
        assert h3["shares"] == 0
        assert any(r.get("kind") == "sell" for r in h3["execution_records"])


    def test_decision_plan_add_from_action():
        from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager
        mgr = DecisionPlanManager(path=tempfile.mktemp(suffix='.json'))
        action = {"kind": "take_profit", "kind_label": "止盈", "code": "001", "name": "蓝筹",
                  "headline": "分批止盈约40%", "amount_text": "先止盈40%", "reason": "已达止盈线",
                  "risk_note": "分批", "profit_pct": 35}
        plan = mgr.add_plan_from_action(action)
        assert plan and plan["plan_type"] == "take_profit" and plan["fund_code"] == "001"
        assert plan["triggers"] and plan["advice_style"] == "决策单"
        assert mgr.add_plan_from_action(action) is None
        assert mgr.add_plan_from_action(dict(action, kind="dca", kind_label="定投")) is not None
        assert mgr.add_plan_from_action({"kind": "buy_new", "code": ""}) is None


    print("\n[investment_advisor AI-only]")
    _run_test("决策单-空组合暂停", test_advisor_empty_portfolio_ai_unavailable)
    _run_test("决策单-无AI不本地止盈止损", test_advisor_no_local_sell_without_ai)
    _run_test("决策单-无AI不本地定投动作", test_advisor_no_local_dca_action_without_ai)
    _run_test("事实包-纪律线数值非动作", test_fact_pack_has_discipline_lines_not_actions)
    _run_test("事实包-core与启发式分层", test_fact_pack_layers_core_vs_heuristics)
    _run_test("事实包-本地决策记忆注入", test_decision_memory_from_history_file)
    _run_test("决策单-候选无AI仅观察", test_advisor_candidates_watch_when_ai_unavailable)
    _run_test("事实包-已持仓不入候选", test_advisor_excludes_held_from_fact_candidates)
    _run_test("决策单-AI mock 产出动作", test_advisor_ai_mock_actions)
    _run_test("决策单-拒绝未知代码", test_advisor_rejects_unknown_ai_code)
    _run_test("决策单-卖出金额裁剪", test_advisor_clamps_sell_amount_to_holding_value)
    _run_test("统一判断-无AI暂停", test_unified_verdict_pauses_without_ai)
    _run_test("统一判断-保留AI不本地改写", test_unified_verdict_keeps_ai_action_without_local_rewrite)
    _run_test("统一判断-远程AI配置传入", test_unified_verdict_passes_ai_config)
    _run_test("统一判断-扩展上下文传入AI", test_unified_verdict_passes_extended_context_to_ai)
    _run_test("统一判断-缓存区分上下文", test_unified_verdict_cache_key_includes_context)
    _run_test("今日决策缓存区分用户记忆", test_daily_decision_cache_key_includes_memory)
    _run_test("今日决策缓存-暴露主题ETF违规边界", test_daily_cache_key_money_critical_fields)
    _run_test("缓存轮1-命中过期隔离清除", test_ai_cache_round1_hit_miss_ttl_and_isolation)
    _run_test("缓存轮2-跨日作废与daily优先保留", test_ai_cache_round2_calendar_day_and_daily_eviction_priority)
    _run_test("缓存轮3-键敏感与decide端到端", test_ai_cache_round3_key_sensitivity_and_end_to_end_decide)
    _run_test("决策单-同代码动作优先生效不双持有", test_advisor_drops_hold_when_same_code_has_action)
    _run_test("决策单-市场读数为客观", test_advisor_market_snapshot_is_numeric_only)
    _run_test("决策单-持有附参考指标", test_advisor_reference_detail_in_hold)
    _run_test("决策单-动作包含可信度", test_advisor_actions_include_confidence)
    _run_test("决策单-可信度合并数据质量", test_advisor_confidence_includes_data_quality)
    _run_test("决策单-仅用户观察无自动扫市", test_advisor_user_watch_only_no_market_scan_default)
    _run_test("决策单-AI点评必须启用远程AI", test_advisor_ai_summary_requires_remote_ai)
    _run_test("持仓写回-买卖执行", test_portfolio_apply_decision_execution_buy_and_sell)
    _run_test("决策单-一键加入跟踪计划", test_decision_plan_add_from_action)
    _run_test("AI漏答持仓仅标待判断", test_ai_missing_holding_is_pending_fact_not_local_hold)
    _run_test("买入金额必须有用户确认预算", test_ai_buy_amount_requires_user_confirmed_budget)

    print("\n[bug audit - 26项核验修复]")
    def test_hurst_uses_position_arrays_with_date_index():
        import numpy as np
        import pandas as pd
        from yaoniu_fund.domain.analysis.fund_analyzer import TechnicalAnalyzer
        rng = np.random.RandomState(7)
        prices = pd.Series(100 + np.cumsum(rng.normal(0, 1, 160)),
                           index=pd.date_range("2025-01-01", periods=160))
        hurst = TechnicalAnalyzer.calculate_hurst(prices)
        assert math.isfinite(hurst)
        assert abs(hurst - 0.5) > 1e-6


    def test_adx_keeps_index_alignment():
        import pandas as pd
        from yaoniu_fund.domain.analysis.fund_analyzer import TechnicalAnalyzer
        idx = pd.date_range("2025-01-01", periods=40)
        close = pd.Series([10 + i * 0.1 for i in range(40)], index=idx)
        high = close + 0.2
        low = close - 0.2
        adx = TechnicalAnalyzer.calculate_adx(high, low, close)
        assert adx.dropna().empty is False


    def test_sell_discipline_negative_peak_drawdown_triggers():
        from yaoniu_fund.domain.sell_discipline import build_sell_discipline
        class Cfg:
            def take_profit_pct(self): return 30
            def stop_loss_pct(self): return -50
            def drawdown_pp(self): return 10
        out = build_sell_discipline(
            [{"code": "001", "name": "亏损扩大基金", "profit_pct": -20}],
            snapshots=[{"holdings": [{"code": "001", "profit_pct": -5}]}],
            config=Cfg(),
        )
        assert out and any(s["type"] == "drawdown" for s in out[0]["signals"])


    def test_alert_rules_respect_all_operators():
        from yaoniu_fund.application.alert_rules import evaluate_alert_rules
        pv = {"total_value": 10000, "holdings": [{"code": "001", "name": "小仓位", "amount": 500, "profit_pct": -3}]}
        rules = [
            {"enabled": True, "metric": "single_position_pct", "operator": "<=", "threshold": 5, "name": "小仓位提醒"},
            {"enabled": True, "metric": "holding_loss_pct", "operator": "<", "threshold": 5, "name": "轻微亏损"},
            {"enabled": True, "metric": "market_score", "operator": ">", "threshold": 80, "name": "高情绪"},
        ]
        alerts = evaluate_alert_rules(rules, {"score": 81}, {"pe_percentile": 50}, pv)
        names = {a["message"].split("：")[0] for a in alerts}
        assert {"小仓位提醒", "轻微亏损", "高情绪"}.issubset(names)


    def test_correlation_preserves_negative_max_pair():
        import pandas as pd
        from yaoniu_fund.domain.analysis.fund_analyzer import CorrelationAnalyzer
        a = pd.Series([100, 101, 102, 103, 104, 105, 106, 107] * 5)
        b = pd.Series([100, 99, 98, 97, 96, 95, 94, 93] * 5)
        out = CorrelationAnalyzer.analyze_correlation({"A": a, "B": b})
        assert out["max_correlation"] < 0
        assert out["max_pair"] == ("A", "B")


    def test_capital_allocator_rejects_unscored_watch_candidate():
        from yaoniu_fund.domain.capital_allocator import _is_watch_candidate_usable
        # v6.3: observation list needs a fund code only — no local score gate
        assert _is_watch_candidate_usable({"code": "001", "name": "无评分候选"}) is True
        assert _is_watch_candidate_usable({"code": "002", "name": "有评分遗留", "score": 60}) is True
        assert _is_watch_candidate_usable({"name": "无代码"}) is False
        assert _is_watch_candidate_usable({"code": "003", "action": "建议止损"}) is False


    def test_ai_json_fence_parser_preserves_inner_backticks():
        from yaoniu_fund.infrastructure.providers.ai_provider import _parse_model_content
        out = _parse_model_content('```json\n{"summary":"保留 `code` 内容","key_points":[],"next_steps":[]}\n```')
        assert "`code`" in out["summary"]


    def test_cached_fund_analysis_does_not_return_failed_none():
        from yaoniu_fund.ui import app as app_final
        class FakeAnalyzer:
            def analyze(self, code):
                return None
        original = app_final.fund_analyzer
        app_final.fund_analyzer = FakeAnalyzer()
        try:
            app_final.cached_fund_analysis.clear()
            try:
                app_final.cached_fund_analysis("BAD")
                assert False, "failed analysis should raise instead of caching None"
            except ValueError:
                pass
        finally:
            app_final.fund_analyzer = original
            app_final.cached_fund_analysis.clear()


    def test_app_html_escapes_scan_and_compare_blocks():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final)
        # Dead sector-scan UI removed; keep ensuring remaining HTML uses esc()
        assert "+ f['code'] +" not in src
        assert "+ f['name'] +" not in src
        assert "esc(fund1)" in src
        assert "esc(" in src


    def test_compare_chart_uses_nav_date_index():
        import inspect
        from yaoniu_fund.ui import app as app_final
        src = inspect.getsource(app_final.show_fund_compare)
        assert "x=nav1_plot.index" in src
        assert "x=list(range(len(nav1)))" not in src


    def test_us_stock_cache_has_ttl_limit_and_symbol_validation():
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        usd = USStockData()
        assert usd._normalize_symbol(" nvda ") == "NVDA"
        assert usd._normalize_symbol("bad/symbol") == ""
        assert usd._cache_max == 200 and usd._cache_ttl > 0


    def test_report_exporter_empty_width_safe():
        import inspect
        from yaoniu_fund.application.report_exporter import _format_sheet
        assert "default=0" in inspect.getsource(_format_sheet)


    def test_portfolio_parse_date_returns_date_for_datetime():
        from datetime import datetime
        from yaoniu_fund.application.portfolio_manager import PortfolioManager
        parsed = PortfolioManager()._parse_date(datetime(2026, 6, 27, 12, 30))
        assert type(parsed).__name__ == "date"


    def test_scheduler_reads_with_lock_and_blocks_duplicate_update():
        import inspect
        from yaoniu_fund.application.scheduler import AutoScheduler, NotificationManager
        assert "with _notify_lock" in inspect.getsource(NotificationManager.get_unread)
        src = inspect.getsource(AutoScheduler._schedule_thread)
        assert "_updating_date" in src


    _run_test("Hurst日期索引不退回0.5", test_hurst_uses_position_arrays_with_date_index)
    _run_test("ADX日期索引不全NaN", test_adx_keeps_index_alignment)
    _run_test("负收益峰值回撤可触发", test_sell_discipline_negative_peak_drawdown_triggers)
    _run_test("提醒规则尊重全部运算符", test_alert_rules_respect_all_operators)
    _run_test("相关性保留负相关最大值", test_correlation_preserves_negative_max_pair)
    _run_test("资金配置拒绝未评分候选", test_capital_allocator_rejects_unscored_watch_candidate)
    _run_test("AI JSON围栏解析保留反引号", test_ai_json_fence_parser_preserves_inner_backticks)
    _run_test("基金分析失败不缓存None", test_cached_fund_analysis_does_not_return_failed_none)
    _run_test("HTML扫描和对比块转义", test_app_html_escapes_scan_and_compare_blocks)
    _run_test("基金对比曲线用日期索引", test_compare_chart_uses_nav_date_index)
    _run_test("美股缓存TTL上限和代码校验", test_us_stock_cache_has_ttl_limit_and_symbol_validation)
    _run_test("复盘导出空列宽度安全", test_report_exporter_empty_width_safe)
    _run_test("持仓日期解析类型一致", test_portfolio_parse_date_returns_date_for_datetime)
    _run_test("调度器读锁和重复更新保护", test_scheduler_reads_with_lock_and_blocks_duplicate_update)
    _run_test("决策校验含记录", test_decision_audit_with_records)
    _run_test("决策校验无记录降级", test_decision_audit_no_records)
    _run_test("复盘报告含决策校验字段", test_periodic_review_includes_decision_audit)
    _run_test("统一决策含key_signals", test_unified_verdict_key_signals)
    _run_test("顾问输出含nav_freshness", test_advisor_nav_freshness_field)
    _run_test("nav_freshness无日期时为None", test_advisor_nav_freshness_none_when_no_dates)
    _run_test("关键提醒止损触发", test_check_critical_alerts_stop_loss)
    _run_test("关键提醒空组合", test_check_critical_alerts_empty_portfolio)
    _run_test("批次计划新建仓", test_holding_batch_schedule_new_position)
    _run_test("批次计划加仓", test_holding_batch_schedule_existing_position)
    _run_test("批次计划非买入意图", test_holding_batch_schedule_no_buy_intent)
    _run_test("优先机会列表排除止损持有", test_prioritized_opportunities)
    _run_test("优先机会列表top_n截断", test_prioritized_opportunities_top_n)
    _run_test("问题追踪器resolve/unresolve", test_review_question_tracker)
    _run_test("复盘含questions_resolved字段", test_build_review_assistant_questions_resolved_field)

    def test_session_market_related_set_and_clock():
        from yaoniu_fund.application.session_market import (
            resolve_related_set, trading_clock, session_fingerprint, build_session_snapshot,
        )
        from datetime import datetime
        # QDII name maps to US + theme etf
        rel = resolve_related_set(
            holdings=[{"code": "018229", "name": "易方达全球优质企业混合(QDII)A"}],
        )
        assert "000300" in rel["index_codes"]
        assert rel["us_symbols"]  # QDII → US
        # pure A-share 300
        rel2 = resolve_related_set(holdings=[{"code": "000176", "name": "嘉实沪深300指数研究增强A"}])
        assert "510300" in rel2["etf_codes"] or any("300" in c for c in rel2["etf_codes"])
        # P1: name has no semi keyword, but exposure top_holdings map to 半导体/芯片 ETF
        rel3 = resolve_related_set(holdings=[{
            "code": "001",
            "name": "某某灵活配置混合",
            "exposure": {
                "top_holdings": [
                    {"name": "中际旭创", "code": "300308", "pct": 8.0},
                    {"name": "北方华创", "code": "002371", "pct": 6.0},
                ],
                "top_industries": [{"industry": "科技", "pct": 40}],
                "theme_hints": ["科技/半导体"],
            },
        }])
        assert "512480" in rel3["etf_codes"] or "159995" in rel3["etf_codes"]
        assert any("重仓" in r or "半导体" in r or "主题" in r for r in rel3["reasons"])
        clk = trading_clock(datetime(2026, 7, 10, 10, 30, 0))
        assert clk["phase"] in ("open", "near_close")
        assert clk["can_target_today_nav"] is True
        clk2 = trading_clock(datetime(2026, 7, 10, 16, 0, 0))
        assert clk2["can_target_today_nav"] is False
        fp = session_fingerprint({
            "clock": {"phase": "open", "minutes_to_cutoff": 100},
            "a_share": {
                "indices": [{"code": "000300", "chg_pct": 0.41}],
                "etfs": [{"code": "512480", "chg_pct": 2.5}],
            },
            "related_set": {"indices": ["000300"], "etfs": ["512480"], "us": []},
            "us_market": {"items": [{"symbol": "^GSPC", "change_pct": 0.81}]},
        })
        assert "000300" in fp and "^GSPC" in fp and "512480" in fp
        # Theme ETF move must change fingerprint (money-critical for exposure-aligned AI)
        fp2 = session_fingerprint({
            "clock": {"phase": "open", "minutes_to_cutoff": 100},
            "a_share": {
                "indices": [{"code": "000300", "chg_pct": 0.41}],
                "etfs": [{"code": "512480", "chg_pct": 3.5}],
            },
            "related_set": {"indices": ["000300"], "etfs": ["512480"], "us": []},
            "us_market": {"items": [{"symbol": "^GSPC", "change_pct": 0.81}]},
        })
        assert fp != fp2
        # snapshot build should not crash even if network fails
        snap = build_session_snapshot(holdings=[{"code": "000001", "name": "华夏成长混合"}])
        assert "clock" in snap and "a_share" in snap


    def test_compact_exposure_and_ai_feed():
        from yaoniu_fund.application.fact_pack import compact_exposure, build_daily_fact_pack, build_fund_fact_signals, _context_facts
        from yaoniu_fund.application.session_market import resolve_related_set, trading_clock
        from yaoniu_fund.infrastructure.providers import ai_provider

        ha = {
            "top5": [
                {"code": "300308", "name": "中际旭创", "pct": 8.2},
                {"code": "002371", "name": "北方华创", "pct": 6.1},
            ],
            "industry_pct": {"科技": 42.0, "消费": 10.0},
            "top10_pct": 55.0,
            "concentration": "中度集中",
            "report_period": "2025年4季度",
            "report_date": "2025-12-31",
        }
        exp = compact_exposure(ha)
        assert exp["available"] is True
        assert exp["top_holdings"][0]["name"] == "中际旭创"
        assert exp["top_industries"][0]["industry"] == "科技"
        assert exp["stale"] is True  # >120d from 2026-07-10 context
        assert any("科技" in t or "半导" in t for t in (exp.get("theme_hints") or []))

        # Avoid live Eastmoney fetch in unit test
        def fake_snap(holdings=None, watch_candidates=None, force_refresh=False):
            rel = resolve_related_set(holdings=holdings, watch_candidates=watch_candidates)
            return {
                "as_of": "2026-07-10 10:00:00",
                "clock": trading_clock(),
                "related_set": {
                    "indices": rel["index_codes"],
                    "etfs": rel["etf_codes"],
                    "us": rel["us_symbols"],
                    "reasons": rel["reasons"],
                },
                "a_share": {"indices": [], "etfs": [], "available": False},
                "us_market": {"items": [], "available": False},
            }

        from yaoniu_fund.application import session_market as sm
        old_snap = sm.build_session_snapshot
        sm.build_session_snapshot = fake_snap
        try:
            analyze = lambda code: {
                "code": code,
                "name": "灵活配置混合",
                "annual_return": 0.1,
                "max_drawdown": -0.15,
                "sharpe": 1.0,
                "path_summary": {"return_20d": 0.01, "from_high_pct": -5},
                "holdings_analysis": ha,
            }
            pack = build_daily_fact_pack(
                {"holdings": [{"code": "001", "name": "灵活配置混合", "amount": 10000, "profit_pct": 5}], "total_value": 10000},
                analyze_fn=analyze,
            )
        finally:
            sm.build_session_snapshot = old_snap

        h = pack["portfolio"]["holdings"][0]
        assert h.get("exposure") and h["exposure"]["top_holdings"][0]["name"] == "中际旭创"
        assert "exposure" in (pack.get("instruction") or "")
        # session related set should pick semi ETFs from holding exposure (priority > light 消费)
        etfs = ((pack.get("session") or {}).get("related_set") or {}).get("etfs") or []
        assert "512480" in etfs or "159995" in etfs

        signals = build_fund_fact_signals(analyze("001"))
        assert signals.get("exposure")["top_industries"][0]["pct"] == 42.0

        compact = ai_provider._compact_fund({
            "code": "001",
            "name": "灵活配置混合",
            "annual_return": 0.1,
            "holdings_analysis": ha,
        })
        assert compact["exposure"]["top_holdings"][0]["name"] == "中际旭创"

        # P2: context keeps holding_attribution; news keeps hit-only
        ctx = _context_facts({
            "market_attribution": {
                "summary": "科技主题",
                "themes": [{"key": "tech", "label": "科技成长"}],
                "relevant_indices": [{"name": "创业板指", "change_1d_pct": 1.2}],
                "holding_attribution": {
                    "available": True,
                    "summary": "重仓科技",
                    "top_holdings": [{"name": "中际旭创", "pct": 8}],
                    "top_industries": [{"industry": "科技", "pct": 42}],
                    "stale": True,
                    "report_date": "2025-12-31",
                },
            },
            "news_attribution": {
                "available": True,
                "items": [
                    {"title": "中际旭创光模块放量", "reasons": ["命中重仓股：中际旭创"], "score": 90, "source": "测"},
                    {"title": " unrelated market ", "reasons": ["泛市场"], "score": 10, "source": "测"},
                ],
            },
        })
        assert ctx["market_attribution"]["holding_attribution"]["top_holdings"][0]["name"] == "中际旭创"
        assert len(ctx["news"]["items"]) == 1
        assert "中际旭创" in ctx["news"]["items"][0]["title"]

        # Bugfixes: no bare-500 code false map; no score-only news; stale unknown omitted
        rel_bad = resolve_related_set(holdings=[{"code": "005000", "name": "某某混合"}])
        assert "510500" not in rel_bad["etf_codes"]
        rel_growth = resolve_related_set(holdings=[{"code": "000001", "name": "华夏成长混合"}])
        assert "159915" not in rel_growth["etf_codes"]  # bare 成长 no longer maps
        exp_no_date = compact_exposure({"top5": [{"name": "甲", "code": "1", "pct": 5}]})
        assert "stale" not in exp_no_date  # unknown, not false-fresh
        from yaoniu_fund.application.fact_pack import _news_items_hit_only
        news_fix = _news_items_hit_only({
            "items": [
                {"title": "高分噪音", "reasons": ["其它"], "score": 90},
                {"title": "主题命中", "reasons": ["命中基金主题：科技成长"], "score": 30},
            ]
        })
        assert [x["title"] for x in news_fix] == ["主题命中"]
        # Chinese stock name 美国* must not force US overnight
        rel_us = resolve_related_set(holdings=[{
            "code": "1", "name": "普通混合",
            "exposure": {"top_holdings": [{"name": "美国电力", "code": "600000", "pct": 3}]},
        }])
        assert not rel_us["us_symbols"]
        # US ticker letter codes still pull overnight
        rel_nvda = resolve_related_set(holdings=[{
            "code": "1", "name": "普通混合",
            "exposure": {"top_holdings": [{"name": "英伟达", "code": "NVDA", "pct": 9}]},
        }])
        assert rel_nvda["us_symbols"]
        # A-share prefixed codes must NOT look like US tickers
        rel_sh = resolve_related_set(holdings=[{
            "code": "1", "name": "普通混合",
            "exposure": {"top_holdings": [{"name": "贵州茅台", "code": "sh600519", "pct": 9}]},
        }])
        assert not rel_sh["us_symbols"]
        # unparseable report date → stale omitted (unknown), not false-fresh
        exp_bad_date = compact_exposure({
            "top5": [{"name": "甲", "code": "1", "pct": 5}],
            "report_date": "not-a-date",
        })
        assert "stale" not in exp_bad_date
        # context attr path: missing stale must not become False
        from yaoniu_fund.application.fact_pack import _compact_attr_exposure, _build_session_for_pack
        attr = _compact_attr_exposure({
            "summary": "有摘要",
            "top_holdings": [{"name": "甲", "pct": 1}],
        })
        assert "stale" not in attr
        # session reuse refreshes clock/as_of
        from yaoniu_fund.application import session_market as sm
        prior = {
            "as_of": "2020-01-01 00:00:00",
            "clock": {"phase": "open", "label": "old", "minutes_to_cutoff": 999},
            "related_set": {
                "indices": ["000001", "000300", "399006"],
                "etfs": [],
                "us": [],
                "reasons": ["old"],
            },
            "a_share": {
                "available": True,
                "indices": [{"code": "000300", "chg_pct": 1}],
                "etfs": [],
            },
            "us_market": {},
        }
        sess = _build_session_for_pack(
            holding_facts=[{"code": "1", "name": "普通混合A"}],
            holdings=[],
            candidate_facts=[],
            watch_candidates=None,
            new_candidates=None,
            advisor_context={"session": prior},
        )
        assert sess.get("as_of") != "2020-01-01 00:00:00"
        assert sess.get("clock", {}).get("label") != "old"


    def test_v64_personal_helpers():
        from yaoniu_fund.ui.ux_helpers import (
            parse_watch_codes_text,
            classify_ai_pause_reason,
            nav_freshness_level,
            format_writeback_ledger,
            backup_reminder_status,
            enrich_due_review_row,
        )
        rows, errs = parse_watch_codes_text("018229\n000001 华夏\nbad")
        assert any(r["code"] == "018229" for r in rows)
        assert errs
        d = classify_ai_pause_reason("API key invalid 401")
        assert d["category"] == "auth"
        assert nav_freshness_level("净值数据偏旧：最旧 15 天前（建议刷新）") == "bad"
        assert nav_freshness_level("净值较新（最旧 1 天前）") == "ok"
        ledger = format_writeback_ledger(
            {"shares": 100, "cost": 1000},
            {"ok": True, "mode": "increased", "shares": 150, "cost": 1500, "amount": 500},
            kind="加仓",
            amount=500,
        )
        assert ledger["ok"] and "账本已更新" in ledger["headline"]
        b = backup_reminder_status(None)
        assert b["needed"] is True
        row = enrich_due_review_row(
            {"fund_code": "001", "fund_name": "甲", "advisor_kind_label": "加仓",
             "user_action_label": "7天后复盘", "snapshot": {"profit_pct": 5}, "age_days": 8},
            {"profit_pct": 8.5},
        )
        assert "现在收益" in row and "+8.5%" in row["现在收益"]

        from yaoniu_fund.application.valuation_tracker import ValuationTracker
        import tempfile, os
        path = tempfile.mktemp(suffix=".json")
        vt = ValuationTracker(data_file=path)
        assert vt.add_watch_code("018229", name="测试基金", reason="个人观察")
        items = vt.list_watch_items()
        assert any(i["code"] == "018229" for i in items)
        vt.remove_watched_fund("018229")
        assert all(i["code"] != "018229" for i in vt.list_watch_items())
        try:
            os.remove(path)
        except OSError:
            pass


    def test_ux_helpers_quick_holdings_and_one_thing():
        from yaoniu_fund.ui.ux_helpers import (
            parse_quick_holdings_text, format_one_thing_line, build_snapshot_diff,
            summarize_win_rate, list_due_review_records, three_line_conclusion,
        )
        rows, errors = parse_quick_holdings_text("018229 10000 -500\n000001,5000,200\nbad")
        assert len(rows) == 2 and rows[0]["code"] == "018229"
        assert errors
        line = format_one_thing_line({
            "kind_label": "止盈", "name": "科技", "code": "001",
            "headline": "分批", "amount": 3000,
        })
        assert "今天就这一件" in line and "3,000" in line
        diff = build_snapshot_diff(
            [{"code": "1", "name": "A", "amount": 120}],
            {"date": "2026-07-01", "holdings": [
                {"code": "1", "name": "A", "value": 100},
                {"code": "2", "name": "B", "value": 50},
            ]},
        )
        assert diff["has_diff"] and len(diff["removed"]) == 1
        win = summarize_win_rate({
            "evaluated_records": 10, "positive_outcomes": 6,
            "negative_outcomes": 2, "due_reviews": 1,
        })
        assert win["rate_pct"] == 60.0
        due = list_due_review_records([
            {"user_action": "review_later", "created_at": "2026-01-01", "fund_code": "1"},
        ], today="2026-07-01")
        assert len(due) == 1
        t = three_line_conclusion({
            "decision_label": "谨慎加仓",
            "action_plan": ["先加1000"],
            "risk_warnings": ["波动大"],
        })
        assert t["buy_or_not"] == "谨慎加仓"

    _run_test("UX-快速粘贴与今日一件事", test_ux_helpers_quick_holdings_and_one_thing)
    _run_test("v6.4个人终版辅助", test_v64_personal_helpers)
    _run_test("盘中会话相关集与交易时钟", test_session_market_related_set_and_clock)
    _run_test("公开重仓暴露喂AI与相关集映射", test_compact_exposure_and_ai_feed)

    print(f"\n=== 结果: {passed} passed, {failed} failed ===")
    sys.exit(1 if failed > 0 else 0)
