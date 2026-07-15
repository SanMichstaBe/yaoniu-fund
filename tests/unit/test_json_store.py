"""JSON 存储 fail-closed 行为测试。"""

import math

import pytest

from yaoniu_fund.infrastructure.storage.json_store import (
    DataFileError,
    load_json_file,
    save_json_file,
    update_json_file,
)


def test_save_and_load_json_atomically(tmp_path):
    """正常 JSON 应完整保存，第二次保存应留下上一版备份。"""
    path = tmp_path / "ledger.json"

    save_json_file(path, {"version": 1, "name": "测试"})
    save_json_file(path, {"version": 2, "name": "测试"})

    assert load_json_file(path, {}, strict=True) == {"version": 2, "name": "测试"}
    assert load_json_file(str(path) + ".bak", {}, strict=True) == {"version": 1, "name": "测试"}


@pytest.mark.parametrize("invalid_value", [math.nan, math.inf, -math.inf])
def test_non_finite_number_is_rejected_without_overwriting(tmp_path, invalid_value):
    """NaN/Inf 必须拒绝写入，原账本保持不变。"""
    path = tmp_path / "ledger.json"
    save_json_file(path, {"cost": 100})

    with pytest.raises(DataFileError, match="非法数值"):
        save_json_file(path, {"cost": invalid_value})

    assert load_json_file(path, {}, strict=True) == {"cost": 100}


def test_corrupt_json_strict_load_preserves_copy_and_raises(tmp_path):
    """损坏关键文件应保留副本并阻断，不得回退为空对象。"""
    path = tmp_path / "portfolio.json"
    path.write_text('{"broken":', encoding="utf-8")

    with pytest.raises(DataFileError, match="已阻断写入"):
        load_json_file(path, [], strict=True)

    assert path.read_text(encoding="utf-8") == '{"broken":'
    assert list(tmp_path.glob("portfolio.json.corrupt-*"))


def test_locked_update_uses_latest_persisted_value(tmp_path):
    """原子更新应基于磁盘最新值计算，而不是调用方旧缓存。"""
    path = tmp_path / "counter.json"
    save_json_file(path, {"value": 1})

    result = update_json_file(
        path,
        {"value": 0},
        lambda current: {"value": current["value"] + 1},
    )

    assert result == {"value": 2}
    assert load_json_file(path, {}, strict=True) == {"value": 2}
