"""
远程 AI 决策接入层。

投资结论（买卖/定投/止盈等）仅在 remote_enabled + 有效 Key 时由远程模型生成。
本地只组装事实包与做护栏校验；AI 不可用时暂停，不回退本地规则推荐。
"""

import copy
import hashlib
import json
import re
import threading
import time
from datetime import date, datetime
from pathlib import Path

import requests

from yaoniu_fund.infrastructure.storage.json_store import (
    DataFileError,
    load_json_file,
    save_json_file,
)

# 远程 AI 调用的内存级 TTL 缓存。
# - daily: 今日决策单；TTL 长，但键含 as_of/持仓/记忆，且读取时再做「跨自然日作废」
# - 其它问答：10 分钟
# 金额/跳过/风格变化必须 miss，绝不能用旧结论误导加仓卖出。
_AI_RESPONSE_CACHE = {}
_AI_CACHE_TTL_SECONDS = 600  # 10 分钟
_AI_CACHE_DAILY_TTL_SECONDS = 12 * 3600  # 12 小时上限；跨自然日另强制失效
_AI_CACHE_MAX_ENTRIES = 50
_AI_CACHE_LOCK = threading.Lock()


def _cache_ttl_for_key(key):
    text = str(key or "")
    if text.startswith("daily:"):
        return _AI_CACHE_DAILY_TTL_SECONDS
    return _AI_CACHE_TTL_SECONDS


def _ai_cache_get(key):
    """Return a deep copy of cached value, or None if missing/expired/stale day."""
    with _AI_CACHE_LOCK:
        entry = _AI_RESPONSE_CACHE.get(key)
        if not entry:
            return None
        ts, value = entry
        age = (datetime.now() - ts).total_seconds()
        if age > _cache_ttl_for_key(key):
            _AI_RESPONSE_CACHE.pop(key, None)
            return None
        # Money-critical: daily decision must not survive past calendar day even if TTL left.
        # Missing day markers are treated as unsafe → miss (never serve undated daily).
        if str(key).startswith("daily:"):
            cached_day = None
            if isinstance(value, dict):
                cached_day = value.get("_cache_as_of") or value.get("as_of")
            today = date.today().isoformat()
            day_text = str(cached_day)[:10] if cached_day else ""
            if not day_text or day_text != today:
                _AI_RESPONSE_CACHE.pop(key, None)
                return None
        try:
            return copy.deepcopy(value)
        except Exception:
            # Fallback: shallow dict copy for simple payloads
            return dict(value) if isinstance(value, dict) else value


def _ai_cache_set(key, value):
    """Store a deep copy so callers cannot poison the cache by mutating results."""
    try:
        stored = copy.deepcopy(value)
    except Exception:
        stored = dict(value) if isinstance(value, dict) else value
    if str(key).startswith("daily:") and isinstance(stored, dict):
        stored["_cache_as_of"] = date.today().isoformat()
    with _AI_CACHE_LOCK:
        if len(_AI_RESPONSE_CACHE) >= _AI_CACHE_MAX_ENTRIES and key not in _AI_RESPONSE_CACHE:
            _evict_one_cache_entry_unlocked()
        _AI_RESPONSE_CACHE[key] = (datetime.now(), stored)


def _evict_one_cache_entry_unlocked():
    """Evict one entry; prefer non-daily keys so today's decision is less likely dropped."""
    if not _AI_RESPONSE_CACHE:
        return
    for k in list(_AI_RESPONSE_CACHE.keys()):
        if not str(k).startswith("daily:"):
            _AI_RESPONSE_CACHE.pop(k, None)
            return
    # All daily — drop oldest insertion
    oldest = next(iter(_AI_RESPONSE_CACHE))
    _AI_RESPONSE_CACHE.pop(oldest, None)


def clear_ai_response_cache(prefix=None):
    """Clear all AI response cache, or only keys starting with prefix."""
    with _AI_CACHE_LOCK:
        if not prefix:
            _AI_RESPONSE_CACHE.clear()
            return
        prefix = str(prefix)
        for key in list(_AI_RESPONSE_CACHE.keys()):
            if str(key).startswith(prefix):
                _AI_RESPONSE_CACHE.pop(key, None)


def _ai_cache_size():
    """Test helper: current entry count."""
    with _AI_CACHE_LOCK:
        return len(_AI_RESPONSE_CACHE)


def _ai_cache_force_timestamp(key, when):
    """Test helper: rewrite entry timestamp without changing value."""
    with _AI_CACHE_LOCK:
        entry = _AI_RESPONSE_CACHE.get(key)
        if not entry:
            return False
        _AI_RESPONSE_CACHE[key] = (when, entry[1])
        return True


DEFAULT_AI_CONFIG = {
    "provider": "local",
    "remote_enabled": False,
    "advice_style": "平衡",
    "openai_api_key": "",
    "openai_model": "",  # 填写实际模型名，如 gpt-4o
    "deepseek_api_key": "",
    "deepseek_model": "",  # 填写实际模型名，如 deepseek-chat
    "mimo_api_key": "",
    "mimo_model": "mimo-v2.5-pro",  # MiMo 官方模型名相对稳定
    # 通用 OpenAI 兼容端点：填 base_url + key + model 即可接入任意兼容服务
    "custom_base_url": "",
    "custom_api_key": "",
    "custom_model": "",
}

PROVIDERS = {
    "openai": {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "key_field": "openai_api_key",
        "model_field": "openai_model",
    },
    "deepseek": {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "key_field": "deepseek_api_key",
        "model_field": "deepseek_model",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
    },
    "mimo": {
        "name": "MiMo",
        "base_url": "https://token-plan-sgp.xiaomimimo.com/v1",
        "key_field": "mimo_api_key",
        "model_field": "mimo_model",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
    },
}

PROVIDERS["openai"]["auth_header"] = "Authorization"
PROVIDERS["openai"]["auth_prefix"] = "Bearer "


def resolve_provider(config):
    """Resolve the provider spec for the configured AI.

    "custom" builds a generic OpenAI-compatible spec from the user-supplied
    base_url, so any compatible endpoint works with just url + key + model.
    Returns None when the provider is unknown or custom base_url is missing.
    """
    config = config or {}
    provider_id = config.get("provider", "local")
    if provider_id == "custom":
        base_url = (config.get("custom_base_url") or "").strip()
        if not base_url:
            return None
        return {
            "name": "自定义",
            "base_url": base_url,
            "key_field": "custom_api_key",
            "model_field": "custom_model",
            "auth_header": "Authorization",
            "auth_prefix": "Bearer ",
        }
    return PROVIDERS.get(provider_id)


def _extract_chat_content(data):
    """从 chat/completions 响应中安全提取文本内容。"""
    choices = data.get("choices")
    if not choices:
        raise ValueError("API 返回空 choices，响应: " + str(data)[:200])
    message = choices[0].get("message")
    if not message:
        raise ValueError("API 返回无 message，响应: " + str(data)[:200])
    content = message.get("content")
    if not content:
        raise ValueError("API 返回空 content，响应: " + str(data)[:200])
    return content


def _call_completion(
    provider, api_key, model, system_msg, user_msg, max_output_tokens, request_post=None, temperature=0.2
):
    """Shared HTTP call for all chat/completions endpoints."""
    url = provider["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        "temperature": temperature,
        "stream": False,
    }
    token_field = "max_completion_tokens" if provider["name"] == "MiMo" else "max_tokens"
    payload[token_field] = max_output_tokens
    if provider["name"] in ["DeepSeek", "MiMo"]:
        payload["thinking"] = {"type": "disabled"}
    headers = {
        "Content-Type": "application/json",
        provider.get("auth_header", "Authorization"): provider.get("auth_prefix", "Bearer ") + api_key,
    }
    response = (request_post or requests.post)(url, headers=headers, json=payload, timeout=30)
    response.raise_for_status()
    return _extract_chat_content(response.json())


def _safe_parse_json(text):
    """尝试解析 JSON，失败时尝试提取第一个 JSON 对象。"""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 尝试从文本中提取第一个 {...} 块
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
        raise


class AIConfigManager:
    """读写 AI 配置。"""

    def __init__(self, path="ai_config.json"):
        self.path = Path(path)

    def load(self):
        config = dict(DEFAULT_AI_CONFIG)
        loaded = load_json_file(str(self.path), {}, strict=True)
        if not isinstance(loaded, dict):
            raise DataFileError(str(self.path), "AI 配置结构无效，必须是对象")
        config.update(loaded)
        return config

    def save(self, config, preserve_blank_keys=False):
        existing = self.load()
        next_config = dict(DEFAULT_AI_CONFIG)
        next_config.update(existing)
        next_config.update(config or {})

        if preserve_blank_keys:
            for key in ["openai_api_key", "deepseek_api_key", "mimo_api_key", "custom_api_key"]:
                if not (config or {}).get(key) and existing.get(key):
                    next_config[key] = existing[key]

        save_json_file(str(self.path), next_config)
        return next_config

    def mask_key(self, key):
        if not key:
            return "未配置"
        if len(key) <= 8:
            return "已配置"
        return key[:4] + "..." + key[-4:]


# ---------------------------------------------------------------------------
# Unified verdict: one coherent recommendation from all signals
# ---------------------------------------------------------------------------

UNIFIED_ACTION_WHITELIST = [
    "强烈推荐",
    "推荐买入",
    "可以买入",
    "可以关注",
    "观望等回调",
    "谨慎",
    "不推荐",
    "暂停决策",
]


DAILY_ACTION_KINDS = {
    "stop_loss",
    "take_profit",
    "drawdown",
    "add",
    "dca",
    "buy_new",
    "watch_candidate",
    "hold",
}


