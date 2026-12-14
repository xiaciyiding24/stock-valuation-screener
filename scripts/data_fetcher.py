#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股票数据获取层（data_fetcher.py）

封装 akshare 数据源，提供行情、财务、行业、公告的统一接口。
支持 mock 模式（使用 sample/ 内置数据）以便离线测试。

设计原则：
- mock 与真实模式接口完全一致，策略层无需感知数据源
- 失败时降级返回空数据，不阻断主流程
- 所有方法容错：单只股票失败不影响其他股票
- v1.3 起：所有字段名映射采用「候选键」策略，兼容 akshare 多版本字段差异
- v2.4 起：网络请求重试（configure）+ 板块级数据磁盘缓存（TTL）+
  行情快照扩展字段（换手率/量比/60日涨幅/年初至今）+ 多周期板块资金流
- v2.6 起：性能优化 —— 全市场快照价格进程内缓存（修复每股重复拉取
  spot 的性能缺陷）+ sample JSON mtime 记忆化 + 个股资金流/ETF 磁盘缓存
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Any

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SKILL_DIR = Path(__file__).resolve().parent.parent
SAMPLE_DIR = SKILL_DIR / "sample"


# ---------------------------------------------------------------------------
# v2.4：网络配置（重试/超时）+ 磁盘缓存
# ---------------------------------------------------------------------------

_NET_CONFIG = {"retry": 3, "timeout": 10}


def configure(data_source_cfg: dict | None) -> None:
    """应用 data_source 配置（retry/timeout/cache_ttl，v2.4）。

    由 daily_scan.run() 在拉数据前调用；不调用时用内置默认值。
    """
    global _CACHE_TTL
    cfg = data_source_cfg or {}
    _NET_CONFIG["retry"] = max(1, int(cfg.get("retry", 3) or 3))
    _NET_CONFIG["timeout"] = max(1, int(cfg.get("timeout", 10) or 10))
    if cfg.get("cache_ttl") is not None:
        try:
            _CACHE_TTL = float(cfg.get("cache_ttl") or 0)
        except (TypeError, ValueError):
            pass


def _with_retry(fn, *args, **kwargs):
    """带重试的调用（v2.4）：指数退避，重试耗尽后抛出最后异常。

    akshare 偏发超时/限流场景下，单次失败不应直接降级 mock。
    """
    retries = _NET_CONFIG.get("retry", 3)
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 网络层统一兜底重试
            last_exc = e
            if attempt < retries - 1:
                time.sleep(min(2.0 ** attempt, 5.0))
    if last_exc is not None:
        raise last_exc
    return None


# 磁盘缓存（板块级快照数据，避免同日重复拉取；放在系统临时目录，
# 不污染 skill 目录；与 v2.0.1 图表目录策略一致）
_CACHE_DIR = Path(os.environ.get(
    "STOCK_SCREENER_CACHE_DIR",
    str(Path(tempfile.gettempdir()) / "stock-valuation-screener" / "cache")))
# TTL（秒）：环境变量可覆盖；≤0 禁用缓存
_CACHE_TTL = float(os.environ.get("STOCK_SCREENER_CACHE_TTL", "600"))


