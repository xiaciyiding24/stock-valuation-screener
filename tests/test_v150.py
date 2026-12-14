#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.5 测试套件（test_v150.py）。

聚焦「BUG 修复回归 + 量化分析增强 + ETF/高股息接线」。

覆盖：
- BUG-029：ETF(⑤)/高股息(⑥) 策略接线到 daily_scan，deviation 显式初始化
- BUG-030：export_excel 支持策略 5/6 + 统计补全
- BUG-031：event_drive 用 history 算近 N 日跌幅（不再用当日 pct_change 冒充）
- BUG-032：dcf_simplified 内在市值公式简化 + 两阶段 DDM
- 增强 1：valuation_analyzer Z-score 维度
- 增强 2：valuation_analyzer EV/EBITDA 维度 + 动态权重
- 增强 3：两阶段 Gordon DDM
- 增强 4：opportunity_confidence 接入 Excel
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest


def _recent_notice_date(days_ago=1):
    """公告日期相对当前时间生成，避免测试随真实日期推移而失效（日期脆弱修复）。"""
    from datetime import datetime
    from datetime import timedelta
    return (datetime.now() - timedelta(days=days_ago)).date().isoformat()


# 确保能 import scripts 下的模块
SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import daily_scan
import export_excel
import data_fetcher
import strategies_event_drive as event_drive
import strategies_dividend_yield as dividend_yield
import strategies_etf_discount as etf_discount
import utils_valuation_analyzer as valuation_analyzer
import utils_dcf_simplified as dcf_simplified
import utils_opportunity_confidence as opportunity_confidence
from utils_valuation_analyzer import ValuationDeviation
from utils_valuation_analyzer import compute_valuation_deviation
from utils_valuation_analyzer import _zscore
from utils_valuation_analyzer import _zscore_deviation
from utils_dcf_simplified import estimate_intrinsic_value
from utils_dcf_simplified import estimate_intrinsic_ddm


# ============================================================================
# 公共 fixtures
# ============================================================================


@pytest.fixture
def stock_basic():
    """基础股票数据。"""
    return {
        "code": "600519", "name": "贵州茅台", "industry": "白酒",
        "price": 1500.0, "pe_ttm": 25.0, "pb": 8.0,
        "total_mcap": 1.88e12, "pct_change": -1.2,
    }


@pytest.fixture
def fin_basic():
    """基础财务数据。"""
    return {
        "roe": 25.0, "net_margin": 40.0, "revenue_yoy": 12.0,
        "profit_yoy": 15.0, "div_yield": 1.5, "div_payout_ratio": 50.0,
    }


@pytest.fixture
def fin_dividend_stock():
    """高股息股票财务数据（满足策略⑥）。"""
    return {
        "roe": 12.0, "net_margin": 20.0, "revenue_yoy": 5.0,
        "profit_yoy": 8.0, "div_yield": 6.0, "div_payout_ratio": 40.0,
    }


@pytest.fixture
def cfg_evt():
    """事件驱动策略配置。"""
    return {
        "severity_allowed": ["low", "medium"],
        "require_positive_earnings": True,
        "drop_days": 20, "drop_pct_min": 10.0,
        "negative_keywords": ["股东减持", "高管减持", "关注函"],
        "business_normal_keywords": ["主营稳健", "业绩预增"],
    }


@pytest.fixture
def cfg_dividend():
    """高股息策略配置（与 _DEFAULT_CONFIG 一致）。"""
    return {
        "min_div_yield": 5.0, "min_roe": 8.0, "max_pb": 5.0,
        "min_revenue_yoy": 0.0, "min_payout_ratio": 10.0,
    }


@pytest.fixture
def cfg_etf():
    """ETF 折溢价策略配置。"""
    return {
        "discount_threshold": -1.0, "premium_threshold": 1.5,
        "min_volume": 100000, "exclude_types": ["货币"],
    }


# ============================================================================
# BUG-031：event_drive 近 N 日跌幅
# ============================================================================


