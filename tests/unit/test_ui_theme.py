"""应用静态主题的边界与渲染测试。"""

from yaoniu_fund.ui import theme


def test_app_css_has_single_style_wrapper_and_core_tokens():
    """静态主题应保留唯一 style 包装和核心颜色变量。"""
    # Arrange
    css = theme.APP_CSS.strip()

    # Act
    style_open_count = css.count("<style>")
    style_close_count = css.count("</style>")

    # Assert
    assert css.startswith("<style>\n:root {")
    assert css.endswith("</style>")
    assert style_open_count == 1
    assert style_close_count == 1
    assert "--bg: #f5f7fb;" in css
    assert "--accent: #2563eb;" in css


def test_app_css_preserves_china_market_profit_colors():
    """静态主题应继续遵循正收益红色、负收益绿色。"""
    # Arrange
    css = theme.APP_CSS

    # Act
    positive_rule = ".positive { color: var(--danger) !important; }"
    negative_rule = ".negative { color: var(--success) !important; }"

    # Assert
    assert positive_rule in css
    assert negative_rule in css


def test_app_css_preserves_responsive_and_reduced_motion_boundaries():
    """静态主题应保留桌面、移动端和减少动画的降级规则。"""
    # Arrange
    css = theme.APP_CSS

    # Act
    media_rules = (
        "@media (max-width: 1180px)",
        "@media (max-width: 760px)",
        "@media (max-width: 640px)",
        "@media (prefers-reduced-motion: reduce)",
    )

    # Assert
    assert all(rule in css for rule in media_rules)
    assert "animation-duration: 0.01ms !important;" in css


def test_render_app_theme_renders_exact_css_once(monkeypatch):
    """渲染主题时，应只向 Streamlit 提交一次完整静态样式。"""
    # Arrange
    calls = []

    def fake_markdown(body, **kwargs):
        calls.append((body, kwargs))

    monkeypatch.setattr(theme.st, "markdown", fake_markdown)

    # Act
    theme.render_app_theme()

    # Assert
    assert calls == [(theme.APP_CSS, {"unsafe_allow_html": True})]