def cache_get(key: str, ttl: float | None = None):
    """读磁盘缓存（未命中/过期返回 None，v2.4）。"""
    use_ttl = _CACHE_TTL if ttl is None else ttl
    if use_ttl <= 0:
        return None
    p = _CACHE_DIR / f"{key}.json"
    try:
        if not p.exists():
            return None
        age = time.time() - p.stat().st_mtime
        if age > use_ttl:
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cache_set(key: str, data) -> None:
    """写磁盘缓存（失败静默，不影响主流程，v2.4）。"""
    if _CACHE_TTL <= 0:
        return
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (_CACHE_DIR / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# v2.6：sample JSON 记忆化缓存（mtime 校验，避免同进程重复读盘/解析）
# ---------------------------------------------------------------------------

_SAMPLE_CACHE: dict[str, tuple[int, Any]] = {}


def _load_json_cached(path: Path):
    """读 JSON 并做进程内记忆化（v2.6 性能优化）。

    以 (mtime_ns) 为版本标记：文件未变时直接返回深拷贝，
    省去重复磁盘 I/O + json 解析（测试/多轮扫描下显著提速）。
    深拷贝返回保证调用方修改（如 DCF 补全回写）不污染缓存。
    文件不存在返回 None。
    """
    try:
        st = path.stat()
    except OSError:
        return None
    hit = _SAMPLE_CACHE.get(str(path))
    if hit is not None and hit[0] == st.st_mtime_ns:
        return copy.deepcopy(hit[1])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    _SAMPLE_CACHE[str(path)] = (st.st_mtime_ns, data)
    return copy.deepcopy(data)


# ---------------------------------------------------------------------------
# v2.6：全市场快照价格进程内缓存（修复性能缺陷）
# ---------------------------------------------------------------------------

_SPOT_CACHE: dict[str, Any] = {"ts": 0.0, "prices": None}


def get_spot_price_map(max_age: float = 600.0, fetcher=None) -> dict[str, float]:
    """获取 {代码: 最新价} 映射（进程内缓存，v2.6）。

    修复性能缺陷：旧版 fetch_financial_akshare 为算股息率，
    每股都重新调用一次 ak.stock_zh_a_spot_em()（全市场约 5000 行），
    N 只股 = N 次全市场请求。现统一缓存，默认 600s 内复用。
    fetcher 可注入（测试用，返回 dict 的 DataFrame 状物）。
    失败时返回空字典（股息率退化为派息率记录，不阻断流程）。
    """
    now = time.time()
    if _SPOT_CACHE["prices"] is not None and (now - _SPOT_CACHE["ts"]) <= max_age:
        return _SPOT_CACHE["prices"]
    prices: dict[str, float] = {}
    try:
        if fetcher is not None:
            df = fetcher()
        else:
            import akshare as ak
            df = _with_retry(ak.stock_zh_a_spot_em)
        if df is not None:
            for _, row in df.iterrows():
                code = str(row.get("代码", "") or "")
                price = _safe_float(row.get("最新价"))
                if code and price > 0:
                    prices[code] = price
    except (ImportError, RuntimeError):
        return {}
    except Exception:
        return {}
    if prices:
        _SPOT_CACHE["prices"] = prices
        _SPOT_CACHE["ts"] = now
    return prices


def clear_perf_caches() -> None:
    """清空进程内性能缓存（测试用，v2.6）。"""
    _SAMPLE_CACHE.clear()
    _SPOT_CACHE["ts"] = 0.0
    _SPOT_CACHE["prices"] = None


def _load_sample_universe():
    """加载 sample/universe.json（mock 全市场快照；v2.6 记忆化缓存）。

    v2.2 修复 BUG-033：sample 数据 total_mcap/circ_mcap 单位为「亿元」
    （如 600519 total_mcap=18200.0 表示 18200 亿元），
    而 akshare 真实模式 fetch_universe_akshare 已 ×1e8 转成「元」。
    这里统一转成「元」，保证 mock 与真实模式口径一致，
    避免 detect_value_traps / risk_analyzer 的市值阈值判断在 demo 下误判壳股。
    """
    data = _load_json_cached(SAMPLE_DIR / "universe.json")
    if not data:
        return []
    out = []
    for item in data:
        s = dict(item)
        # 亿元 → 元（阈值判断：若绝对值 < 1e7 视为亿元，×1e8 转元）
        for key in ("total_mcap", "circ_mcap"):
            v = s.get(key)
            if isinstance(v, (int, float)) and 0 < abs(v) < 1e9:
                s[key] = v * 1e8
        out.append(s)
    return out


def _load_sample_financial(code: str):
    """加载 sample/financials/<code>.json（mock 单股财务数据；v2.6 记忆化）。"""
    return _load_json_cached(SAMPLE_DIR / f"financials_{code}.json") or {}


def _load_sample_history(code: str):
    """加载 sample/history/<code>.json（mock 历史 PE/PB 序列）。

    v2.2 修复 BUG-033b：sample 的 mcap_series 单位为「亿元」，
    与 akshare 的 fetch_history_akshare（×1e8 转元）不一致。
    统一转成「元」，保证历史市值百分位在 mock/真实模式口径一致。
    """
    data = _load_json_cached(SAMPLE_DIR / f"history_{code}.json")
    if not data:
        return []
    if isinstance(data, dict) and isinstance(data.get("mcap_series"), list):
        data = dict(data)
        data["mcap_series"] = [
            v * 1e8 if isinstance(v, (int, float)) and 0 < abs(v) < 1e9 else v
            for v in data["mcap_series"]
        ]
        for key in ("current_mcap",):
            v = data.get(key)
            if isinstance(v, (int, float)) and 0 < abs(v) < 1e9:
                data[key] = v * 1e8
    elif isinstance(data, list):
        out = []
        for p in data:
            item = dict(p)
            v = item.get("mcap")
            if isinstance(v, (int, float)) and 0 < abs(v) < 1e9:
                item["mcap"] = v * 1e8
            out.append(item)
        data = out
    return data


def _load_sample_notices(code: str):
    """加载 sample/notices/<code>.json（mock 公告列表；v2.6 记忆化）。"""
    return _load_json_cached(SAMPLE_DIR / f"notices_{code}.json") or []


def _load_sample_sector_fund_flow(period: str = "today"):
    """加载 mock 行业资金流向（v2.1；v2.4 支持多周期）。

    文件约定：today → sample/sector_fund_flow.json；
    3d/5d → sample/sector_fund_flow_3d.json / sector_fund_flow_5d.json
    （不存在时返回空列表，持续性分析自动降级为单日判断）。
    """
    fname = "sector_fund_flow.json" if period == "today" \
        else f"sector_fund_flow_{period}.json"
    return _load_json_cached(SAMPLE_DIR / fname) or []


def _load_sample_sector_heat():
    """加载 sample/sector_heat.json（mock 行业热度，v2.1；v2.6 记忆化）。"""
    return _load_json_cached(SAMPLE_DIR / "sector_heat.json") or []


def _load_sample_stock_fund_flow(code: str):
    """加载 sample/stock_fund_flow/<code>.json（mock 个股资金流向；v2.6 记忆化）。"""
    return _load_json_cached(SAMPLE_DIR / f"stock_fund_flow_{code}.json") or []


# ---------------------------------------------------------------------------
# 字段提取辅助函数（v1.3 起：候选键策略，兼容 akshare 多版本字段差异）
# ---------------------------------------------------------------------------


def _safe_float(val, default: float = 0.0) -> float:
    """安全转 float：None/NaN/空字符串/非数值都回退到 default。

    修复 BUG-024：akshare 接口偶发返回 NaN 或 pd.NA，
    直接 float() 会抛 ValueError，影响后续策略判断。
    """
    if val is None:
        return default
    if isinstance(val, (int, float)):
        if val != val:  # NaN 检测
            return default
        return float(val)
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "-", "--", "null"):
        return default
    try:
        return float(s)
    except (ValueError, TypeError):
        return default