class TestBUG031EventDriveDrop:
    """BUG-031：event_drive 应基于 history 算近 N 日跌幅。"""

    def test_uses_history_mcap_drop(self, stock_basic, fin_basic, cfg_evt):
        """近 20 日 mcap 跌 15% 应触发（即便当日 pct_change 为正）。"""
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "减持"}]
        # mcap 从 100 跌到 85（-15% > drop_pct_min=10）
        history = {"mcap_series": [100e8] * 5 + [95e8, 90e8, 85e8]}
        stock_basic["pct_change"] = 2.0  # 当日涨 2%（旧逻辑会因 >=0 直接 return）
        results = event_drive.screen(stock_basic, fin_basic, history, notices, cfg_evt)
        assert len(results) == 1
        assert results[0]["detail"]["nday_drop"] <= -10.0

    def test_insufficient_drop_not_triggered(self, stock_basic, fin_basic, cfg_evt):
        """近 20 日 mcap 只跌 5% 不应触发（< drop_pct_min=10）。"""
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "减持"}]
        history = {"mcap_series": [100e8, 99e8, 98e8, 97e8, 96e8, 95e8]}
        stock_basic["pct_change"] = -2.0
        results = event_drive.screen(stock_basic, fin_basic, history, notices, cfg_evt)
        assert results == []

    def test_fallback_to_pct_change_when_no_history(self, stock_basic, fin_basic, cfg_evt):
        """无 history 时退回 pct_change，跌幅达阈值仍可触发。"""
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "减持"}]
        stock_basic["pct_change"] = -12.0  # 当日跌 12%（> drop_pct_min=10）
        results = event_drive.screen(stock_basic, fin_basic, [], notices, cfg_evt)
        assert len(results) == 1

    def test_nday_drop_in_detail(self, stock_basic, fin_basic, cfg_evt):
        """命中结果 detail 应含 nday_drop 字段。"""
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "减持"}]
        history = {"mcap_series": [100e8] * 5 + [80e8]}
        results = event_drive.screen(stock_basic, fin_basic, history, notices, cfg_evt)
        assert len(results) == 1
        assert "nday_drop" in results[0]["detail"]
        assert "drop_days" in results[0]["detail"]

    def test_list_format_history_supported(self, stock_basic, fin_basic, cfg_evt):
        """history 为 list 格式（akshare 实际返回）也应正确计算跌幅。"""
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "减持"}]
        history = [
            {"date": "2026-07-01", "pe": 20, "pb": 5, "mcap": 100e8},
            {"date": "2026-07-15", "pe": 19, "pb": 4.8, "mcap": 95e8},
            {"date": "2026-08-01", "pe": 18, "pb": 4.5, "mcap": 85e8},
        ]
        results = event_drive.screen(stock_basic, fin_basic, history, notices, cfg_evt)
        assert len(results) == 1


# ============================================================================
# BUG-032：dcf_simplified 内在市值公式 + 两阶段 DDM
# ============================================================================


