"""
AI review assistant.

Turns the periodic-review report into proactive observations and follow-up
questions, so review becomes a continuing conversation rather than a static
table. Rule-based observations and questions always work; when a remote model
is configured it adds a few sharper follow-ups. Review-only; it never trades.
"""


class ReviewQuestionTracker:
    """Persist which review questions the user has marked as resolved."""

    def __init__(self, path="review_question_resolved.json"):
        self.path = path
        self._resolved = self._load()

    def _load(self):
        from yaoniu_fund.infrastructure.storage.json_store import load_json_file

        data = load_json_file(self.path, {"resolved": []})
        if isinstance(data, dict) and isinstance(data.get("resolved"), list):
            return set(str(q) for q in data["resolved"])
        return set()

    def _save(self):
        from yaoniu_fund.infrastructure.storage.json_store import save_json_file

        save_json_file(self.path, {"resolved": sorted(self._resolved)})

    def resolve(self, question_text):
        key = str(question_text or "").strip()
        if key and key not in self._resolved:
            self._resolved.add(key)
            self._save()

    def unresolve(self, question_text):
        key = str(question_text or "").strip()
        if key in self._resolved:
            self._resolved.discard(key)
            self._save()

    def is_resolved(self, question_text):
        return str(question_text or "").strip() in self._resolved

    def list_resolved(self):
        return sorted(self._resolved)


def build_review_assistant(periodic_report, config=None, request_post=None, question_tracker=None):
    periodic_report = periodic_report or {}
    observations = _rule_observations(periodic_report)
    questions = _rule_questions(periodic_report)

    ai_meta = {"used_ai": False}
    if config and config.get("remote_enabled"):
        ai_questions, ai_meta = _ai_questions(periodic_report, observations, config, request_post)
        for question in ai_questions:
            if question and question not in questions:
                questions.append(question)

    questions = questions[:6]
    return {
        "observations": observations,
        "questions": questions,
        "questions_resolved": {q: (question_tracker.is_resolved(q) if question_tracker else False) for q in questions},
        "ai_meta": ai_meta,
    }


def _rule_observations(report):
    handling = report.get("handling", {}) or {}
    recurring = report.get("recurring", []) or []
    profit = report.get("profit_change", {}) or {}
    label = report.get("period_label", "本期")

    observations = []
    total = handling.get("total", 0)
    if total:
        observations.append(
            label
            + "共处理 "
            + str(total)
            + " 项（已处理 "
            + str(handling.get("done", 0))
            + "、延后 "
            + str(handling.get("snoozed", 0))
            + "）。"
        )
    else:
        observations.append(label + "暂无处理记录，复盘动作偏少。")
    if recurring:
        names = "、".join(item.get("title", "") for item in recurring[:3])
        observations.append("有 " + str(len(recurring)) + " 项反复触发（" + names + "），可能没有真正解决。")
    if profit.get("available"):
        change = profit.get("value_change", 0)
        observations.append("区间组合市值变化 " + _money(change) + "。")
    return observations


def _rule_questions(report):
    recurring = report.get("recurring", []) or []
    profit = report.get("profit_change", {}) or {}
    attribution = report.get("current_attribution", {}) or {}

    questions = []
    for item in recurring[:3]:
        questions.append(
            "「"
            + str(item.get("title", ""))
            + "」在本期反复触发 "
            + str(item.get("times", 0))
            + " 次，是否需要设定明确的处理线或一次性处理？"
        )
    if profit.get("available") and _to_float(profit.get("value_change")) < 0:
        questions.append("组合区间市值回撤，是否检查主要亏损来源并复盘是否触及止损纪律？")
    losers = attribution.get("losers", []) or []
    if losers:
        questions.append("当前亏损来源以 " + str(losers[0].get("name", "")) + " 为主，是否复盘其逻辑是否仍成立？")
    if not questions:
        questions.append("本期复盘平稳，是否有计划在下期主动检查的持仓或纪律线？")
    return questions


def _ai_questions(report, observations, config, request_post):
    try:
        import requests as _requests

        from yaoniu_fund.infrastructure.providers.ai_provider import PROVIDERS, _call_completion
    except Exception as exc:
        return [], {"used_ai": False, "fallback_reason": str(exc)[:120]}

    provider = PROVIDERS.get(config.get("provider", "local"))
    if provider is None:
        return [], {"used_ai": False, "fallback_reason": "未启用远程 AI。"}
    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return [], {"used_ai": False, "fallback_reason": "未配置可用的 API Key 或模型名称。"}

    request_post = request_post or _requests.post
    try:
        content = _call_completion(
            provider,
            api_key,
            model,
            system_msg=(
                "你是基金投资复盘助理（AI-only 产品的复盘侧）。"
                "基于复盘观察提出 2-3 个具体、可执行的追问，帮助用户改进仓位纪律与决策复盘质量。"
                "不要给确定性买卖指令，不要假装存在本地规则推荐。只输出 JSON 数组的中文问题字符串。"
            ),
            user_msg=(
                "复盘观察（事实与历史处理记录，不是买卖指令）：\n"
                + "\n".join("- " + o for o in observations)
                + '\n请只输出 JSON 数组，例如 ["问题1", "问题2"]。'
            ),
            request_post=request_post,
            max_output_tokens=300,
        )
        import json

        text = str(content or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].strip().startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        parsed = json.loads(text)
        questions = [str(q).strip() for q in parsed if str(q).strip()] if isinstance(parsed, list) else []
        return questions[:3], {"used_ai": True, "provider": provider["name"]}
    except Exception as exc:
        return [], {"used_ai": False, "fallback_reason": str(exc)[:120]}


def _money(value):
    return f"{_to_float(value):,.0f} 元"


def _to_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)