def _pick(row: dict, *keys: str, default=None):
    """从 dict 中按候选键顺序取值，找到第一个非 None 的值。

    修复 BUG-018~022：akshare 不同版本的字段名差异。
    例如 pe_ttm 可能叫 '市盈率-动态'/'市盈率动态'/'pe_ttm'/'pe' 之一。
    """
    for k in keys:
        if k in row.index if hasattr(row, "index") else k in row:
            v = row.get(k) if hasattr(row, "get") else row[k]
            if v is not None and (not isinstance(v, float) or v == v):  # not NaN
                return v
    return default


def _parse_date_flex(date_val) -> datetime | None:
    """灵活解析日期：支持 datetime/Timestamp/str/date。

    修复 BUG-019/022：akshare 的 trade_date/公告日期可能是
    pandas.Timestamp、字符串、datetime 对象，类型不固定。
    """
    if date_val is None:
        return None
    if hasattr(date_val, "to_pydatetime"):
        return date_val.to_pydatetime()
    if isinstance(date_val, datetime):
        return date_val
    if isinstance(date_val, str):
        s = date_val.strip()
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(s[: len(fmt) + 5], fmt)
            except (ValueError, TypeError):
                continue
        return None
    return None


def _is_suspended_by_price(price: float, high: Any, low: Any) -> bool:
    """根据价格字段判断是否停牌（修复 BUG-020）。

    停牌股的特征：
    - 最新价为 0 / None / NaN
    - 最高价或最低价为 "-"（akshare 用 "-" 占位）
    """
    if price is None or (isinstance(price, float) and price != price):
        return True
    if price <= 0:
        return True
    if str(high).strip() in ("-", "--", "None", "nan", ""):
        return True
    if str(low).strip() in ("-", "--", "None", "nan", ""):
        return True
    return False


# ---------------------------------------------------------------------------
# 真实数据接口（akshare）
# ---------------------------------------------------------------------------


# BUG-024 修复：akshare 行业成分股结果缓存，避免重复调用
_INDUSTRY_CACHE: dict[str, dict[str, str]] = {}