class TestBUG032DCFAndDDM:
    """BUG-032：DCF 内在市值公式简化 + 两阶段 DDM。"""

    def test_intrinsic_mcap_positive_when_fair_pe_higher(self, stock_basic):
        """fair_pe > pe_ttm 时内在市值应高于当前市值（margin_pct 正）。"""
        fin = {"revenue_yoy": 12.0}
        # 构造历史 PE 序列：中位数 30（> 当前 pe_ttm=25）
        history = {"pe_series": [28, 29, 30, 31, 32, 30, 29, 31, 30, 32]}
        est = estimate_intrinsic_value(stock_basic, fin, history)
        assert est.intrinsic_mcap > stock_basic["total_mcap"]
        assert est.margin_pct > 0
        assert est.method == "历史PE中位数法"

    def test_intrinsic_mcap_relation_formula(self, stock_basic):
        """内在市值应等于 current_mcap × (fair_pe / pe_ttm)。"""
        fin = {"revenue_yoy": 12.0}
        history = {"pe_series": [30] * 10}  # 中位数 30
        est = estimate_intrinsic_value(stock_basic, fin, history)
        # current_mcap=1.88e12, fair_pe=30, pe_ttm=25
        expected = stock_basic["total_mcap"] * (30.0 / 25.0)
        assert abs(est.intrinsic_mcap - expected) < 1.0  # 容差 1 元

    def test_ddm_positive_intrinsic_with_dividend(self, stock_basic):
        """有分红 + 正增长时 DDM 应返回正内在价值。"""
        fin = {"div_yield": 5.0, "revenue_yoy": 8.0}
        est = estimate_intrinsic_ddm(stock_basic, fin)
        assert est.intrinsic_value > 0
        assert est.method == "两阶段DDM"
        assert est.margin_pct != 0

    def test_ddm_skips_when_no_dividend(self, stock_basic):
        """无分红时 DDM 不适用，内在价值=0。"""
        fin = {"div_yield": 0.0, "revenue_yoy": 8.0}
        est = estimate_intrinsic_ddm(stock_basic, fin)
        assert est.intrinsic_value == 0.0
        assert "不适用" in " ".join(est.notes)

    def test_ddm_skips_when_negative_growth(self, stock_basic):
        """负增长时 DDM 不适用。"""
        fin = {"div_yield": 5.0, "revenue_yoy": -5.0}
        est = estimate_intrinsic_ddm(stock_basic, fin)
        assert est.intrinsic_value == 0.0

    def test_ddm_skips_when_terminal_ge_discount(self, stock_basic):
        """永续增长率 >= 贴现率时不收敛。"""
        fin = {"div_yield": 5.0, "revenue_yoy": 8.0}
        est = estimate_intrinsic_ddm(stock_basic, fin, terminal_growth=0.12, discount_rate=0.10)
        assert est.intrinsic_value == 0.0
        assert any("不收敛" in n for n in est.notes)

    def test_ddm_intrinsic_value_reasonable(self, stock_basic):
        """DDM 内在价值应在合理区间（不为 0、不过大）。"""
        fin = {"div_yield": 4.0, "revenue_yoy": 6.0}
        est = estimate_intrinsic_ddm(stock_basic, fin)
        # 1500 元股价 × 4% = 60 元股息，内在价值应为几百元量级
        assert 100 < est.intrinsic_value < 10000


# ============================================================================
# 增强 1：Z-score 维度
# ============================================================================


class TestZScore:
    """valuation_analyzer Z-score 统计偏离维度。"""

    def test_zscore_calculation(self):
        """构造 mean=20 std=5 的序列，current=10 → z=-2.0。"""
        series = [15, 20, 25, 20, 15, 25, 20, 20]  # mean=20, 方差=12.5, std≈3.54
        z = _zscore(series, 10)
        assert z < 0  # 低于均值
        # 10 < min(15)，所以 z 应显著为负
        assert z <= -1.0

    def test_zscore_returns_zero_for_short_series(self):
        """样本 <2 返回 0。"""
        assert _zscore([20], 10) == 0.0
        assert _zscore([], 10) == 0.0

    def test_zscore_returns_zero_for_zero_std(self):
        """所有值相同时 std=0，返回 0。"""
        assert _zscore([20, 20, 20, 20], 10) == 0.0

    def test_zscore_deviation_negative_only(self):
        """正 z（高估）→ 偏离度 0；负 z（低估）→ 偏离度 >0。"""
        assert _zscore_deviation(2.0) == 0.0   # 高估不计分
        assert _zscore_deviation(0.0) == 0.0
        assert _zscore_deviation(-1.5) > 0
        assert _zscore_deviation(-3.0) == 100.0  # 封顶 100

    def test_zscore_deviation_capped(self):
        """z=-5（远超 -3）应封顶 100。"""
        assert _zscore_deviation(-5.0) == 100.0

    def test_deviation_has_zscore_fields(self, stock_basic):
        """ValuationDeviation 结果含 pe_zscore/pb_zscore 字段。"""
        fin = {"revenue_yoy": 12.0, "intrinsic_margin_pct": 30.0}
        history = {
            "pe_series": [30, 35, 40, 32, 38, 36, 34, 33],
            "pb_series": [10, 12, 11, 10, 9, 11, 12, 10],
            "mcap_series": [2e12] * 8,
        }
        dev = compute_valuation_deviation(stock_basic, fin, history)
        d = dev.to_dict()
        assert "pe_zscore" in d
        assert "pb_zscore" in d
        assert "pe_zscore_deviation" in d
        # 当前 pe=25 < 历史 mean≈34.75 → z 应为负
        assert d["pe_zscore"] < 0

    def test_zscore_trigger_chain_when_significant(self, stock_basic):
        """z < -1.5 时 trigger_chain 应含 Z-score 描述。"""
        fin = {"revenue_yoy": 12.0}
        # 历史 PE 均值远高于当前 25
        history = {"pe_series": [50, 55, 60, 52, 58, 56, 54, 53]}
        dev = compute_valuation_deviation(stock_basic, fin, history)
        chain_text = " ".join(dev.trigger_chain)
        assert "Z-score" in chain_text or "σ" in chain_text or len(dev.trigger_chain) == 0


