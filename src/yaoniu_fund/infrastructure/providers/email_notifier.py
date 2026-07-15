"""
邮件提醒模块
支持QQ邮箱发送提醒
"""

import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file


class EmailNotifier:
    """邮件通知器"""

    def __init__(self, config_file="email_config.json"):
        self.config_file = config_file
        self.config = self._load_config()

    def _load_config(self):
        default = {
            "smtp_server": "smtp.qq.com",
            "smtp_port": 465,
            "sender": "",
            "password": "",
            "receiver": "",
            "enabled": False,
        }
        data = load_json_file(self.config_file, default)
        if isinstance(data, dict):
            default.update(data)
        return default

    def save_config(self, sender, password, receiver):
        """保存邮箱配置"""
        self.config = {
            "smtp_server": "smtp.qq.com",
            "smtp_port": 465,
            "sender": sender,
            "password": password,
            "receiver": receiver,
            "enabled": True,
        }
        save_json_file(self.config_file, self.config)

    def test_connection(self):
        """测试邮箱连接"""
        if not self.config.get("sender") or not self.config.get("password"):
            return False, "请先配置邮箱"

        try:
            server = smtplib.SMTP_SSL(self.config["smtp_server"], self.config["smtp_port"])
            try:
                server.login(self.config["sender"], self.config["password"])
                server.quit()
                return True, "连接成功"
            except Exception:
                server.quit()
                raise
        except Exception as e:
            return False, "连接失败: " + str(e)[:50]

    def send_alert(self, subject, content):
        """发送提醒邮件"""
        if not self.config.get("enabled"):
            return False, "邮件未启用"

        if not self.config.get("sender") or not self.config.get("password"):
            return False, "请先配置邮箱"

        receiver = self.config.get("receiver") or self.config["sender"]

        try:
            msg = MIMEMultipart()
            msg["From"] = self.config["sender"]
            msg["To"] = receiver
            msg["Subject"] = subject

            # HTML邮件内容
            html_content = f"""
            <html>
            <body style="font-family: Arial, sans-serif; padding: 20px;">
                <h2 style="color: #1e293b;">要牛基金智能分析系统</h2>
                <hr style="border: 1px solid #e2e8f0;">
                <p style="color: #374151; font-size: 14px;">{content}</p>
                <hr style="border: 1px solid #e2e8f0;">
                <p style="color: #9ca3af; font-size: 12px;">
                    发送时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}<br>
                    系统: 要牛基金智能分析系统
                </p>
            </body>
            </html>
            """

            msg.attach(MIMEText(html_content, "html", "utf-8"))

            server = smtplib.SMTP_SSL(self.config["smtp_server"], self.config["smtp_port"])
            try:
                server.login(self.config["sender"], self.config["password"])
                server.sendmail(self.config["sender"], receiver, msg.as_string())
            finally:
                server.quit()

            return True, "邮件发送成功"
        except Exception as e:
            return False, "发送失败: " + str(e)[:50]


def build_daily_report_content(alerts, market_history, portfolio_value, watched_funds=None):
    """构建每日邮件正文。"""
    content_parts = []
    alerts = alerts or []
    market_history = market_history or []
    portfolio_value = portfolio_value or {}
    watched_funds = watched_funds or {}

    if market_history:
        latest = market_history[-1]
        content_parts.append(
            "<b>市场热度:</b> 情绪"
            + escape(str(latest.get("score", "N/A")))
            + "分("
            + escape(str(latest.get("level", "N/A")))
            + "), 价格分位"
            + escape(str(latest.get("pe_percentile", "N/A")))
            + "%"
        )

    holdings = portfolio_value.get("holdings", [])
    content_parts.append(
        "<b>持仓概览:</b> "
        + str(len(holdings))
        + "只基金, 总市值"
        + _money(portfolio_value.get("total_value", 0))
        + "元, 收益"
        + _money(portfolio_value.get("total_profit", 0))
        + "元("
        + _percent_value(portfolio_value.get("total_profit_pct", 0))
        + ")"
    )

    drawdown_alerts = [alert for alert in alerts if alert.get("type") == "回撤机会提醒"]
    content_parts.append(_build_drawdown_opportunity_section(drawdown_alerts))

    watched_section = _build_watched_drawdown_section(watched_funds)
    if watched_section:
        content_parts.append(watched_section)

    other_alerts = [alert for alert in alerts if alert.get("type") != "回撤机会提醒"]
    if other_alerts:
        content_parts.append("<b>其他未读提醒:</b> " + str(len(other_alerts)) + "条")
        for alert in other_alerts[:5]:
            content_parts.append(
                "  - " + escape(str(alert.get("type", "提醒"))) + ": " + escape(str(alert.get("message", "")))
            )
    elif not alerts:
        content_parts.append("<b>其他未读提醒:</b> 暂无")

    return "<br><br>".join(content_parts)