def get_unified_verdict(signals, config=None):
    """Produce a single coherent verdict from objective facts only.

    Called by unified_decision.get_unified_verdict(); remote AI is the only
    judgement path. Returns None when remote AI is unavailable.
    """
    config = config or DEFAULT_AI_CONFIG
    provider_id = config.get("provider", "local")
    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        return None

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return None

    cache_key = _unified_verdict_cache_key(signals or {}, provider_id, model)
    if cache_key:
        cached = _ai_cache_get(cache_key)
        if cached is not None:
            if isinstance(cached, dict):
                cached["from_cache"] = True
            return cached

    for attempt in range(3):
        try:
            content = _call_unified_verdict_content(
                provider=provider,
                api_key=api_key,
                model=model,
                signals=signals,
                max_output_tokens=900,
            )
            result = _parse_unified_verdict(content)
            result["source"] = "ai"
            result["provider"] = provider["name"]
            if cache_key:
                _ai_cache_set(cache_key, result)
            return result
        except Exception as exc:
            is_429 = "429" in str(exc)
            is_5xx = any(f"{c}" in str(exc) for c in (500, 502, 503, 504))
            if (is_429 or is_5xx) and attempt < 2:
                time.sleep(2**attempt)  # 1s, 2s
                continue
            return None
    return None


