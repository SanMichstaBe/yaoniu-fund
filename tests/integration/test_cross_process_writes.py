"""跨进程账本锁集成测试。"""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from yaoniu_fund.application.portfolio_manager import PortfolioManager


@pytest.mark.integration
def test_two_processes_add_different_holdings_without_lost_update(tmp_path):
    """两个进程同时新增不同持仓时，两条记录都必须保留。"""
    project_root = Path(__file__).resolve().parents[2]
    portfolio_path = tmp_path / "portfolio.json"
    pending_path = tmp_path / "pending.json"
    gate_path = tmp_path / "go"
    script = textwrap.dedent(
        """
        import sys
        import time
        from pathlib import Path

        from yaoniu_fund.application.portfolio_manager import PortfolioManager

        gate = Path(sys.argv[1])
        while not gate.exists():
            time.sleep(0.005)
        manager = PortfolioManager(config_file=sys.argv[2], pending_file=sys.argv[3])
        created = manager.add_or_update_dca_plan(sys.argv[4], sys.argv[5], 100, "2026-07-13")
        raise SystemExit(0 if created else 2)
        """
    )
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPATH"] = os.pathsep.join([str(project_root), str(project_root / "src")])
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                str(gate_path),
                str(portfolio_path),
                str(pending_path),
                code,
                name,
            ],
            cwd=project_root,
            env=environment,
        )
        for code, name in [("001", "第一只"), ("002", "第二只")]
    ]

    gate_path.touch()
    exit_codes = [process.wait(timeout=15) for process in processes]
    holdings = PortfolioManager(
        config_file=str(portfolio_path),
        pending_file=str(pending_path),
    ).portfolio

    assert exit_codes == [0, 0]
    assert {holding["code"] for holding in holdings} == {"001", "002"}


@pytest.mark.integration
def test_direct_dca_services_reload_state_after_cross_process_lock(tmp_path):
    """两个进程直接调用定投服务时，锁内必须重读账本并保留两条持仓。"""
    # Arrange
    project_root = Path(__file__).resolve().parents[2]
    portfolio_path = tmp_path / "portfolio.json"
    pending_path = tmp_path / "pending.json"
    gate_path = tmp_path / "go"
    ready_paths = [tmp_path / "ready-1", tmp_path / "ready-2"]
    script = textwrap.dedent(
        """
        import sys
        import time
        from pathlib import Path

        from yaoniu_fund.application.dca_confirmation_service import save_dca_plan
        from yaoniu_fund.application.portfolio_manager import PortfolioManager

        ready = Path(sys.argv[1])
        gate = Path(sys.argv[2])
        manager = PortfolioManager(config_file=sys.argv[3], pending_file=sys.argv[4])
        ready.touch()
        while not gate.exists():
            time.sleep(0.005)
        result = save_dca_plan(
            manager,
            sys.argv[5],
            sys.argv[6],
            100,
            "2026-07-13",
            today="2026-07-13",
            now="2026-07-13T09:00:00+08:00",
        )
        raise SystemExit(0 if result.get("ok") else 2)
        """
    )
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPATH"] = os.pathsep.join([str(project_root), str(project_root / "src")])
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                str(ready_path),
                str(gate_path),
                str(portfolio_path),
                str(pending_path),
                code,
                name,
            ],
            cwd=project_root,
            env=environment,
        )
        for ready_path, code, name in zip(
            ready_paths,
            ("001", "002"),
            ("第一只", "第二只"),
        )
    ]
    deadline = time.monotonic() + 10
    while not all(path.exists() for path in ready_paths) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert all(path.exists() for path in ready_paths)

    # Act
    gate_path.touch()
    exit_codes = [process.wait(timeout=15) for process in processes]
    holdings = PortfolioManager(
        config_file=str(portfolio_path),
        pending_file=str(pending_path),
    ).portfolio

    # Assert
    assert exit_codes == [0, 0]
    assert {holding["code"] for holding in holdings} == {"001", "002"}


@pytest.mark.integration
def test_history_rollback_keeps_cross_process_write_after_transaction(tmp_path):
    """历史保存失败回滚时，另一进程的新增必须在事务后写入且不能被覆盖。"""
    # Arrange
    project_root = Path(__file__).resolve().parents[2]
    portfolio_path = tmp_path / "portfolio.json"
    pending_path = tmp_path / "pending.json"
    history_entered = tmp_path / "history-entered"
    writer_done = tmp_path / "writer-done"
    manager = PortfolioManager(
        config_file=str(portfolio_path),
        pending_file=str(pending_path),
    )
    manager.portfolio = [{
        "code": "BASE", "name": "原持仓", "cost": 100, "shares": 100,
    }]
    manager.save_portfolio()
    executor_script = textwrap.dedent(
        """
        import sys
        import time
        from pathlib import Path

        from yaoniu_fund.application.decision_execution_service import persist_decision_handling
        from yaoniu_fund.application.portfolio_manager import PortfolioManager

        entered = Path(sys.argv[1])
        writer_done = Path(sys.argv[2])

        class FailingHistory:
            def list_records(self, **_kwargs):
                return []

            def add_record(self, *_args, **_kwargs):
                entered.touch()
                deadline = time.monotonic() + 2
                while not writer_done.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                raise OSError("simulated history failure")

        manager = PortfolioManager(config_file=sys.argv[3], pending_file=sys.argv[4])
        result = persist_decision_handling(
            {"code": "BASE", "name": "原持仓", "kind": "add"},
            "executed",
            executed_amount=100,
            actual_nav=2,
            writeback=True,
            portfolio_manager=manager,
            history_manager=FailingHistory(),
            now="2026-07-13T10:00:00+08:00",
        )
        raise SystemExit(0 if result.get("error_code") == "history_save_failed" else 2)
        """
    )
    writer_script = textwrap.dedent(
        """
        import sys
        from pathlib import Path

        from yaoniu_fund.application.portfolio_manager import PortfolioManager

        manager = PortfolioManager(config_file=sys.argv[1], pending_file=sys.argv[2])
        result = manager.add_or_update_dca_plan(
            "NEW", "并发新增", 200, "2026-07-13", enabled=True, frequency="daily",
        )
        Path(sys.argv[3]).touch()
        raise SystemExit(0 if result else 2)
        """
    )
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPATH"] = os.pathsep.join([str(project_root), str(project_root / "src")])
    executor = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-c",
            executor_script,
            str(history_entered),
            str(writer_done),
            str(portfolio_path),
            str(pending_path),
        ],
        cwd=project_root,
        env=environment,
    )
    deadline = time.monotonic() + 10
    while not history_entered.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert history_entered.exists()

    # Act
    writer = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-c",
            writer_script,
            str(portfolio_path),
            str(pending_path),
            str(writer_done),
        ],
        cwd=project_root,
        env=environment,
    )
    exit_codes = [executor.wait(timeout=15), writer.wait(timeout=15)]
    holdings = PortfolioManager(
        config_file=str(portfolio_path),
        pending_file=str(pending_path),
    ).portfolio

    # Assert
    assert exit_codes == [0, 0]
    assert next(item for item in holdings if item["code"] == "BASE")["cost"] == 100
    assert next(item for item in holdings if item["code"] == "NEW")["dca_plan"]["amount"] == 200