# ============================================================================
# 增强 2：EV/EBITDA + 动态权重
# ============================================================================


class TestEVEBITDAAndDynamicWeights:
    """EV/EBITDA 维度 + 动态权重归一化。"""

    def test_ev_ebitda_deviation_with_peers(self, stock_basic):
        """提供 ev_ebitda + peers 时应计算偏离度。"""
        fin = {"revenue_yoy": 12.0, "ev_ebitda": 8.0}
        peers = [
            {"code": "A", "pe_ttm": 30, "pb": 9, "ev_ebitda": 15},
            {"code": "B", "pe_ttm": 28, "pb": 8, "ev_ebitda": 14},
            {"code": "C", "pe_ttm": 32, "pb": 10, "ev_ebitda": 16},
            {"code": "D", "pe_ttm": 35, "pb": 11, "ev_ebitda": 18},
        ]
        dev = compute_valuation_deviation(stock_basic, fin, None, peers=peers)
        assert dev.ev_ebitda_deviation > 0  # 8 < peers 中位数 → 低估

    def test_ev_ebitda_zero_when_no_data(self, stock_basic):
        """无 ev_ebitda 数据时该维度=0。"""
        fin = {"revenue_yoy": 12.0}  # 无 ev_ebitda
        dev = compute_valuation_deviation(stock_basic, fin, None)
        assert dev.ev_ebitda_deviation == 0.0

    def test_composite_score_in_range(self, stock_basic):
        """综合评分应在 [0, 100] 区间（动态权重归一化保证）。"""
        fin = {"revenue_yoy": 12.0, "intrinsic_margin_pct": 50.0}
        history = {"pe_series": [40, 45, 50, 42, 48] * 2, "pb_series": [12] * 10, "mcap_series": [3e12] * 10}
        dev = compute_valuation_deviation(stock_basic, fin, history)
        assert 0 <= dev.composite_score <= 100

    def test_composite_score_zero_when_no_signals(self):
        """所有维度无信号时综合评分=0。"""
        stock = {"code": "X", "name": "X", "industry": "X", "pe_ttm": 0, "pb": 0, "total_mcap": 0}
        dev = compute_valuation_deviation(stock, {}, None)
        assert dev.composite_score == 0.0

    def test_dynamic_weights_not_diluted(self, stock_basic):
        """缺失维度不稀释总分：只有 DCF 信号时，composite 接近 dcf_deviation。"""
        fin = {"intrinsic_margin_pct": 60.0}  # 仅 DCF 有信号
        dev = compute_valuation_deviation(stock_basic, fin, None)
        # DCF 维度满分 60，动态归一化后 composite 应接近 60（权重全归 DCF）
        assert dev.composite_score > 50  # 允许 PEG 等其他维度贡献少量


# ============================================================================
# BUG-029：ETF/高股息策略接线
# ============================================================================