def decide_daily_portfolio(fact_pack, config=None, request_post=None):
    """Single remote-AI call that turns a pure fact pack into today's action list.

    Returns None when remote AI is unavailable. Local code must not invent
    buy/sell actions as a fallback.
    """
    config = config or DEFAULT_AI_CONFIG
    provider_id = config.get("provider", "local")
    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        return None

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return None

    request_post = request_post or requests.post
    cache_key = _daily_decision_cache_key(fact_pack or {}, provider_id, model)
    if cache_key:
        cached = _ai_cache_get(cache_key)
        if cached is not None and isinstance(cached, dict):
            cached["from_cache"] = True
            cached["provider"] = cached.get("provider") or provider["name"]
            cached["model"] = cached.get("model") or model
            if not cached.get("generated_at"):
                cached["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            # as_of for UI / day-boundary already enforced in _ai_cache_get
            if not cached.get("as_of"):
                cached["as_of"] = (fact_pack or {}).get("as_of") or date.today().isoformat()
            return cached

    last_error = None
    for attempt in range(3):
        try:
            content = _call_completion(
                provider,
                api_key,
                model,
                system_msg=(
                    "你是用户的唯一基金投资决策大脑，今天只服务「已有持仓」"
                    "（以及用户主动加入观察列表的基金，若有）。"
                    "不要主动从全市场海选新基；candidates 为空或不含某代码时不要编造买入标的。"
                    "本地只提供事实包，不提供买卖结论；用户侧栏的建议风格是你的执行偏好，"
                    "用来调节节奏与仓位强度，不是另一套本地算法。"
                    "你没有跨请求长期记忆；memory 是本地注入的近期操作与计划，必须阅读并尊重。"
                    "【关键】场外基金净值多为 T+1 已公布，不是实时成交价。"
                    "session 提供交易时钟与盘中指数/ETF/美股代理，用于判断「今天 15:00 前是否执行」。"
                    "15:00 前下单通常对应今日收盘后才确认的净值；15:00 后多对应下一交易日净值。"
                    "禁止把昨日净值当成今日已成交价；禁止编造今日基金实时净值。"
                    "优先用账本纪律 + exposure（公开重仓/行业/theme_hints）+ session 盘中代理 + path_summary/core_stats。"
                    "主题判断优先 exposure 与 session 主题 ETF，宽基指数只作背景；exposure.stale 时勿当今日精确仓位。"
                    "新闻仅当命中重仓/主题时参考，勿用泛市场新闻硬套个基。"
                    "对 recently_skipped_or_disagreed_codes 不要无新事实地重复强推。"
                    "actions 请按优先级排序，第一条必须是今天最该做的一件事（若仍在 15:00 前，优先可执行动作）。"
                    "不能承诺收益，不能编造未提供的净值点、新闻或重仓股分时。必须输出 JSON。"
                ),
                user_msg=_build_daily_decision_prompt(fact_pack),
                max_output_tokens=3500,
                request_post=request_post,
                temperature=0.12,
            )
            result = _parse_daily_decision(content)
            result["source"] = "ai"
            result["provider"] = provider["name"]
            result["model"] = model
            result["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
            result["from_cache"] = False
            result["as_of"] = (fact_pack or {}).get("as_of") or date.today().isoformat()
            if cache_key:
                _ai_cache_set(cache_key, result)
            # Return a copy so later UI mutation never touches the stored entry.
            return copy.deepcopy(result)
        except Exception as exc:
            last_error = exc
            is_429 = "429" in str(exc)
            is_5xx = any(f"{c}" in str(exc) for c in (500, 502, 503, 504))
            if (is_429 or is_5xx) and attempt < 2:
                time.sleep(2**attempt)
                continue
            return None
    if last_error:
        return None
    return None


def _daily_decision_cache_key(fact_pack, provider_id, model):
    """Fingerprint must change when user memory, exposure, session proxies, or ledger change.

    Otherwise a 12h daily cache can keep pushing the same add/sell after the
    user skipped/disagreed, or after theme exposure / theme-ETF moves — money-critical.
    """
    try:
        memory = (fact_pack or {}).get("memory") or {}
        memory_fp = {
            "skipped": list(memory.get("recently_skipped_or_disagreed_codes") or [])[:40],
            "actions": [
                {
                    "c": a.get("code"),
                    "u": a.get("user_action"),
                    "d": a.get("date"),
                    "k": a.get("ai_kind"),
                }
                for a in (memory.get("recent_user_actions") or [])[:16]
            ],
            "plans": [
                {
                    "c": p.get("code"),
                    "l": p.get("decision_label"),
                    "s": p.get("status"),
                }
                for p in (memory.get("open_plans") or memory.get("active_plans") or [])[:12]
            ],
        }
        # Session fingerprint: indices + theme ETFs + related composition + clock phase.
        try:
            from yaoniu_fund.application.session_market import session_fingerprint

            session_fp = session_fingerprint((fact_pack or {}).get("session") or {})
        except Exception:
            session_fp = str(((fact_pack or {}).get("session") or {}).get("as_of") or "")

        breaches = []
        for b in (fact_pack or {}).get("budget_breaches") or []:
            if not isinstance(b, dict):
                continue
            breaches.append(
                {
                    "c": b.get("fund_code") or b.get("code"),
                    "d": b.get("dimension"),
                    "cur": b.get("current_pct"),
                    "lim": b.get("limit_pct"),
                }
            )

        # Compact news titles in context — only hit-filtered items should be present.
        ctx = (fact_pack or {}).get("context") or {}
        news_fp = []
        for item in ((ctx.get("news") or {}).get("items") or [])[:6]:
            if isinstance(item, dict):
                news_fp.append(str(item.get("title") or "")[:80])

        raw = json.dumps(
            {
                "as_of": (fact_pack or {}).get("as_of"),
                "style": (fact_pack or {}).get("advice_style"),
                "invest": (fact_pack or {}).get("invest_amount"),
                "mode": (fact_pack or {}).get("mode") or "facts_only",
                "session_fp": session_fp,
                "holdings": [
                    {
                        "c": h.get("code"),
                        "v": h.get("market_value"),
                        "p": h.get("profit_pct"),
                        "w": h.get("weight_pct"),
                        "nav": str(h.get("nav_date") or "")[:10],
                        "d": (h.get("dca_plan") or {}).get("enabled"),
                        # Prefer core_stats; fall back to reference_metrics (same content in facts_only).
                        "m": h.get("core_stats") or h.get("reference_metrics"),
                        "path": {
                            "r20": (h.get("path_summary") or {}).get("return_20d")
                            if isinstance(h.get("path_summary"), dict)
                            else None,
                            "fh": (h.get("path_summary") or {}).get("from_high_pct")
                            if isinstance(h.get("path_summary"), dict)
                            else None,
                        },
                        # Public exposure must bust cache when top holdings / industries change.
                        "exp": _exposure_cache_fp(h.get("exposure")),
                    }
                    for h in ((fact_pack or {}).get("portfolio") or {}).get("holdings") or []
                ],
                "cands": [
                    {
                        "c": c.get("code"),
                        "exp": _exposure_cache_fp(c.get("exposure")),
                    }
                    for c in (fact_pack or {}).get("candidates") or []
                ],
                "market": (fact_pack or {}).get("market"),
                "breaches": breaches[:20],
                "news": news_fp,
                "memory": memory_fp,
                "provider": provider_id,
                "model": model,
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
    except Exception:
        return None
    return "daily:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _exposure_cache_fp(exposure):
    """Stable compact fingerprint of public holdings exposure for cache keys."""
    if not isinstance(exposure, dict) or not exposure:
        return None
    tops = []
    for item in (exposure.get("top_holdings") or exposure.get("top") or [])[:5]:
        if not isinstance(item, dict):
            continue
        tops.append(
            {
                "n": item.get("name"),
                "c": item.get("code"),
                "p": item.get("pct") if item.get("pct") is not None else item.get("weight"),
            }
        )
    inds = []
    for item in (exposure.get("top_industries") or [])[:3]:
        if isinstance(item, dict):
            inds.append({"i": item.get("industry"), "p": item.get("pct")})
    return {
        "t": tops or None,
        "i": inds or None,
        "s": exposure.get("stale"),
        "rd": str(exposure.get("report_date") or "")[:10] or None,
        "h": (exposure.get("theme_hints") or [])[:4] or None,
    }


def _build_daily_decision_prompt(fact_pack):
    kinds = "|".join(sorted(DAILY_ACTION_KINDS))
    # Send a lean pack to the model: drop bulky duplicate reference_metrics when layered fields exist.
    lean = _lean_fact_pack_for_prompt(fact_pack)
    mode = str((fact_pack or {}).get("mode") or "facts_only")
    style = _normalize_advice_style((fact_pack or {}).get("advice_style"))
    return "\n".join(
        [
            "根据事实包输出「持仓」今日决策单（模式：" + mode + "）。本地没有做过任何买卖判断；你是唯一决策大脑。",
            "范围：优先 holdings；candidates 仅含用户观察列表时才可出现 watch/buy_new，禁止臆造市场新基。",
            "请自行阅读 path_summary.points 与 return_*d 推断走势与回撤；并结合 session 盘中代理。",
            "主题/行业判断优先 holdings[].exposure（top_holdings/top_industries/theme_hints/stale）；"
            "session.related_set 已按基金名+公开重仓映射主题 ETF，宽基只作背景。",
            "本产品已取消本地算法：无综合评分/技术总信号/买点分/多信号结论；禁止臆造这些字段。",
            "禁止编造今日场外基金实时净值；净值字段是已公布账本事实。",
            "禁止编造重仓股实时行情；包内无个股分时。",
            "字段优先级：holdings 账本 + exposure + session.clock/proxies + path_summary + core_stats + memory > market/news。",
            _advice_style_instruction(style),
            "规则：",
            "1) 每条 action/hold 的 code 必须来自 holdings 或 candidates；未知代码无效。",
            "2) kind 只能是：" + kinds + "。持仓决策以 stop_loss|take_profit|drawdown|add|dca|hold 为主；"
            "buy_new/watch_candidate 仅当 code 已在 candidates（用户观察）中。",
            "3) amount 为建议金额（可 null）；卖出类不得超过 market_value；"
            "加仓尽量不超过 invest_amount（为 0 则可 null）；金额须体现建议风格的节奏偏好。",
            "4) priority 为 high|medium|low；headline/reason/risk_note 用中文，具体可执行；"
            "actions 按优先级排序，第一条必须是「今天最该做的一件事」。",
            "5) 若 memory 显示用户近期已跳过/不同意/已执行同类动作，须在 reason 中说明为何仍建议或不重复催促。",
            "6) 不要输出全市场选基清单；单只新基金应由用户在研究页单独询问。",
            "输出严格 JSON：",
            '{"headline":"今日摘要","actions":[{"kind":"add","code":"000001","name":"基金名",'
            '"headline":"一句话","amount":1000,"amount_text":"操作说明","reason":"依据",'
            '"risk_note":"风险","priority":"medium"}],'
            '"holds":[{"kind":"hold","code":"000002","name":"基金名","headline":"继续持有",'
            '"reason":"依据","risk_note":"","priority":"low"}]}',
            "事实包：",
            json.dumps(lean, ensure_ascii=False, default=str),
        ]
    )


def _lean_fact_pack_for_prompt(fact_pack):
    """Drop duplicate bulky fields before sending to the model."""
    pack = dict(fact_pack or {})
    portfolio = dict(pack.get("portfolio") or {})
    holdings = []
    for h in portfolio.get("holdings") or []:
        item = dict(h)
        # Prefer layered core_stats; drop flat duplicate.
        if item.get("core_stats") is not None:
            item.pop("reference_metrics", None)
        item.pop("local_heuristics", None)
        holdings.append(item)
    portfolio["holdings"] = holdings
    pack["portfolio"] = portfolio
    cands = []
    for c in pack.get("candidates") or []:
        item = dict(c)
        if item.get("core_stats") is not None:
            item.pop("reference_metrics", None)
        item.pop("local_heuristics", None)
        cands.append(item)
    pack["candidates"] = cands
    return pack


def _parse_daily_decision(content):
    text = _strip_code_fence(content)
    parsed = _safe_parse_json(text)
    actions = []
    for item in parsed.get("actions") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        if kind not in DAILY_ACTION_KINDS or kind == "hold":
            # hold items belong in holds; tolerate misplacement
            if kind == "hold":
                continue
            continue
        actions.append(_normalize_daily_action_item(item, kind))
    holds = []
    for item in parsed.get("holds") or []:
        if not isinstance(item, dict):
            continue
        holds.append(_normalize_daily_action_item(item, "hold"))
    headline = _compliance_filter(str(parsed.get("headline") or "").strip())
    return {
        "headline": headline or "AI 已生成今日决策。",
        "actions": actions,
        "holds": holds,
    }


def _normalize_daily_action_item(item, kind):
    amount = item.get("amount")
    try:
        amount = float(amount) if amount is not None and str(amount).strip() != "" else None
    except (TypeError, ValueError):
        amount = None
    priority = str(item.get("priority") or "medium").strip().lower()
    if priority not in ("high", "medium", "low"):
        priority = "medium"
    return {
        "kind": kind,
        "code": str(item.get("code") or "").strip(),
        "name": str(item.get("name") or item.get("code") or "").strip(),
        "headline": _compliance_filter(str(item.get("headline") or "").strip()),
        "amount": amount,
        "amount_text": _compliance_filter(str(item.get("amount_text") or "").strip()),
        "reason": _compliance_filter(str(item.get("reason") or "").strip()),
        "risk_note": _compliance_filter(str(item.get("risk_note") or "").strip()),
        "priority": priority,
    }


def _call_unified_verdict_content(provider, api_key, model, signals, max_output_tokens=500):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是用户的唯一基金投资决策大脑（AI-only）。本地只提供分层事实，没有买卖结论。"
            "你没有跨请求长期记忆；若有 memory/decision_history，必须阅读并尊重用户近期选择。"
            "优先账本、core_stats（净值统计）与 exposure（公开重仓/行业/theme_hints）。"
            "本产品不提供本地综合评分/技术总信号/买点分。"
            "主题判断优先 exposure，宽基只作背景；stale 重仓勿当今日仓位。"
            "用户建议风格若在事实包中，用于调节节奏与仓位，不能把观察硬改成买入。"
            "不能承诺收益，不能编造未提供的事实或个股分时。必须输出 JSON。"
        ),
        user_msg=_build_unified_verdict_prompt(signals),
        max_output_tokens=max_output_tokens,
    )


def _unified_verdict_cache_key(signals, provider_id, model):
    signals = signals or {}
    holding = signals.get("holding") if isinstance(signals.get("holding"), dict) else {}
    code = str(signals.get("fund_code") or holding.get("code") or "").strip()
    name = str(signals.get("fund_name") or holding.get("name") or "").strip()
    if not code and not name:
        return None
    style = _normalize_advice_style(signals.get("advice_style"))
    core = signals.get("core_stats") or signals.get("reference_metrics") or {}
    stats_key = "|".join(
        [
            str(core.get("annual_return", "")),
            str(core.get("max_drawdown", "")),
            str(core.get("sharpe", "")),
            str(core.get("return_20d", "")),
            str(core.get("from_high_pct", "")),
            str(signals.get("market_valuation", "")),
            str(signals.get("market_sentiment", "")),
        ]
    )
    context_keys = (
        "exposure",
        "top_holdings",
        "market_attribution",
        "valuation_heat",
        "news_attribution",
        "sector_momentum",
        "valuation_trend",
        "us_market",
        "analysis_history",
        "decision_history",
        "data_scope",
        "data_quality",
        "memory",
        "path_summary",
    )
    context = {k: signals.get(k) for k in context_keys if signals.get(k)}
    context_hash = "noctx"
    if context:
        raw = json.dumps(context, ensure_ascii=False, sort_keys=True, default=str)
        context_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"verdict:{provider_id}:{model}:{code or name}:{style}:{stats_key}:{context_hash}"


def _build_unified_verdict_prompt(signals):
    style = (signals or {}).get("advice_style", "平衡")
    holding = (signals or {}).get("holding")
    analysis_history = (signals or {}).get("analysis_history") or []
    decision_history = (signals or {}).get("decision_history") or []
    compact = {k: v for k, v in (signals or {}).items() if k != "holding" and v is not None}
    parts = [
        "以下是某只基金的分层事实包。本地没有买卖结论，请你作为唯一决策者独立判断。",
        _advice_style_instruction(style),
        "优先：holding 账本 + exposure（重仓/行业）+ core_stats + path_summary + memory。",
        "主题判断优先 exposure.theme_hints/top_industries/top_holdings；宽基估值只作背景。",
        "本包不含本地综合评分/技术总信号/买点分/多信号买卖结论——禁止臆造这些字段。",
        "若 memory 含近期用户处理（跳过/不同意/已执行），避免无新事实地重复同一强推。",
        "如果 data_quality.level 为 low，只能给观察/谨慎/不推荐/暂停决策，不要给买入或加仓结论；"
        "medium 时必须说明缺口并降低仓位强度。",
        "reasons 只写最关键的 2-3 条，每条不超过 20 字。",
    ]
    if analysis_history or decision_history:
        parts.append(
            "历史记录使用规则：如果过去多次判断都是「观望/谨慎」而当前事实出现改善，"
            "应明确说明是否认为时机已到；如果本次与上次方向一致，说明主要变化因素；"
            "不要无意义重复历史结论。"
        )
    parts += [
        "输出严格 JSON，不要 Markdown，格式为：",
        '{"action":"' + "|".join(UNIFIED_ACTION_WHITELIST) + '",'
        '"reasons":["原因1","原因2"],'
        '"risk_warnings":["风险1"],'
        '"summary":"一句话结论"}',
        "事实数据：" + json.dumps(compact, ensure_ascii=False, default=str),
    ]
    if holding:
        parts.append("持仓事实：" + json.dumps(holding, ensure_ascii=False, default=str))
    return "\n".join(parts)


def _parse_unified_verdict(content):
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
    parsed = _safe_parse_json(text)
    action = str(parsed.get("action", "观望等回调")).strip()
    if action not in UNIFIED_ACTION_WHITELIST:
        action = "观望等回调"
    return {
        "action": action,
        "reasons": _compliance_filter_list(_list_of_strings(parsed.get("reasons", []))),
        "risk_warnings": _compliance_filter_list(_list_of_strings(parsed.get("risk_warnings", []))),
        "summary": _compliance_filter(str(parsed.get("summary", "")).strip()),
    }


def get_ai_screening_explanation(
    screening_result,
    screening_context,
    config=None,
    request_post=None,
):
    """远程 AI 筛选解读；AI 不可用时暂停，不回退本地买卖话术。"""
    config = config or DEFAULT_AI_CONFIG
    paused = {
        "source": "ai_unavailable",
        "provider": "AI 未启用",
        "title": "AI 筛选解读暂停",
        "summary": "AI 决策大脑未启用或暂不可用，本地不生成筛选买卖解读。",
        "ranking_notes": ["本地只展示候选指标事实，不给出建仓排序结论。"],
        "risk_warnings": ["启用远程 AI 后再生成筛选判断。"],
        "next_steps": ["到设置页启用远程 AI。"],
        "tone": "caution",
        "disclaimer": "AI 不可用；当前内容不是投资建议。",
    }

    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        paused["fallback_reason"] = "未启用远程 AI 决策。"
        return paused

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        paused["fallback_reason"] = "未配置可用的 API Key 或模型名称。"
        return paused

    request_post = request_post or requests.post
    try:
        content = _call_screening_completion_content(
            provider=provider,
            api_key=api_key,
            model=model,
            screening_result=screening_result,
            screening_context=screening_context,
            request_post=request_post,
            max_output_tokens=650,
        )
        remote = _parse_screening_model_content(content)
        remote["source"] = "remote"
        remote["provider"] = provider["name"]
        remote["title"] = provider["name"] + " AI 筛选解读"
        remote["disclaimer"] = "这是远程模型基于候选客观指标生成的判断，不构成确定性买卖指令。"
        return remote
    except Exception as exc:
        paused["fallback_reason"] = str(exc)[:120]
        return paused


def get_ai_portfolio_explanation(
    portfolio_analysis,
    config=None,
    request_post=None,
    holdings=None,
):
    """远程 AI 组合解读；AI 不可用时暂停，不回退本地买卖话术。"""
    config = config or DEFAULT_AI_CONFIG
    paused = {
        "source": "ai_unavailable",
        "provider": "AI 未启用",
        "title": "AI 组合解读暂停",
        "summary": "AI 决策大脑未启用或暂不可用，本地不生成组合调整结论。",
        "key_points": ["本地只展示持仓占比与分类事实。"],
        "risk_warnings": ["启用远程 AI 后再生成组合诊断。"],
        "next_steps": ["到设置页启用远程 AI。"],
        "holding_actions": [],
        "tone": "caution",
        "disclaimer": "AI 不可用；当前内容不是投资建议。",
    }

    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        paused["fallback_reason"] = "未启用远程 AI 决策。"
        return paused

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        paused["fallback_reason"] = "未配置可用的 API Key 或模型名称。"
        return paused

    request_post = request_post or requests.post
    try:
        content = _call_portfolio_completion_content(
            provider=provider,
            api_key=api_key,
            model=model,
            portfolio_analysis=portfolio_analysis,
            request_post=request_post,
            max_output_tokens=650,
        )
        remote = _parse_portfolio_model_content(content)
        remote["source"] = "remote"
        remote["provider"] = provider["name"]
        remote["title"] = provider["name"] + " AI 组合解读"
        remote["disclaimer"] = "这是远程模型基于组合客观结构生成的诊断，不构成确定性买卖指令。"
        return remote
    except Exception as exc:
        paused["fallback_reason"] = str(exc)[:120]
        return paused


def get_ai_holding_decision_advice(
    holding_context,
    question,
    config=None,
    request_post=None,
):
    """按配置为单只持仓生成问答式决策辅助建议。"""
    config = config or DEFAULT_AI_CONFIG
    holding_context = dict(holding_context or {})
    if not holding_context.get("advice_style"):
        holding_context["advice_style"] = _normalize_advice_style(config.get("advice_style"))
    provider_id = config.get("provider", "local")
    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        return _ai_unavailable_advice(holding_context, "未启用远程 AI 决策。")

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return _ai_unavailable_advice(holding_context, "未配置可用的 API Key 或模型名称。")

    request_post = request_post or requests.post
    cache_key = _ai_advice_cache_key("holding", holding_context, question, provider_id, model)
    if cache_key:
        cached = _ai_cache_get(cache_key)
        if cached is not None and isinstance(cached, dict):
            cached["from_cache"] = True
            cached["provider"] = cached.get("provider") or provider["name"]
            cached["model"] = cached.get("model") or model
            return cached
    try:
        content = _call_holding_decision_completion_content(
            provider=provider,
            api_key=api_key,
            model=model,
            holding_context=holding_context,
            question=question,
            request_post=request_post,
            max_output_tokens=1400,
        )
        remote = _parse_holding_decision_model_content(content)
        compact_context = _compact_holding_context(holding_context)
        # Style is already in the prompt; do not rewrite AI labels or invent local plans.
        remote["advice_style"] = holding_context.get("advice_style") or compact_context.get("advice_style")
        if compact_context.get("data_quality"):
            remote["data_quality"] = compact_context.get("data_quality")
        if not remote.get("data_scope"):
            remote["data_scope"] = compact_context.get("data_scope") or ""
        remote["source"] = "remote"
        remote["provider"] = provider["name"]
        remote["model"] = model
        remote["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        remote["from_cache"] = False
        remote["title"] = provider["name"] + " AI 持仓决策助理"
        remote["disclaimer"] = (
            "这是远程模型基于本地事实包（持仓、客观指标、组合结构、市场与可选新闻）"
            "独立生成的辅助建议；本地不提供替代结论，不构成确定性买卖指令。"
        )
        if cache_key:
            _ai_cache_set(cache_key, dict(remote))
        return remote
    except Exception as exc:
        return _ai_unavailable_advice(holding_context, str(exc)[:120])


def get_ai_daily_advisor_summary(advisor, config=None, request_post=None):
    """Brief the user on today's already-made AI decision list (not a second brain).

    advisor comes from investment_advisor.build_daily_advisor() whose actions/holds
    are remote-AI decisions (or empty when AI paused). The summary must not treat
    them as local rule tips, and should not invent a conflicting action set.
    """
    config = config or DEFAULT_AI_CONFIG
    advisor = advisor or {}
    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        return _ai_unavailable_summary(advisor, "未启用远程 AI 决策。")

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return _ai_unavailable_summary(advisor, "未配置可用的 API Key 或模型名称。")

    request_post = request_post or requests.post
    try:
        content = _call_advisor_summary_content(provider, api_key, model, advisor, request_post)
        summary = _compliance_filter((content or "").strip())
        if not summary:
            return _ai_unavailable_summary(advisor, "远程 AI 返回为空。")
        return {
            "source": "remote",
            "provider": provider["name"],
            "title": provider["name"] + " AI 决策大脑",
            "summary": summary,
            "disclaimer": "这是远程模型基于本地事实包生成的辅助决策，本地只提供数据和风险事实，不构成确定性买卖指令。",
        }
    except Exception as exc:
        return _ai_unavailable_summary(advisor, str(exc)[:120])


def _ai_unavailable_advice(holding_context, reason):
    compact = _compact_holding_context(holding_context)
    holding = compact.get("holding", {})
    name = holding.get("name") or holding.get("code") or "这只基金"
    reasons = [
        "AI 决策大脑未启用或暂不可用，本地只展示数据，不生成买入、卖出、加仓或定投结论。",
    ]
    if compact.get("data_scope"):
        reasons.append("数据范围：" + str(compact.get("data_scope")))
    return {
        "source": "ai_unavailable",
        "provider": "AI 未启用",
        "title": "AI 决策暂停",
        "summary": name + " 暂不生成操作建议，等待 AI 综合判断。",
        "decision_label": "暂停决策",
        "reasons": reasons[:4],
        "action_plan": ["配置并启用远程 AI 后再生成具体操作方案。"],
        "risk_warnings": [
            "本地只展示高风险、低质量、大回撤或追高等风险事实，不替代 AI 做最终投资判断。",
            "AI 不可用期间，不建议根据本地指标直接执行买入、加仓或卖出。",
        ],
        "data_scope": compact.get("data_scope", ""),
        "data_quality": compact.get("data_quality") or {},
        "tone": "caution",
        "disclaimer": "AI 决策不可用；当前内容只是数据状态提示，不构成买卖建议。",
        "fallback_reason": reason,
    }


def _ai_unavailable_summary(advisor, reason):
    advisor = advisor or {}
    lines = [
        "AI 决策大脑未启用或暂不可用，今日不生成买入、加仓、卖出或调仓建议。",
        "本地模块只完成持仓、候选、风险、估值、新闻和资金流等数据收集；请启用远程 AI 后再查看今日决策。",
    ]
    if advisor.get("data_scope"):
        lines.append("数据范围：" + str(advisor.get("data_scope")))
    return {
        "source": "ai_unavailable",
        "title": "AI 决策暂停",
        "summary": "\n".join(lines),
        "disclaimer": "AI 决策不可用；当前内容只是数据状态提示，不构成买卖建议。",
        "fallback_reason": reason,
    }


def _build_advisor_summary_prompt(advisor):
    style = _normalize_advice_style(advisor.get("advice_style", "平衡"))
    source = str(advisor.get("decision_source") or "")
    lines = [
        "任务：为用户写一段「今日决策简报」。下面 actions/holds 已是远程 AI 的决策结果（或 AI 暂停后的空/等待态），"
        "不是本地规则推荐；请据此做摘要与排序说明，不要另起一套矛盾的买卖清单。",
        _advice_style_instruction(style),
        f"decision_source={source}",
        f"headline={advisor.get('headline', '')}",
        f"数据范围：{advisor.get('data_scope', '')}",
    ]
    data_quality = advisor.get("data_quality") or {}
    if data_quality:
        lines.append("数据可信度：" + json.dumps(data_quality, ensure_ascii=False))
    market = advisor.get("market") or {}
    if market:
        lines.append("市场读数（事实）：" + json.dumps(market, ensure_ascii=False))
    lines.append("已生成的 AI 行动清单：")
    for a in advisor.get("actions", []) or []:
        amt = f"，金额 {a['amount']:,.0f} 元" if a.get("amount") else ""
        lines.append(
            f"- [{a.get('priority', '')}] {a.get('kind_label', '')} {a.get('name', '')}"
            f"（{a.get('code', '')}）：{a.get('headline', '')}{amt}；"
            f"依据：{a.get('reason', '')}；风险：{a.get('risk_note', '')}"
        )
    holds = advisor.get("holds", []) or []
    if holds:
        lines.append("AI 判定持有/观察的持仓：")
        for h in holds[:8]:
            lines.append(
                f"- {h.get('name', '')}（{h.get('code', '')}）：{h.get('headline') or h.get('reason', '')}；"
                f"{h.get('risk_note', '')}"
            )
    lines.append(
        "请输出：①今天最重要的一件事；②其余行动的先后次序；③最该盯的风险；"
        "语气直接。不要新增清单外基金；不要无本地评分门槛推翻已有 AI 动作，除非你指出明显自相矛盾并说明理由。"
    )
    return "\n".join(lines)


def _call_advisor_summary_content(provider, api_key, model, advisor, request_post, max_output_tokens=1000):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是今日决策简报官。用户侧已由远程 AI 生成了行动清单；你的工作是提炼、排序、点明风险，"
            "方便用户一眼看完。不要扮演第二套决策引擎去推翻清单，不要编造清单外标的，不能承诺收益。"
        ),
        user_msg=_build_advisor_summary_prompt(advisor),
        max_output_tokens=max_output_tokens,
        request_post=request_post,
        temperature=0.3,
    )


def test_ai_connection(config, request_post=None):
    """测试当前 AI 配置是否能完成一次最小请求。"""
    config = config or DEFAULT_AI_CONFIG
    provider = resolve_provider(config)

    if not config.get("remote_enabled") or provider is None:
        return {
            "ok": False,
            "provider": "未接入远程 AI",
            "message": "当前未启用远程 AI。本产品为 AI-only：未接入时不会生成投资结论，请先配置并开启远程模型。",
        }

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return {
            "ok": False,
            "provider": provider["name"],
            "message": "请先配置可用的 API Key 和模型名称。",
        }

    request_post = request_post or requests.post
    try:
        content = _call_chat_completion_content(
            provider=provider,
            api_key=api_key,
            model=model,
            fund_result={
                "code": "TEST",
                "name": "连接测试基金",
                "annual_return": 0.08,
                "max_drawdown": -0.12,
                "sharpe": 0.9,
            },
            signal_analysis={},
            portfolio_risk={"max_single_pct": 10, "position_limit_pct": 25},
            final_decision={"action": "仅测试连接", "allocation": "不涉及真实基金"},
            existing_holding=False,
            request_post=request_post,
            max_output_tokens=120,
        )
        summary = content or "模型返回正常。"
        return {
            "ok": True,
            "provider": provider["name"],
            "message": "连接正常：" + str(summary)[:120],
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider["name"],
            "message": str(exc)[:200],
        }


def _call_chat_completion_content(
    provider,
    api_key,
    model,
    fund_result,
    signal_analysis,
    portfolio_risk,
    final_decision,
    existing_holding,
    request_post,
    max_output_tokens,
):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是用户的唯一基金投资判断者。本地只提供客观指标与持仓事实，没有买卖结论，也没有必须服从的规则评分。"
            "请独立判断：现在更适合买入、持有还是减仓？买点是否成熟？主要风险是什么？"
            "评分/技术信号仅作弱参考，不可机械服从。不能承诺收益，不要绝对化指令。必须输出 JSON。"
        ),
        user_msg=_build_prompt(fund_result, signal_analysis, portfolio_risk, final_decision, existing_holding),
        max_output_tokens=max_output_tokens,
        request_post=request_post,
    )


