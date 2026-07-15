"""
定时任务模块
收盘后自动更新数据、自动发送邮件提醒
"""

import threading
import uuid
from datetime import datetime

from yaoniu_fund.infrastructure.storage.json_store import load_json_file, save_json_file

# Serialize all NotificationManager write operations so concurrent callers
# (background scheduler thread + Streamlit main thread) don't clobber each other.
_notify_lock = threading.Lock()


class NotificationManager:
    """通知管理器"""

    def __init__(self, notification_file="notifications.json"):
        self.notification_file = notification_file
        self.notifications = self._load()

    def _load(self):
        data = load_json_file(self.notification_file, {"alerts": []})
        if not isinstance(data, dict) or not isinstance(data.get("alerts"), list):
            return {"alerts": []}
        return data

    def _save(self):
        save_json_file(self.notification_file, self.notifications)

    def add_alert(self, fund_code, fund_name, alert_type, message, priority="normal", details=None):
        """添加提醒"""
        with _notify_lock:
            self.notifications = self._load()
            today = datetime.now().strftime("%Y-%m-%d")
            fund_code = str(fund_code)
            message = str(message)
            for existing in self.notifications.get("alerts", []):
                if (
                    existing.get("created_at", "").startswith(today)
                    and str(existing.get("fund_code", "")) == fund_code
                    and existing.get("type") == alert_type
                    and str(existing.get("message", "")) == message
                ):
                    return existing

            alert = {
                "id": datetime.now().strftime("%Y%m%d%H%M%S%f") + "-" + uuid.uuid4().hex[:8],
                "fund_code": fund_code,
                "fund_name": fund_name,
                "type": alert_type,
                "message": message,
                "priority": priority,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "read": False,
            }
            if details:
                alert["details"] = details
            self.notifications["alerts"].append(alert)
            self._save()
            return alert

    def get_unread(self):
        """获取未读提醒"""
        with _notify_lock:
            self.notifications = self._load()
            return [a for a in self.notifications["alerts"] if not a.get("read", False)]

    def get_all(self, limit=20):
        """获取所有提醒"""
        with _notify_lock:
            self.notifications = self._load()
            return self.notifications["alerts"][-limit:]

    def mark_read(self, alert_id):
        """标记为已读"""
        with _notify_lock:
            self.notifications = self._load()
            for a in self.notifications["alerts"]:
                if a["id"] == alert_id:
                    a["read"] = True
            self._save()

    def mark_all_read(self):
        """全部标记为已读"""
        with _notify_lock:
            self.notifications = self._load()
            for a in self.notifications["alerts"]:
                a["read"] = True
            self._save()

    def clear_old(self, days=30):
        """清除旧提醒"""
        with _notify_lock:
            self.notifications = self._load()
            from datetime import timedelta

            cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
            self.notifications["alerts"] = [
                a for a in self.notifications["alerts"] if a.get("created_at", "") >= cutoff
            ]
            self._save()


def build_market_alert_payloads(sentiment, valuation):
    """Build non-conflicting market *fact* alerts from sentiment and price percentile.

    Messages must never contain buy/sell/DCA instructions — remote AI is the
    decision brain. Alerts only surface objective zone labels + numbers.
    """
    sentiment = sentiment or {}
    valuation = valuation or {}
    score = float(sentiment.get("score", 0) or 0)
    pe = float(valuation.get("pe_percentile", 0) or 0)
    low_signal = score < 30 or pe < 30
    high_signal = score > 70 or pe > 70
    divergent = (score < 30 and pe > 70) or (score > 70 and pe < 30)
    if divergent:
        return [
            {
                "fund_code": "MARKET",
                "fund_name": "市场",
                "alert_type": "市场分歧提醒",
                "message": (
                    f"市场信号分歧（事实）：情绪{score:g}分，价格分位{pe:g}%。买卖结论请到操作台由远程 AI 判断。"
                ),
                "priority": "high",
            }
        ]
    if low_signal:
        return [
            {
                "fund_code": "MARKET",
                "fund_name": "市场",
                "alert_type": "价格分位提醒",
                "message": (f"偏低区间事实：情绪{score:g}分，价格分位{pe:g}%。是否配置由远程 AI 判断。"),
                "priority": "high",
            }
        ]
    if high_signal:
        return [
            {
                "fund_code": "MARKET",
                "fund_name": "市场",
                "alert_type": "风险提醒",
                "message": (f"偏高区间事实：情绪{score:g}分，价格分位{pe:g}%。买卖结论请到操作台由远程 AI 判断。"),
                "priority": "high",
            }
        ]
    return []