def fetch_universe_akshare() -> list[dict]:
    """拉取全 A 股实时行情（含 PE/PB/市值/涨跌幅等）。

    返回字段：code/name/price/pct_change/pe_ttm/pb/ps/total_mcap/circ_mcap/
              industry/board/suspend/st/snapshot_time；
              v2.4 新增 turnover_rate/volume_ratio/pct_change_60d/pct_change_ytd
              （供活跃度信号与追高/超跌判断）。

    v1.3 修复：
    - BUG-018：字段名采用候选键策略（pe_ttm/pb/total_mcap 等）
    - BUG-020：停牌判断改用「最新价缺失 或 最高价为 '-'」
    v2.4：spot 请求带重试（_with_retry）。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装，请运行 pip install akshare")
    df = _with_retry(ak.stock_zh_a_spot_em)
    out = []
    for _, row in df.iterrows():
        code = str(row.get("代码", "") or "")
        if not code:
            continue
        name = str(row.get("名称", "") or "")
        # 修复 BUG-020：停牌判断
        # akshare 停牌股：最新价为 None 或 最高价/最低价为 "-"
        price = _safe_float(row.get("最新价"))
        high = row.get("最高")
        low = row.get("最低")
        is_suspended = price <= 0 or str(high) == "-" or str(low) == "-"
        out.append({
            "code": code,
            "name": name,
            "price": price,
            "pct_change": _safe_float(row.get("涨跌幅")),
            # 修复 BUG-018：pe_ttm/pb 等字段名兼容「市盈率-动态」「市盈率动态」「pe_ttm」
            "pe_ttm": _safe_float(_pick(row, "市盈率-动态", "市盈率动态", "pe_ttm", "PE-TTM")),
            "pb": _safe_float(_pick(row, "市净率", "pb", "PB")),
            "ps": _safe_float(_pick(row, "市销率", "ps", "PS")),
            "total_mcap": _safe_float(_pick(row, "总市值", "total_mv")) * 1e8,  # 亿 → 元
            "circ_mcap": _safe_float(_pick(row, "流通市值", "circ_mv")) * 1e8,
            # v2.4 新增：活跃度与中期动量字段（供 quant 活跃度信号/追高判断）
            "turnover_rate": _safe_float(_pick(row, "换手率", "turnover_rate")),
            "volume_ratio": _safe_float(_pick(row, "量比", "volume_ratio")),
            "pct_change_60d": _safe_float(_pick(row, "60日涨跌幅", "pct_change_60d")),
            "pct_change_ytd": _safe_float(_pick(row, "年初至今涨跌幅", "pct_change_ytd")),
            "industry": "",  # akshare 行情不含行业，需另查
            "board": str(row.get("市场类型", "") or ""),
            "suspend": is_suspended,
            "st": ("ST" in name or "*ST" in name),
            "snapshot_time": datetime.now().isoformat(timespec="seconds"),
        })
    return out


def fetch_industries_akshare(universe: list[dict]) -> list[dict]:
    """批量补齐 universe 中每只股票的所属行业（akshare 行业列表接口）。

    v1.3 修复 BUG-021：行业成分股结果缓存到模块级 _INDUSTRY_CACHE，
    同一进程内多次调用复用结果，避免 80+ 次重复 HTTP 请求。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    # 修复 BUG-021：缓存 + 一次性聚合所有行业成分股
    cache_key = "_all"
    if cache_key not in _INDUSTRY_CACHE:
        _INDUSTRY_CACHE[cache_key] = {}
        try:
            ind_df = ak.stock_board_industry_name_em()
        except Exception:
            ind_df = None
        if ind_df is None or ind_df.empty:
            return universe  # 失败时 passthrough
        for _, row in ind_df.iterrows():
            ind_name = str(row.get("板块名称", "") or "")
            if not ind_name:
                continue
            try:
                cons = ak.stock_board_industry_cons_em(symbol=ind_name)
                if cons is None or cons.empty:
                    continue
                for _, c in cons.iterrows():
                    code = str(c.get("代码", "") or "")
                    if code and code not in _INDUSTRY_CACHE[cache_key]:
                        _INDUSTRY_CACHE[cache_key][code] = ind_name
            except Exception:
                continue
    code_to_ind = _INDUSTRY_CACHE[cache_key]
    enriched = []
    for stock in universe:
        s = dict(stock)
        s["industry"] = code_to_ind.get(stock["code"], "")
        enriched.append(s)
    return enriched