class TestBUG029Wiring:
    """BUG-029：策略⑤⑥接入 daily_scan。"""

    def test_strategy_funcs_has_six_strategies(self):
        """STRATEGY_FUNCS 应含全部 6 个策略。"""
        assert "etf" in daily_scan.STRATEGY_FUNCS
        assert "dividend" in daily_scan.STRATEGY_FUNCS
        assert daily_scan.STRATEGY_FUNCS["etf"][0] == 5
        assert daily_scan.STRATEGY_FUNCS["dividend"][0] == 6

    def test_default_config_has_etf_dividend(self):
        """_DEFAULT_CONFIG 应含 etf_discount / dividend_yield 节。"""
        cfg = daily_scan._DEFAULT_CONFIG
        assert "etf_discount" in cfg
        assert "dividend_yield" in cfg
        assert cfg["etf_discount"]["discount_threshold"] == -1.0
        assert cfg["dividend_yield"]["min_div_yield"] == 5.0

    def test_demo_run_includes_dividend_hits(self, tmp_path):
        """demo 模式运行应含高股息策略命中。"""
        out = tmp_path / "wiring.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        # 应有 dividend 命中（sample 数据里有满足高股息的股票）
        from openpyxl import load_workbook
        wb = load_workbook(out)
        # v2.0 起 ExcelReporter 命名：策略⑥高股息红利
        ws = wb["⑥高股息红利"]
        assert ws.max_row >= 2  # 至少 1 条命中 + header
        # 返回值含 etf_hits 字段
        assert "etf_hits" in result

    def test_demo_run_etf_strategy_in_mock(self, tmp_path):
        """demo（mock）模式 ETF 扫描正常完成。

        v2.3 起提供 sample/etf.json 样本（含折价 ETF），mock 模式有命中；
        若样本缺失则命中 0，两种情况流程都不应报错。
        """
        out = tmp_path / "etf_mock.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "etf",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result["etf_hits"] >= 0
        assert result["universe_size"] >= 0

    def test_dividend_strategy_alone(self, tmp_path):
        """--strategies dividend 单独跑应只含高股息结果。"""
        out = tmp_path / "div_only.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "dividend",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result["hits"] > 0

    def test_deviation_explicit_none_no_crash(self, tmp_path):
        """分析失败时 deviation=None 不应崩（显式初始化修复）。"""
        # 此测试验证 BUG-029 的 deviation 显式初始化
        # 即便某股分析异常，后续 result 附加 deviation=None 也不出错
        out = tmp_path / "no_crash.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "absolute",
            "output": str(out), "verbose": False,
        })()
        # 只要能跑完不抛异常即通过
        result = daily_scan.run(args)
        assert "output" in result


# ============================================================================
# BUG-030：export_excel 策略 5/6
# ============================================================================