def _build_prompt(fund_result, signal_analysis, portfolio_risk, final_decision, existing_holding):
    """Prompt for AI connection test / legacy single-fund explanation path."""
    # final_decision is legacy passthrough; treat as optional note only, never as authority.
    compact_context = {
        "fund": _compact_fund(fund_result),
        "portfolio_risk_facts": portfolio_risk or {},
        "existing_holding": bool(existing_holding),
        "optional_note": (final_decision or {}).get("action") if isinstance(final_decision, dict) else None,
        "note": "portfolio_risk 与评分类字段均为本地事实/特征，不是买卖指令。",
    }
    return (
        "你是唯一决策者。请基于下列客观事实独立判断：现在更适合持有、买入还是减仓？买点是否成熟？主要风险是什么？\n"
        "不要服从任何「本地规则结论」——输入里没有这类权威结论。\n"
        "输出严格 JSON，不要 Markdown，格式为："
        '{"summary":"一句话判断结论","key_points":["判断依据1","判断依据2"],'
        '"next_steps":["可执行步骤1","可执行步骤2"],"tone":"positive|neutral|caution"}。\n'
        "上下文：\n" + json.dumps(compact_context, ensure_ascii=False)
    )


def _call_screening_completion_content(
    provider,
    api_key,
    model,
    screening_result,
    screening_context,
    request_post,
    max_output_tokens,
):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是基金候选筛选的唯一判断者。输入里的排序分/综合分只是本地客观特征，不是买卖结论。"
            "请独立判断：哪几只现在入场依据更充分、哪几只还需等待；给出优先顺序与分批节奏。"
            "不能添加数据中没有的基金，不能承诺收益。必须输出 JSON。"
        ),
        user_msg=_build_screening_prompt(screening_result, screening_context),
        max_output_tokens=max_output_tokens,
        request_post=request_post,
    )