def fetch_financial_akshare(code: str) -> dict:
    """拉取单只股票的财务摘要（ROE/净利/收入/分红率/资产负债率等）。

    v1.3 修复：
    - BUG-018：所有字段采用候选键策略
    - BUG-018b：div_yield 不能从「派息率」字段取（那是分红/利润）
      改为根据「每股派息 / 股价」现算

    v2.1 增强（支柱 B）：补全估值偏离分析 & 价值陷阱识别所需字段，
    使 undervalued_screener 的价值陷阱检测与多阶段 DCF 在真实模式下生效。
    新增字段：gross_margin / net_profit / revenue / op_cash_flow /
    debt_ratio / roe_prev / free_cash_flow / ar_to_revenue / ev_ebitda。
    全部沿用候选键 + _safe_float 容错，单字段失败不影响其他。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    out = {}
    # 1. 业绩快报 / 财务摘要
    try:
        df = ak.stock_financial_abstract(symbol=code)
        if df is not None and not df.empty:
            latest = df.iloc[-1]
            out["roe"] = _safe_float(_pick(latest, "净资产收益率", "ROE", "roe"))
            out["net_margin"] = _safe_float(_pick(latest, "销售净利率", "净利率", "net_margin"))
            out["revenue_yoy"] = _safe_float(_pick(latest, "营业收入同比", "营收同比", "revenue_yoy"))
            out["profit_yoy"] = _safe_float(_pick(latest, "净利润同比", "净利同比", "profit_yoy"))
            # v2.1 支柱 B：补全价值陷阱 & DCF 所需字段
            out["gross_margin"] = _safe_float(_pick(latest, "销售毛利率", "毛利率", "gross_margin"))
            out["net_profit"] = _safe_float(_pick(latest, "净利润", "归属净利润", "归母净利润", "net_profit"))
            out["revenue"] = _safe_float(_pick(latest, "营业收入", "营业总收入", "revenue"))
            out["op_cash_flow"] = _safe_float(_pick(
                latest, "经营现金流量净额", "经营活动产生的现金流量净额",
                "经营活动现金流净额", "op_cash_flow"))
            out["debt_ratio"] = _safe_float(_pick(latest, "资产负债率", "debt_ratio"))
            # v2.1：上一期 ROE（用于「ROE 持续下降」陷阱判定）
            if len(df) >= 2:
                prev = df.iloc[-2]
                out["roe_prev"] = _safe_float(_pick(prev, "净资产收益率", "ROE", "roe"))
            # 应收账款/收入比（百分比，无直接字段时估算）
            ar = _safe_float(_pick(latest, "应收账款", "应收票据及应收账款", "accounts_receivable"))
            if ar > 0 and out.get("revenue", 0) > 0:
                out["ar_to_revenue"] = round(ar / out["revenue"] * 100, 2)
            # 自由现金流 = 经营现金流 - 资本性支出（简化估算，供多阶段 DCF）
            capex = _safe_float(_pick(
                latest, "资本性支出",
                "购建固定资产无形资产和其他长期资产支付的现金", "capex"))
            if out.get("op_cash_flow", 0) != 0 or capex != 0:
                out["free_cash_flow"] = out.get("op_cash_flow", 0) - capex
    except Exception:
        pass
    # 1b. 财务分析指标接口（补 ev_ebitda 等更丰富的比率，缺失则跳过）
    try:
        df = ak.stock_financial_analysis_indicator(symbol=code)
        if df is not None and not df.empty:
            latest = df.iloc[-1]
            # EV/EBITDA 优先取直接字段（akshare 可能叫「企业倍数」/「市现率」）
            ev_ebitda = _safe_float(_pick(
                latest, "企业倍数", "EV/EBITDA", "ev_ebitda", "市现率"))
            if ev_ebitda > 0:
                out["ev_ebitda"] = ev_ebitda
            # 补全前面没取到的毛利率 / 资产负债率
            if out.get("gross_margin", 0) == 0:
                gm = _safe_float(_pick(latest, "销售毛利率", "毛利率", "gross_margin"))
                if gm > 0:
                    out["gross_margin"] = gm
            if out.get("debt_ratio", 0) == 0:
                dr = _safe_float(_pick(latest, "资产负债率", "debt_ratio"))
                if dr > 0:
                    out["debt_ratio"] = dr
    except Exception:
        pass
    # 2. 分红信息
    try:
        df = ak.stock_dividend_history_em(symbol=code)
        if df is not None and not df.empty:
            latest = df.iloc[0]
            # 修复 BUG-018b：派息率 ≠ 股息率
            # 派息率 = 每股派息 / 每股收益，是分红占利润的比例
            # 股息率 = 每股派息 / 股价，是分红占股价的比例（投资回报率）
            payout_ratio = _safe_float(_pick(latest, "派息率", "dividend_ratio"))
            # 尝试取每股派息
            div_per_share = _safe_float(_pick(latest, "每股派息", "现金分红-每股派息", "dps"))
            if div_per_share > 0:
                # v2.6 性能修复：旧版在此处每股重复拉一次全市场 spot（ak.stock_zh_a_spot_em）
                # 只为取一个价格；改为进程内缓存的价格映射（600s 内全市场只拉 1 次）
                price = get_spot_price_map().get(code, 0.0)
                if price > 0:
                    out["div_yield"] = round(div_per_share / price * 100, 2)
            if "div_yield" not in out and payout_ratio > 0:
                # 退路：用派息率 + 估算（仅在无法获取股价时使用）
                # 由于派息率与股息率数量级不同，不能直接等同
                out["div_payout_ratio"] = payout_ratio
    except Exception:
        pass
    return out


def fetch_history_akshare(code: str, years: int = 5) -> list[dict]:
    """拉取近 N 年 PE/PB 季度序列（用于历史分位计算）。

    v1.3 修复：
    - BUG-019：trade_date 字符串解析支持（兼容 "2025-08-09" 字符串）
    - BUG-024：NaN/None 过滤
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    try:
        df = ak.stock_a_indicator_lg(symbol=code)
        if df is None or df.empty:
            return []
        cutoff = datetime.now() - timedelta(days=years * 365)
        out = []
        for _, row in df.iterrows():
            try:
                # 修复 BUG-019：trade_date 可能是字符串
                dt = _parse_date_flex(row.get("trade_date"))
                if dt is None:
                    continue
                if dt < cutoff:
                    continue
                pe = _safe_float(_pick(row, "pe", "pe_ttm", "PE", "市盈率"))
                pb = _safe_float(_pick(row, "pb", "PB", "市净率"))
                mcap = _safe_float(_pick(row, "total_mv", "总市值"))
                if mcap > 0:
                    mcap = mcap * 1e8  # 亿 → 元
                out.append({
                    "date": dt.strftime("%Y-%m-%d"),
                    "pe": pe,
                    "pb": pb,
                    "mcap": mcap,
                })
            except Exception:
                continue
        return out
    except Exception:
        return []


