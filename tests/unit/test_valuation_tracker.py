"""个人观察列表持久化边界测试。"""

import math

import pytest

from yaoniu_fund.application.valuation_tracker import ValuationTracker
from yaoniu_fund.infrastructure.storage.json_store import load_json_file


def test_add_watch_code_keeps_legacy_positional_call_compatible(tmp_path):
    """仅使用原有四个位置参数时，应保持观察列表的原有行为。"""
    # Arrange
    tracker = ValuationTracker(data_file=tmp_path / "valuation_history.json")

    # Act
    added = tracker.add_watch_code("018229", "测试基金", "回撤观察", "等待更好价格")
    item = tracker.list_watch_items()[0]

    # Assert
    assert added is True
    assert item["code"] == "018229"
    assert item["name"] == "测试基金"
    assert item["reason"] == "回撤观察"
    assert item["note"] == "等待更好价格"
    assert item["target_percentile"] is None


@pytest.mark.parametrize(
    ("input_value", "expected_value"),
    [
        (0, 0.0),
        ("40.5", 40.5),
        (100, 100.0),
    ],
)
def test_add_watch_code_persists_normalized_target_percentile(
    tmp_path,
    input_value,
    expected_value,
):
    """目标分位在 0 到 100 之间时，应归一化并在重新加载后保持不变。"""
    # Arrange
    data_file = tmp_path / "valuation_history.json"
    tracker = ValuationTracker(data_file=data_file)

    # Act
    tracker.add_watch_code("018229", target_percentile=input_value)
    reloaded_item = ValuationTracker(data_file=data_file).list_watch_items()[0]

    # Assert
    assert reloaded_item["target_percentile"] == expected_value


def test_add_watch_code_none_target_does_not_overwrite_existing_value(tmp_path):
    """已有目标分位时传入 None，应仅更新其他信息而不清空原值。"""
    # Arrange
    data_file = tmp_path / "valuation_history.json"
    tracker = ValuationTracker(data_file=data_file)
    tracker.add_watch_code("018229", note="原备注", target_percentile=35)

    # Act
    tracker.add_watch_code("018229", note="新备注", target_percentile=None)
    item = ValuationTracker(data_file=data_file).list_watch_items()[0]

    # Assert
    assert item["target_percentile"] == 35.0
    assert item["note"] == "新备注"


@pytest.mark.parametrize(
    "invalid_value",
    [-0.01, 100.01, "", "not-a-number", True, math.nan, math.inf, -math.inf],
)
def test_add_watch_code_rejects_invalid_target_without_overwriting_file(
    tmp_path,
    invalid_value,
):
    """目标分位非法时，应给出精确错误并保持已有文件不变。"""
    # Arrange
    data_file = tmp_path / "valuation_history.json"
    tracker = ValuationTracker(data_file=data_file)
    tracker.add_watch_code("018229", name="原基金", target_percentile=40)
    before = load_json_file(data_file, {}, strict=True)

    # Act / Assert
    with pytest.raises(
        ValueError,
        match="目标价格分位必须是 0 到 100 之间的有限数字",
    ):
        tracker.add_watch_code("018229", name="不应保存", target_percentile=invalid_value)

    assert load_json_file(data_file, {}, strict=True) == before