def daily_update(instances=None):
    """每日收盘后更新
    instances: 可选的单例实例字典 {'pm': PortfolioManager, 'ea': EnhancedAnalyzer, ...}
    传入时会直接更新单例缓存，避免数据写入后页面仍显示旧值
    """
    from yaoniu_fund.application.analysis.enhanced_analyzer import EnhancedAnalyzer
    from yaoniu_fund.application.portfolio_manager import PortfolioManager
    from yaoniu_fund.application.valuation_tracker import ValuationTracker

    print(f"[{datetime.now().strftime('%H:%M:%S')}] 开始每日更新...")

    pm = instances["pm"] if instances else PortfolioManager()
    pm.clear_nav_cache()

    # 1. 更新持仓数据
    portfolio_value = pm.calculate_portfolio_value()
    print(f"  持仓: {len(portfolio_value['holdings'])}只, 总市值{portfolio_value['total_value']:.0f}元")

    # 1b. 记录组合每日快照，供周/月复盘计算区间收益变化
    try:
        from yaoniu_fund.application.periodic_review import PortfolioSnapshotManager

        PortfolioSnapshotManager().record(portfolio_value)
    except Exception as exc:
        print(f"  组合快照记录异常: {str(exc)[:50]}")

    # 2. 更新估值数据
    tracker = ValuationTracker()
    ea = instances["ea"] if instances else EnhancedAnalyzer()
    ea.tech_analyzer._cache.clear()
    ea.tech_analyzer._cache_time.clear()
    sentiment = ea.tech_analyzer.get_market_sentiment()
    valuation = ea.tech_analyzer.get_valuation_percentile()
    tracker.record_market_valuation(
        sentiment["score"], sentiment["level"], valuation["pe_percentile"], valuation["level"]
    )
    print(f"  价格分位: 情绪{sentiment['score']}分, 价格分位{valuation['pe_percentile']}%")

    # 3. 检查提醒
    nm = NotificationManager()
    for alert in build_market_alert_payloads(sentiment, valuation):
        nm.add_alert(
            alert["fund_code"],
            alert["fund_name"],
            alert["alert_type"],
            alert["message"],
            priority=alert.get("priority", "normal"),
        )

    # 5. 检查持仓亏损
    for h in portfolio_value["holdings"]:
        if h["profit_pct"] < -10:
            nm.add_alert(h["code"], h["name"], "亏损提醒", f"{h['name']}亏损{h['profit_pct']:.2f}%", priority="high")

    # 6. 检查用户自定义提醒规则
    try:
        from yaoniu_fund.application.alert_rules import AlertRuleManager, evaluate_alert_rules

        rule_manager = AlertRuleManager()
        for alert in evaluate_alert_rules(rule_manager.list_rules(), sentiment, valuation, portfolio_value):
            nm.add_alert(
                alert["fund_code"],
                alert["fund_name"],
                alert["alert_type"],
                alert["message"],
                priority=alert.get("priority", "normal"),
                details=alert.get("details"),
            )
    except Exception as exc:
        print(f"  自定义提醒检查异常: {str(exc)[:50]}")

    # 7. 检查未关注基金的回撤机会
    # Market-wide drawdown opportunity hunting disabled (holdings-first product).
    # Use 基金研究 for user-picked funds instead of nightly auto recommend.
    # 8. 检查 AI 决策计划复盘条件
    try:
        from yaoniu_fund.application.decision_plan_manager import DecisionPlanManager

        plan_manager = DecisionPlanManager()
        plan_alerts = plan_manager.evaluate(portfolio_value)
        for alert in plan_alerts:
            nm.add_alert(
                alert["fund_code"],
                alert["fund_name"],
                alert["alert_type"],
                alert["message"],
                priority=alert.get("priority", "normal"),
                details=alert.get("details"),
            )
        if plan_alerts:
            print(f"  AI计划复盘提醒: {len(plan_alerts)}条")
    except Exception as exc:
        print(f"  AI计划复盘检查异常: {str(exc)[:50]}")

    nm.clear_old(30)

    # 9. 更新科技赛道热度
    try:
        ea.tech_analyzer.update_sector_hotness()
        print("  赛道热度已更新")
    except Exception as e:
        print(f"  赛道热度更新失败: {str(e)[:50]}")

    print(f"[{datetime.now().strftime('%H:%M:%S')}] 每日更新完成")

    # 10. 自动发送邮件
    try:
        from yaoniu_fund.infrastructure.providers.email_notifier import EmailNotifier, send_daily_report

        notifier = EmailNotifier()
        if notifier.config.get("enabled") and notifier.config.get("sender"):
            success, msg = send_daily_report()
            if success:
                print("  邮件发送成功")
            else:
                print(f"  邮件发送失败: {msg}")
    except Exception as e:
        print(f"  邮件发送异常: {str(e)[:50]}")

    return True