def _call_portfolio_completion_content(
    provider,
    api_key,
    model,
    portfolio_analysis,
    request_post,
    max_output_tokens,
):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是组合配置的唯一诊断者。输入是持仓分类占比与风险事实（本地算术/关键词粗分），不是调仓指令。"
            "请独立判断：当前最大问题是什么？最优先处理的 1-2 个风险？调整方向与力度如何？"
            "不能凭空新增持仓，不能承诺收益。必须输出 JSON。"
        ),
        user_msg=_build_portfolio_prompt(portfolio_analysis),
        max_output_tokens=max_output_tokens,
        request_post=request_post,
    )


def _call_holding_decision_completion_content(
    provider,
    api_key,
    model,
    holding_context,
    question,
    request_post,
    max_output_tokens,
):
    return _call_completion(
        provider,
        api_key,
        model,
        system_msg=(
            "你是基金持仓决策助理，是这只基金的唯一判断核心。必须给出明确行动方案。"
            "本地只提供事实，不提供买卖结论；用户建议风格是你的执行偏好（节奏/仓位），不是本地规则引擎。"
            "你没有跨请求长期记忆；上下文里的 decision_history/memory 是本地注入，必须尊重用户近期选择。"
            "优先账本市值/收益/占比、core_stats（净值统计）与 fund_analysis.exposure（公开重仓/行业）。"
            "主题判断优先 exposure 与 market_attribution.holding_attribution；不要期望本地综合评分/技术总信号——"
            "本产品已取消本地算法。结合仓位占比事实给出首批比例与约对应金额，金额与批次要体现建议风格。"
            "不能承诺收益；无命中重仓/主题的新闻时须说明未纳入高相关资讯。"
            "禁止编造重仓股实时行情。必须输出 JSON。"
        ),
        user_msg=_build_holding_decision_prompt(holding_context, question),
        max_output_tokens=max_output_tokens,
        request_post=request_post,
    )


def _build_holding_decision_prompt(holding_context, question):
    compact_context = _compact_holding_context(holding_context)
    advice_style = compact_context.get("advice_style", "平衡")
    return (
        "请回答用户关于单只基金持仓的决策问题，重点缓解“涨多了什么时候卖、继续拿还是减仓、还能不能定投”的焦虑。\n"
        "请只基于上下文里的持仓、基金分析（含 exposure 公开重仓）、组合风险、主要指数/主题归因、命中重仓/主题的新闻和页面市场数据作答；"
        "如果没有 news_attribution 或新闻不可用，请明确说明未纳入实时新闻/政策事件。\n"
        "如果上下文包含 fund_analysis.exposure 或 market_attribution.holding_attribution，主题判断优先这些公开重仓/行业；"
        "stale=true 时说明季报可能滞后。\n"
        "如果上下文包含 market_attribution，回答“为什么涨/跌”时优先解释相关指数、主题、公开重仓股/行业线索和基金自身净值变化的关系，不要编造新闻原因。\n"
        "如果上下文包含 news_attribution 且 available 为 true，回答“为什么涨/跌”时可以引用其中的新闻标题、来源和相关原因，但只能表述为“可能相关事件线索”，不能断言新闻就是涨跌唯一原因；"
        "仅当 reasons 命中重仓/行业/主题时提高权重。\n"
        "如果上下文包含 valuation_heat，回答“能不能买、要不要加仓、是不是追高”时必须结合市场情绪和价格分位说明当前是否处于偏热/追高区；当 chase_risk 为 high 时不要鼓励一次性追入，优先分批、定投或等待回撤。\n"
        "如果上下文包含 data_quality，必须先看数据可信度：level=low 时只能建议观察/暂停/等待数据恢复，不能给买入、加仓或提高定投；level=medium 时必须把缺失项写进风险提醒并降低操作强度。\n"
        + _advice_style_instruction(advice_style)
        + "\n"
        "操作方案必须尽量具体：结合持仓市值、收益率、组合占比和仓位上限，给出首批处理比例、约对应金额、目标仓位和复盘条件；"
        "金额与批次必须体现上述建议风格。\n"
        "输出严格 JSON，不要 Markdown，格式为："
        '{"summary":"一句话结论","decision_label":"继续持有|分批止盈|谨慎加仓|小额试仓|暂停定投|保持定投|谨慎定投|小额定投|观察",'
        '"reasons":["原因1","原因2"],"action_plan":["步骤1","步骤2"],'
        '"risk_warnings":["风险1","风险2"],"data_scope":"数据范围说明","tone":"positive|neutral|caution"}。\n'
        "用户问题：" + str(question or "").strip() + "\n"
        "上下文：\n" + json.dumps(compact_context, ensure_ascii=False)
    )