def fetch_notices_akshare(code: str, days: int = 30) -> list[dict]:
    """拉取近 N 日公告列表（含负面舆情过滤）。

    v1.3 修复：
    - BUG-022：公告日期兼容 Timestamp/str/datetime
    - BUG-024：标题/类型 NaN 过滤
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    try:
        df = ak.stock_notice_report(symbol=code)
        if df is None or df.empty:
            return []
        cutoff = datetime.now() - timedelta(days=days)
        out = []
        for _, row in df.iterrows():
            try:
                # 修复 BUG-022：日期兼容多种类型
                nd = _parse_date_flex(row.get("公告日期"))
                if nd is None:
                    continue
                if nd < cutoff:
                    continue
                title = str(row.get("公告标题", "") or "").strip()
                if not title or title.lower() in ("nan", "none"):
                    continue
                out.append({
                    "date": nd.strftime("%Y-%m-%d"),
                    "title": title,
                    "type": str(row.get("公告类型", "") or "").strip(),
                })
            except Exception:
                continue
        return out
    except Exception:
        return []


def fetch_etf_universe_akshare() -> list[dict]:
    """拉取全市场 ETF 实时行情（v1.5 新增，供策略 ⑤ ETF 折溢价使用）。

    数据源：akshare.fund_etf_spot_em()，返回约 1572 只 ETF。
    关键字段映射为 screen_etf 需要的 {code/name/price/iopv/discount_rate/volume/type}。

    v1.5 修复 BUG-025 风格：所有字段经 _safe_float / _pick 候选键兜底，
    兼容 akshare 多版本字段名差异（如『基金折价率』/『折价率』）。
    v2.6：磁盘缓存（TTL），同日多次扫描/语音交互重复查询不再重复拉取。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    cached = cache_get("etf_universe")
    if cached is not None:
        return cached
    df = _with_retry(ak.fund_etf_spot_em)
    if df is None or df.empty:
        return []
    out = []
    for _, row in df.iterrows():
        try:
            code = str(_pick(row, "代码", "code") or "")
            if not code:
                continue
            name = str(_pick(row, "名称", "name") or "")
            price = _safe_float(_pick(row, "最新价", "最新净值", "price"))
            # IOPV 实时估值：akshare 字段名可能是『IOPV实时估值』/『iopv』
            iopv = _safe_float(_pick(row, "IOPV实时估值", "IOPV估值", "iopv"))
            # 折价率：akshare 字段名『基金折价率』/『折价率』，单位 %
            discount = _safe_float(_pick(row, "基金折价率", "折价率", "discount_rate"))
            volume = _safe_float(_pick(row, "成交量", "手数", "volume"))
            etf_type = str(_pick(row, "类型", "type") or "")
            out.append({
                "code": code,
                "name": name,
                "price": price,
                "iopv": iopv,
                "discount_rate": discount,
                "volume": volume,
                "type": etf_type,
            })
        except Exception:
            continue
    if out:
        cache_set("etf_universe", out)
    return out


# v2.4：资金流周期映射（akshare indicator 参数）
FLOW_PERIOD_MAP = {"today": "今日", "3d": "3日", "5d": "5日", "10d": "10日"}


