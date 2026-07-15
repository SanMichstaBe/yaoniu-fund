"""破坏性持仓操作与存储层恢复边界集成测试。"""

import copy
import sys

import pytest

from yaoniu_fund.application import portfolio_manager as portfolio_module
from yaoniu_fund.application.portfolio_manager import PortfolioManager
from yaoniu_fund.infrastructure.storage import backup as backup_module
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file
from yaoniu_fund.infrastructure.storage.portfolio_operations import PortfolioOperationError


def build_manager(tmp_path):
    """使用独立临时账本创建持仓管理器。"""
    return PortfolioManager(
        config_file=str(tmp_path / "portfolio.json"),
        pending_file=str(tmp_path / "pending.json"),
    )


@pytest.mark.integration
def test_clear_success_updates_disk_backup_and_all_live_managers(tmp_path):
    """成功清空时主账本、恢复副本和全部活跃 manager 必须保持一致。"""
    # Arrange
    first = build_manager(tmp_path)
    before = [{"code": "001", "name": "测试基金", "cost": 100, "shares": 100}]
    first.portfolio = copy.deepcopy(before)
    first.save_portfolio()
    second = build_manager(tmp_path)

    # Act
    cleared = first.clear_all_holdings()

    # Assert
    assert cleared == 1
    assert first.portfolio == []
    assert second.portfolio == []
    assert load_json_file(first.config_file, None, strict=True) == []
    assert load_json_file(first.config_file + ".backup.json", None, strict=True) == before


@pytest.mark.integration
def test_clear_write_after_success_failure_restores_memory_and_disk(tmp_path, monkeypatch):
    """主账本已经写空后才抛错时，必须从事务快照恢复内存与磁盘。"""
    # Arrange
    manager = build_manager(tmp_path)
    before = [{"code": "001", "name": "测试基金", "cost": 100, "shares": 100}]
    manager.portfolio = copy.deepcopy(before)
    manager.save_portfolio()
    original_save = portfolio_module.save_json_file
    failed = {"value": False}

    def fail_after_clear(path, data):
        if str(path) == manager.config_file and data == [] and not failed["value"]:
            failed["value"] = True
            original_save(path, data)
            raise OSError("simulated post-write failure")
        return original_save(path, data)

    monkeypatch.setattr(portfolio_module, "save_json_file", fail_after_clear)

    # Act / Assert
    with pytest.raises(PortfolioOperationError, match="已恢复") as captured:
        manager.clear_all_holdings()

    assert captured.value.state_uncertain is False
    assert manager.portfolio == before
    assert load_json_file(manager.config_file, None, strict=True) == before
    assert load_json_file(manager.config_file + ".backup.json", None, strict=True) == before


@pytest.mark.integration
def test_clear_rollback_failure_marks_uncertain_and_matches_actual_disk(tmp_path, monkeypatch):
    """清空和回滚连续失败时必须显式标记不确定，并让活跃状态反映实际磁盘。"""
    # Arrange
    manager = build_manager(tmp_path)
    before = [{"code": "001", "name": "测试基金", "cost": 100, "shares": 100}]
    manager.portfolio = copy.deepcopy(before)
    manager.save_portfolio()
    original_save = portfolio_module.save_json_file
    main_writes = {"count": 0}

    def fail_clear_and_rollback(path, data):
        if str(path) == manager.config_file:
            main_writes["count"] += 1
            if main_writes["count"] == 1:
                original_save(path, data)
                raise OSError("simulated clear failure")
            raise OSError("simulated rollback failure")
        return original_save(path, data)

    monkeypatch.setattr(portfolio_module, "save_json_file", fail_clear_and_rollback)

    # Act / Assert
    with pytest.raises(PortfolioOperationError, match="回滚不完整") as captured:
        manager.clear_all_holdings()

    assert main_writes["count"] == 2
    assert captured.value.state_uncertain is True
    assert load_json_file(manager.config_file, None, strict=True) == []
    assert manager.portfolio == []
    assert load_json_file(manager.config_file + ".backup.json", None, strict=True) == before


@pytest.mark.integration
def test_restore_portfolio_does_not_depend_on_application_compatibility_module(tmp_path, monkeypatch):
    """存储层恢复完整备份时不得反向导入根目录应用兼容模块。"""
    # Arrange
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    expected = [{"code": "RESTORED", "name": "恢复持仓", "cost": 300, "shares": 200}]
    save_json_file(source / "portfolio.json", expected)
    payload = backup_module.create_backup_bytes(backup_module.MODE_FULL, base_dir=source)
    monkeypatch.setitem(sys.modules, "portfolio_manager", None)

    # Act
    result = backup_module.restore_backup(
        payload,
        restore_mode=backup_module.MODE_FULL,
        base_dir=target,
        backup_current=False,
    )

    # Assert
    assert result["restored"] == ["portfolio.json"]
    assert load_json_file(target / "portfolio.json", None, strict=True) == expected