def _build_portfolio_prompt(portfolio_analysis):
    compact_context = {
        "categories": (portfolio_analysis or {}).get("categories", {}),
        "risk": (portfolio_analysis or {}).get("risk", {}),
        # Structural facts only (may be empty strings); not local trade tips.
        "structure_facts": (portfolio_analysis or {}).get("suggestions", []),
        "note": "categories 按名称关键词粗分；structure_facts 是占比事实，不是买卖指令。",
    }
    return (
        "你是唯一诊断者。基于组合结构事实判断：最大风险在哪？优先处理什么？调整方向与幅度如何？\n"
        "不要把结构事实当成已有调仓结论。\n"
        "输出严格 JSON，不要 Markdown，格式为："
        '{"summary":"一句话诊断结论","key_points":["核心问题1","核心问题2"],'
        '"risk_warnings":["风险1","风险2"],"next_steps":["调整步骤1","调整步骤2"],'
        '"tone":"positive|neutral|caution"}。\n'
        "上下文：\n" + json.dumps(compact_context, ensure_ascii=False)
    )


def _build_screening_prompt(screening_result, screening_context):
    compact_context = {
        "screening_context": screening_context or {},
        "screening_summary": (screening_result or {}).get("summary", ""),
        "candidates": _compact_screening_items((screening_result or {}).get("items", [])),
        "note": "本产品无本地排序分/综合评分；候选仅含净值统计与代码名称，由你独立判断。",
    }
    return (
        "你是唯一筛选判断者。基于候选净值统计与用户上下文判断："
        "哪几只现在可考虑建仓（给出小额试仓/分批等节奏）？哪几只还需观察？"
        "给出入场依据与优先顺序。禁止臆造本地评分字段。\n"
        "输出严格 JSON，不要 Markdown，格式为："
        '{"summary":"一句话判断","ranking_notes":["判断依据1","判断依据2"],'
        '"risk_warnings":["风险1","风险2"],"next_steps":["下一步1","下一步2"],'
        '"tone":"positive|neutral|caution"}。\n'
        "上下文：\n" + json.dumps(compact_context, ensure_ascii=False)
    )


def _compact_fund(fund_result):
    """NAV stats + public exposure strip — never local score/grade/tech labels."""
    fund_result = fund_result or {}
    allowed_keys = [
        "code",
        "name",
        "annual_return",
        "annual_return_1y",
        "annual_return_3y",
        "max_drawdown",
        "sharpe",
        "sortino",
        "calmar",
        "win_rate",
        "latest_nav",
        "path_summary",
    ]
    out = {key: fund_result.get(key) for key in allowed_keys if key in fund_result}
    # Optional raw path numbers if present at top level
    for key in ("return_20d", "return_60d", "from_high_pct"):
        if fund_result.get(key) is not None:
            out[key] = fund_result.get(key)
    # P0: always attach structured exposure when holdings_analysis is present.
    exposure = fund_result.get("exposure")
    if not exposure:
        try:
            from yaoniu_fund.application.fact_pack import compact_exposure

            exposure = compact_exposure(fund_result.get("holdings_analysis"))
        except Exception:
            exposure = None
    if exposure:
        out["exposure"] = exposure
    return out


def _compact_portfolio_risk_facts(portfolio_risk):
    """Raw concentration arithmetic only — drop local level/action judgments."""
    risk = portfolio_risk or {}
    if not risk:
        return {}
    return {
        "max_single_pct": risk.get("max_single_pct"),
        "same_category_pct": risk.get("same_category_pct"),
        "max_correlation": risk.get("max_correlation"),
        "position_limit_pct": risk.get("position_limit_pct"),
        "category": risk.get("category"),
        "note": "百分比与相关性为本地算术事实，不是买卖指令。",
    }


def _compact_holding_context(holding_context):
    holding_context = holding_context or {}
    holding = holding_context.get("holding") or {}
    portfolio_summary = holding_context.get("portfolio_summary") or {}
    fund_analysis = holding_context.get("fund_analysis") or {}
    portfolio_risk = holding_context.get("portfolio_risk") or {}
    dca_plan = holding_context.get("dca_plan") or {}
    market_attribution = holding_context.get("market_attribution") or {}
    valuation_heat = holding_context.get("valuation_heat") or {}
    news_attribution = holding_context.get("news_attribution") or {}

    compact_holding = {
        key: holding.get(key)
        for key in [
            "code",
            "name",
            "amount",
            "cost",
            "current_nav",
            "profit",
            "profit_pct",
            "daily_profit",
            "daily_profit_pct",
            "has_daily_change",
            "portfolio_weight_pct",
            "nav_date",
        ]
        if key in holding
    }
    compact_portfolio = {
        key: portfolio_summary.get(key)
        for key in [
            "total_cost",
            "total_value",
            "total_profit",
            "total_profit_pct",
            "daily_profit",
            "daily_profit_pct",
            "holding_count",
            "planned_amount",
        ]
        if key in portfolio_summary
    }
    compact_fund = _compact_fund(fund_analysis)

    return {
        "advice_style": _normalize_advice_style(holding_context.get("advice_style")),
        "holding": compact_holding,
        "dca_plan": dca_plan,
        "portfolio_summary": compact_portfolio,
        "fund_analysis": compact_fund,
        # Explicitly omit multi-signal / local recommendation payloads.
        "portfolio_risk_facts": _compact_portfolio_risk_facts(portfolio_risk),
        "market_attribution": _compact_market_attribution(market_attribution),
        "valuation_heat": _compact_valuation_heat(valuation_heat),
        "news_attribution": _compact_news_attribution(news_attribution),
        "sector_momentum": (holding_context.get("sector_momentum") or [])[:6],
        "valuation_trend": holding_context.get("valuation_trend") or {},
        "us_market": holding_context.get("us_market") or {},
        "analysis_history": (holding_context.get("analysis_history") or [])[:3],
        "decision_history": (holding_context.get("decision_history") or [])[:3],
        "data_scope": holding_context.get(
            "data_scope",
            "持仓账本 + 净值统计 + 公开重仓暴露 + 组合占比事实 + 市场/命中新闻；无本地评分/多信号买卖结论。",
        ),
        "data_quality": holding_context.get("data_quality") or {},
    }


def _compact_market_attribution(attribution):
    attribution = attribution or {}
    return (
        {
            "themes": attribution.get("themes", [])[:3],
            "relevant_indices": [
                {
                    "name": item.get("name"),
                    "change_1d_pct": item.get("change_1d_pct"),
                    "change_5d_pct": item.get("change_5d_pct"),
                    "change_20d_pct": item.get("change_20d_pct"),
                    "available": item.get("available"),
                }
                for item in (attribution.get("relevant_indices", []) or [])[:4]
            ],
            "holding_attribution": _compact_holding_attribution(attribution.get("holding_attribution") or {}),
            "summary": attribution.get("summary", ""),
            "data_scope": attribution.get("data_scope", ""),
        }
        if attribution
        else {}
    )


def _compact_holding_attribution(holding_attribution):
    holding_attribution = holding_attribution or {}
    if not holding_attribution:
        return {}
    # Preserve explicit False; only coerce when key present as bool-like.
    stale_raw = holding_attribution.get("stale", None)
    if stale_raw is None:
        stale_val = None
    else:
        stale_val = bool(stale_raw)
    out = {
        "available": holding_attribution.get("available", False),
        "summary": holding_attribution.get("summary", ""),
        "top_industries": (holding_attribution.get("top_industries") or [])[:3],
        "top_holdings": (holding_attribution.get("top_holdings") or [])[:5],
        "top10_pct": holding_attribution.get("top10_pct", 0),
        "concentration": holding_attribution.get("concentration", ""),
        "report_period": holding_attribution.get("report_period") or "",
        "report_date": holding_attribution.get("report_date") or "",
        "stale": stale_val,
        "theme_hints": (holding_attribution.get("theme_hints") or [])[:4],
        "note": "公开季报重仓；stale=true 勿当今日仓位；stale 缺失=报告期未知。",
    }
    return {k: v for k, v in out.items() if v is not None and v != "" and v != []}


def _compact_valuation_heat(valuation_heat):
    valuation_heat = valuation_heat or {}
    if not valuation_heat:
        return {}
    sentiment = valuation_heat.get("sentiment") or {}
    market_valuation = valuation_heat.get("market_valuation") or {}
    return {
        "heat_level": valuation_heat.get("heat_level"),
        "chase_risk": valuation_heat.get("chase_risk"),
        "heat_score": valuation_heat.get("heat_score"),
        "sentiment": {
            "score": sentiment.get("score"),
            "level": sentiment.get("level"),
        },
        "market_valuation": {
            "name": market_valuation.get("name"),
            "percentile": market_valuation.get("percentile"),
            "level": market_valuation.get("level"),
        },
        "theme_valuations": [
            {
                "name": item.get("name"),
                "percentile": item.get("percentile"),
                "level": item.get("level"),
            }
            for item in (valuation_heat.get("theme_valuations", []) or [])[:3]
        ],
        "summary": valuation_heat.get("summary", ""),
        "data_scope": valuation_heat.get("data_scope", ""),
    }


