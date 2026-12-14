#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日估值扫描主入口（daily_scan.py）。

工作流：
1. 加载 config.yaml + universe
2. 行业分组（相对估值策略需要）
3. 逐股票跑 6 类策略（v2.2 支持线程池并行）
4. 汇总去重 + 组合聚合 + 数据质量 + 生成报告（Excel/Word/PPT/HTML）

用法：
  python daily_scan.py --demo                           # 用 sample/ 内置数据
  python daily_scan.py --backend akshare               # 真实数据
  python daily_scan.py --strategies absolute,relative  # 仅跑部分策略
  python daily_scan.py --output reports/2026-08-09.xlsx
  python daily_scan.py --workers 4                      # v2.2 并行扫描（真实模式提速）
  python daily_scan.py --html-report                    # v2.2 额外生成 HTML Dashboard
  python daily_scan.py --save-json --save-csv           # v2.2 结构化输出
  python daily_scan.py --backtest                       # v2.2 对命中股做历史回测
  python daily_scan.py --benchmark                      # v2.6 输出各阶段耗时分解（性能基准）
  python daily_scan.py --voice                          # v2.6 语音交互模式（说/打字均可）
  python daily_scan.py --demo --kb --save-json          # v3.0 扫描入库 + 写知识库
  python daily_scan.py --kb-only outputs/scan_x.json    # v3.0 不重扫，直接回放 JSON 到知识库
  python scripts/kb_cli.py read --code 600519           # v3.0 从知识库读回股票卡
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

# v2.0.2: 禁止生成 .pyc 缓存文件（避免二进制文件被打包上传）
sys.dont_write_bytecode = True

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))


def _auto_clean_pyc() -> None:
    """v2.0.2: 自动清理 skill 内的 __pycache__ 和 .pyc（兜底防护）。

    解决：用户运行 `python -c "..."` 或 pytest 时绕过了 sys.dont_write_bytecode，
    导致 .pyc 在 skill 包内重新生成 → 上传被拒。
    """
    try:
        for cache_dir in SKILL_DIR.rglob("__pycache__"):
            if not cache_dir.is_dir():
                continue
            for pyc in cache_dir.glob("*.pyc"):
                pyc.unlink(missing_ok=True)
            try:
                cache_dir.rmdir()
            except OSError:
                pass  # 非空目录跳过
        # 兜底：散落的 .pyc
        for pyc in SKILL_DIR.rglob("*.pyc"):
            if "__pycache__" not in str(pyc):
                pyc.unlink(missing_ok=True)
    except Exception:
        pass  # 清理失败不影响主程序


_auto_clean_pyc()

import data_fetcher
import export_excel
from strategies_absolute_value import screen as screen_absolute
from strategies_relative_value import screen as screen_relative
from strategies_historical_low import screen as screen_historical
from strategies_event_drive import screen as screen_event
from strategies_etf_discount import screen as screen_etf
from strategies_dividend_yield import screen as screen_dividend
from strategies_hot_sector import full_hot_sector_analysis
from strategies_nav_discount import full_nav_discount_analysis
from utils_data_validator import validate_all
from utils_valuation_analyzer import compute_valuation_deviation
from utils_risk_analyzer import compute_risk_score
from utils_dcf_simplified import estimate_intrinsic_value
from utils_dcf_simplified import estimate_intrinsic_ddm
from utils_opportunity_confidence import aggregate_confidence
from utils_anomaly_monitor import full_anomaly_monitor, format_anomaly_summary_text
# v3.2 修复：此前缺少该 import，量化信号被 NameError 静默吞掉，
# 导致 smart_money_score / quant_map / 底部异动资金共振全部失效。
from utils_quant_analyzer import analyze_stock_quant
from strategies_backtest import backtest_all_strategies
from utils_portfolio_aggregator import aggregate_portfolio
from utils_data_quality import evaluate_all_data_quality


STRATEGY_FUNCS = {
    "absolute": (1, screen_absolute),
    "relative": (2, screen_relative),
    "historical": (3, screen_historical),
    "event": (4, screen_event),
    "etf": (5, screen_etf),
    "dividend": (6, screen_dividend),
}

STRATEGY_LABELS = {
    "absolute": "绝对估值低估",
    "relative": "相对估值低估",
    "historical": "历史分位低估",
    "event": "舆情事件机会",
    "etf": "ETF 折溢价机会",
    "dividend": "高股息红利机会",
}


def _load_config() -> dict:
    """加载 config.yaml，缺键回退到默认值（修复 BUG-013/014）。"""
    try:
        import yaml
    except ImportError:
        # pyyaml 未装时返回最简默认配置（避免 KeyError）
        return _DEFAULT_CONFIG
    cfg_path = SKILL_DIR / "config.yaml"
    try:
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return _DEFAULT_CONFIG
    # 缺键补默认值
    return _deep_merge(_DEFAULT_CONFIG, cfg or {})


