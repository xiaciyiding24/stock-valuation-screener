#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.1 测试套件：热门板块 + 估值偏离准确性 + 量化分析。

覆盖：
1. hot_sector.py — 热度评分/排名/龙头/交叉低估/趋势分类
2. data_fetcher.py — 板块资金流/板块热度/个股资金流 + 财务字段补全（fake akshare）
3. undervalued_screener.py — 百分位 peer 对比/_merge_deviation/资金流交叉验证
4. quant_analyzer.py — 资金流信号/动量/聪明钱综合分/融资融券
5. valuation_analyzer.py — quant 辅助校验 + 样本标准差修复
6. 端到端 — daily_scan demo 含热门板块 + 量化列
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = TESTS_DIR.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import data_fetcher
from strategies_hot_sector import SectorHeatStats
from strategies_hot_sector import classify_sector_trend
from strategies_hot_sector import compute_sector_heat_score
from strategies_hot_sector import cross_hot_and_undervalued
from strategies_hot_sector import find_sector_leaders
from strategies_hot_sector import full_hot_sector_analysis
from strategies_hot_sector import rank_hot_sectors
from strategies_undervalued_screener import _deviation_vs_peers
from strategies_undervalued_screener import _fund_flow_caution_flag
from strategies_undervalued_screener import _merge_deviation
from strategies_undervalued_screener import compute_multiples_valuation
from strategies_undervalued_screener import detect_value_traps
from strategies_undervalued_screener import screen_undervalued_comprehensive
from strategies_sector_relative import _std as sector_std
from utils_quant_analyzer import QuantSignal
from utils_quant_analyzer import analyze_stock_quant
from utils_quant_analyzer import compute_fund_flow_signal
from utils_quant_analyzer import compute_margin_signal
from utils_quant_analyzer import compute_momentum_signal
from utils_quant_analyzer import compute_smart_money_score
from utils_quant_analyzer import smart_money_level
from utils_valuation_analyzer import _zscore
from utils_valuation_analyzer import compute_valuation_deviation


# ============================================================
# A. hot_sector.py 测试
# ============================================================

class TestHeatScore:
    """热度评分测试。"""

    def test_score_composition(self):
        """评分 = 资金50 + 涨幅25 + 换手25。"""
        heat = {"sector": "电子", "pct_change": 2.0, "turnover_rate": 2.0}
        flow = {"sector": "电子", "main_net_inflow": 1e9, "main_net_pct": 4.0}
        hs = compute_sector_heat_score(heat, flow)
        # 资金: 50 * (4/5) = 40；涨幅: 25 * (2/5) = 10；换手: 25 * (2/5) = 10
        assert hs.heat_score == pytest.approx(60.0, abs=0.01)
        assert hs.heat_level == "热门"

    def test_full_score(self):
        """满分：净占比 5%+ 涨幅 5%+ 换手 5%。"""
        heat = {"sector": "AI", "pct_change": 6.0, "turnover_rate": 8.0}
        flow = {"sector": "AI", "main_net_inflow": 2e9, "main_net_pct": 5.0}
        hs = compute_sector_heat_score(heat, flow)
        assert hs.heat_score == pytest.approx(100.0, abs=0.01)
        assert hs.heat_level == "极热"

    def test_outflow_zero_component(self):
        """资金净流出时资金分量归零，但涨幅/换手仍计分。"""
        heat = {"sector": "银行", "pct_change": -1.0, "turnover_rate": 0.5}
        flow = {"sector": "银行", "main_net_inflow": -5e8, "main_net_pct": -2.8}
        hs = compute_sector_heat_score(heat, flow)
        assert hs.main_net_pct == -2.8
        # 资金分量 = 0；涨幅 = 0（负）；换手 = 25 * 0.5/5 = 2.5
        assert hs.heat_score == pytest.approx(2.5, abs=0.01)
        assert hs.heat_level == "冷门"

    def test_no_fund_flow_data(self):
        """无资金流数据时按 0 处理（不报错）。"""
        heat = {"sector": "白酒", "pct_change": 1.0, "turnover_rate": 1.0}
        hs = compute_sector_heat_score(heat)
        assert hs.heat_score == pytest.approx(10.0, abs=0.01)

    def test_to_dict(self):
        """to_dict 含全部字段。"""
        hs = compute_sector_heat_score(
            {"sector": "证券", "pct_change": 2.4, "turnover_rate": 2.8},
            {"sector": "证券", "main_net_inflow": 6.8e8, "main_net_pct": 3.5},
        )
        d = hs.to_dict()
        assert d["sector"] == "证券"
        assert "heat_score" in d and "heat_level" in d and "signal" in d