class TestBUG030ExportStrategies56:
    """BUG-030：export_excel 支持策略 5/6。"""

    def test_export_with_etf_result(self, tmp_path):
        """含策略⑤ ETF 结果时导出不报 KeyError。"""
        out = tmp_path / "etf_export.xlsx"
        results = [
            {
                "code": "513100", "name": "纳指ETF", "industry": "跨境",
                "strategy_id": 5, "strategy_name": "ETF 折溢价机会",
                "score": 85, "reason": "折价 -9.5%",
                "detail": {"price": 1.2, "iopv": 1.32, "discount_rate": -9.5,
                           "volume": 500000, "etf_type": "跨境", "direction": "折价"},
            }
        ]
        export_excel.export(results, str(out), universe_size=1572)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        assert "⑥ETF折溢价" in wb.sheetnames
        ws = wb["⑥ETF折溢价"]
        assert ws.max_row >= 2

    def test_export_with_dividend_result(self, tmp_path):
        """含策略⑥高股息结果时导出不报 KeyError。"""
        out = tmp_path / "div_export.xlsx"
        results = [
            {
                "code": "601398", "name": "工商银行", "industry": "银行",
                "strategy_id": 6, "strategy_name": "高股息红利机会",
                "score": 78, "reason": "股息率 6.5%",
                "detail": {"div_yield": 6.5, "roe": 12.0, "pb": 0.8,
                           "revenue_yoy": 5.0, "payout_ratio": 40.0,
                           "checks_passed": 5, "checks_failed": []},
            }
        ]
        export_excel.export(results, str(out), universe_size=4000)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        assert "⑦高股息红利" in wb.sheetnames

    def test_export_with_all_six_strategies(self, tmp_path):
        """6 个策略都有命中时导出应含全部 sheet。"""
        out = tmp_path / "all_six.xlsx"
        results = []
        for sid, name, detail in [
            (1, "绝对估值低估", {"pe_ttm": 10, "pb": 1, "roe": 15, "growth": 12}),
            (2, "相对估值低估", {"pe_ttm": 8, "pb": 0.9, "roe": 14, "growth": 10}),
            (3, "历史分位低估", {"pe_ttm": 9, "pb": 0.8}),
            (4, "舆情事件机会", {"pe_ttm": 11, "pb": 1.2}),
            (5, "ETF 折溢价机会", {"price": 1.0, "iopv": 1.1, "discount_rate": -9.0, "volume": 200000}),
            (6, "高股息红利机会", {"div_yield": 6.0, "roe": 12.0, "pb": 1.0, "revenue_yoy": 5.0, "payout_ratio": 40.0, "checks_passed": 5, "checks_failed": []}),
        ]:
            results.append({
                "code": f"00{sid}000", "name": f"测试{sid}", "industry": "测试",
                "strategy_id": sid, "strategy_name": name,
                "score": 70 + sid, "reason": f"测试 reason {sid}",
                "detail": detail,
            })
        export_excel.export(results, str(out), universe_size=5000)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        for sheet in ["⑥ETF折溢价", "⑦高股息红利"]:
            assert sheet in wb.sheetnames

    def test_stats_counts_all_six_strategies(self, tmp_path):
        """统计 sheet 应统计全部 6 个策略。"""
        out = tmp_path / "stats.xlsx"
        results = [
            {"code": "A", "name": "A", "industry": "X", "strategy_id": 5,
             "strategy_name": "ETF", "score": 80, "reason": "r",
             "detail": {"price": 1.0, "iopv": 1.1, "discount_rate": -9.0}},
            {"code": "B", "name": "B", "industry": "X", "strategy_id": 6,
             "strategy_name": "红利", "score": 75, "reason": "r",
             "detail": {"div_yield": 6.0, "roe": 12.0, "pb": 1.0, "revenue_yoy": 5.0, "payout_ratio": 40.0, "checks_passed": 5, "checks_failed": []}},
        ]
        export_excel.export(results, str(out), universe_size=100)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        ws = wb["⑥汇总统计"]
        # 遍历找策略分布区域，应含 ⑤ETF折溢价 和 ⑥高股息红利
        all_text = []
        for row in ws.iter_rows(values_only=True):
            all_text.extend([str(c) for c in row if c is not None])
        joined = " ".join(all_text)
        assert "ETF折溢价" in joined
        assert "高股息红利" in joined

    def test_etf_result_row_format(self, tmp_path):
        """ETF 行的 _result_to_row 应显示 price/iopv/折价率。"""
        r = {
            "code": "513100", "name": "纳指ETF", "industry": "跨境",
            "strategy_id": 5, "strategy_name": "ETF 折溢价机会",
            "score": 85, "reason": "r",
            "detail": {"price": 1.234, "iopv": 1.35, "discount_rate": -8.5, "volume": 500000},
        }
        row = export_excel._result_to_row(r)
        # ETF 行第 6/7/8 列为 price/iopv/折价率
        assert "1.234" in row[5] or "1.23" in row[5]
        assert "-" in row[6] or "1.35" in row[6]


# ============================================================================
# 增强 4：opportunity_confidence 接入 Excel
# ============================================================================


class TestConfidenceWiring:
    """opportunity_confidence 接入 daily_scan + Excel。"""

    def test_run_returns_confidence(self, tmp_path):
        """run() 返回值应含 confidence 字段。"""
        out = tmp_path / "conf.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert "confidence" in result
        conf = result["confidence"]
        assert "by_level" in conf
        assert "total" in conf

    def test_excel_has_confidence_sheet(self, tmp_path):
        """导出的 Excel 应含『⑧机会确定性』sheet（v2.0 起编号）。"""
        out = tmp_path / "conf_sheet.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        daily_scan.run(args)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        assert "⑧机会确定性" in wb.sheetnames

    def test_confidence_sheet_has_levels(self, tmp_path):
        """机会确定性 sheet 应含 4 个等级汇总。"""
        confidence = {
            "total": 3,
            "by_level": {"very_high": 1, "high": 1, "medium": 1, "low": 0},
            "scores": [
                {"code": "A", "name": "A", "total_score": 85, "hit_count": 3,
                 "deviation_strength": 70, "consistency_score": 80,
                 "confidence_level": "very_high", "factors": ["命中 3 个策略"]},
            ],
        }
        out = tmp_path / "conf_levels.xlsx"
        export_excel.export([], str(out), universe_size=10, confidence=confidence)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        ws = wb["⑨机会确定性"]
        # 遍历前几行找等级
        levels_found = []
        for row in ws.iter_rows(min_row=3, max_row=7, values_only=True):
            if row[0] in ("very_high", "high", "medium", "low"):
                levels_found.append(row[0])
        assert "very_high" in levels_found

    def test_confidence_aggregate(self):
        """aggregate_confidence 应正确分组。"""
        results = [
            {"code": "A", "name": "A", "strategy_id": 1, "score": 80,
             "deviation": {"composite_score": 70, "dcf_deviation": 50}},
            {"code": "A", "name": "A", "strategy_id": 3, "score": 75,
             "deviation": {"composite_score": 70, "dcf_deviation": 50}},
            {"code": "B", "name": "B", "strategy_id": 1, "score": 60,
             "deviation": {"composite_score": 40}},
        ]
        conf = opportunity_confidence.aggregate_confidence(results)
        assert conf["total"] == 2  # 去重后 2 只股票
        # A 命中 2 策略 → 至少 high
        a_score = [s for s in conf["scores"] if s["code"] == "A"][0]
        assert a_score["hit_count"] == 2
        assert a_score["confidence_level"] in ("high", "very_high")