class AutoScheduler:
    """自动定时任务调度器"""

    def __init__(self):
        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread = None
        self._last_update = None
        self._updating_date = None
        self._update_hour = 21  # 晚上21点更新，覆盖绝大多数基金净值发布时间
        self._update_minute = 0

    def start(self):
        """启动自动调度"""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()
        self._schedule_thread()

    def _schedule_thread(self):
        """后台线程检查定时任务"""

        def check_schedule():
            while True:
                with self._lock:
                    if not self._running:
                        break
                now = datetime.now()
                with self._lock:
                    should_update = (
                        now.hour == self._update_hour
                        and now.minute >= self._update_minute
                        and (self._last_update is None or self._last_update.date() < now.date())
                        and self._updating_date != now.date()
                    )
                    if should_update:
                        self._updating_date = now.date()
                if should_update:
                    try:
                        from yaoniu_fund.ui import app as app_final

                        if not (
                            hasattr(app_final, "portfolio_manager")
                            and hasattr(app_final, "enhanced_analyzer")
                            and hasattr(app_final, "fund_analyzer")
                        ):
                            print("定时任务跳过: app_final 尚未完成初始化")
                        else:
                            daily_update(
                                instances={
                                    "pm": app_final.portfolio_manager,
                                    "ea": app_final.enhanced_analyzer,
                                }
                            )
                            app_final.fund_analyzer._nav_cache.clear()
                            app_final.fund_analyzer._analysis_cache.clear()
                        with self._lock:
                            self._last_update = now
                    except Exception as e:
                        print(f"定时任务失败: {str(e)[:80]}")
                    finally:
                        with self._lock:
                            self._updating_date = None

                if self._stop_event.wait(60):
                    break

        thread = threading.Thread(target=check_schedule, name="AutoScheduler", daemon=True)
        self._thread = thread
        thread.start()
        print(f"自动调度已启动，每天{self._update_hour}:{self._update_minute:02d}更新")

    def get_status(self):
        """获取调度状态"""
        with self._lock:
            return {
                "running": self._running,
                "last_update": self._last_update.strftime("%Y-%m-%d %H:%M") if self._last_update else "未执行",
                "next_update": f"每天 {self._update_hour}:{self._update_minute:02d}",
            }

    def stop(self, join_timeout=1):
        """停止调度"""
        with self._lock:
            self._running = False
            thread = self._thread
        self._stop_event.set()
        if thread and thread.is_alive():
            thread.join(timeout=join_timeout)


# 全局调度器实例
_scheduler = None
_scheduler_lock = threading.Lock()


def get_scheduler():
    """获取全局调度器"""
    global _scheduler
    if _scheduler is None:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = AutoScheduler()
    return _scheduler