class TestTrendClassification:
    """板块趋势分类测试。"""

    def test_sustained_hot(self):
        assert classify_sector_trend(75, 1e8) == "持续火热"

    def test_rising(self):
        assert classify_sector_trend(45, 1e8) == "热度上升"

    def test_light_inflow(self):
        assert classify_sector_trend(20, 5e7) == "温和流入"

    def test_cooling(self):
        assert classify_sector_trend(65, -1e8) == "热度降温"

    def test_outflow(self):
        assert classify_sector_trend(10, -1e8) == "资金流出"


class TestRankHotSectors:
    """热门板块排名测试。"""

    def test_ordering(self):
        heat_list = [
            {"sector": "A", "pct_change": 1.0, "turnover_rate": 1.0},
            {"sector": "B", "pct_change": 4.0, "turnover_rate": 4.0},
            {"sector": "C", "pct_change": 2.0, "turnover_rate": 2.0},
        ]
        flow_list = [
            {"sector": "A", "main_net_inflow": 1e8, "main_net_pct": 1.0},
            {"sector": "B", "main_net_inflow": 5e8, "main_net_pct": 4.0},
            {"sector": "C", "main_net_inflow": 2e8, "main_net_pct": 2.0},
        ]
        ranked = rank_hot_sectors(heat_list, flow_list)
        assert [r.sector for r in ranked] == ["B", "C", "A"]

    def test_min_heat_score_filter(self):
        heat_list = [
            {"sector": "A", "pct_change": 5.0, "turnover_rate": 5.0},
            {"sector": "B", "pct_change": 0.1, "turnover_rate": 0.1},
        ]
        flow_list = [
            {"sector": "A", "main_net_inflow": 1e9, "main_net_pct": 5.0},
            {"sector": "B", "main_net_inflow": -1e8, "main_net_pct": -1.0},
        ]
        ranked = rank_hot_sectors(heat_list, flow_list, min_heat_score=60)
        assert len(ranked) == 1
        assert ranked[0].sector == "A"

    def test_top_n(self):
        # 用不封顶的数值保证评分互不相同
        heat_list = [
            {"sector": f"S{i}", "pct_change": i * 0.5, "turnover_rate": i * 0.5}
            for i in range(1, 8)
        ]
        flow_list = [
            {"sector": f"S{i}", "main_net_inflow": i * 1e8, "main_net_pct": i * 0.5}
            for i in range(1, 8)
        ]
        ranked = rank_hot_sectors(heat_list, flow_list, top_n=3)
        assert len(ranked) == 3
        assert [r.sector for r in ranked] == ["S7", "S6", "S5"]


class TestSectorLeaders:
    """龙头股识别测试。"""

    def test_official_leader_first(self):
        universe = [
            {"code": "1", "name": "普通股", "industry": "电子",
             "pct_change": 6.0, "pe_ttm": 30.0, "total_mcap": 1e11},
            {"code": "2", "name": "领涨王", "industry": "电子",
             "pct_change": 9.5, "pe_ttm": 40.0, "total_mcap": 2e11},
            {"code": "3", "name": "下跌股", "industry": "电子",
             "pct_change": -2.0, "pe_ttm": 15.0, "total_mcap": 5e10},
        ]
        hot = [SectorHeatStats(sector="电子", heat_score=80, leader_stock="领涨王")]
        leaders = find_sector_leaders(universe, hot, top_per=2)
        assert "电子" in leaders
        assert leaders["电子"][0]["name"] == "领涨王"  # 官方领涨置顶
        assert leaders["电子"][0]["is_official_leader"] is True
        assert len(leaders["电子"]) == 2

    def test_no_stocks_skipped(self):
        """板块无股票时跳过。"""
        hot = [SectorHeatStats(sector="空板块", heat_score=80)]
        leaders = find_sector_leaders([], hot)
        assert leaders == {}