_DEFAULT_CONFIG = {
    "data_source": {"backend": "mock", "retry": 3, "timeout": 10},
    "universe": {
        "exclude_st": True, "exclude_suspended": True,
        "exclude_new_ipo_days": 0, "min_total_mcap": 0.0,
        "include_industries": [], "exclude_industries": [],
    },
    "absolute_value": {
        "enabled": True, "margin_pct": 20.0, "peg_max": 0.8,
        "ddm_min_div_yield": 3.0, "min_roe": 0.0,
    },
    "relative_value": {
        "enabled": True, "pe_percentile_max": 20, "pb_percentile_max": 20,
        "min_roe": 0.0, "min_revenue_cagr": 0.0, "min_peers": 3,
    },
    "historical_low": {
        "enabled": True, "lookback_years": 5,
        "pe_percentile_max": 10, "pb_percentile_max": 10, "mcap_percentile_max": 10,
        "min_samples": 8,
    },
    "event_drive": {
        "enabled": True, "severity_allowed": ["low", "medium"],
        "require_positive_earnings": True, "drop_days": 30, "drop_pct_min": 10.0,
        "negative_keywords": ["高管减持", "股东减持"],
        "business_normal_keywords": ["主营稳健", "业绩预增"],
    },
    # v1.5 新增：ETF 折溢价（策略⑤）与高股息红利（策略⑥）默认配置
    "etf_discount": {
        "enabled": True,
        "discount_threshold": -1.0,    # 折价率 < -1% 触发折价机会
        "premium_threshold": 1.5,      # 溢价率 > 1.5% 触发溢价机会
        "min_volume": 100000,          # 最小成交量（手）
        "exclude_types": ["货币"],      # 排除货币型 ETF
    },
    "dividend_yield": {
        "enabled": True,
        "min_div_yield": 5.0,          # 最低股息率 %
        "min_roe": 8.0,                # 最低 ROE %
        "max_pb": 5.0,                 # 最高 PB
        "min_revenue_yoy": 0.0,        # 最低收入增速 %
        "min_payout_ratio": 10.0,      # 最低分红率 %
    },
    # v2.1 新增：热门板块分析（支柱 A）；v2.3 扩展估值便宜股分析；v2.4 扩展估值偏离筛选
    "hot_sector": {
        "enabled": True,
        "top_n": 10,                   # 热门板块 Top N
        "min_heat_score": 60,          # 热门板块热度分下限
        "leader_top_per_sector": 3,    # 每板块龙头股数量
        "bargain_top_per_sector": 5,   # v2.3：每板块估值便宜股数量
        "min_bargain_score": 55.0,     # v2.3：便宜分下限（0-100）
        "min_divergence_score": 60.0,  # v2.4：偏离度评分下限（0-100，低于此值不进入偏离股名单）
        "enable_flow_periods": True,   # v2.4：拉取 3日/5日 板块资金流做持续性分析
    },
    # v2.3 新增：净值便宜板块分析（板块 ETF 折价聚合）
    "nav_sector": {
        "enabled": True,
        "avg_discount_threshold": -0.5,   # 板块平均折价率 ≤ 此值视为净值便宜（%）
        "deep_discount_threshold": -1.0,  # 单只 ETF 深折价阈值（%）
        "min_etfs": 1,                    # 板块最少 ETF 数量
        "min_volume": 10000.0,            # 板块合计成交量下限（手）
        "top_n": 10,                      # 输出 Top N
    },
    # v2.1 新增：量化分析（支柱 C）
    "quant": {
        "enable_fund_flow": True,      # 个股资金流信号
        "enable_momentum": True,       # 动量信号
        "enable_margin": False,        # 融资融券信号（预留，默认关）
        "fund_flow_lookback_days": 5,  # 资金流回看天数
    },
    # v2.2 新增：回测引擎
    "backtest": {
        "enabled": False,              # 默认关闭（--backtest 开启）
        "horizons": [5, 20, 60],       # 前瞻收益窗口（交易日）
        "min_samples": 8,              # 最少历史样本数
    },
    # v2.5 新增：底部异动监控（量比/换手率异动 + 底部判定 + 资金监控）
    "anomaly": {
        "enabled": True,                 # 总开关
        "bottom_60d_drop": -20.0,        # 60 日跌幅 ≤ 此值（%）进入底部区判定
        "bottom_score_min": 40.0,        # 底部得分下限
        "volume_ratio_threshold": 2.0,   # 量比绝对阈值
        "volume_ratio_strong": 3.0,      # 量比强异动阈值
        "turnover_rate_threshold": 8.0,  # 换手率绝对阈值（%）
        "zscore_threshold": 2.0,         # 截面 robust z-score 阈值
        "min_anomaly_score": 40.0,       # 异动分输出下限
        "fund_consecutive_days": 3,      # 资金持续流入/流出判定天数
        "fund_single_day_pct": 0.5,      # 单日净流入占市值 ≥ 此值（%）= 大额
        "top_n": 20,                     # 输出 Top N
    },
    # v3.0 新增：知识库/数据库交互（SQLite 扫描历史 + ima/dify 等知识库写入读取）
    "knowledge_base": {
        "enabled": True,       # SQLite 扫描历史入库总开关（--no-db 临时关闭）
        "auto_sync": False,    # 扫描后自动写入已登记知识库目标（false 时 --kb 手动触发）
        "db_path": "",         # SQLite 路径（空 = ~/.stock-valuation-screener/db/scan_history.db）
        "tracking": {          # 命中跟踪闭环阈值
            "pass_threshold": 5.0,    # 区间收益 ≥ 此值（%）→ 验证达标
            "fail_threshold": -10.0,  # 区间收益 ≤ 此值（%）→ 验证失败
            "min_hold_days": 5,       # 距首次命中 ≥ N 个交易日才下结论
        },
    },
    "output": {"dir": "", "include_charts": False,
               "max_per_strategy": 50, "filename_prefix": "valuation_screen"},
    "logging": {"level": "INFO", "file": "logs/daily.log"},
}


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并字典，override 优先。返回深拷贝（修改结果不影响 base）。"""
    import copy
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _filter_universe(universe: list[dict], cfg: dict) -> list[dict]:
    """应用股票池过滤。"""
    universe_cfg = cfg["universe"]
    out = []
    for stock in universe:
        if universe_cfg.get("exclude_st") and stock.get("st"):
            continue
        if universe_cfg.get("exclude_suspended") and stock.get("suspend"):
            continue
        # 排除上市未满 N 天的次新股
        ipo_days = universe_cfg.get("exclude_new_ipo_days", 0)
        if ipo_days > 0:
            ipo_date = stock.get("ipo_date")
            if ipo_date:
                from datetime import datetime
                from datetime import timedelta
                try:
                    if isinstance(ipo_date, str):
                        ipo_date = datetime.fromisoformat(ipo_date)
                    if datetime.now() - ipo_date < timedelta(days=ipo_days):
                        continue
                except Exception:
                    pass
        mcap = stock.get("total_mcap", 0)
        # v2.2 修复 BUG-033：统一市值单位比较。
        # config.min_total_mcap 单位为「亿元」；akshare 真实模式 total_mcap 为「元」（×1e8）。
        # 若 mcap 绝对值 >= 1e9 视为「元」（>10亿），把阈值换算成元再比较。
        min_mcap = universe_cfg.get("min_total_mcap", 0)
        if min_mcap > 0 and abs(mcap) >= 1e9:
            min_mcap = min_mcap * 1e8
        if mcap < min_mcap:
            continue
        if universe_cfg.get("include_industries"):
            if stock.get("industry") not in universe_cfg["include_industries"]:
                continue
        if universe_cfg.get("exclude_industries"):
            if stock.get("industry") in universe_cfg["exclude_industries"]:
                continue
        out.append(stock)
    return out


def _group_by_industry(universe: list[dict]) -> dict[str, list[dict]]:
    """按行业分组。"""
    groups = defaultdict(list)
    for s in universe:
        groups[s.get("industry") or "未知"].append(s)
    return dict(groups)


# --strategies 的合法取值（内部名）
_STRATEGY_NAMES = (
    "absolute", "relative", "historical", "event", "dividend", "etf", "nav",
)

# 允许的别名 -> 内部名。别名让配置键名（historical_low / event_drive /
# dividend_yield / etf_discount / nav_sector / absolute_value / relative_value）
# 也能直接用于 --strategies，避免拼错后被静默丢弃。
_STRATEGY_ALIASES = {
    "absolute_value": "absolute",
    "relative_value": "relative",
    "historical_low": "historical",
    "event_drive": "event",
    "dividend_yield": "dividend",
    "etf_discount": "etf",
    "nav_sector": "nav",
}


def _normalize_strategy_names(raw_names: list[str]) -> set[str]:
    """归一化 --strategies 输入：解析别名、忽略大小写空白、告警未知名称。

    旧行为直接做集合交集，未知名称会被静默丢弃——用户以为跑了 6 个策略，
    实际只跑了 2 个，且没有任何提示。这里改为显式告警。
    """
    normalized: set[str] = set()
    unknown: list[str] = []
    for raw in raw_names:
        name = raw.strip().lower()
        if not name:
            continue
        if name in _STRATEGY_NAMES:
            normalized.add(name)
            continue
        alias = _STRATEGY_ALIASES.get(name)
        if alias:
            normalized.add(alias)
            continue
        unknown.append(raw.strip())

    if unknown:
        logging.getLogger("daily_scan").warning(
            "未知策略名被忽略: %s（合法值: %s）",
            ", ".join(unknown), ", ".join(_STRATEGY_NAMES),
        )
    return normalized


# ============================================================
# v2.2：单股扫描任务（支持线程池并行，逻辑与串行一致）
# ============================================================

def _scan_one_stock(
    stock: dict,
    cfg: dict,
    enabled_strategies: list[str],
    industry_groups: dict[str, list[dict]],
    backend: str,
) -> dict:
    """扫描单只股票：拉数据 + 估值分析 + 量化 + 策略命中。

    返回 dict（可安全并入主线程结果）：
    {
        "code": ..., "name": ...,
        "results": [...],       # 命中结果列表（含 deviation/risk 注入）
        "analysis": {...} | None,
        "fin": {...},           # 供数据质量聚合
        "history": ...,         # 供回测
        "error": str | None,
    }
    """
    code = stock["code"]
    log = logging.getLogger("daily_scan")
    try:
        fin = data_fetcher.fetch_financial(code, backend)
        history = data_fetcher.fetch_history(code, cfg["historical_low"]["lookback_years"], backend)
        notices = data_fetcher.fetch_notices(code, 30, backend)

        deviation = None
        risk = None

        # v1.3：DCF 补全（当 fin 中 intrinsic_margin_pct 为 None 时估算）
        # v1.5：PE 中位数法失败（margin==0）时，若该股有分红+正增长，再用两阶段 DDM 估算
        if isinstance(fin, dict) and fin.get("intrinsic_margin_pct") is None:
            try:
                iv_est = estimate_intrinsic_value(stock, fin, history)
                if iv_est.margin_pct != 0:
                    fin["intrinsic_margin_pct"] = iv_est.margin_pct
                    fin["dcf_intrinsic_value_estimated"] = iv_est.intrinsic_value
                    fin["dcf_estimate_method"] = iv_est.method
                else:
                    iv_ddm = estimate_intrinsic_ddm(stock, fin)
                    if iv_ddm.margin_pct != 0:
                        fin["intrinsic_margin_pct"] = iv_ddm.margin_pct
                        fin["dcf_intrinsic_value_estimated"] = iv_ddm.intrinsic_value
                        fin["dcf_estimate_method"] = iv_ddm.method
            except Exception:
                pass

        # v2.1：个股量化信号（资金流 + 动量 + 聪明钱综合分）
        quant_signal = None
        fund_flow = None
        if cfg["quant"]["enable_fund_flow"] or cfg["quant"]["enable_momentum"]:
            try:
                fund_flow = data_fetcher.fetch_stock_fund_flow(
                    code, cfg["quant"]["fund_flow_lookback_days"], backend)
                quant_signal = analyze_stock_quant(
                    code, fund_flow, history, stock=stock)
            except Exception as e:
                # v3.2：量化失败会影响资金确认与异动共振，改为 WARNING 便于发现
                log.warning("股票 %s 量化信号异常: %s", code, e)

        # v3.2：接入数据校验器（此前仅导入未调用，异常数据未进入质量评估）
        validation_warnings: list[str] = []
        try:
            report = validate_all(stock, fin, history)
            validation_warnings = report.warnings + report.abnormal_values
        except Exception as e:
            log.debug("股票 %s 数据校验异常: %s", code, e)

        analysis_item = None
        # v1.3：综合估值偏离度分析（v2.1 起传入 quant 做资金面交叉校验）
        try:
            peers_for_analysis = [p for p in industry_groups.get(stock["industry"], []) if p["code"] != code]
            deviation = compute_valuation_deviation(
                stock, fin, history, peers=peers_for_analysis, quant=quant_signal)
            risk = compute_risk_score(stock, fin, notices)
            analysis_item = {
                "code": code,
                "name": stock.get("name", ""),
                "industry": stock.get("industry", ""),
                "deviation": deviation.to_dict(),
                "risk": risk.to_dict(),
            }
            if quant_signal is not None:
                analysis_item["quant"] = quant_signal.to_dict()
        except Exception as e:
            log.debug("股票 %s 分析异常: %s", code, e)

        results = []
        for strat_key in enabled_strategies:
            _, func = STRATEGY_FUNCS[strat_key]
            try:
                if strat_key == "relative":
                    peers = [p for p in industry_groups.get(stock["industry"], []) if p["code"] != code]
                    res = func(stock, fin, history, notices, cfg["relative_value"], peers=peers)
                elif strat_key == "absolute":
                    res = func(stock, fin, history, notices, cfg["absolute_value"])
                elif strat_key == "historical":
                    res = func(stock, fin, history, notices, cfg["historical_low"])
                elif strat_key == "event":
                    res = func(stock, fin, history, notices, cfg["event_drive"])
                elif strat_key == "dividend":
                    res = func(stock, fin, history, notices, cfg["dividend_yield"])
                else:
                    res = []
            except Exception as e:
                log.warning("%s %s 策略 %s 异常: %s", code, stock.get("name"), strat_key, e)
                res = []
            if res:
                for r in res:
                    r["deviation"] = deviation.to_dict() if deviation is not None else None
                    r["risk"] = risk.to_dict() if risk is not None else None
                    # v3.2：异常数据随命中结果透传到报告与知识库股票卡
                    r["data_warnings"] = validation_warnings[:10]
                results.extend(res)
        if analysis_item is not None:
            analysis_item["data_warnings"] = validation_warnings[:10]

        return {
            "code": code,
            "name": stock.get("name", ""),
            "results": results,
            "analysis": analysis_item,
            "fin": fin,
            "history": history,
            "stock": stock,
            "fund_flow": fund_flow,  # v2.5：供底部异动监控的资金监控复用
            "validation_warnings": validation_warnings,  # v3.2
            "error": None,
        }
    except Exception as e:
        log.warning("股票 %s 扫描失败: %s", code, e)
        return {
            "code": code,
            "name": stock.get("name", ""),
            "results": [],
            "analysis": None,
            "fin": {},
            "history": None,
            "stock": stock,
            "fund_flow": None,
            "error": str(e),
        }


def _default_output_dir(cfg_dir: str = "") -> Path:
    """v3.0.1：报告默认输出目录移到用户目录。

    xlsx/docx/pptx 本质是 zip 二进制，放 skill 包内（outputs/）会被上传系统
    以「禁止上传二进制文件」拒收——与 v2.0.1 把图表 PNG 挪到 %TEMP% 同理。
    优先级：环境变量 STOCK_SCREENER_OUTPUT_DIR > config output.dir
    （绝对路径直用；相对路径兼容旧版、相对 skill 目录）>
    默认 ~/.stock-valuation-screener/outputs。
    """
    env = os.environ.get("STOCK_SCREENER_OUTPUT_DIR")
    if env:
        return Path(env)
    if cfg_dir:
        p = Path(cfg_dir)
        return p if p.is_absolute() else SKILL_DIR / p
    return Path.home() / ".stock-valuation-screener" / "outputs"


def run(args) -> dict:
    """执行主扫描流程，返回结果 dict。"""
    timings: dict[str, float] = {}  # v2.6：阶段耗时分解（--benchmark 输出）
    t_run = time.time()
    cfg = _load_config()
    backend = "mock" if args.demo else cfg["data_source"]["backend"]
    # v2.4：应用网络重试/超时配置（真实模式下提升数据拉取稳定性）
    try:
        data_fetcher.configure(cfg["data_source"])
    except Exception:
        pass
    log = logging.getLogger("daily_scan")

    # v2.2：并行 worker 数（默认 1 = 串行，保持 v2.1 行为）
    workers = getattr(args, "workers", None) or 1

    log.info("=" * 60)
    log.info("每日估值扫描启动  时间=%s  后端=%s%s", datetime.now().isoformat(timespec="seconds"),
             backend, f"  workers={workers}" if workers > 1 else "")
    log.info("=" * 60)

    # 1. 拉取全市场（修复 BUG-005/011：akshare 不可用时自动降级 mock）
    log.info("拉取全市场快照...")
    try:
        universe = data_fetcher.fetch_universe(backend)
        universe = data_fetcher.enrich_industries(universe, backend)
    except RuntimeError as e:
        if backend == "mock":
            log.error("mock 数据加载失败: %s", e)
            raise
        log.warning("akshare 不可用 (%s)，自动降级到 mock 模式", e)
        backend = "mock"
        universe = data_fetcher.fetch_universe(backend)
        universe = data_fetcher.enrich_industries(universe, backend)
    timings["fetch_universe"] = round(time.time() - t_run, 2)
    log.info("原始股票数: %d", len(universe))

    # v2.2：并行判定放在 universe 加载之后
    use_parallel = workers > 1 and len(universe) > 1

    # 2. 过滤
    universe = _filter_universe(universe, cfg)
    log.info("过滤后股票数: %d", len(universe))

    industry_groups = _group_by_industry(universe)
    log.info("覆盖行业数: %d", len(industry_groups))

    # 3. 选定策略
    enabled_strategies = []
    if cfg["absolute_value"]["enabled"]:
        enabled_strategies.append("absolute")
    if cfg["relative_value"]["enabled"]:
        enabled_strategies.append("relative")
    if cfg["historical_low"]["enabled"]:
        enabled_strategies.append("historical")
    if cfg["event_drive"]["enabled"]:
        enabled_strategies.append("event")
    if cfg["dividend_yield"]["enabled"]:
        enabled_strategies.append("dividend")
    # ETF 策略需要独立数据源，单独处理（见循环后）
    run_etf = cfg["etf_discount"]["enabled"]
    # v2.3：净值便宜板块分析（与 ETF 共用数据源）
    run_nav = cfg["nav_sector"]["enabled"]
    if args.strategies:
        requested = _normalize_strategy_names(args.strategies.split(","))
        enabled_strategies = [s for s in enabled_strategies if s in requested]
        run_etf = run_etf and ("etf" in requested)
        run_nav = run_nav and bool(requested & {"etf", "nav"})
    log.info("启用策略: %s%s%s", ", ".join(enabled_strategies),
             "（含 ETF 独立扫描）" if run_etf else "",
             "（含净值便宜板块）" if run_nav else "")

    # 4. 扫描（v2.2：支持线程池并行；akshare I/O 密集场景提速明显）
    all_results = []
    all_analyses = []
    fin_map: dict[str, dict] = {}
    history_map: dict[str, Any] = {}
    fund_flow_map: dict[str, list] = {}  # v2.5：供资金监控复用
    t0 = time.time()

    if use_parallel and len(universe) > 1:
        log.info("并行扫描（workers=%d）...", workers)
        stock_by_code = {s["code"]: s for s in universe}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_scan_one_stock, s, cfg, enabled_strategies, industry_groups, backend): s
                for s in universe
            }
            done = 0
            for fut in as_completed(futures):
                task = fut.result()
                done += 1
                code = task["code"]
                if task["results"]:
                    all_results.extend(task["results"])
                if task["analysis"]:
                    all_analyses.append(task["analysis"])
                if task["fin"]:
                    fin_map[code] = task["fin"]
                if task["history"]:
                    history_map[code] = task["history"]
                if task.get("fund_flow"):
                    fund_flow_map[code] = task["fund_flow"]
                if done % 100 == 0 or done == len(universe):
                    log.info("进度: %d/%d  累计命中: %d  耗时: %.1fs",
                             done, len(universe), len(all_results), time.time() - t0)
    else:
        # 串行（v2.1 原逻辑）
        for i, stock in enumerate(universe, 1):
            task = _scan_one_stock(stock, cfg, enabled_strategies, industry_groups, backend)
            if task["results"]:
                all_results.extend(task["results"])
            if task["analysis"]:
                all_analyses.append(task["analysis"])
            if task["fin"]:
                fin_map[task["code"]] = task["fin"]
            if task["history"]:
                history_map[task["code"]] = task["history"]
            if task.get("fund_flow"):
                fund_flow_map[task["code"]] = task["fund_flow"]
            if i % 50 == 0 or i == len(universe):
                log.info("进度: %d/%d  累计命中: %d  耗时: %.1fs",
                         i, len(universe), len(all_results), time.time() - t0)

    # v1.5 BUG-029：ETF 折溢价策略（策略⑤）——独立数据源，单股循环外执行
    # v2.3：净值便宜板块分析与 ETF 策略共用数据源，统一拉取一次
    t_phase = time.time()
    etf_count = 0
    etf_universe: list[dict] = []
    if run_etf or run_nav:
        try:
            etf_universe = data_fetcher.fetch_etf_universe(backend)
            log.info("ETF 总数: %d", len(etf_universe))
        except Exception as e:
            log.warning("ETF 行情拉取失败（akshare 不可用时跳过 ETF 相关分析）: %s", e)
    if run_etf and etf_universe:
        log.info("扫描 ETF 折溢价机会...")
        for etf in etf_universe:
            try:
                res = screen_etf(etf, cfg["etf_discount"])
                if res:
                    all_results.extend(res)
                    etf_count += 1
            except Exception as e:
                log.debug("ETF %s 扫描异常: %s", etf.get("code", "?"), e)
        log.info("ETF 命中: %d", etf_count)

    # v2.1：热门板块分析（支柱 A）——独立数据源（板块资金流/热度），
    # 在主扫描后执行，以便与估值偏离命中做「热门×低估」交叉筛选
    timings["etf_scan"] = round(time.time() - t_phase, 2)
    t_phase = time.time()
    hot_sector_result = None
    if cfg["hot_sector"]["enabled"]:
        log.info("分析热门板块（资金流+热度+龙头+交叉低估+估值偏离）...")
        try:
            sector_flow = data_fetcher.fetch_sector_fund_flow(backend)
            sector_heat = data_fetcher.fetch_sector_heat(backend)
            log.info("板块资金流: %d 个板块 | 板块热度: %d 个板块",
                     len(sector_flow), len(sector_heat))
            # v2.4：多周期板块资金流（资金流持续性分析；失败不影响主流程）
            flow_3d, flow_5d = None, None
            if cfg["hot_sector"].get("enable_flow_periods", True):
                try:
                    flow_3d = data_fetcher.fetch_sector_fund_flow(backend, "3d")
                    flow_5d = data_fetcher.fetch_sector_fund_flow(backend, "5d")
                    log.info("板块资金流多周期: 3日=%d 5日=%d",
                             len(flow_3d), len(flow_5d))
                except Exception as e:
                    log.debug("多周期板块资金流拉取失败（降级为单日）: %s", e)
            # v2.4：个股量化信号映射（偏离度评分的资金确认项）
            quant_map = {a["code"]: a.get("quant") for a in all_analyses if a.get("quant")}
            hot_sector_result = full_hot_sector_analysis(
                sector_heat,
                sector_flow,
                universe,
                undervalued_results=all_results,
                top_n=cfg["hot_sector"]["top_n"],
                min_heat_score=cfg["hot_sector"]["min_heat_score"],
                bargain_top_per=cfg["hot_sector"].get("bargain_top_per_sector", 5),
                min_bargain_score=cfg["hot_sector"].get("min_bargain_score", 55.0),
                fin_map=fin_map,
                quant_map=quant_map,
                flow_3d_list=flow_3d,
                flow_5d_list=flow_5d,
                min_divergence_score=cfg["hot_sector"].get("min_divergence_score", 60.0),
            )
            hot_list = hot_sector_result.get("hot_sectors", [])
            log.info("热门板块 Top%d: %s", len(hot_list),
                     "、".join(h.get("sector", "") for h in hot_list[:5]))
            cross = hot_sector_result.get("cross_hits", [])
            if cross:
                log.info("热门×低估交叉命中: %d 只", len(cross))
            bargains = hot_sector_result.get("bargains", [])
            if bargains:
                log.info("热门板块估值便宜股: %d 只（Top: %s）", len(bargains),
                         "、".join(b.get("name", "") for b in bargains[:3]))
            # v2.4：估值偏离股名单与资金流持续性
            divergences = hot_sector_result.get("divergences", [])
            if divergences:
                log.info("热门板块估值偏离股: %d 只（Top: %s）", len(divergences),
                         "、".join(d.get("name", "") for d in divergences[:3]))
            for sector, label in (hot_sector_result.get("flow_sustainability", {}) or {}).items():
                log.debug("板块资金流持续性: %s → %s", sector, label)
        except Exception as e:
            log.warning("热门板块分析失败（mock 无样本数据时正常跳过）: %s", e)
            hot_sector_result = None

    # v2.3：净值便宜板块分析（板块 ETF 折价聚合）——
    # 在热门板块分析后执行，以便标记「热门+净值折价」双重信号
    timings["hot_sector"] = round(time.time() - t_phase, 2)
    t_phase = time.time()
    nav_sector_result = None
    if run_nav and etf_universe:
        log.info("分析净值便宜板块（板块 ETF 折价聚合）...")
        try:
            hot_names = [h.get("sector", "") for h in
                         (hot_sector_result or {}).get("hot_sectors", [])]
            nav_sector_result = full_nav_discount_analysis(
                etf_universe, hot_sector_names=hot_names, cfg=cfg["nav_sector"])
            nav_list = nav_sector_result.get("nav_sectors", [])
            log.info("净值便宜板块: %d 个（折价最深: %s）",
                     len(nav_list),
                     "、".join(n.get("sector", "") for n in nav_list[:3]) or "无")
            cross_nav = nav_sector_result.get("cross_sectors", [])
            if cross_nav:
                log.info("热门+净值折价双重信号: %s",
                         "、".join(c.get("sector", "") for c in cross_nav))
        except Exception as e:
            log.warning("净值便宜板块分析失败: %s", e)
            nav_sector_result = None

    # v2.5：底部异动监控（量比/换手率异动 + 底部判定 + 资金监控）——
    # 复用扫描阶段已拉取的 history/fund_flow，不额外发请求
    timings["nav_sector"] = round(time.time() - t_phase, 2)
    t_phase = time.time()
    anomaly_result = None
    if cfg["anomaly"].get("enabled", True):
        log.info("底部异动监控（量比/换手率异动 + 资金监控）...")
        try:
            anomaly_result = full_anomaly_monitor(
                universe, history_map, fund_flow_map, cfg["anomaly"])
            sm = anomaly_result.get("summary", {})
            log.info("底部异动: 检出 %d 只（强 %d / 中 %d / 弱 %d，资金共振 %d）",
                     sm.get("total", 0), sm.get("strong", 0),
                     sm.get("medium", 0), sm.get("weak", 0),
                     sm.get("with_fund_resonance", 0))
            for a in anomaly_result.get("alerts", [])[:3]:
                log.info("  异动: %s %s %s 异动分 %.0f（%s）%s",
                         a.code, a.name, a.anomaly_type, a.anomaly_score, a.level,
                         f"资金{a.fund_signal}" if a.fund_signal else "")
            log.debug("异动监控摘要:\n%s", format_anomaly_summary_text(anomaly_result))
            # 资金共振回写：底部异动 + 吸筹/持续流入 → 对应股聪明钱分 +5
            resonance_codes = {a.code for a in anomaly_result.get("alerts", [])
                               if a.fund_signal in ("底部吸筹", "持续流入")}
            if resonance_codes:
                for an in all_analyses:
                    q = an.get("quant")
                    if an.get("code") in resonance_codes and q:
                        q["smart_money_score"] = round(
                            min(100.0, q["smart_money_score"] + 5), 2)
                        q["notes"] = list(q.get("notes", [])) + [
                            "底部异动+资金共振（v2.5 低位吸筹确认）"]
        except Exception as e:
            log.warning("底部异动监控失败: %s", e)
            anomaly_result = None

    timings["anomaly"] = round(time.time() - t_phase, 2)
    elapsed = time.time() - t0
    log.info("扫描完成  命中: %d  耗时: %.1fs", len(all_results), elapsed)

    # v1.5：机会确定性汇总评分（aggregate_confidence，之前已构建但未接入）
    confidence = aggregate_confidence(all_results)
    log.info("机会确定性汇总: %s", confidence.get("by_level", {}))

    # v2.2：组合聚合分析（HHI 集中度 / 加权偏离度 / 风险 / 健康度）
    portfolio_summary = None
    try:
        portfolio_summary = aggregate_portfolio(
            all_results, all_analyses, universe=universe)
        log.info("组合摘要: HHI=%.0f(%s) 健康度=%s(%.1f)",
                 portfolio_summary.hhi_index, portfolio_summary.concentration_level,
                 portfolio_summary.health_level, portfolio_summary.health_score)
        for alert in portfolio_summary.alerts:
            log.warning("组合警示: %s", alert)
    except Exception as e:
        log.debug("组合聚合分析失败: %s", e)

    # v2.2：数据质量评估（完整性/时效性/一致性 → 等级）
    quality_report = None
    try:
        quality_report = evaluate_all_data_quality(
            all_results, all_analyses, fin_map=fin_map)
        log.info("数据质量: 平均分=%.1f 等级=%s",
                 quality_report.get("avg_score", 0), quality_report.get("by_grade", {}))
    except Exception as e:
        log.debug("数据质量评估失败: %s", e)

    # v3.2：把校验器捕获的异常值汇总进质量报告（命中结果已逐条带 data_warnings）
    if quality_report is not None:
        validation_map = {
            str(r["code"]): r["data_warnings"]
            for r in all_results if r.get("data_warnings")
        }
        quality_report["validation_warnings"] = validation_map
        quality_report["validation_codes"] = list(validation_map)
        if validation_map:
            log.warning("数据校验异常: %d 只命中股存在异常字段，详见质量报告", len(validation_map))

    # v2.2：回测（--backtest 或 config.backtest.enabled）
    backtest_results = None
    run_backtest = getattr(args, "backtest", False) or cfg.get("backtest", {}).get("enabled", False)
    if run_backtest and history_map:
        log.info("回测命中股历史表现（%d 只有历史数据）...", len(history_map))
        try:
            stock_list = [s for s in universe if s["code"] in history_map]
            backtest_results = backtest_all_strategies(
                stock_list, history_map, thresholds={
                    3: {k: v for k, v in cfg["historical_low"].items() if k in (
                        "pe_percentile_max", "pb_percentile_max", "mcap_percentile_max")},
                })
            log.info("回测完成: %s", ", ".join(
                f"{r.strategy_name} 20日均 {r.avg_return_20d:.2f}%" for r in backtest_results))
        except Exception as e:
            log.warning("回测失败: %s", e)
            backtest_results = None

    # 5. 输出报告（v2.0：Excel / Word / PPT；v2.2：+ HTML）
    t_phase = time.time()
    output_path = args.output
    if not output_path:
        date_str = datetime.now().strftime("%Y-%m-%d")
        output_path = str(_default_output_dir(cfg["output"].get("dir", "")) /
                          f"{cfg['output']['filename_prefix']}_{date_str}.xlsx")

    # v2.1 兼容：旧测试 Args 可能无 report_format/no_charts 属性
    report_format = getattr(args, "report_format", "excel")
    no_charts = getattr(args, "no_charts", False)
    formats = ["excel", "word", "ppt"] if report_format == "all" else [report_format]
    # v2.2：HTML 报告（独立开关，可与三件套叠加）
    want_html = getattr(args, "html_report", False) or report_format == "html"
    log.info("导出报告格式: %s%s", report_format, " + html" if want_html else "")

    report_kwargs = dict(
        analyses=all_analyses,
        confidence=confidence,
        universe_size=len(universe),
        include_charts=not no_charts,
        hot_sector=hot_sector_result,
        nav_sector=nav_sector_result,
        portfolio=portfolio_summary.to_dict() if portfolio_summary else None,
        quality=quality_report,
    )

    # 5.1 Excel（v1.x 兼容路径）
    if "excel" in formats:
        log.info("导出 Excel: %s", output_path)
        try:
            from reports_excel_reporter import ExcelReporter
            reporter = ExcelReporter()
            reporter.build(all_results, output_path=output_path, **report_kwargs)
        except Exception as e:
            log.warning("新 ExcelReporter 失败，回退到 v1.x export_excel: %s", e)
            export_excel.export(
                all_results, output_path,
                universe_size=len(universe),
                analyses=all_analyses,
                confidence=confidence,
                hot_sector=hot_sector_result,
            )

    # 5.2 Word（v2.0 新增）
    def _build_word():
        try:
            from reports_word_reporter import WordReporter
            reporter = WordReporter()
            word_path = str(Path(output_path).with_suffix(".docx"))
            reporter.build(all_results, output_path=word_path, **report_kwargs)
            log.info("✓ Word 报告: %s", word_path)
        except ImportError:
            log.warning("python-docx 未安装，跳过 Word（pip install python-docx）")
        except Exception as e:
            log.warning("Word 报告失败: %s", e)

    # 5.3 PPT（v2.0 新增）
    def _build_ppt():
        try:
            from reports_ppt_reporter import PPTReporter
            reporter = PPTReporter()
            ppt_path = str(Path(output_path).with_suffix(".pptx"))
            reporter.build(all_results, output_path=ppt_path, **report_kwargs)
            log.info("✓ PPT 报告: %s", ppt_path)
        except ImportError:
            log.warning("python-pptx 未安装，跳过 PPT（pip install python-pptx）")
        except Exception as e:
            log.warning("PPT 报告失败: %s", e)

    # 5.4 HTML（v2.2 新增）
    def _build_html():
        try:
            from reports_html_reporter import HTMLReporter
            reporter = HTMLReporter()
            html_path = str(Path(output_path).with_suffix(".html"))
            reporter.build(all_results, output_path=html_path, **report_kwargs)
            log.info("✓ HTML 报告: %s", html_path)
        except Exception as e:
            log.warning("HTML 报告失败: %s", e)

    # v2.6 性能优化：多格式报告并行生成（Word/PPT/HTML 互不依赖，
    # I/O 密集；四件套场景下报告阶段耗时约为串行的 1/2～1/3）
    report_tasks = []
    if "word" in formats:
        report_tasks.append(_build_word)
    if "ppt" in formats:
        report_tasks.append(_build_ppt)
    if want_html:
        report_tasks.append(_build_html)
    if len(report_tasks) >= 2:
        with ThreadPoolExecutor(max_workers=len(report_tasks)) as pool:
            futures = [pool.submit(fn) for fn in report_tasks]
            for fut in futures:
                fut.result()  # 异常已在各 builder 内部处理，此处仅等待完成
    else:
        for fn in report_tasks:
            fn()

    # 5.5 v3.0：统一扫描 payload（save-json / SQLite 入库 / 知识库写入三路共用）
    kb_cfg = cfg.get("knowledge_base", {})
    scan_date = datetime.now().strftime("%Y-%m-%d")
    price_map = {s["code"]: s.get("price") for s in universe if s.get("price")}
    for _r in all_results:  # 命中行注入现价（供 SQLite 入库与命中跟踪回看）
        _r.setdefault("price", price_map.get(str(_r.get("code"))))
    scan_payload = {
        "scan_date": scan_date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "backend": backend,
        "universe_size": len(universe),
        "hits": len(all_results),
        "results": all_results,
        "analyses": all_analyses,
        "confidence": confidence,
        "portfolio": portfolio_summary.to_dict() if portfolio_summary else None,
        "quality": quality_report,
        "hot_sector": hot_sector_result,
        "nav_sector": nav_sector_result,
        "anomaly": {
            "alerts": [a.to_dict() for a in anomaly_result["alerts"]],
            "fund_monitor": anomaly_result["fund_monitor"],
            "summary": anomaly_result["summary"],
        } if anomaly_result else None,
        "backtest": [r.to_dict() for r in backtest_results] if backtest_results else None,
    }

    # 5.6 v3.0：SQLite 扫描历史入库（同日重跑=替换，幂等；--no-db 跳过）
    db_result = None
    if kb_cfg.get("enabled", True) and not getattr(args, "no_db", False):
        try:
            import knowledge_base_scan_store as scan_store
            db_result = scan_store.save_scan(
                scan_payload, db_path=kb_cfg.get("db_path") or None)
            log.info("✓ SQLite 历史库: %s（累计扫描 %s 天）",
                     db_result["db"], len(scan_store.scan_dates()))
        except Exception as e:
            log.warning("SQLite 入库失败（不影响扫描主流程）: %s", e)

    # 5.7 v3.0：命中跟踪闭环（历史命中 × 现价 → 验证达标率）
    tracking_result = None
    if db_result:
        try:
            from utils_signal_tracker import format_tracking_summary
            from utils_signal_tracker import track_from_db
            tracking_result = track_from_db(
                price_map={k: v for k, v in price_map.items() if v},
                db_path=kb_cfg.get("db_path") or None,
                cfg=kb_cfg.get("tracking"),
                before_date=scan_date)
            log.info(format_tracking_summary(tracking_result))
        except Exception as e:
            log.debug("命中跟踪失败: %s", e)
    scan_payload["tracking"] = tracking_result

    # 5.8 v3.0：知识库写入（--kb 或 config knowledge_base.auto_sync）
    kb_result = None
    want_kb = getattr(args, "kb", False) or kb_cfg.get("auto_sync", False)
    if want_kb:
        try:
            import knowledge_base_kb_sync as kb_sync
            kb_result = kb_sync.sync(scan_payload)
            if kb_result.get("success"):
                log.info("✓ 知识库写入: %s（失败 %s）",
                         "、".join(kb_result["ok"]) or "无",
                         "、".join(kb_result["failed"]) or "0")
            else:
                log.warning("知识库写入未执行: %s", kb_result.get("error"))
        except Exception as e:
            log.warning("知识库写入失败（不影响扫描主流程）: %s", e)
    scan_payload["db"] = db_result
    scan_payload["kb"] = {
        "ok": kb_result.get("ok"), "failed": kb_result.get("failed"),
    } if kb_result else None

    if getattr(args, "save_json", False):
        try:
            json_path = Path(output_path).with_suffix(".json")
            json_path.write_text(
                json.dumps(scan_payload, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
            log.info("✓ JSON: %s", json_path)
        except Exception as e:
            log.warning("JSON 落盘失败: %s", e)

    # 5.6 v2.2：CSV 摘要导出
    if getattr(args, "save_csv", False):
        try:
            csv_path = Path(output_path).with_suffix(".csv")
            _export_csv(all_results, csv_path)
            log.info("✓ CSV: %s", csv_path)
        except Exception as e:
            log.warning("CSV 导出失败: %s", e)

    timings["reports"] = round(time.time() - t_phase, 2)
    timings["total"] = round(time.time() - t_run, 2)
    # v2.6：扫描阶段耗时（与既有 elapsed 口径一致）
    timings["scan"] = round(elapsed, 2)
    log.info("✓ 完成")

    hot_count = len((hot_sector_result or {}).get("hot_sectors", []))
    cross_count = len((hot_sector_result or {}).get("cross_hits", []))
    bargain_count = len((hot_sector_result or {}).get("bargains", []))
    divergence_count = len((hot_sector_result or {}).get("divergences", []))  # v2.4
    nav_count = len((nav_sector_result or {}).get("nav_sectors", []))
    nav_cross_count = len((nav_sector_result or {}).get("cross_sectors", []))

    return {
        "universe_size": len(universe),
        "hits": len(all_results),
        "etf_hits": etf_count,
        "analyses": len(all_analyses),
        "confidence": confidence,
        "hot_sectors": hot_count,
        "hot_cross_hits": cross_count,
        "hot_bargains": bargain_count,
        "hot_divergences": divergence_count,  # v2.4：估值偏离股数量
        "nav_cheap_sectors": nav_count,
        "nav_cross_sectors": nav_cross_count,
        "nav_sector": nav_sector_result,
        # v2.5：底部异动监控结果
        "anomaly": {
            "alerts": [a.to_dict() for a in anomaly_result["alerts"]],
            "fund_monitor": anomaly_result["fund_monitor"],
            "summary": anomaly_result["summary"],
        } if anomaly_result else None,
        "portfolio": portfolio_summary.to_dict() if portfolio_summary else None,
        "quality": quality_report,
        "backtest": [r.to_dict() for r in backtest_results] if backtest_results else None,
        "db": db_result,                # v3.0：SQLite 入库结果
        "tracking": tracking_result,    # v3.0：命中跟踪回顾
        "kb": {"ok": kb_result.get("ok"), "failed": kb_result.get("failed")} if kb_result else None,
        "output": output_path,
        "elapsed_sec": round(elapsed, 1),
        "timings": timings,  # v2.6：阶段耗时分解（--benchmark 输出）
    }


def _export_csv(results: list[dict], path: Path) -> None:
    """导出命中结果 CSV 摘要（v2.2）。"""
    # 按代码去重合并
    by_code: dict[str, list[dict]] = {}
    for r in results:
        by_code.setdefault(r["code"], []).append(r)
    merged = []
    for code, items in by_code.items():
        best = max(items, key=lambda x: x.get("score", 0) or 0)
        types_str = "+".join(str(x.get("strategy_id", "")) for x in items)
        item = dict(best)
        item["strategies"] = types_str
        merged.append(item)
    merged.sort(key=lambda x: x.get("score", 0) or 0, reverse=True)

    columns = ["code", "name", "industry", "strategies", "score",
               "pe_ttm", "pb", "roe", "reason"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for r in merged:
        detail = r.get("detail", {}) or {}
        writer.writerow({
            "code": r.get("code", ""),
            "name": r.get("name", ""),
            "industry": r.get("industry", ""),
            "strategies": r.get("strategies", ""),
            "score": r.get("score", 0),
            "pe_ttm": detail.get("pe_ttm", ""),
            "pb": detail.get("pb", ""),
            "roe": detail.get("roe", ""),
            "reason": str(r.get("reason", "")),
        })
    path.write_text(buf.getvalue(), encoding="utf-8-sig")


def run_doctor() -> int:
    """v3.2：环境自检，自动给出可用路径与降级项（对应 SKILL.md Step 1）。"""
    import importlib.util

    print("=" * 64)
    print("A股估值偏离扫描器 · 环境自检")
    print("=" * 64)
    print(f"解释器: {sys.executable}")
    print(f"版本:   {sys.version.split()[0]}")

    version = tuple(int(p) for p in sys.version.split()[0].split(".")[:2])
    fatal = version < (3, 9)
    print(f"Python >= 3.9: {'OK' if not fatal else 'FAIL（不兼容，请换 3.9+）'}")

    modules = {
        "yaml": ("配置解析", True),
        "openpyxl": ("Excel 报告", True),
        "pandas": ("数据处理", False),
        "akshare": ("真实模式数据", False),
        "matplotlib": ("图表 / 完整 Excel", False),
        "numpy": ("图表 / 完整 Excel", False),
        "docx": ("Word 报告", False),
        "pptx": ("PPT 报告", False),
    }
    found: dict[str, bool] = {}
    for name, (purpose, required) in modules.items():
        ok = importlib.util.find_spec(name) is not None
        found[name] = ok
        flag = "OK" if ok else ("MISSING（致命）" if required else "MISSING（降级）")
        print(f"  {name:<12} {flag:<16} {purpose}")
        if required and not ok:
            fatal = True

    cfg = _load_config()
    print(f"配置文件: {'OK' if cfg else 'FAIL'}  {SKILL_DIR / 'config.yaml'}")
    sample = SKILL_DIR / "sample" / "universe.json"
    print(f"离线样本: {'OK' if sample.exists() else 'MISSING（--demo 不可用）'}  {sample}")

    out_dir = Path(os.path.expanduser("~/.stock-valuation-screener/outputs"))
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        writable = os.access(out_dir, os.W_OK)
    except OSError:
        writable = False
    print(f"输出目录: {'OK' if writable else 'FAIL'}  {out_dir}")

    print("-" * 64)
    if fatal:
        print("结论：环境不满足最低要求，请先补齐致命依赖。")
        return 1
    if not found.get("akshare"):
        print("建议命令：python scripts/daily_scan.py --demo --report-format all --save-json")
        print("（akshare 未安装，真实模式不可用；demo 使用内置样本，结果非实时）")
    else:
        charts = "" if found.get("matplotlib") and found.get("numpy") else " --no-charts"
        print(f"建议命令：python scripts/daily_scan.py --report-format all --save-json{charts}")
    missing_optional = [k for k, v in found.items() if not v and not modules[k][1]]
    if missing_optional:
        print("可选依赖缺失（对应功能降级）：" + "、".join(missing_optional))
    print("=" * 64)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="每日 A 股估值偏离扫描器（15:30-16:00 收盘后运行）",
    )
    parser.add_argument("--demo", action="store_true",
                        help="Demo 模式：使用 sample/ 内置数据，无需 akshare")
    parser.add_argument("--strategies",
                        help="仅跑指定策略（逗号分隔：absolute,relative,historical,event,dividend,etf,nav）")
    parser.add_argument("--output", "-o", help="Excel 输出路径")
    parser.add_argument("--report-format", default="excel",
                        choices=["excel", "word", "ppt", "html", "all"],
                        help="v2.0 新增：报告格式（默认 excel；all=Excel+Word+PPT 三件套；html=仅 HTML）")
    parser.add_argument("--no-charts", action="store_true",
                        help="v2.0 新增：不生成图表（加速报告生成）")
    parser.add_argument("--workers", type=int, default=None,
                        help="v2.2 新增：并行扫描线程数（默认 1=串行；akshare 真实模式推荐 4-8）")
    parser.add_argument("--html-report", action="store_true",
                        help="v2.2 新增：在指定格式之外额外生成 HTML Dashboard")
    parser.add_argument("--save-json", action="store_true",
                        help="v2.2 新增：把扫描结果落盘为 scan_<date>.json")
    parser.add_argument("--save-csv", action="store_true",
                        help="v2.2 新增：导出命中结果 CSV 摘要")
    parser.add_argument("--backtest", action="store_true",
                        help="v2.2 新增：对命中股历史序列做策略回测（仅 mock/有 history 时有效）")
    parser.add_argument("--benchmark", action="store_true",
                        help="v2.6 新增：输出各阶段耗时分解（性能基准；结果同时含 timings 字段）")
    parser.add_argument("--voice", action="store_true",
                        help="v2.6 新增：语音交互模式（Windows SAPI 零依赖，自动降级文本输入）")
    parser.add_argument("--kb", action="store_true",
                        help="v3.0 新增：扫描后把结果写入已登记的知识库目标（kb_cli.py add-target 登记）")
    parser.add_argument("--kb-only", dest="kb_only", metavar="JSON",
                        help="v3.0 新增：不重扫，直接把已有扫描 JSON 写入知识库（--save-json 产物）")
    parser.add_argument("--no-db", action="store_true",
                        help="v3.0 新增：跳过 SQLite 扫描历史入库")
    parser.add_argument("--doctor", action="store_true",
                        help="v3.2 新增：环境自检（解释器/依赖/样本/输出目录），给出建议命令")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    # v3.2：环境自检（只读，不扫描）
    if args.doctor:
        return run_doctor()

    # v2.6：语音交互模式（进入会话循环，不直接跑扫描）
    if args.voice:
        try:
            from voice_interface import run_voice_session
        except ImportError as e:
            logging.error("语音模块加载失败: %s", e)
            return 1
        return run_voice_session(demo=args.demo)

    # v3.0：知识库直写模式（不重扫，回放已有 JSON）
    if args.kb_only:
        import knowledge_base_kb_sync as kb_sync
        try:
            payload = json.loads(Path(args.kb_only).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logging.error("读取扫描 JSON 失败: %s", e)
            return 1
        r = kb_sync.sync(payload)
        if not r.get("success"):
            logging.error("知识库写入失败: %s", r.get("error"))
            return 1
        for name in r["ok"]:
            print(f"✅ {name}：写入 {len(r['details'].get(name, []))} 项")
        for name in r["failed"]:
            print(f"❌ {name}：{'；'.join(r['details'].get(name, []))}")
        return 1 if r["failed"] else 0

    try:
        result = run(args)
        print()
        print("=" * 60)
        print("扫描完成")
        print(f"  全市场: {result['universe_size']} 只")
        print(f"  命中:   {result['hits']} 条")
        if result.get("portfolio"):
            pf = result["portfolio"]
            print(f"  组合:   HHI {pf['hhi_index']:.0f}（{pf['concentration_level']}）"
                  f" 健康度 {pf['health_level']}（{pf['health_score']:.1f}）")
        if result.get("anomaly"):
            am = result["anomaly"]["summary"]
            print(f"  底部异动: 检出 {am['total']} 只"
                  f"（强 {am['strong']} / 中 {am['medium']} / 弱 {am['weak']}，"
                  f"资金共振 {am['with_fund_resonance']}）")
            for a in result["anomaly"]["alerts"][:3]:
                fund = f"，资金{a['fund_signal']}" if a.get("fund_signal") else ""
                print(f"    - {a['code']} {a['name']}：{a['anomaly_type']} "
                      f"异动分 {a['anomaly_score']:.0f}（{a['level']}）"
                      f"量比 {a['volume_ratio']} 换手 {a['turnover_rate']}%{fund}")
        if result.get("backtest"):
            for b in result["backtest"]:
                print(f"  回测:   {b['strategy_name']} 命中率 {b['hit_rate']:.1f}% "
                      f"20日均 {b['avg_return_20d']:+.2f}% 胜率 {b['win_rate_20d']:.1f}%")
        if result.get("db"):
            db = result["db"]
            print(f"  入库:   {db['db']}（命中 {db['hits']} 条 / 板块 {db['sectors']} / "
                  f"异动 {db['alerts']}，日期 {db['scan_date']}）")
        if result.get("tracking") and result["tracking"].get("summary", {}).get("tracked"):
            from utils_signal_tracker import format_tracking_summary
            for line in format_tracking_summary(result["tracking"]).splitlines():
                print(f"  {line}")
        if result.get("kb"):
            kb = result["kb"]
            print(f"  知识库: 写入 {len(kb.get('ok') or [])} 个目标"
                  + (f"（失败：{'、'.join(kb['failed'])}）" if kb.get("failed") else ""))
        print(f"  耗时:   {result['elapsed_sec']}s")
        if getattr(args, "benchmark", False) and result.get("timings"):
            print("-" * 60)
            print("性能基准（各阶段耗时）:")
            order = ["fetch_universe", "scan", "etf_scan", "hot_sector",
                     "nav_sector", "anomaly", "reports", "total"]
            for key in order:
                if key in result["timings"]:
                    print(f"  {key:<16} {result['timings'][key]:>8.2f}s")
            print("-" * 60)
        print(f"  输出:   {result['output']}")
        print("=" * 60)
        return 0
    except KeyboardInterrupt:
        print("\n用户中断")
        return 130
    except Exception as e:
        logging.error("执行失败: %s", e, exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
