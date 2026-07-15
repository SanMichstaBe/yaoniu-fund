"""外部市场数据超时与离线降级单元测试。"""

from yaoniu_fund.application import session_market
from yaoniu_fund.domain.analysis import tech_fund_analyzer
from yaoniu_fund.domain.analysis.tech_fund_analyzer import TechFundAnalyzer


def test_market_history_timeout_is_cached_and_returns_precise_neutral_fallback(monkeypatch):
    """同一指数请求超时时，情绪与价格分位应共享一次请求并返回明确中性降级。"""
    timeout_calls = []

    # Arrange
    def return_timeout(_fn, timeout_seconds):
        timeout_calls.append(timeout_seconds)
        return None, "请求超时"

    monkeypatch.setattr(tech_fund_analyzer, "run_daemon_timeout", return_timeout)
    analyzer = TechFundAnalyzer()

    # Act
    sentiment = analyzer.get_market_sentiment()
    valuation = analyzer.get_valuation_percentile()

    # Assert
    assert timeout_calls == [tech_fund_analyzer.MARKET_DATA_TIMEOUT_SECONDS]
    assert sentiment == {
        "score": 50,
        "level": "中性",
        "description": "市场数据请求超时，已使用中性默认值",
        "data_available": False,
    }
    assert valuation == {
        "metric_name": "价格分位",
        "price_percentile": 50,
        "pe_percentile": 50,
        "pb_percentile": 50,
        "level": "中性",
        "description": "市场数据请求超时，已使用中性默认值",
        "data_available": False,
    }


def test_session_snapshot_skips_external_fetch_when_decision_context_is_disabled(monkeypatch):
    """AI 未启用或无决策对象时，盘中快照应保留交易时钟但完全不访问外部行情。"""
    # Arrange
    def unexpected_fetch(*_args, **_kwargs):
        raise AssertionError("不应调用外部行情")

    monkeypatch.setattr(session_market, "_get_a_share_proxies", unexpected_fetch)
    monkeypatch.setattr(session_market, "_get_us_proxies", unexpected_fetch)

    # Act
    snapshot = session_market.build_session_snapshot(fetch_market=False)

    # Assert
    assert snapshot["clock"]["local_time"]
    assert snapshot["a_share"]["available"] is False
    assert snapshot["a_share"]["indices"] == []
    assert snapshot["a_share"]["error"] == "AI 未启用或暂无持仓/观察项，本次未请求盘中代理"
    assert snapshot["us_market"]["items"] == []


def test_a_share_proxy_timeout_returns_bounded_empty_payload(monkeypatch):
    """盘中代理整体请求超时时，应在固定时限内返回可识别的空数据而不是卡住页面。"""
    captured = {}

    # Arrange
    def return_timeout(_fn, timeout_seconds):
        captured["timeout_seconds"] = timeout_seconds
        return None, "请求超时"

    monkeypatch.setattr(session_market, "run_daemon_timeout", return_timeout)
    monkeypatch.setitem(session_market._A_CACHE, "ts", 0.0)
    monkeypatch.setitem(session_market._A_CACHE, "payload", None)
    related = {"index_codes": ["000300"], "etf_codes": [], "us_symbols": []}

    # Act
    payload = session_market._get_a_share_proxies(related, force_refresh=True)

    # Assert
    assert captured["timeout_seconds"] == session_market._A_FETCH_TIMEOUT_SEC
    assert payload["available"] is False
    assert payload["indices"] == []
    assert payload["etfs"] == []
    assert payload["error"] == "盘中代理请求超时，已降级为空数据"
