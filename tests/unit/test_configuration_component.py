"""配置保存反馈组件测试。"""

from yaoniu_fund.ui.components import configuration


class FakeStreamlit:
    def __init__(self):
        self.successes = []
        self.errors = []
        self.rerun_count = 0

    def success(self, message):
        self.successes.append(message)

    def error(self, message):
        self.errors.append(message)

    def rerun(self):
        self.rerun_count += 1


def test_successful_save_shows_success_and_reruns(monkeypatch):
    """在应用边界确认保存成功时，应显示成功并触发一次重跑。"""
    # Arrange
    fake_st = FakeStreamlit()
    monkeypatch.setattr(configuration, "st", fake_st)

    # Act
    result = configuration.render_configuration_save_result(
        {"ok": True},
        success_message="风险预算已保存。",
    )

    # Assert
    assert result is True
    assert fake_st.successes == ["风险预算已保存。"]
    assert fake_st.errors == []
    assert fake_st.rerun_count == 1


def test_failed_save_shows_only_error_without_rerun(monkeypatch):
    """在应用边界报告保存失败时，不应显示成功或触发重跑。"""
    # Arrange
    fake_st = FakeStreamlit()
    monkeypatch.setattr(configuration, "st", fake_st)

    # Act
    result = configuration.render_configuration_save_result(
        {"ok": False, "message": "纪律线保存失败，原配置未确认变更。"},
        success_message="纪律线已保存。",
    )

    # Assert
    assert result is False
    assert fake_st.successes == []
    assert fake_st.errors == ["纪律线保存失败，原配置未确认变更。"]
    assert fake_st.rerun_count == 0