def send_daily_report(force=False):
    """发送每日报告。

    频率控制：默认当天已发过则不重发，且无未读提醒、组合市值变动<1% 时跳过，
    避免"暂无变化"邮件淹没真实告警。force=True 可绕过频率限制（手动发送用）。
    """
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.application.scheduler import NotificationManager
    from yaoniu_fund.application.valuation_tracker import ValuationTracker

    nm = NotificationManager()
    tracker = ValuationTracker()
    pm = PortfolioManager()

    today = datetime.now().strftime("%Y-%m-%d")
    state = load_json_file("email_send_state.json", {})
    if not force:
        if str(state.get("last_sent_date")) == today:
            return True, "今日已发送过日报，跳过重复发送。"
        # 无未读提醒、且组合市值日内变动<1% 时不发，减少噪音。
        alerts = nm.get_unread()
        portfolio_value = pm.calculate_portfolio_value()
        if not alerts and not _portfolio_changed_enough(state, portfolio_value):
            return True, "今日无未读提醒且组合变动很小，跳过日报。"

    alerts = nm.get_unread()
    market_history = tracker.get_market_history(1)
    portfolio_value = pm.calculate_portfolio_value()
    content = build_daily_report_content(
        alerts=alerts,
        market_history=market_history,
        portfolio_value=portfolio_value,
        watched_funds=tracker.data.get("funds", {}),
    )

    notifier = EmailNotifier()
    if not notifier.config.get("enabled") or not notifier.config.get("sender"):
        return False, "邮件未启用或未配置发件人。"
    success, msg = notifier.send_alert(f"要牛基金日报 - {datetime.now().strftime('%Y-%m-%d')}", content)
    if success:
        state["last_sent_date"] = today
        state["last_sent_total_value"] = round(float(portfolio_value.get("total_value") or 0), 2)
        save_json_file("email_send_state.json", state)
    return success, msg


def _portfolio_changed_enough(state, portfolio_value):
    """组合市值较上次发送变动>=1% 才算"值得发"。"""
    last = _to_float(state.get("last_sent_total_value"))
    total = _to_float((portfolio_value or {}).get("total_value"))
    if last <= 0 or total <= 0:
        return True  # 首次或数据缺失时放行
    return abs(total - last) / last >= 0.01


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _build_drawdown_opportunity_section(drawdown_alerts):
    if not drawdown_alerts:
        return "<b>回撤机会:</b> 今日未发现符合条件的未关注回撤机会。"

    rows = ["<b>回撤机会:</b> " + str(len(drawdown_alerts)) + "只基金进入观察区"]
    for alert in drawdown_alerts[:5]:
        details = alert.get("details") or {}
        rows.append(
            "  - "
            + escape(str(alert.get("fund_name", "基金")))
            + " ("
            + escape(str(alert.get("fund_code", "")))
            + ")：当前回撤 "
            + _format_ratio(details.get("current_drawdown"))
            + "，回调评分 "
            + _plain_number(details.get("entry_score"))
            + "，综合评分 "
            + _plain_number(details.get("score"))
            + "，深度标签 "
            + escape(str(details.get("recommendation") or "回调特征"))
            + "，主题 "
            + escape(str(details.get("keyword") or "默认候选池"))
            + "。"
        )
    return "<br>".join(rows)


def _build_watched_drawdown_section(watched_funds):
    if not watched_funds:
        return ""

    rows = []
    for code, history in list(watched_funds.items())[:5]:
        if not history:
            continue
        latest = history[-1]
        if "drawdown" not in latest:
            continue
        rows.append(
            "  - "
            + escape(str(code))
            + "：最大回撤 "
            + _format_ratio(latest.get("drawdown"))
            + "，评分 "
            + _plain_number(latest.get("score"))
            + "，标签 "
            + escape(str(latest.get("action", "N/A")))
            + "（事实；买卖由远程 AI 判断）"
        )
    if not rows:
        return ""
    return "<b>监控基金回撤:</b><br>" + "<br>".join(rows)


def _format_ratio(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A"
    return "{:.2%}".format(number)


def _plain_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A"
    if number.is_integer():
        return str(int(number))
    return str(round(number, 1))


def _money(value):
    try:
        return "{:.0f}".format(float(value))
    except (TypeError, ValueError):
        return "0"


def _percent_value(value):
    try:
        return "{:.2f}%".format(float(value))
    except (TypeError, ValueError):
        return "0.00%"