class TestCrossHotUndervalued:
    """热门×低估交叉筛选测试。"""

    def test_intersection(self):
        hot = [
            SectorHeatStats(sector="电子", heat_score=80),
            SectorHeatStats(sector="白酒", heat_score=65),
        ]
        undervalued = [
            {"code": "1", "name": "电子低估", "industry": "电子",
             "strategy_name": "绝对低估", "score": 70, "reason": "r"},
            {"code": "2", "name": "白酒低估", "industry": "白酒",
             "strategy_name": "历史分位", "score": 60, "reason": "r"},
            {"code": "3", "name": "银行低估", "industry": "银行",
             "strategy_name": "相对低估", "score": 90, "reason": "r"},
        ]
        hits = cross_hot_and_undervalued(hot, undervalued)
        codes = [h["code"] for h in hits]
        assert codes == ["1", "2"]  # 仅热门板块内，且按 score 降序
        assert hits[0]["hot_sector"] == "电子"
        assert hits[0]["heat_score"] == 80


class TestFullHotSectorAnalysis:
    """综合热门板块分析（报告用）。"""

    def test_bundle_structure(self):
        heat_list = [
            {"sector": "电子", "pct_change": 3.0, "turnover_rate": 3.0,
             "leader_stock": "立讯精密"},
            {"sector": "银行", "pct_change": -1.0, "turnover_rate": 0.5},
        ]
        flow_list = [
            {"sector": "电子", "main_net_inflow": 1e9, "main_net_pct": 4.0},
            {"sector": "银行", "main_net_inflow": -5e8, "main_net_pct": -2.0},
        ]
        universe = [
            {"code": "1", "name": "立讯精密", "industry": "电子",
             "pct_change": 5.0, "pe_ttm": 30.0, "total_mcap": 2e11},
        ]
        undervalued = [
            {"code": "1", "name": "立讯精密", "industry": "电子",
             "strategy_name": "绝对低估", "score": 80, "reason": "r"},
        ]
        result = full_hot_sector_analysis(
            heat_list, flow_list, universe, undervalued,
            min_heat_score=40,
        )
        assert "hot_sectors" in result and "leaders" in result
        assert "cross_hits" in result and "signals" in result
        assert result["hot_sectors"][0]["sector"] == "电子"
        assert result["leaders"]["电子"][0]["name"] == "立讯精密"
        assert len(result["cross_hits"]) == 1


# ============================================================
# B. data_fetcher mock 数据 + 字段补全测试
# ============================================================

class TestMockSectorData:
    """mock 板块资金流/热度/个股资金流加载。"""

    def test_mock_sector_fund_flow(self):
        flow = data_fetcher.fetch_sector_fund_flow("mock")
        assert len(flow) >= 10
        sectors = {f["sector"] for f in flow}
        assert "人工智能" in sectors and "银行" in sectors

    def test_mock_sector_heat(self):
        heat = data_fetcher.fetch_sector_heat("mock")
        assert len(heat) >= 10
        item = next(h for h in heat if h["sector"] == "人工智能")
        assert item["pct_change"] > 0
        assert item["leader_stock"] == "科大讯飞"

    def test_mock_stock_fund_flow(self):
        flow = data_fetcher.fetch_stock_fund_flow("002230", 5, "mock")
        assert len(flow) == 5
        assert flow[0]["date"] and "main_net_inflow" in flow[0]

    def test_mock_stock_fund_flow_missing(self):
        flow = data_fetcher.fetch_stock_fund_flow("999999", 5, "mock")
        assert flow == []


# ---------------------------------------------------------------------------
# fake akshare（验证真实模式的字段提取逻辑）
# ---------------------------------------------------------------------------