def _compact_news_attribution(news_attribution):
    news_attribution = news_attribution or {}
    if not news_attribution:
        return {}
    return {
        "available": bool(news_attribution.get("available")),
        "summary": news_attribution.get("summary", ""),
        "items": [
            {
                "title": item.get("title"),
                "source": item.get("source"),
                "published_at": item.get("published_at"),
                "reasons": item.get("reasons", []),
                "score": item.get("score", 0),
                "direction": item.get("direction"),
                "impact_industries": item.get("impact_industries", []),
            }
            for item in (news_attribution.get("items", []) or [])[:5]
        ],
        "data_scope": news_attribution.get("data_scope", ""),
        "updated_at": news_attribution.get("updated_at", ""),
        "from_cache": news_attribution.get("from_cache", False),
    }


def _compact_screening_items(items):
    """NAV / path stats only — never local score ranks or tech labels."""
    allowed_keys = [
        "code",
        "name",
        "annual_return",
        "max_drawdown",
        "sharpe",
        "current_drawdown",
        "momentum_5d",
        "momentum_20d",
        "source_keyword",
    ]
    compacted = []
    for item in (items or [])[:8]:
        compacted.append({key: item.get(key) for key in allowed_keys if key in item and item.get(key) is not None})
    return compacted


DECISION_LABEL_WHITELIST = {
    "继续持有",
    "分批止盈",
    "谨慎加仓",
    "小额试仓",
    "暂停定投",
    "保持定投",
    "谨慎定投",
    "小额定投",
    "观察",
    "考虑减仓",
    "考虑减仓到上限",
    "建议止损减仓",
    "建议止损",
    "适合定投",
    "谨慎持有",
    "持有不动",
    "持有控仓",
}

# 绝对化/保证性表达 → 合规口径。远程模型偶发不遵守 system prompt 时兜底。
_ABSOLUTE_PATTERNS = [
    (re.compile(r"必须(买入|卖出|加仓|减仓|止盈|止损|清仓|全仓)"), r"建议\1"),
    (re.compile(r"一定要(买|卖|加|减|止盈|止损)"), r"建议\1"),
    (re.compile(r"一定(会涨|会跌|会赚|会亏|上涨|下跌|盈利|亏损)"), r"可能\1"),
    (re.compile(r"保证(收益|盈利|不亏|赚钱|上涨|不跌)"), r"不保证\1"),
    (re.compile(r"稳赚|稳赢|必涨|必跌|包赚|包涨"), "可能盈利/可能波动"),
    (re.compile(r"绝对(会|能|安全|赚钱|盈利|上涨)"), r"相对\1"),
    (re.compile(r"全仓(买入|杀入|跟进)?"), "分批控制仓位"),
    (re.compile(r"满仓(买入|操作|跟进)?"), "控制仓位分批"),
    (re.compile(r"梭哈"), "分批建仓"),
    (re.compile(r"无风险"), "相对低风险"),
    (re.compile(r"百分百"), "可能"),
]


def _compliance_filter(text):
    """把绝对化/保证性表达改写为合规的辅助口径。"""
    if not text:
        return text
    out = str(text)
    for pattern, repl in _ABSOLUTE_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def _compliance_filter_list(items):
    return [_compliance_filter(x) for x in (items or []) if x is not None]


