"""
Application-level intraday/session proxies for pre-15:00 fund decisions.

Design:
- Only fetch a small related set (market anchors + holdings-mapped proxies).
- Never invent real-time OTC fund NAV (still T+1).
- Cache aggressively to avoid Eastmoney rate limits.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from datetime import time as dtime

from yaoniu_fund.infrastructure.runtime.timeout import run_daemon_timeout

# A-share related proxies cache
_A_CACHE = {"ts": 0.0, "payload": None}
_A_TTL_SEC = 5 * 60  # 5 minutes
_A_FETCH_TIMEOUT_SEC = 8

_US_CACHE = {"ts": 0.0, "payload": None}
_US_TTL_SEC = 15 * 60  # 15 minutes

# Always-on market anchors (index codes on Eastmoney spot table)
ANCHOR_INDICES = [
    {"code": "000001", "name": "上证指数", "role": "anchor"},
    {"code": "000300", "name": "沪深300", "role": "anchor"},
    {"code": "399006", "name": "创业板指", "role": "anchor"},
]

# Keyword → extra ETF proxies (code, name). Keep list tiny.
# Keywords match fund name + public exposure (top holdings / industries / theme_hints).
# Avoid bare short tokens that false-hit fund codes (e.g. "500" in "005000") or ultra-broad
# name fragments (e.g. lone "成长").
THEME_ETFS = [
    (["纳斯达克", "纳指", "QDII", "标普", "美股"], [
        {"code": "513100", "name": "纳指ETF", "role": "theme"},
        {"code": "159941", "name": "纳指ETF", "role": "theme"},
    ]),
    # Overseas fund-name cues (checked mainly on fund name; see resolve_related_set)
    (["全球", "美国", "海外"], [
        {"code": "513100", "name": "纳指ETF", "role": "theme"},
    ]),
    (["沪深300", "300指数", "300ETF"], [
        {"code": "510300", "name": "沪深300ETF", "role": "theme"},
    ]),
    (["创业板", "创业板指", "创成长"], [
        {"code": "159915", "name": "创业板ETF", "role": "theme"},
    ]),
    (["中证500", "500指数", "500ETF"], [
        {"code": "510500", "name": "中证500ETF", "role": "theme"},
    ]),
    (["消费", "白酒", "食品", "饮料", "家电"], [
        {"code": "159928", "name": "消费ETF", "role": "theme"},
    ]),
    (["医药", "医疗", "生物", "创新药"], [
        {"code": "512010", "name": "医药ETF", "role": "theme"},
    ]),
    (["新能源", "光伏", "电池", "锂电", "储能", "宁德", "比亚迪"], [
        {"code": "516160", "name": "新能源ETF", "role": "theme"},
    ]),
    # Semiconductor / tech — often only visible via holdings, not fund name
    ([
        "半导体", "芯片", "集成电路", "电子", "光模块", "CPO", "通信", "计算机", "软件",
        "人工智能", "科技", "中际旭创", "北方华创", "寒武纪", "海光", "中芯",
        "英伟达", "NVDA", "台积电",
    ], [
        {"code": "512480", "name": "半导体ETF", "role": "theme"},
        {"code": "159995", "name": "芯片ETF", "role": "theme"},
    ]),
    (["金融", "银行", "证券", "保险"], [
        {"code": "512800", "name": "银行ETF", "role": "theme"},
    ]),
    (["有色", "煤炭", "钢铁", "化工", "原油", "资源"], [
        {"code": "512400", "name": "有色ETF", "role": "theme"},
    ]),
]

# Fund-name only: broad geo words that false-hit Chinese stock names (e.g. 美国电力).
_FUND_NAME_ONLY_THEME_KEYWORDS = frozenset({"全球", "美国", "海外"})

US_SYMBOLS_FOR_QDII = [
    {"symbol": "^GSPC", "name": "标普500", "role": "us_overnight"},
    {"symbol": "^IXIC", "name": "纳斯达克", "role": "us_overnight"},
]


def build_session_snapshot(holdings=None, watch_candidates=None, force_refresh=False, fetch_market=True):
    """Return session block for fact pack + UI.

    holdings / watch_candidates: list of dicts with name/code.
    fetch_market=False returns the clock and scope without touching external data.
    """
    now = datetime.now()
    clock = trading_clock(now)
    related = resolve_related_set(holdings, watch_candidates)

    if fetch_market:
        a_share = _get_a_share_proxies(related, force_refresh=force_refresh)
        us = _get_us_proxies(related, force_refresh=force_refresh)
    else:
        fetched_at = now.strftime("%Y-%m-%d %H:%M:%S")
        a_share = {
            "indices": [],
            "etfs": [],
            "fetched_at": fetched_at,
            "from_cache": False,
            "available": False,
            "error": "AI 未启用或暂无持仓/观察项，本次未请求盘中代理",
        }
        us = {
            "items": [],
            "available": False,
            "from_cache": False,
            "note": "本次无需请求美股代理",
            "fetched_at": fetched_at,
        }

    return {
        "as_of": now.strftime("%Y-%m-%d %H:%M:%S"),
        "clock": clock,
        "related_set": {
            "indices": related["index_codes"],
            "etfs": related["etf_codes"],
            "us": related["us_symbols"],
            "reasons": related["reasons"],
        },
        "a_share": a_share,
        "us_market": us,
        "refresh_policy": {
            "a_share_ttl_sec": _A_TTL_SEC,
            "us_ttl_sec": _US_TTL_SEC,
            "note": "仅相关集；非全市场。A股约5分钟，美股约15分钟；可强制刷新。",
        },
        "limitations": [
            "场外基金净值仍为已公布日（T+1），无今日实时净值。",
            "盘中指数/ETF 为代理读数，不是基金成交价。",
            "相关集按基金名 + 公开重仓/行业关键词映射，重仓来自季报可能滞后。",
            "不拉取重仓个股分时；主题 ETF 仅作板块节奏代理。",
            "15:00 前下单通常对应当日收盘后才确认的净值（以销售机构规则为准）。",
            "美股在 A 股上午多为隔夜收盘事实。",
        ],
        "data_scope": (
            "盘中会话：交易时钟 + 按名称/公开暴露映射的相关指数/ETF 代理 + 美股隔夜；"
            "账本净值仍为 T+1 已确认数据。"
        ),
    }


def trading_clock(now=None):
    """Local China session clock for OTC fund cutoff ~15:00."""
    now = now or datetime.now()
    weekday = now.weekday()  # 0=Mon
    t = now.time()
    is_weekday = weekday < 5

    if not is_weekday:
        phase = "holiday_or_weekend"
        can_same_day_nav = False
        label = "非交易日"
        tip = "今天通常无场内交易；若销售渠道仍开放，多按下一交易日净值确认。建议只复盘、定计划。"
        minutes_to_cutoff = None
    elif t < dtime(9, 15):
        phase = "pre_open"
        can_same_day_nav = True
        label = "开盘前"
        tip = "可看隔夜美股与计划；9:30 后结合开盘再确认 15:00 前是否执行。"
        minutes_to_cutoff = _minutes_between(t, dtime(15, 0))
    elif t < dtime(15, 0):
        phase = "open"
        can_same_day_nav = True
        label = "盘中决策窗口（15:00 前）"
        tip = "此时下单通常对应【今日收盘净值】（收盘后确认）。请用盘中代理+账本纪律决策，勿把昨日净值当成交价。"
        minutes_to_cutoff = _minutes_between(t, dtime(15, 0))
        if t >= dtime(14, 30):
            phase = "near_close"
            label = "临近 15:00 截止"
            tip = "只做确认/取消，避免大改逻辑。下单仍对应今日收盘净值（未知）。"
    else:
        phase = "after_close"
        can_same_day_nav = False
        label = "已过今日申赎点"
        tip = "现在下单多对应【下一交易日净值】。建议对账与定明天计划，勿当作补今天的盘。"
        minutes_to_cutoff = 0

    return {
        "local_time": now.strftime("%Y-%m-%d %H:%M:%S"),
        "weekday": weekday,
        "phase": phase,
        "label": label,
        "tip": tip,
        "minutes_to_cutoff": minutes_to_cutoff,
        "can_target_today_nav": can_same_day_nav,
        "order_nav_implication": (
            "before_15:00_typically_today_close_nav_unknown_until_published"
            if can_same_day_nav
            else "after_15:00_typically_next_trading_day_nav"
        ),
    }


def resolve_related_set(holdings=None, watch_candidates=None):
    """Map fund names + public exposure (holdings/industries) to a tiny proxy set.

    Exposure comes from quarterly reports (often lagging). Proxies are theme ETFs /
    indices — never realtime OTC fund NAV.

    Priority when capping ETFs: stock-name hits in top holdings > fund name >
    industry labels (so a light 消费 bucket does not crowd out 中际旭创→半导体).
    """
    names = []
    holding_name_bits = []
    industry_bits = []
    for h in list(holdings or []) + list(watch_candidates or []):
        if not isinstance(h, dict):
            continue
        names.append(str(h.get("name") or "") + " " + str(h.get("code") or ""))
        hn, ind = _exposure_parts_from_item(h)
        holding_name_bits.append(hn)
        industry_bits.append(ind)
    name_blob = " ".join(names)
    holdings_blob = " ".join(x for x in holding_name_bits if x)
    industry_blob = " ".join(x for x in industry_bits if x)
    index_codes = [x["code"] for x in ANCHOR_INDICES]
    us_symbols = []
    reasons = ["固定大盘锚点：上证/沪深300/创业板"]

    # (priority, etf_code, reason_fragment) — higher priority kept first when capping
    scored = []  # list of tuples
    seen_codes = set()

    for keywords, etfs in THEME_ETFS:
        # Some geo keywords only match fund name (not stock names like 美国电力).
        name_kws = list(keywords)
        hold_kws = [k for k in keywords if k not in _FUND_NAME_ONLY_THEME_KEYWORDS]
        hit_name = any(k in name_blob for k in name_kws)
        hit_holdings = any(k in holdings_blob for k in hold_kws) if holdings_blob else False
        hit_ind = any(k in industry_blob for k in hold_kws) if industry_blob else False
        if not (hit_holdings or hit_name or hit_ind):
            continue
        if hit_holdings:
            prio, src = 30, "公开重仓股"
        elif hit_name:
            prio, src = 20, "基金名"
        else:
            prio, src = 10, "行业粗分"
        frag = (
            "主题映射（" + src + "）："
            + "/".join(keywords[:3])
            + " → "
            + ",".join(e["code"] for e in etfs)
        )
        reasons.append(frag)
        for e in etfs:
            code = e["code"]
            if code in seen_codes:
                # keep higher priority if already present
                scored = [
                    (max(p, prio) if c == code else p, c, r if c != code else frag)
                    for p, c, r in scored
                ]
                continue
            seen_codes.add(code)
            scored.append((prio, code, frag))

    scored.sort(key=lambda row: (-row[0], row[1]))
    etf_codes = [c for _, c, _ in scored[:4]]

    # QDII / overseas → US overnight.
    # Fund-name geo cues + explicit overseas labels; US ticker letters in holdings.
    # Do NOT treat Chinese stock names containing 美国/全球 as QDII.
    qdii_name_keys = ("QDII", "纳斯达克", "纳指", "全球", "美国", "海外", "标普", "美元", "美股")
    qdii_hold_keys = ("QDII", "纳斯达克", "纳指", "标普", "美股", "NVDA", "AAPL", "MSFT", "GOOGL", "META", "TSLA", "AMZN")
    us_from_name = any(k in name_blob for k in qdii_name_keys)
    us_from_hold = any(k in holdings_blob for k in qdii_hold_keys) if holdings_blob else False
    us_from_ticker = _has_us_ticker_holdings(hold_src=list(holdings or []) + list(watch_candidates or []))
    if us_from_name or us_from_hold or us_from_ticker:
        us_symbols = [u["symbol"] for u in US_SYMBOLS_FOR_QDII]
        reasons.append("持仓含海外/QDII 特征 → 拉美股隔夜")

    return {
        "index_codes": index_codes,
        "etf_codes": etf_codes,
        "us_symbols": us_symbols,
        "reasons": reasons,
    }


def _has_us_ticker_holdings(hold_src):
    """True if any public top holding code looks like a US ticker.

    Accepts AAPL / NVDA / BRK.B style. Rejects A-share prefixes (sh600519, sz000001)
    and pure digit codes.
    """
    for item in hold_src or []:
        if not isinstance(item, dict):
            continue
        for src_key in ("exposure", "holdings_analysis", "holding_attribution", "top_holdings"):
            src = item.get(src_key)
            rows = []
            if isinstance(src, dict):
                rows = src.get("top_holdings") or src.get("top5") or src.get("top") or []
            elif isinstance(src, list):
                rows = src
            for h in rows[:8]:
                if not isinstance(h, dict):
                    continue
                if _looks_like_us_ticker(h.get("code")):
                    return True
    return False


def _looks_like_us_ticker(code):
    text = str(code or "").strip().upper()
    if not text:
        return False
    # Strip common Yahoo-style suffixes
    if text.endswith(".US"):
        text = text[:-3]
    # Reject CN market prefixes / pure digits
    if text.startswith(("SH", "SZ", "BJ", "SS", "HK")) and any(ch.isdigit() for ch in text):
        return False
    if text.isdigit():
        return False
    # US tickers: 1-5 letters, optional .A/.B class
    return bool(re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", text))


def _exposure_parts_from_item(item):
    """Return (holdings_text, industry_text) for priority-aware theme mapping."""
    holding_parts = []
    industry_parts = []
    exp = item.get("exposure") if isinstance(item.get("exposure"), dict) else None
    if not exp and isinstance(item.get("top_holdings"), dict):
        exp = item.get("top_holdings")
    ha = item.get("holdings_analysis") if isinstance(item.get("holdings_analysis"), dict) else None
    holding_attr = item.get("holding_attribution") if isinstance(item.get("holding_attribution"), dict) else None

    sources = [x for x in (exp, ha, holding_attr) if x]
    for src in sources:
        for h in (src.get("top_holdings") or src.get("top5") or src.get("top") or [])[:8]:
            if isinstance(h, dict):
                holding_parts.append(str(h.get("name") or ""))
                holding_parts.append(str(h.get("code") or ""))
            else:
                holding_parts.append(str(h))
        for ind in (src.get("top_industries") or [])[:4]:
            if isinstance(ind, dict):
                industry_parts.append(str(ind.get("industry") or ""))
            else:
                industry_parts.append(str(ind))
        industry_pct = src.get("industry_pct") or {}
        if isinstance(industry_pct, dict):
            industry_parts.extend(str(k) for k in industry_pct.keys())
        for hint in src.get("theme_hints") or []:
            # Hints mix industry + stock themes; keep mid-tier via industry_blob (prio 10),
            # not holdings-level (prio 30), so light side-buckets don't crowd core stock hits.
            industry_parts.append(str(hint))
        for theme in src.get("themes") or []:
            if isinstance(theme, dict):
                industry_parts.append(str(theme.get("label") or theme.get("key") or ""))
            else:
                industry_parts.append(str(theme))

    bare = item.get("top_holdings")
    if isinstance(bare, list):
        for h in bare[:8]:
            if isinstance(h, dict):
                holding_parts.append(str(h.get("name") or ""))
                holding_parts.append(str(h.get("code") or ""))

    return (
        " ".join(p for p in holding_parts if p),
        " ".join(p for p in industry_parts if p),
    )


def session_fingerprint(snapshot):
    """Compact fingerprint for AI daily-cache key (not full payload).

    Must change when theme ETF proxies move or related-set composition changes —
    otherwise a 12h daily AI cache can reuse a decision that never saw the
    sector move the user is actually trading against.
    """
    if not isinstance(snapshot, dict):
        return ""
    clock = snapshot.get("clock") or {}
    phase = str(clock.get("phase") or "")
    # Bucket minutes so open-session does not thrash every minute; near_close
    # uses a finer bucket so pre-15:00 still re-asks.
    mtc = clock.get("minutes_to_cutoff")
    try:
        mtc_i = int(mtc) if mtc is not None and str(mtc).strip() != "" else None
    except (TypeError, ValueError):
        mtc_i = None
    if mtc_i is None:
        mtc_bucket = ""
    elif phase == "near_close" or (isinstance(mtc_i, int) and mtc_i <= 30):
        mtc_bucket = str((mtc_i // 5) * 5)  # 5-minute buckets near cutoff
    else:
        mtc_bucket = str((mtc_i // 15) * 15)  # 15-minute buckets earlier
    bits = [phase, mtc_bucket]

    related = snapshot.get("related_set") or {}
    # Composition of proxies (codes), not just prices.
    for label, key in (("I", "indices"), ("E", "etfs"), ("U", "us")):
        codes = related.get(key) or []
        if codes:
            bits.append(label + ":" + ",".join(str(c) for c in codes))

    for row in (snapshot.get("a_share") or {}).get("indices") or []:
        # round chg to 0.1% so tiny ticks don't thrash AI cache every second
        try:
            chg = round(float(row.get("chg_pct") or 0), 1)
        except (TypeError, ValueError):
            chg = 0.0
        bits.append(f"i{row.get('code')}:{chg}")
    # Theme ETFs are first-class for exposure-aligned decisions.
    for row in (snapshot.get("a_share") or {}).get("etfs") or []:
        try:
            chg = round(float(row.get("chg_pct") or 0), 1)
        except (TypeError, ValueError):
            chg = 0.0
        bits.append(f"e{row.get('code')}:{chg}")
    for row in (snapshot.get("us_market") or {}).get("items") or []:
        try:
            chg = round(float(row.get("change_pct") or 0), 1)
        except (TypeError, ValueError):
            chg = 0.0
        bits.append(f"u{row.get('symbol')}:{chg}")
    return "|".join(bits)


def _minutes_between(start, end):
    s = start.hour * 60 + start.minute
    e = end.hour * 60 + end.minute
    return max(0, e - s)


def _get_a_share_proxies(related, force_refresh=False):
    now = time.time()
    if (
        not force_refresh
        and _A_CACHE["payload"] is not None
        and now - _A_CACHE["ts"] < _A_TTL_SEC
        and _A_CACHE["payload"].get("_related_key") == _related_key(related)
    ):
        out = dict(_A_CACHE["payload"])
        out["from_cache"] = True
        return out

    result, error = run_daemon_timeout(
        lambda: (
            _fetch_indices(related["index_codes"]),
            _fetch_etfs(related["etf_codes"]),
        ),
        _A_FETCH_TIMEOUT_SEC,
    )
    if error is None and result is not None:
        indices, etfs = result
        error_message = None if (indices or etfs) else "盘中代理暂不可用（网络或限流）"
    else:
        indices, etfs = [], []
        error_message = (
            "盘中代理请求超时，已降级为空数据"
            if error == "请求超时"
            else "盘中代理获取失败：" + str(error)[:80]
        )
    payload = {
        "indices": indices,
        "etfs": etfs,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "from_cache": False,
        "available": bool(indices or etfs),
        "error": error_message,
        "_related_key": _related_key(related),
    }
    _A_CACHE["ts"] = now
    _A_CACHE["payload"] = payload
    out = dict(payload)
    out["from_cache"] = False
    return out


def _get_us_proxies(related, force_refresh=False):
    symbols = related.get("us_symbols") or []
    if not symbols:
        return {
            "items": [],
            "available": False,
            "from_cache": False,
            "note": "当前持仓未映射到美股代理（非 QDII/海外主题时可不拉）",
            "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    now = time.time()
    key = ",".join(symbols)
    if (
        not force_refresh
        and _US_CACHE["payload"] is not None
        and now - _US_CACHE["ts"] < _US_TTL_SEC
        and _US_CACHE["payload"].get("_key") == key
    ):
        out = dict(_US_CACHE["payload"])
        out["from_cache"] = True
        return out

    items = []
    try:
        from yaoniu_fund.infrastructure.providers.us_stock import USStockData
        us = USStockData()
        name_map = {u["symbol"]: u["name"] for u in US_SYMBOLS_FOR_QDII}
        for sym in symbols:
            info = us.get_stock_info(sym) or {}
            if not info:
                continue
            items.append({
                "symbol": sym,
                "name": name_map.get(sym, sym),
                "price": info.get("price"),
                "change_pct": info.get("change_pct"),
                "previous_close": info.get("previous_close"),
                "role": "us_overnight",
            })
    except Exception as exc:
        payload = {
            "items": [],
            "available": False,
            "from_cache": False,
            "error": str(exc)[:120],
            "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "_key": key,
        }
        _US_CACHE["ts"] = now
        _US_CACHE["payload"] = payload
        return dict(payload)

    payload = {
        "items": items,
        "available": bool(items),
        "from_cache": False,
        "note": "A 股交易时段内多为美股隔夜收盘事实，非美国盘中实时。",
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "_key": key,
    }
    _US_CACHE["ts"] = now
    _US_CACHE["payload"] = payload
    return dict(payload)


def _related_key(related):
    return "|".join([
        ",".join(related.get("index_codes") or []),
        ",".join(related.get("etf_codes") or []),
        ",".join(related.get("us_symbols") or []),
    ])


def _fetch_indices(codes):
    codes = set(str(c) for c in (codes or []))
    if not codes:
        return []
    try:
        import akshare as ak
        df = ak.stock_zh_index_spot_em()
    except Exception:
        try:
            import akshare as ak
            df = ak.stock_zh_index_spot_sina()
        except Exception:
            return []
    if df is None or df.empty:
        return []
    # normalize columns
    col_code = "代码" if "代码" in df.columns else df.columns[0]
    col_name = "名称" if "名称" in df.columns else None
    col_last = "最新价" if "最新价" in df.columns else None
    col_chg = "涨跌幅" if "涨跌幅" in df.columns else None
    col_open = "今开" if "今开" in df.columns else None
    col_prev = "昨收" if "昨收" in df.columns else None

    rows = []
    for _, r in df.iterrows():
        code = str(r.get(col_code, "")).replace("sh", "").replace("sz", "").strip()
        if code not in codes:
            continue
        rows.append({
            "code": code,
            "name": str(r.get(col_name) or code) if col_name else code,
            "last": _num(r.get(col_last)),
            "chg_pct": _num(r.get(col_chg)),
            "open": _num(r.get(col_open)),
            "prev_close": _num(r.get(col_prev)),
            "role": "anchor",
        })
    return rows


def _fetch_etfs(codes):
    codes = [str(c) for c in (codes or [])]
    if not codes:
        return []
    want = set(codes)
    try:
        import akshare as ak
        df = ak.fund_etf_spot_em()
    except Exception:
        return []
    if df is None or df.empty:
        return []
    col_code = "代码" if "代码" in df.columns else df.columns[0]
    rows = []
    for _, r in df.iterrows():
        code = str(r.get(col_code, "")).strip()
        if code not in want:
            continue
        rows.append({
            "code": code,
            "name": str(r.get("名称") or code),
            "last": _num(r.get("最新价")),
            "chg_pct": _num(r.get("涨跌幅")),
            "open": _num(r.get("开盘价")),
            "prev_close": _num(r.get("昨收")),
            "role": "theme",
        })
    return rows


def _num(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