class _FakeAk:
    """模拟 akshare 模块（构造 DataFrame 返回）。"""

    def __init__(self):
        import pandas as pd
        self.pd = pd

        # stock_financial_abstract：2 期（akshare 语义：最后一行 = 最新期）
        # 行0 = 上一期（用于 roe_prev），行1 = 最新期（iloc[-1]）
        self.fin_df = pd.DataFrame([
            {"净资产收益率": 15.0, "销售净利率": 16.0, "营业收入同比": 12.0,
             "净利润同比": 20.0, "销售毛利率": 42.0, "净利润": 900000000,
             "营业收入": 7000000000, "经营现金流量净额": 1100000000,
             "资产负债率": 44.0, "应收账款": 400000000, "资本性支出": 180000000},
            {"净资产收益率": 12.5, "销售净利率": 15.0, "营业收入同比": 8.0,
             "净利润同比": 10.0, "销售毛利率": 40.0, "净利润": 1000000000,
             "营业收入": 8000000000, "经营现金流量净额": 1200000000,
             "资产负债率": 45.0, "应收账款": 500000000, "资本性支出": 200000000},
        ])
        # 财务分析指标
        self.ind_df = pd.DataFrame([{"企业倍数": 8.5}])
        # 板块资金流
        self.sector_flow_df = pd.DataFrame([
            {"行业": "电子", "今日主力净流入-净额": 820000000,
             "今日主力净流入-净占比": 4.1, "今日超大单净流入-净额": 5e8,
             "今日大单净流入-净额": 3e8},
            {"行业": "银行", "今日主力净流入-净额": -560000000,
             "今日主力净流入-净占比": -2.8, "今日超大单净流入-净额": -3e8,
             "今日大单净流入-净额": -2e8},
        ])
        # 板块热度
        self.board_df = pd.DataFrame([
            {"板块名称": "电子", "涨跌幅": 2.9, "换手率": 3.2,
             "上涨家数": 280, "下跌家数": 95, "领涨股票": "立讯精密",
             "总市值": 35000, "成交量": 32000000},
            {"板块名称": "银行", "涨跌幅": -1.8, "换手率": 0.4,
             "上涨家数": 12, "下跌家数": 30, "领涨股票": "招商银行",
             "总市值": 600000, "成交量": 28000000},
        ])
        # 个股资金流（日期倒序）
        self.stock_flow_df = self.pd.DataFrame([
            {"日期": "2026-08-13", "主力净流入-净额": 95000000,
             "主力净流入-净占比": 4.1, "超大单净流入-净额": 6e7,
             "大单净流入-净额": 3e7},
            {"日期": "2026-08-12", "主力净流入-净额": 60000000,
             "主力净流入-净占比": 2.6, "超大单净流入-净额": 4e7,
             "大单净流入-净额": 2e7},
        ])

    def stock_financial_abstract(self, symbol):
        return self.fin_df

    def stock_financial_analysis_indicator(self, symbol):
        return self.ind_df

    def stock_dividend_history_em(self, symbol):
        return self.pd.DataFrame()  # 空 → 分红段跳过

    def stock_sector_fund_flow_rank(self, indicator="今日", sector_type="行业资金流"):
        return self.sector_flow_df

    def stock_board_industry_name_em(self):
        return self.board_df

    def stock_individual_fund_flow(self, stock):
        return self.stock_flow_df


@pytest.fixture
def fake_ak(monkeypatch):
    """把 akshare 替换为 fake 模块。"""
    monkeypatch.setattr(data_fetcher, "_INDUSTRY_CACHE", {})
    import sys as _sys
    fake = _FakeAk()
    monkeypatch.setitem(_sys.modules, "akshare", fake)
    return fake


class TestFinancialFieldEnrichment:
    """B1：fetch_financial_akshare 财务字段补全。"""

    def test_extracts_rich_fields(self, fake_ak):
        out = data_fetcher.fetch_financial_akshare("600036")
        # v1.3 原有字段
        assert out["roe"] == 12.5
        assert out["net_margin"] == 15.0
        assert out["revenue_yoy"] == 8.0
        assert out["profit_yoy"] == 10.0
        # v2.1 补全字段
        assert out["gross_margin"] == 40.0
        assert out["net_profit"] == 1000000000
        assert out["revenue"] == 8000000000
        assert out["op_cash_flow"] == 1200000000
        assert out["debt_ratio"] == 45.0
        assert out["roe_prev"] == 15.0  # 上一期
        assert out["ar_to_revenue"] == pytest.approx(500000000 / 8000000000 * 100, abs=0.01)
        assert out["free_cash_flow"] == 1200000000 - 200000000
        assert out["ev_ebitda"] == 8.5  # 来自财务分析指标接口

    def test_field_count_exceeds_five(self, fake_ak):
        """真实模式下字段数 > 5（验收标准 3）。"""
        out = data_fetcher.fetch_financial_akshare("600036")
        assert len(out) > 10

    def test_tolerates_missing_columns(self, fake_ak):
        """缺列时对应字段不设置，不抛异常。"""
        fake_ak.fin_df = fake_ak.fin_df.drop(columns=["资本性支出"])
        out = data_fetcher.fetch_financial_akshare("600036")
        # 无 capex 时 FCF = 经营现金流 - 0（不抛异常）
        assert out["free_cash_flow"] == 1200000000
        assert out["roe"] == 12.5