def fetch_sector_fund_flow_akshare(period: str = "today") -> list[dict]:
    """拉取全市场行业资金流向（v2.1 新增，v2.4 支持多周期）。

    数据源：akshare.stock_sector_fund_flow_rank(indicator=今日/3日/5日,
    sector_type="行业资金流")。v2.4 多周期供热门板块资金流持续性分析。
    返回字段：sector / main_net_inflow(元) / main_net_pct(%) /
              super_net_inflow / big_net_inflow / medium_net_inflow / small_net_inflow。

    v2.1：所有字段经 _safe_float / _pick 候选键兜底，兼容 akshare 多版本字段名差异。
    v2.4：重试 + 磁盘缓存（TTL）；字段名前缀随周期变化（今日/3日/5日主力净流入-…）。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    indicator = FLOW_PERIOD_MAP.get(period, "今日")
    cache_key = f"sector_fund_flow_{period}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    df = _with_retry(ak.stock_sector_fund_flow_rank,
                     indicator=indicator, sector_type="行业资金流")
    if df is None or df.empty:
        return []
    out = []
    for _, row in df.iterrows():
        try:
            sector = str(_pick(row, "行业", "板块名称", "名称") or "").strip()
            if not sector:
                continue
            # 不同周期列名前缀不同（今日主力净流入-净额 / 3日主力净流入-净额）
            out.append({
                "sector": sector,
                "period": period,
                "main_net_inflow": _safe_float(_pick(
                    row, f"{indicator}主力净流入-净额", "主力净流入-净额",
                    "主力净流入净额", "main_net_inflow")),
                "main_net_pct": _safe_float(_pick(
                    row, f"{indicator}主力净流入-净占比", "主力净流入-净占比",
                    "主力净流入净占比", "main_net_pct")),
                "super_net_inflow": _safe_float(_pick(
                    row, f"{indicator}超大单净流入-净额", "超大单净流入-净额", "super_net_inflow")),
                "big_net_inflow": _safe_float(_pick(
                    row, f"{indicator}大单净流入-净额", "大单净流入-净额", "big_net_inflow")),
                "medium_net_inflow": _safe_float(_pick(
                    row, f"{indicator}中单净流入-净额", "中单净流入-净额", "medium_net_inflow")),
                "small_net_inflow": _safe_float(_pick(
                    row, f"{indicator}小单净流入-净额", "小单净流入-净额", "small_net_inflow")),
            })
        except Exception:
            continue
    if out:
        cache_set(cache_key, out)
    return out


def fetch_sector_heat_akshare() -> list[dict]:
    """拉取全市场行业板块热度数据（v2.1 新增，供热门板块分析使用）。

    数据源：akshare.stock_board_industry_name_em() —— 与行业成分股复用同一接口，
    但此前只取板块名映射成分股，本次保留 涨跌幅/换手率/上涨家数/下跌家数/领涨股票
    等热度字段。

    返回字段：sector / pct_change / turnover_rate / up_count / down_count /
              leader_stock / total_mcap / volume。
    复用模块级缓存避免重复请求（与 fetch_industries_akshare 的 _INDUSTRY_CACHE 共用）。
    v2.4：进程内缓存未命中时先查磁盘缓存（TTL），减少同日重复拉取。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    cache_key = "_heat"
    if cache_key not in _INDUSTRY_CACHE:
        _INDUSTRY_CACHE[cache_key] = []
        # v2.4：磁盘缓存优先
        disk = cache_get("sector_heat")
        if disk:
            _INDUSTRY_CACHE[cache_key] = disk
            return list(_INDUSTRY_CACHE[cache_key])
        try:
            ind_df = _with_retry(ak.stock_board_industry_name_em)
        except Exception:
            ind_df = None
        if ind_df is not None and not ind_df.empty:
            for _, row in ind_df.iterrows():
                try:
                    sector = str(_pick(row, "板块名称", "行业") or "").strip()
                    if not sector:
                        continue
                    _INDUSTRY_CACHE[cache_key].append({
                        "sector": sector,
                        "pct_change": _safe_float(_pick(row, "涨跌幅", "pct_change")),
                        "turnover_rate": _safe_float(_pick(row, "换手率", "turnover_rate")),
                        "up_count": _safe_float(_pick(row, "上涨家数", "up_count")),
                        "down_count": _safe_float(_pick(row, "下跌家数", "down_count")),
                        "leader_stock": str(_pick(row, "领涨股票", "leader_stock") or "").strip(),
                        "total_mcap": _safe_float(_pick(row, "总市值", "total_mcap")) * 1e8,
                        "volume": _safe_float(_pick(row, "成交量", "volume")),
                    })
                except Exception:
                    continue
            # v2.4：写入磁盘缓存
            if _INDUSTRY_CACHE[cache_key]:
                cache_set("sector_heat", _INDUSTRY_CACHE[cache_key])
    return list(_INDUSTRY_CACHE[cache_key])