def _ai_advice_cache_key(scope, holding_context, question, provider_id, model):
    """Holding-advice cache key.

    Money-critical fields (profit / weight / amount bucket / exposure) are included
    so a large position or holdings-report change cannot keep serving a 10-minute-old
    add/sell answer.
    """
    holding = (holding_context or {}).get("holding") or {}
    code = str(holding.get("code") or "").strip()
    if not code:
        return None
    style = _normalize_advice_style((holding_context or {}).get("advice_style"))
    q = str(question or "").strip()
    dq = str(((holding_context or {}).get("data_quality") or {}).get("level") or "")
    try:
        profit = round(float(holding.get("profit_pct") or 0), 1)
    except (TypeError, ValueError):
        profit = 0.0
    try:
        weight = round(float(holding.get("portfolio_weight_pct") or 0), 1)
    except (TypeError, ValueError):
        weight = 0.0
    try:
        # Bucket amount to 1000 CNY so tiny float noise does not thrash cache.
        amount_bucket = int(float(holding.get("amount") or 0) // 1000)
    except (TypeError, ValueError):
        amount_bucket = 0
    # Exposure / holdings_analysis must bust cache when top holdings change.
    fund = (holding_context or {}).get("fund_analysis") or {}
    exp = fund.get("exposure")
    if not exp:
        try:
            from yaoniu_fund.application.fact_pack import compact_exposure

            exp = compact_exposure(fund.get("holdings_analysis"))
        except Exception:
            exp = None
    exp_raw = json.dumps(_exposure_cache_fp(exp), ensure_ascii=False, sort_keys=True, default=str)
    exp_hash = hashlib.sha1(exp_raw.encode("utf-8")).hexdigest()[:10] if exp else "noexp"
    news = (holding_context or {}).get("news_attribution") or {}
    news_fp = ""
    if news.get("available"):
        titles = [str(i.get("title") or "")[:40] for i in (news.get("items") or [])[:3] if isinstance(i, dict)]
        news_fp = hashlib.sha1("|".join(titles).encode("utf-8")).hexdigest()[:8] if titles else "news0"
    return (
        f"{scope}:{provider_id}:{model}:{code}:{style}:{dq}:{q}"
        f":p{profit}:w{weight}:a{amount_bucket}:e{exp_hash}:n{news_fp}"
    )


def _parse_model_content(content):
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
    parsed = _safe_parse_json(text)
    return {
        "summary": _compliance_filter(str(parsed.get("summary", "")).strip()),
        "key_points": _compliance_filter_list(_list_of_strings(parsed.get("key_points", []))),
        "next_steps": _compliance_filter_list(_list_of_strings(parsed.get("next_steps", []))),
        "tone": parsed.get("tone", "neutral")
        if parsed.get("tone") in ["positive", "neutral", "caution"]
        else "neutral",
    }


def _parse_screening_model_content(content):
    text = _strip_code_fence(content)
    parsed = _safe_parse_json(text)
    return {
        "summary": _compliance_filter(str(parsed.get("summary", "")).strip()),
        "ranking_notes": _compliance_filter_list(_list_of_strings(parsed.get("ranking_notes", []))),
        "risk_warnings": _compliance_filter_list(_list_of_strings(parsed.get("risk_warnings", []))),
        "next_steps": _compliance_filter_list(_list_of_strings(parsed.get("next_steps", []))),
        "tone": parsed.get("tone", "neutral")
        if parsed.get("tone") in ["positive", "neutral", "caution"]
        else "neutral",
    }


def _parse_portfolio_model_content(content):
    text = _strip_code_fence(content)
    parsed = _safe_parse_json(text)
    return {
        "summary": _compliance_filter(str(parsed.get("summary", "")).strip()),
        "key_points": _compliance_filter_list(_list_of_strings(parsed.get("key_points", []))),
        "risk_warnings": _compliance_filter_list(_list_of_strings(parsed.get("risk_warnings", []))),
        "next_steps": _compliance_filter_list(_list_of_strings(parsed.get("next_steps", []))),
        "tone": parsed.get("tone", "neutral")
        if parsed.get("tone") in ["positive", "neutral", "caution"]
        else "neutral",
    }


def _parse_holding_decision_model_content(content):
    text = _strip_code_fence(content)
    parsed = _safe_parse_json(text)
    tone = parsed.get("tone", "neutral")
    decision_label = str(parsed.get("decision_label", "观察")).strip() or "观察"
    if decision_label not in DECISION_LABEL_WHITELIST:
        decision_label = "观察"
    return {
        "summary": _compliance_filter(str(parsed.get("summary", "")).strip()),
        "decision_label": decision_label,
        "reasons": _compliance_filter_list(_list_of_strings(parsed.get("reasons", []))),
        "action_plan": _compliance_filter_list(_list_of_strings(parsed.get("action_plan", []))),
        "risk_warnings": _compliance_filter_list(_list_of_strings(parsed.get("risk_warnings", []))),
        "data_scope": str(parsed.get("data_scope", "")).strip(),
        "tone": tone if tone in ["positive", "neutral", "caution"] else "neutral",
    }


def _local_holding_decision_advice(holding_context, question):
    return _ai_unavailable_advice(holding_context, "本地持仓决策兜底已在 v5.5 停用。")


def _holding_question_intent(question):
    text = str(question or "")
    if any(word in text for word in ["卖", "止盈", "清仓", "落袋", "减仓"]):
        return "take_profit"
    if any(word in text for word in ["定投", "继续投"]):
        return "dca"
    if any(word in text for word in ["买", "入", "加仓", "补仓", "建仓", "申购", "追高"]):
        return "buy"
    return "hold"


def _holding_batch_schedule(holding_context, decision_label, question):
    """Return a structured [{batch, amount, trigger, note}] schedule for add/buy intents.

    Returns an empty list when the decision label or intent doesn't warrant a schedule.
    """
    compact = _compact_holding_context(holding_context)
    holding = compact.get("holding", {})
    portfolio_summary = compact.get("portfolio_summary", {})
    portfolio_risk = compact.get("portfolio_risk", {})

    amount = _to_float(holding.get("amount"))
    total_value = _to_float(portfolio_summary.get("total_value"))
    planned_amount = _to_float(portfolio_summary.get("planned_amount"))
    position_limit = _to_float(portfolio_risk.get("position_limit_pct"), 25) or 25
    intent = _holding_question_intent(question)
    label = str(decision_label or "")

    if total_value <= 0 and amount > 0:
        weight_pct = _to_float(holding.get("portfolio_weight_pct"))
        if weight_pct > 0:
            total_value = amount / (weight_pct / 100)

    if intent != "buy":
        return []
    if any(word in label for word in ["观察", "不推荐", "暂停"]):
        return []

    if amount <= 0:
        base = planned_amount if planned_amount > 0 else 10000
        cap_pct = min(position_limit, 5.0)
        cap = min(total_value * cap_pct / 100, base) if total_value > 0 else base
        b1 = round(min(base * 0.3, cap), 0)
        b2 = round(min(base * 0.3, max(0.0, cap - b1)), 0)
        b3 = round(max(0.0, cap - b1 - b2), 0)
        schedule = [{"batch": 1, "amount": b1, "trigger": "立即，首次试仓", "note": "不超过计划资金 30%"}]
        if b2 > 100:
            schedule.append({"batch": 2, "amount": b2, "trigger": "回撤 3%-5% 且信号未转弱", "note": "追加不超过 30%"})
        if b3 > 100:
            schedule.append(
                {"batch": 3, "amount": b3, "trigger": "再次回撤或趋势确认后", "note": "剩余仓位，视情况决定"}
            )
        return schedule

    target = total_value * position_limit / 100
    cap = max(0.0, target - amount)
    if cap <= 100:
        return []
    b1 = round(cap * 0.4, 0)
    b2 = round(cap * 0.35, 0)
    b3 = round(cap * 0.25, 0)
    schedule = [{"batch": 1, "amount": b1, "trigger": "立即，首次加仓", "note": "不超过剩余空间 40%"}]
    if b2 > 100:
        schedule.append({"batch": 2, "amount": b2, "trigger": "持仓回撤或 2 周后复盘", "note": "视组合风险决定"})
    if b3 > 100:
        schedule.append({"batch": 3, "amount": b3, "trigger": "确认信号持续", "note": "补足剩余空间"})
    return schedule


def _apply_advice_style(advice, advice_style, compact, question):
    """Annotate style only — never rewrite AI decision_label or invent buy plans.

    Product path embeds style in the remote prompt; this helper is kept for
    offline tests and must not upgrade observe→buy or inject local steps.
    """
    advice_style = _normalize_advice_style(advice_style)
    advice = dict(advice or {})
    compact = compact or {}
    portfolio_risk = compact.get("portfolio_risk", {})
    risk_level = portfolio_risk.get("level", "low")
    hard_blocked = risk_level == "high"

    reasons = list(advice.get("reasons", []))
    plans = list(advice.get("action_plan", []))
    warnings = list(advice.get("risk_warnings", []))

    reasons.append("当前建议风格：" + advice_style + "（已告知远程 AI；本地不改写结论）。")
    # Do not inject local action_plan steps. Style must not change decision_label.

    if hard_blocked:
        warnings = _merge_unique(
            ["本地风险事实：当前风险等级偏高或仓位受限，本地不改写 AI 结论。"],
            warnings,
            limit=5,
        )

    # Preserve AI decision_label exactly; only annotate metadata.
    label = str(advice.get("decision_label") or "观察")
    advice["decision_label"] = label
    advice["reasons"] = _compliance_filter_list(reasons)[:5]
    advice["action_plan"] = _compliance_filter_list(plans)[:6]
    advice["risk_warnings"] = _compliance_filter_list(warnings)[:5]
    advice["advice_style"] = advice_style
    return advice


def _normalize_advice_style(value):
    text = str(value or "平衡").strip()
    aliases = {
        "稳健": "保守",
        "谨慎": "保守",
        "默认": "平衡",
        "进取": "激进",
    }
    text = aliases.get(text, text)
    return text if text in ["保守", "平衡", "激进"] else "平衡"


def _advice_style_instruction(style):
    """User risk preference for the remote AI decision brain (AI-only product).

    Style must shape the AI's own sizing/pace/priority. Local code never rewrites
    the AI conclusion; the model is the only investment judge.
    """
    style = _normalize_advice_style(style)
    common = (
        "【建议风格=" + style + "】你是唯一决策者：本地只给事实包，不做买卖判断。"
        "风格是用户的风险与执行偏好，用来约束你输出的节奏、仓位与优先顺序；"
        "不是本地第二套规则，也不允许你为了迁就风格而编造事实。"
        "硬约束：数据可信度 low、风险明显过高、或事实不支持行动时，"
        "任何风格都不能把「观察/暂停/持有」硬改成买入或加仓。"
    )
    if style == "保守":
        detail = (
            "保守偏好：默认少动。优先 hold / 观察 / 维持定投或略降定投；"
            "止盈可更积极分批（先锁住部分收益）；止损与高集中度优先处理。"
            "若建议加仓或新买：首笔与总额偏小（相对计划资金约 20%–40% 量级，"
            "且尊重单只/类别上限），多批次、拉长间隔；避免一次性打满。"
            "今日 actions 宁少勿多：优先 1 件高优先级事，其余可 hold。"
        )
    elif style == "激进":
        detail = (
            "激进偏好：仅在你已判断「事实支持行动」时，才提高执行强度——"
            "例如加仓/定投金额可更大、首笔可略高、批次可更紧，仍须受 invest_amount "
            "与仓位上限约束。"
            "禁止：仅因风格激进就把观察、暂停、数据不足或高风险场景改成买入/加仓。"
            "可以行动时：优先说清楚金额与复盘条件，而不是空喊进取。"
        )
    else:
        detail = (
            "平衡偏好：默认节奏。该止盈/止损则分批处理；可行动时用中等仓位与分批方案"
            "（相对计划资金常见约 30%–50% 首笔量级，视事实调整）。"
            "既不过度持币观望，也不因小信号重仓追入。"
        )
    return common + detail


def _fmt_money(value):
    return f"{float(value or 0):,.0f} 元"


def _fmt_pct(value):
    return f"{float(value or 0):.0f}%"


def _merge_unique(primary, secondary, limit=6):
    merged = []
    for item in list(primary or []) + list(secondary or []):
        text = str(item).strip()
        if text and text not in merged:
            merged.append(text)
        if len(merged) >= limit:
            break
    return merged


def _to_float(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _list_of_strings(value):
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


# ===== v3.4 news direction tagging (利好/利空 + 影响行业) =====


def tag_news_direction(items, config=None, request_post=None, max_items=5):
    """Tag each news item with 利好/利空/中性, confidence and impacted industries.

    Returns (items, meta). Requires a configured remote model; otherwise it
    degrades to the items unchanged with a fallback reason (no direction added).
    """
    config = config or DEFAULT_AI_CONFIG
    items = list(items or [])
    targets = [item for item in items if item.get("title")][:max_items]

    provider = resolve_provider(config)
    if not config.get("remote_enabled") or provider is None:
        return items, {"tagged": False, "fallback_reason": "未启用远程 AI，无法判断利好/利空。"}
    if not targets:
        return items, {"tagged": False, "fallback_reason": "没有可判断的新闻。"}

    api_key = (config.get(provider["key_field"]) or "").strip()
    model = (config.get(provider["model_field"]) or "").strip()
    if not api_key or not model:
        return items, {"tagged": False, "fallback_reason": "未配置可用的 API Key 或模型名称。"}

    request_post = request_post or requests.post
    try:
        content = _call_completion(
            provider,
            api_key,
            model,
            system_msg=(
                "你是严谨的财经新闻分析助手。判断每条新闻对相关基金或行业是利好、利空还是中性，"
                "并指出可能受影响的行业。不夸大，证据不足时判为中性。只输出 JSON 数组，不要其他文字。"
            ),
            user_msg=_build_news_direction_prompt(targets),
            request_post=request_post,
            max_output_tokens=500,
        )
        tags = _parse_news_direction_content(content)
        for tag in tags:
            idx = tag.get("i")
            if isinstance(idx, int) and 0 <= idx < len(targets):
                targets[idx]["direction"] = tag.get("direction", "中性")
                targets[idx]["direction_confidence"] = tag.get("confidence", "中")
                targets[idx]["impact_industries"] = tag.get("industries", [])
        return items, {"tagged": True, "provider": provider["name"]}
    except Exception as exc:
        return items, {"tagged": False, "fallback_reason": str(exc)[:120]}


def _build_news_direction_prompt(items):
    lines = ["请判断以下每条新闻对相关基金/行业的方向，返回 JSON 数组。"]
    for i, item in enumerate(items):
        reasons = "；".join(str(r) for r in (item.get("reasons") or [])[:2])
        lines.append(
            str(i)
            + ". 标题："
            + str(item.get("title", ""))[:80]
            + "（来源："
            + str(item.get("source", ""))
            + (("；命中：" + reasons) if reasons else "")
            + "）"
        )
    lines.append(
        '每项格式：{"i": 序号, "direction": "利好" 或 "利空" 或 "中性", '
        '"confidence": "高" 或 "中" 或 "低", "industries": ["受影响行业", ...]}。'
        "只输出 JSON 数组。"
    )
    return "\n".join(lines)


def _parse_news_direction_content(content):
    text = _strip_code_fence(content)
    parsed = _safe_parse_json(text)
    if isinstance(parsed, dict):
        parsed = parsed.get("items") or parsed.get("results") or []
    result = []
    for entry in parsed if isinstance(parsed, list) else []:
        if not isinstance(entry, dict):
            continue
        direction = entry.get("direction", "中性")
        if direction not in ["利好", "利空", "中性"]:
            direction = "中性"
        result.append(
            {
                "i": entry.get("i"),
                "direction": direction,
                "confidence": entry.get("confidence", "中"),
                "industries": _list_of_strings(entry.get("industries", [])),
            }
        )
    return result


def _strip_code_fence(content):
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
    return text