class TestSectorFundFlowAkShare:
    """A1：板块资金流/热度/个股资金流真实模式字段映射。"""

    def test_sector_fund_flow_mapping(self, fake_ak):
        flow = data_fetcher.fetch_sector_fund_flow_akshare()
        assert len(flow) == 2
        first = next(f for f in flow if f["sector"] == "电子")
        assert first["main_net_inflow"] == 820000000
        assert first["main_net_pct"] == 4.1
        assert first["super_net_inflow"] == 5e8
        bank = next(f for f in flow if f["sector"] == "银行")
        assert bank["main_net_inflow"] < 0

    def test_sector_heat_mapping(self, fake_ak):
        heat = data_fetcher.fetch_sector_heat_akshare()
        assert len(heat) == 2
        first = next(h for h in heat if h["sector"] == "电子")
        assert first["pct_change"] == 2.9
        assert first["turnover_rate"] == 3.2
        assert first["up_count"] == 280
        assert first["leader_stock"] == "立讯精密"
        # 总市值 亿 → 元
        assert first["total_mcap"] == 35000 * 1e8

    def test_sector_heat_cached(self, fake_ak):
        """板块热度应缓存（第二次调用不再请求）。"""
        data_fetcher.fetch_sector_heat_akshare()
        calls = []

        def _boom(*a, **k):
            calls.append(1)
            raise RuntimeError("不应重复请求")

        fake_ak.stock_board_industry_name_em = _boom
        data_fetcher.fetch_sector_heat_akshare()
        assert calls == []

    def test_stock_fund_flow_mapping(self, fake_ak):
        flow = data_fetcher.fetch_stock_fund_flow_akshare("002230", days=5)
        assert len(flow) == 2
        assert flow[0]["date"] == "2026-08-13"  # 最新在前
        assert flow[0]["main_net_inflow"] == 95000000

    def test_stock_fund_flow_days_limit(self, fake_ak):
        flow = data_fetcher.fetch_stock_fund_flow_akshare("002230", days=1)
        assert len(flow) == 1


# ============================================================
# C. undervalued_screener 精度增强测试
# ============================================================

class TestPeerDeviationEnhancement:
    """B2：百分位 peer 对比 + _merge_deviation。"""

    def test_below_median_uses_deeper(self):
        """低于中位数时取中位数法与百分位法中更负者。"""
        peers = [{"pe_ttm": 12.0}, {"pe_ttm": 10.0}, {"pe_ttm": 11.0},
                 {"pe_ttm": 13.0}, {"pe_ttm": 9.0}]
        dev = _deviation_vs_peers(peers, "pe_ttm", 6.0)
        assert dev == -100.0  # 百分位 0 → -100

    def test_above_median_guard(self):
        """安全护栏：当前高于中位数时，排名低不视为低估。"""
        # 离群簇：4 只 PE=10 + 1 只 PE=50，当前 12（> 中位数 10）
        peers = [{"pe_ttm": 10.0}, {"pe_ttm": 10.0}, {"pe_ttm": 10.0},
                 {"pe_ttm": 10.0}, {"pe_ttm": 50.0}]
        dev = _deviation_vs_peers(peers, "pe_ttm", 12.0)
        # 中位数法: (12-10)/10 = +20（高估方向）；百分位法会误报 -100
        # 护栏生效 → 返回 +20
        assert dev == pytest.approx(20.0, abs=0.01)

    def test_merge_deviation_basics(self):
        assert _merge_deviation(0.0, -50.0) == -50.0
        assert _merge_deviation(-30.0, 0.0) == -30.0
        assert _merge_deviation(-30.0, -80.0) == -80.0  # 取更负
        assert _merge_deviation(20.0, -10.0) == -10.0

    def test_merge_deviation_fixes_max_clamp_bug(self):
        """回归：无历史时 peers 相对偏离不再被 max(0, x) 钳制。"""
        stock = {"code": "T", "name": "T", "industry": "银行",
                 "pe_ttm": 6.0, "pb": 0.7}
        peers = [{"pe_ttm": 12.0}, {"pe_ttm": 10.0}, {"pe_ttm": 11.0},
                 {"pe_ttm": 13.0}, {"pe_ttm": 9.0}]
        mv = compute_multiples_valuation(stock, peers=peers)
        assert mv.pe_dev < 0  # v2.0 曾因 max() 钳制恒为 0