def fetch_stock_fund_flow_akshare(code: str, days: int = 5) -> list[dict]:
    """拉取单只股票近期资金流向（v2.1 新增，供量化分析使用）。

    数据源：akshare.stock_individual_fund_flow(stock=code)，
    返回近 100 个交易日的主力/超大单/大单/中单/小单净流入序列，
    days 控制只返回最近 N 条（默认 5，取最新在前？akshare 返回最新在前，直接截取前 N 条）。

    返回字段：date / main_net_inflow / main_net_pct / super / big / medium / small。
    失败时返回 []（不阻断主流程）。
    v2.6：磁盘缓存（TTL），同日重复扫描/语音查询不再重复拉取。
    """
    try:
        import akshare as ak
    except ImportError:
        raise RuntimeError("akshare 未安装")
    cached = cache_get(f"stock_fund_flow_{code}")
    if cached is not None:
        out = cached
        if days > 0 and len(out) > days:
            out = out[:days]
        return out
    try:
        df = ak.stock_individual_fund_flow(stock=code)
        if df is None or df.empty:
            return []
        out = []
        for _, row in df.iterrows():
            try:
                d = _parse_date_flex(_pick(row, "日期", "date"))
                if d is None:
                    continue
                out.append({
                    "date": d.strftime("%Y-%m-%d"),
                    "main_net_inflow": _safe_float(_pick(
                        row, "主力净流入-净额", "主力净流入净额", "main_net_inflow")),
                    "main_net_pct": _safe_float(_pick(
                        row, "主力净流入-净占比", "主力净流入净占比", "main_net_pct")),
                    "super_net_inflow": _safe_float(_pick(
                        row, "超大单净流入-净额", "super_net_inflow")),
                    "big_net_inflow": _safe_float(_pick(
                        row, "大单净流入-净额", "big_net_inflow")),
                    "medium_net_inflow": _safe_float(_pick(
                        row, "中单净流入-净额", "medium_net_inflow")),
                    "small_net_inflow": _safe_float(_pick(
                        row, "小单净流入-净额", "small_net_inflow")),
                })
            except Exception:
                continue
        if days > 0 and len(out) > days:
            out = out[:days]
        if out:
            cache_set(f"stock_fund_flow_{code}", out)
        return out
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 统一入口（mock 与真实模式接口一致）
# ---------------------------------------------------------------------------


def fetch_universe(backend: str = "akshare") -> list[dict]:
    """获取全市场快照。"""
    if backend == "mock":
        return _load_sample_universe()
    return fetch_universe_akshare()


def enrich_industries(universe: list[dict], backend: str = "akshare") -> list[dict]:
    """补齐行业字段。"""
    if backend == "mock":
        # sample 数据已含 industry 字段
        return universe
    return fetch_industries_akshare(universe)


def fetch_financial(code: str, backend: str = "akshare") -> dict:
    """获取单只股票财务摘要。"""
    if backend == "mock":
        return _load_sample_financial(code)
    return fetch_financial_akshare(code)


def fetch_history(code: str, years: int = 5, backend: str = "akshare") -> list[dict]:
    """获取历史 PE/PB 序列。"""
    if backend == "mock":
        return _load_sample_history(code)
    return fetch_history_akshare(code, years)


def fetch_notices(code: str, days: int = 30, backend: str = "akshare") -> list[dict]:
    """获取近期公告列表。"""
    if backend == "mock":
        return _load_sample_notices(code)
    return fetch_notices_akshare(code, days)


def fetch_etf_universe(backend: str = "akshare") -> list[dict]:
    """获取全市场 ETF 行情（v1.5 新增，供策略 ⑤ 使用）。

    mock 模式：读取 sample/etf.json（若存在），否则返回空列表（无 sample ETF 时跳过 ETF 扫描）。
    """
    if backend == "mock":
        p = SAMPLE_DIR / "etf.json"
        if not p.exists():
            return []
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return []
    return fetch_etf_universe_akshare()


def fetch_sector_fund_flow(backend: str = "akshare", period: str = "today") -> list[dict]:
    """获取全市场行业资金流向（v2.1 新增；v2.4 支持多周期）。

    Args:
        backend: akshare / mock
        period: today / 3d / 5d / 10d（v2.4，供资金流持续性分析）
    """
    if backend == "mock":
        return _load_sample_sector_fund_flow(period)
    return fetch_sector_fund_flow_akshare(period)


def fetch_sector_heat(backend: str = "akshare") -> list[dict]:
    """获取全市场行业热度（v2.1 新增，热门板块分析用）。"""
    if backend == "mock":
        return _load_sample_sector_heat()
    return fetch_sector_heat_akshare()


def fetch_stock_fund_flow(code: str, days: int = 5, backend: str = "akshare") -> list[dict]:
    """获取单只股票近期资金流向（v2.1 新增，量化分析用）。

    mock 模式：读取 sample/stock_fund_flow/<code>.json（若存在），
    否则返回空列表（无样本时 quant 信号按中性处理）。
    """
    if backend == "mock":
        return _load_sample_stock_fund_flow(code)
    return fetch_stock_fund_flow_akshare(code, days)


if __name__ == "__main__":
    # 简单自测
    import argparse
    parser = argparse.ArgumentParser(description="数据层自测")
    parser.add_argument("--backend", default="mock", choices=["mock", "akshare"])
    parser.add_argument("--code", help="拉取单股财务/历史/公告")
    args = parser.parse_args()

    print(f"后端: {args.backend}")
    if args.code:
        print(f"财务: {fetch_financial(args.code, args.backend)}")
        print(f"历史: {len(fetch_history(args.code, 5, args.backend))} 条")
        print(f"公告: {len(fetch_notices(args.code, 30, args.backend))} 条")
    else:
        u = fetch_universe(args.backend)
        print(f"市场快照: {len(u)} 只股票")
        if u:
            print(f"  示例: {u[0]}")