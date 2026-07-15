"""Read-only DCA history models and rendering for the portfolio page."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pandas as pd
import streamlit as st


@dataclass(frozen=True)
class DCAHistoryView:
    """Immutable rows consumed by the DCA history UI."""

    plan_rows: tuple[Mapping[str, Any], ...]
    event_rows: tuple[Mapping[str, Any], ...]
    record_rows: tuple[Mapping[str, Any], ...]
    codes_with_plans: tuple[str, ...]

    @property
    def has_content(self) -> bool:
        return bool(self.plan_rows or self.event_rows or self.record_rows)


@dataclass(frozen=True)
class DCAPlanSaveFeedback:
    """UI feedback derived from the structured DCA service result."""

    level: str
    message: str
    should_rerun: bool = False


def build_dca_plan_save_feedback(
    result: Mapping[str, Any] | None,
    *,
    code: str,
    frequency_label: str,
) -> DCAPlanSaveFeedback:
    """Never turn a failed DCA save into a success message."""
    payload = result if isinstance(result, Mapping) else {}
    normalized_code = str(code or "").strip() or "该基金"
    if not payload.get("ok"):
        message = str(payload.get("error") or "定投计划保存失败，请核对输入与本地账本。")
        return DCAPlanSaveFeedback("error", message, should_rerun=False)
    verb = "已创建" if payload.get("created_plan") else "已更新"
    return DCAPlanSaveFeedback(
        "success",
        verb + " " + normalized_code + " 的" + str(frequency_label or "") + "定投计划",
        should_rerun=True,
    )


def is_confirmed_dca_record(record: Mapping[str, Any] | None) -> bool:
    record = record or {}
    return str(record.get("type") or "") == "confirmed_dca" and str(record.get("status") or "") == "confirmed"


def summarize_dca_records(records: Sequence[Mapping[str, Any]] | None) -> dict[str, int]:
    rows = list(records or [])
    confirmed = sum(1 for record in rows if is_confirmed_dca_record(record))
    return {"confirmed": confirmed, "legacy_unverified": len(rows) - confirmed}


def summarize_dca_events(events: Sequence[Mapping[str, Any]] | None) -> dict[str, int]:
    counts = {"pending": 0, "confirmed": 0, "skipped": 0}
    for event in events or []:
        status = str((event or {}).get("status") or "")
        if status in counts:
            counts[status] += 1
    return counts


def build_dca_history_row(record: Mapping[str, Any] | None, fund_code: str) -> dict[str, Any]:
    """Keep confirmed executions distinct from legacy unverified auto-backfills."""
    record = record or {}
    if is_confirmed_dca_record(record):
        actual_date = record.get("date", "")
        scheduled_date = record.get("scheduled_date", "") or "临时定投"
        provenance = "用户确认实际执行"
    else:
        actual_date = "未记录"
        scheduled_date = record.get("date", "") or "未知"
        provenance = "历史自动补记（未核验成交）"
    return {
        "记录口径": provenance,
        "实际确认日": actual_date,
        "对应计划日": scheduled_date,
        "基金代码": fund_code,
        "金额": record.get("amount", 0),
        "净值": record.get("nav", 0),
        "份额": record.get("shares", 0),
        "交易编号": record.get("transaction_id", ""),
        "事项编号": record.get("event_id", ""),
        "原记录类型": record.get("type", ""),
    }


def build_dca_event_history_row(event: Mapping[str, Any] | None) -> dict[str, Any]:
    event = event or {}
    status = str(event.get("status") or "")
    status_label = {
        "pending": "待确认",
        "confirmed": "已确认成交",
        "skipped": "本次未执行",
    }.get(status, "状态异常")
    return {
        "状态": status_label,
        "基金": str(event.get("name") or event.get("code") or ""),
        "基金代码": str(event.get("code") or ""),
        "计划日": str(event.get("scheduled_date") or ""),
        "计划金额": event.get("planned_amount", 0),
        "实际成交日": str(event.get("actual_date") or ""),
        "实际金额": event.get("actual_amount", ""),
        "成交净值": event.get("actual_nav", ""),
        "确认份额": event.get("actual_shares", ""),
        "交易编号": str(event.get("transaction_id") or ""),
        "事项编号": str(event.get("event_id") or ""),
        "备注": str(event.get("note") or event.get("skip_reason") or ""),
    }


def _frequency_label(plan: Mapping[str, Any]) -> str:
    frequency = plan.get("frequency", "daily")
    label = {"daily": "每日", "weekly": "每周", "monthly": "每月"}.get(frequency, "每日")
    if frequency == "weekly":
        day_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        try:
            day_index = int(plan.get("day_of_week", 0))
        except (TypeError, ValueError):
            day_index = 0
        label += "(" + day_names[max(0, min(day_index, 6))] + ")"
    elif frequency == "monthly":
        label += "(" + str(plan.get("day_of_month", 1)) + "日)"
    return label


def build_dca_history_view(portfolio: Sequence[Mapping[str, Any]]) -> DCAHistoryView:
    """Build stable read-only DCA rows without mutating the portfolio."""
    plan_rows: list[Mapping[str, Any]] = []
    record_rows: list[Mapping[str, Any]] = []
    event_rows: list[Mapping[str, Any]] = []
    codes_with_plans: list[str] = []

    for holding in portfolio:
        raw_plan = holding.get("dca_plan")
        plan = raw_plan if isinstance(raw_plan, dict) else {}
        raw_records = holding.get("dca_records", [])
        records = raw_records if isinstance(raw_records, list) else []
        raw_events = holding.get("dca_events", [])
        events = raw_events if isinstance(raw_events, list) else []

        event_rows.extend(build_dca_event_history_row(event) for event in events if isinstance(event, dict))
        record_rows.extend(
            build_dca_history_row(record, holding.get("code", ""))
            for record in records[-5:]
            if isinstance(record, dict)
        )
        if not plan:
            continue

        record_counts = summarize_dca_records(records)
        plan_id = str(plan.get("plan_id") or "")
        plan_events = [
            event
            for event in events
            if isinstance(event, dict) and (not plan_id or str(event.get("plan_id") or "") == plan_id)
        ]
        event_counts = summarize_dca_events(plan_events)
        code = holding.get("code", "")
        codes_with_plans.append(code)
        plan_rows.append(
            {
                "基金代码": code,
                "基金名称": holding.get("name", ""),
                "频率": _frequency_label(plan),
                "金额": plan.get("amount", plan.get("daily_amount", 0)),
                "开始日期": plan.get("start_date", ""),
                "状态": "启用" if plan.get("enabled") else "暂停",
                "待确认": event_counts["pending"],
                "已确认成交": event_counts["confirmed"],
                "本次未执行": event_counts["skipped"],
                "确认流水": record_counts["confirmed"],
                "未核验旧记录": record_counts["legacy_unverified"],
                "最后确认计划日": plan.get("last_record_date", ""),
            }
        )

    event_rows.sort(
        key=lambda row: (str(row.get("计划日") or ""), str(row.get("基金代码") or "")),
        reverse=True,
    )
    return DCAHistoryView(
        plan_rows=tuple(plan_rows),
        event_rows=tuple(event_rows),
        record_rows=tuple(record_rows),
        codes_with_plans=tuple(codes_with_plans),
    )


def render_dca_history(
    view: DCAHistoryView,
    *,
    manage_plans: Callable[[Sequence[str]], Any],
) -> None:
    """Render DCA history and delegate all mutations to the injected manager UI."""
    if not view.has_content:
        return

    with st.expander("定投计划与流水", expanded=False):
        st.caption(
            "计划仅用于提醒；确认中心事项以计划日为唯一口径。只有“已确认成交”会更新成本和份额，"
            "“本次未执行”不会生成交易；升级前自动补记记录仍标为“未核验成交”。"
        )
        if view.plan_rows:
            st.dataframe(pd.DataFrame(view.plan_rows), width="stretch", hide_index=True)
        if view.event_rows:
            st.markdown("**最近定投确认事项**")
            st.dataframe(pd.DataFrame(view.event_rows[:20]), width="stretch", hide_index=True)
        if view.record_rows:
            st.markdown("**最近定投成交流水（可能包含未核验旧记录）**")
            st.dataframe(pd.DataFrame(view.record_rows), width="stretch", hide_index=True)
        if view.codes_with_plans:
            manage_plans(view.codes_with_plans)