class TestFundFlowCrossValidation:
    """B2：资金流交叉验证。"""

    def test_outflow_flag(self):
        q = QuantSignal(code="1", flow_signal="净流出", smart_money_score=25.0)
        flag = _fund_flow_caution_flag(q)
        assert flag is not None and "假低估" in flag

    def test_weak_smart_money_flag(self):
        q = QuantSignal(code="1", flow_signal="中性", smart_money_score=20.0)
        flag = _fund_flow_caution_flag(q)
        assert flag is not None and "聪明钱" in flag

    def test_normal_no_flag(self):
        q = QuantSignal(code="1", flow_signal="净流入", smart_money_score=70.0)
        assert _fund_flow_caution_flag(q) is None

    def test_no_quant_no_flag(self):
        assert _fund_flow_caution_flag(None) is None

    def test_multiples_valuation_attaches_caution(self):
        stock = {"code": "T", "name": "T", "industry": "银行",
                 "pe_ttm": 6.0, "pb": 0.7}
        q = QuantSignal(code="T", flow_signal="净流出", smart_money_score=20.0)
        mv = compute_multiples_valuation(stock, quant=q)
        assert mv.caution_flags, "应附加资金面提示"
        assert "假低估" in mv.caution_flags[0]

    def test_screen_includes_caution_in_reason(self):
        stock = {"code": "T", "name": "T", "industry": "银行",
                 "pe_ttm": 5.0, "pb": 0.5}
        peers = [{"pe_ttm": 12.0, "pb": 1.2}, {"pe_ttm": 11.0, "pb": 1.1},
                 {"pe_ttm": 9.0, "pb": 0.9}, {"pe_ttm": 8.0, "pb": 0.8}]
        fin = {"ev_ebitda": 4.0, "roe": 12.0, "revenue_yoy": 8.0}
        q = QuantSignal(code="T", flow_signal="净流出", smart_money_score=25.0)
        result = screen_undervalued_comprehensive(
            stock, fin, peers=peers, min_composite=50, min_consistency=2, quant=q)
        assert result is not None
        assert "资金面提示" in result["reason"]
        assert result["caution_flags"]


class TestValueTrapRegression:
    """回归：detect_value_traps 空 fin 修复。"""

    def test_small_mcap_detected_with_empty_fin(self):
        """fin={} 时市值壳股信号仍应触发（v2.1 修复）。"""
        stock = {"pe_ttm": 8.0, "total_mcap": 20 * 1e8}
        flags = detect_value_traps(stock, {})
        assert any("壳股" in f for f in flags)

    def test_none_fin_returns_empty(self):
        """fin=None 时仍提前返回。"""
        assert detect_value_traps({"total_mcap": 1e8}, None) == []


# ============================================================
# D. quant_analyzer 测试
# ============================================================

class TestFundFlowSignal:
    """资金流信号。"""

    def test_inflow(self):
        flow = [
            {"date": "2026-08-13", "main_net_inflow": 95e6},
            {"date": "2026-08-12", "main_net_inflow": 60e6},
            {"date": "2026-08-11", "main_net_inflow": -30e6},
            {"date": "2026-08-08", "main_net_inflow": 85e6},
            {"date": "2026-08-07", "main_net_inflow": 120e6},
        ]
        q = compute_fund_flow_signal("1", flow, total_mcap=182e9)
        assert q.flow_signal == "净流入"
        assert q.main_net_inflow == 95e6
        assert q.main_net_inflow_5d == 95e6 + 60e6 - 30e6 + 85e6 + 120e6
        assert q.flow_strength > 0

    def test_outflow(self):
        flow = [
            {"date": "2026-08-13", "main_net_inflow": -50e6},
            {"date": "2026-08-12", "main_net_inflow": -20e6},
        ]
        q = compute_fund_flow_signal("1", flow)
        assert q.flow_signal == "净流出"

    def test_mixed_neutral(self):
        flow = [
            {"date": "2026-08-13", "main_net_inflow": 50e6},
            {"date": "2026-08-12", "main_net_inflow": -80e6},
        ]
        q = compute_fund_flow_signal("1", flow)
        assert q.flow_signal == "中性"

    def test_no_data_neutral(self):
        q = compute_fund_flow_signal("1", None)
        assert q.flow_signal == "中性"
        assert q.flow_strength == 0.0

    def test_strength_by_mcap(self):
        """强度按 5 日净流入占市值比例（0.5% 满分）。"""
        flow = [{"date": f"D{i}", "main_net_inflow": 0.5e9} for i in range(5)]
        q = compute_fund_flow_signal("1", flow, total_mcap=1e12)
        # 2.5e9 / 1e12 = 0.25% → 0.25/0.5*100 = 50
        assert q.flow_strength == pytest.approx(50.0, abs=0.1)


