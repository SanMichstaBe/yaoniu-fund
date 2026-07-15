"""备份恢复多文件事务集成测试。"""


import pytest

from yaoniu_fund.application.portfolio_manager import PortfolioManager
from yaoniu_fund.infrastructure.storage import backup as backup_module
from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file


@pytest.mark.integration
def test_restore_second_file_failure_rolls_back_every_modified_file(tmp_path, monkeypatch):
    """第二个文件写入失败时，第一个文件也必须恢复到原值。"""
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    save_json_file(source / "portfolio.json", [
        {"code": "NEW", "name": "新持仓", "cost": 200, "shares": 100},
    ])
    save_json_file(source / "pending_orders.json", [
        {"id": "new-order", "code": "002", "amount": 200, "status": "pending"},
    ])
    save_json_file(target / "portfolio.json", [
        {"code": "OLD", "name": "旧持仓", "cost": 100, "shares": 100},
    ])
    save_json_file(target / "pending_orders.json", [
        {"id": "old-order", "code": "001", "amount": 100, "status": "pending"},
    ])
    payload = backup_module.create_backup_bytes(backup_module.MODE_FULL, base_dir=source)
    original_save = backup_module.save_json_file

    def fail_pending(path, data):
        if str(path).endswith("pending_orders.json"):
            raise OSError("simulated second-file failure")
        return original_save(path, data)

    monkeypatch.setattr(backup_module, "save_json_file", fail_pending)

    with pytest.raises(RuntimeError, match="已自动回滚"):
        backup_module.restore_backup(
            payload,
            restore_mode=backup_module.MODE_FULL,
            base_dir=target,
            backup_current=False,
        )

    assert load_json_file(target / "portfolio.json", [], strict=True)[0]["code"] == "OLD"
    assert load_json_file(target / "pending_orders.json", [], strict=True)[0]["id"] == "old-order"


@pytest.mark.integration
def test_restore_refreshes_live_portfolio_manager_state(tmp_path):
    """恢复成功后，已存在的 manager 与后续写入都应基于恢复后的账本。"""
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    save_json_file(source / "portfolio.json", [
        {"code": "RESTORED", "name": "恢复持仓", "cost": 300, "shares": 200},
    ])
    payload = backup_module.create_backup_bytes(backup_module.MODE_FULL, base_dir=source)
    manager = PortfolioManager(
        config_file=str(target / "portfolio.json"),
        pending_file=str(target / "pending.json"),
    )
    manager.portfolio = [{"code": "OLD", "name": "旧持仓", "cost": 100, "shares": 100}]
    manager.save_portfolio()

    backup_module.restore_backup(
        payload,
        restore_mode=backup_module.MODE_FULL,
        base_dir=target,
        backup_current=False,
    )
    manager.add_or_update_dca_plan("NEW", "新增计划", 100, "2026-07-13")

    reloaded = PortfolioManager(
        config_file=str(target / "portfolio.json"),
        pending_file=str(target / "pending.json"),
    )
    assert reloaded.get_holding("RESTORED")["cost"] == 300
    assert reloaded.get_holding("NEW")["dca_plan"]["amount"] == 100
    assert reloaded.get_holding("OLD") is None