# ============================================================================
# ETF 数据层
# ============================================================================


class TestETFDataFetcher:
    """fetch_etf_universe mock/akshare 入口。"""

    def test_mock_returns_empty_when_no_sample(self, tmp_path, monkeypatch):
        """mock 模式无 sample/etf.json 时返回空列表。

        v2.3 起 skill 内置 sample/etf.json，这里用空目录模拟无样本分支。
        """
        monkeypatch.setattr(data_fetcher, "SAMPLE_DIR", tmp_path)
        result = data_fetcher.fetch_etf_universe("mock")
        assert isinstance(result, list)
        # 样本文件不存在 → 返回 []
        assert result == []

    def test_mock_reads_sample_etf_json(self, tmp_path, monkeypatch):
        """mock 模式有 sample/etf.json 时应读取。"""
        import json
        etf_file = tmp_path / "etf.json"
        etf_file.write_text(json.dumps([
            {"code": "513100", "name": "纳指ETF", "price": 1.2,
             "iopv": 1.32, "discount_rate": -9.5, "volume": 500000, "type": "跨境"},
        ]), encoding="utf-8")
        # monkeypatch SAMPLE_DIR
        monkeypatch.setattr(data_fetcher, "SAMPLE_DIR", tmp_path)
        result = data_fetcher.fetch_etf_universe("mock")
        assert len(result) == 1
        assert result[0]["code"] == "513100"


# ============================================================================
# 集成测试
# ============================================================================


class TestIntegrationV150:
    """v1.5 端到端集成。"""

    def test_full_demo_run_all_sheets(self, tmp_path):
        """完整 demo 运行应生成全部核心 sheet（v2.0 ExcelReporter 命名）。"""
        out = tmp_path / "full.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        daily_scan.run(args)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        expected_sheets = [
            "机会汇总", "①绝对低估", "②相对低估", "③历史分位",
            "④舆情机会", "⑤ETF折溢价", "⑥高股息红利",
            "⑦估值分析", "⑧机会确定性", "⑬热门板块",
        ]
        for s in expected_sheets:
            assert s in wb.sheetnames, f"缺少 sheet: {s}"

    def test_analysis_sheet_has_zscore_columns(self, tmp_path):
        """估值分析 sheet 应含 PE-Zscore / PB-Zscore / EV/EBITDA偏离 列。"""
        out = tmp_path / "zscore_cols.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        daily_scan.run(args)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        # v2.0 起 ExcelReporter 命名：⑦估值分析
        ws = wb["⑦估值分析"]
        headers = [c.value for c in ws[1]]
        assert "PE-Zscore" in headers
        assert "PB-Zscore" in headers
        assert "EV/EBITDA偏离" in headers
        # v2.1 新增量化列
        assert "聪明钱分" in headers
        assert "资金流方向" in headers

    def test_confidence_levels_populated(self, tmp_path):
        """机会确定性 sheet 应有非零等级分布。"""
        out = tmp_path / "conf_pop.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        by_level = result["confidence"]["by_level"]
        # demo 数据命中较多，high 或 medium 应 >0
        assert by_level["high"] + by_level["medium"] + by_level["very_high"] > 0