class TestMomentumSignal:
    """动量信号。"""

    def test_mcap_up(self):
        history = [
            {"date": "2026-01-01", "mcap": 100e8},
            {"date": "2026-02-01", "mcap": 105e8},
            {"date": "2026-03-01", "mcap": 115e8},
        ]
        q = compute_momentum_signal("1", history)
        assert q.momentum_signal == "动量向上"

    def test_mcap_down(self):
        history = [
            {"date": "2026-01-01", "mcap": 120e8},
            {"date": "2026-02-01", "mcap": 110e8},
            {"date": "2026-03-01", "mcap": 95e8},
        ]
        q = compute_momentum_signal("1", history)
        assert q.momentum_signal == "动量向下"

    def test_pe_fallback(self):
        """市值缺失时用 PE 下行（估值收缩）代理。"""
        history = [
            {"date": "2026-01-01", "pe": 30.0},
            {"date": "2026-02-01", "pe": 25.0},
            {"date": "2026-03-01", "pe": 22.0},
        ]
        q = compute_momentum_signal("1", history)
        assert q.momentum_signal == "动量向上"

    def test_no_data_neutral(self):
        q = compute_momentum_signal("1", None)
        assert q.momentum_signal == "中性"

    def test_dict_history(self):
        history = {"mcap_series": [100e8, 108e8, 116e8]}
        q = compute_momentum_signal("1", history)
        assert q.momentum_signal == "动量向上"


class TestSmartMoney:
    """聪明钱综合分。"""

    def test_strong_inflow_plus_momentum(self):
        q = QuantSignal(code="1", flow_signal="净流入", flow_strength=80.0,
                        momentum_signal="动量向上")
        assert compute_smart_money_score(q) == 90.0

    def test_strong_outflow_minus_momentum(self):
        q = QuantSignal(code="1", flow_signal="净流出", flow_strength=70.0,
                        momentum_signal="动量向下")
        assert compute_smart_money_score(q) == 10.0

    def test_neutral_50(self):
        q = QuantSignal(code="1", flow_signal="中性", momentum_signal="中性")
        assert compute_smart_money_score(q) == 50.0

    def test_none_returns_50(self):
        assert compute_smart_money_score(None) == 50.0

    def test_levels(self):
        assert smart_money_level(80) == "强"
        assert smart_money_level(60) == "偏强"
        assert smart_money_level(50) == "中性"
        assert smart_money_level(35) == "偏弱"
        assert smart_money_level(10) == "弱"

    def test_analyze_stock_quant_full(self):
        flow = [
            {"date": "2026-08-13", "main_net_inflow": 95e6},
            {"date": "2026-08-12", "main_net_inflow": 60e6},
        ]
        history = [
            {"date": "2026-01-01", "mcap": 100e8},
            {"date": "2026-02-01", "mcap": 108e8},
            {"date": "2026-03-01", "mcap": 115e8},
        ]
        q = analyze_stock_quant("002230", flow, history,
                                stock={"total_mcap": 182e9})
        assert q.flow_signal == "净流入"
        assert q.momentum_signal == "动量向上"
        assert q.smart_money_score >= 70

    def test_analyze_stock_quant_with_margin(self):
        margin = [
            {"date": "2026-08-13", "balance": 5e9},
            {"date": "2026-08-12", "balance": 4.8e9},
        ]
        q = analyze_stock_quant("1", None, None, margin=margin)
        assert q.margin_signal == "融资净买入"


class TestMarginSignal:
    """融资融券信号。"""

    def test_buy(self):
        margin = [{"date": "D2", "balance": 1.1e9}, {"date": "D1", "balance": 1.0e9}]
        assert compute_margin_signal("1", margin).margin_signal == "融资净买入"

    def test_repay(self):
        margin = [{"date": "D2", "balance": 0.9e9}, {"date": "D1", "balance": 1.0e9}]
        assert compute_margin_signal("1", margin).margin_signal == "融资净偿还"

    def test_no_data_neutral(self):
        assert compute_margin_signal("1", None).margin_signal == "中性"
        assert compute_margin_signal("1", []).margin_signal == "中性"


# ============================================================
# E. 统计精度 + valuation_analyzer quant 集成
# ============================================================

class TestSampleStdFix:
    """C3：样本标准差（÷(n-1)）修复。"""

    def test_zscore_uses_sample_std(self):
        """_zscore 应使用样本标准差。"""
        # mean=12, 样本 std = sqrt((4+0+4)/2) = 2
        z = _zscore([10, 12, 14], 10)
        assert z == pytest.approx(-1.0, abs=0.001)

    def test_sector_std_uses_sample_std(self):
        """sector_relative._std 应使用样本标准差。"""
        std = sector_std([1, 2, 3, 4, 5], 3.0)
        # 样本: sqrt(10/4) ≈ 1.5811；总体: sqrt(10/5) ≈ 1.4142
        assert std == pytest.approx(1.5811, abs=0.001)
        assert std != pytest.approx(1.4142, abs=0.001)


class TestValuationAnalyzerQuantIntegration:
    """C4：估值偏离分析接入 quant 辅助校验。"""

    def _stock(self):
        return {"code": "1", "name": "低估股", "industry": "银行",
                "pe_ttm": 6.0, "pb": 0.6, "total_mcap": 5e10}

    def test_quant_suspect_flag(self):
        stock = self._stock()
        fin = {"intrinsic_margin_pct": 60.0, "revenue_yoy": 8.0, "roe": 12.0}
        q = QuantSignal(code="1", flow_signal="净流出", smart_money_score=25.0)
        dev = compute_valuation_deviation(stock, fin, None, quant=q)
        # DCF 维度强低估 → composite 高；聪明钱弱 → quant_suspect
        assert dev.composite_score >= 40
        assert dev.quant_suspect is True
        assert dev.smart_money_score == 25.0
        assert dev.fund_flow_signal == "净流出"
        assert any("资金面存疑" in f for f in dev.risk_flags)

    def test_healthy_quant_no_flag(self):
        stock = self._stock()
        fin = {"intrinsic_margin_pct": 60.0, "revenue_yoy": 8.0, "roe": 12.0}
        q = QuantSignal(code="1", flow_signal="净流入", smart_money_score=85.0)
        dev = compute_valuation_deviation(stock, fin, None, quant=q)
        assert dev.quant_suspect is False

    def test_no_quant_no_flag(self):
        stock = self._stock()
        fin = {"intrinsic_margin_pct": 60.0}
        dev = compute_valuation_deviation(stock, fin, None)
        assert dev.quant_suspect is False
        assert dev.smart_money_score == 0.0

    def test_to_dict_new_fields(self):
        stock = self._stock()
        fin = {"intrinsic_margin_pct": 50.0}
        dev = compute_valuation_deviation(stock, fin, None)
        d = dev.to_dict()
        assert "smart_money_score" in d
        assert "fund_flow_signal" in d
        assert "quant_suspect" in d


# ============================================================
# F. 端到端
# ============================================================

class TestEndToEndV210:
    """daily_scan demo 端到端（热门板块 + 量化）。"""

    def _args(self, tmp_path, strategies=None):
        return type("Args", (), {
            "demo": True, "strategies": strategies,
            "output": str(tmp_path / "v210.xlsx"),
            "verbose": False, "report_format": "excel", "no_charts": False,
        })()

    def test_demo_produces_hot_sectors(self, tmp_path):
        import daily_scan
        result = daily_scan.run(self._args(tmp_path))
        assert result["hot_sectors"] > 0
        assert result["hot_cross_hits"] >= 0
        assert "hot_sectors" in result and "hot_cross_hits" in result

    def test_excel_has_hot_sector_sheet(self, tmp_path):
        import daily_scan
        out = tmp_path / "v210_hot.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
            "report_format": "excel", "no_charts": False,
        })()
        daily_scan.run(args)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        assert "⑬热门板块" in wb.sheetnames
        ws = wb["⑬热门板块"]
        # 热度榜表头
        headers = [c.value for c in ws[4]]
        assert "热度分" in headers and "领涨股" in headers

    def test_analysis_sheet_has_quant_columns(self, tmp_path):
        import daily_scan
        out = tmp_path / "v210_quant.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
            "report_format": "excel", "no_charts": False,
        })()
        daily_scan.run(args)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        ws = wb["⑦估值分析"]
        headers = [c.value for c in ws[1]]
        assert "聪明钱分" in headers
        assert "资金流方向" in headers
        assert "资金存疑" in headers

    def test_strategies_subset_still_works(self, tmp_path):
        import daily_scan
        result = daily_scan.run(self._args(tmp_path, strategies="absolute"))
        assert result["hits"] >= 0
        assert "hot_sectors" in result

    def test_default_config_has_new_sections(self):
        import daily_scan
        cfg = daily_scan._DEFAULT_CONFIG
        assert "hot_sector" in cfg
        assert cfg["hot_sector"]["min_heat_score"] == 60
        assert "quant" in cfg
        assert cfg["quant"]["enable_fund_flow"] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
