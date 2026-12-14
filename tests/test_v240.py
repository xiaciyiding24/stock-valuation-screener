#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.4.0 回归测试套件。

聚焦两大增强方向：
- 热门板块估值偏离分析：板块估值画像 / 热度×估值象限 / 偏离度评分 / 资金流持续性
- 数据获取与分析能力：网络重试 / 磁盘缓存 / 多周期板块资金流 / 行情新字段 / 活跃度信号
"""
import json
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

from strategies_hot_sector import SectorHeatStats
from strategies_hot_sector import full_hot_sector_analysis
from strategies_hot_sector import compute_sector_valuation_profiles
from strategies_hot_sector import classify_heat_value_quadrant
from strategies_hot_sector import attach_sector_valuation
from strategies_hot_sector import compute_divergence_score
from strategies_hot_sector import analyze_flow_sustainability
from utils_quant_analyzer import compute_activity_signal
from utils_quant_analyzer import analyze_stock_quant
import data_fetcher  # noqa: E402


# ============================================================
# 测试数据夹具
# ============================================================

def _stock(code, name, industry, pe, pb, mcap_yi, pct=0.0, **extra):
    return {
        "code": code, "name": name, "industry": industry,
        "pe_ttm": pe, "pb": pb,
        "total_mcap": mcap_yi * 1e8, "pct_change": pct,
        **extra,
    }


def _universe_two_sectors():
    """电子（PE 中位 30，便宜板块）vs 软件（PE 中位 90，贵板块）。"""
    return [
        _stock("1", "电A", "电子", 20, 2.0, 500),
        _stock("2", "电B", "电子", 30, 3.0, 300),
        _stock("3", "电C", "电子", 40, 4.0, 200),
        _stock("4", "软A", "软件", 80, 6.0, 400),
        _stock("5", "软B", "软件", 90, 7.0, 300),
        _stock("6", "软C", "软件", 100, 8.0, 200),
    ]


# ============================================================
# 1. 板块估值画像
# ============================================================

class TestSectorValuationProfile:
    def test_basic_profile_fields(self):
        profiles = compute_sector_valuation_profiles(_universe_two_sectors())
        assert set(profiles.keys()) == {"电子", "软件"}
        p = profiles["电子"]
        assert p["pe_median"] == pytest.approx(30.0)
        assert p["pb_median"] == pytest.approx(3.0)
        assert p["pe_weighted"] > 0
        assert p["stock_count"] == 3
        assert p["valuation_level"] in ("低估", "合理", "高估")

    def test_zscore_spread_levels(self):
        """便宜板块 z 为负 / 贵板块 z 为正，分级方向正确。"""
        profiles = compute_sector_valuation_profiles(_universe_two_sectors())
        assert profiles["电子"]["pe_zscore"] < profiles["软件"]["pe_zscore"]
        assert profiles["电子"]["pe_zscore"] <= -0.5
        assert profiles["电子"]["valuation_level"] == "低估"
        assert profiles["软件"]["pe_zscore"] >= 0.5
        assert profiles["软件"]["valuation_level"] == "高估"

    def test_loss_stocks_excluded_from_pe(self):
        """亏损股（PE<=0）不计入 PE 中位数，但计入 stock_count。"""
        uni = _universe_two_sectors() + [
            _stock("7", "电亏", "电子", -10, 1.0, 100)]
        profiles = compute_sector_valuation_profiles(uni)
        assert profiles["电子"]["pe_median"] == pytest.approx(30.0)
        assert profiles["电子"]["stock_count"] == 4

    def test_empty_universe(self):
        assert compute_sector_valuation_profiles([]) == {}


# ============================================================
# 2. 热度×估值象限
# ============================================================

class TestHeatValueQuadrant:
    def test_hot_and_cheap(self):
        assert classify_heat_value_quadrant(80, -0.6) == "热门且便宜"

    def test_hot_and_expensive(self):
        assert classify_heat_value_quadrant(80, 0.8) == "热门且贵"

    def test_cold_cheap(self):
        assert classify_heat_value_quadrant(40, -0.7) == "冷门低估"

    def test_cold_expensive(self):
        assert classify_heat_value_quadrant(40, 0.9) == "冷门高估"

    def test_neutral(self):
        assert classify_heat_value_quadrant(80, 0.1) == "中性"
        assert classify_heat_value_quadrant(40, 0.1) == "中性"

    def test_attach_fills_stats(self):
        profiles = compute_sector_valuation_profiles(_universe_two_sectors())
        hot = [SectorHeatStats(sector="电子", heat_score=80.0),
               SectorHeatStats(sector="不存在", heat_score=80.0)]
        attach_sector_valuation(hot, profiles, min_heat_score=60.0)
        assert hot[0].pe_median == pytest.approx(30.0)
        assert hot[0].quadrant == "热门且便宜"
        assert hot[0].valuation_level == "低估"
        # 无画像 → 中性兜底
        assert hot[1].quadrant == "中性"


# ============================================================
# 3. 估值偏离度评分
# ============================================================

class TestDivergenceScore:
    def test_full_house_strong_divergence(self):
        """便宜度高 + 板块热 + 优质基本面 + 资金确认 → 强偏离。"""
        res = compute_divergence_score(
            {"cheap_score": 80.0}, heat_score=80.0,
            fin={"roe": 12.0}, quant={"smart_money_score": 65.0})
        # 80*0.5 + 80*0.2 + 15 + 15 = 86
        assert res["divergence_score"] == pytest.approx(86.0)
        assert res["divergence_level"] == "强偏离"
        assert res["quality_points"] == 15.0
        assert res["flow_points"] == 15.0

    def test_no_data_neutral_floor(self):
        """无财务/量化数据给中性分，不阻断筛选。"""
        res = compute_divergence_score({"cheap_score": 60.0}, heat_score=60.0)
        assert res["quality_points"] == 7.0
        assert res["flow_points"] == 7.0
        assert "中性" in res["quality_note"]

    def test_loss_company_low_quality(self):
        res = compute_divergence_score(
            {"cheap_score": 60.0}, heat_score=60.0, fin={"roe": -3.0})
        assert res["quality_points"] == 3.0
        assert res["divergence_score"] < 60

    def test_weak_fund_confirmation(self):
        """聪明钱分偏弱 → 资金确认仅 3 分且提示资金未确认。"""
        res = compute_divergence_score(
            {"cheap_score": 70.0}, heat_score=70.0,
            quant={"smart_money_score": 35.0})
        assert res["flow_points"] == 3.0
        assert "未确认" in res["flow_note"]

    def test_score_capped_at_100(self):
        res = compute_divergence_score(
            {"cheap_score": 150.0}, heat_score=150.0,
            fin={"roe": 20.0}, quant={"smart_money_score": 90.0})
        assert res["divergence_score"] <= 100.0


# ============================================================
# 4. 板块资金流持续性
# ============================================================

class TestFlowSustainability:
    def _flow(self, sector, pct):
        return {"sector": sector, "main_net_pct": pct}

    def test_sustained_inflow(self):
        res = analyze_flow_sustainability(
            [self._flow("电子", 4.0)],
            [self._flow("电子", 2.0)],
            [self._flow("电子", 1.5)])
        assert res["电子"]["sustainability"] == "持续流入"

    def test_short_term_return(self):
        res = analyze_flow_sustainability(
            [self._flow("证券", 3.0)],
            [self._flow("证券", -0.5)],
            [self._flow("证券", -0.2)])
        assert res["证券"]["sustainability"] == "短期回流"

    def test_sustained_outflow(self):
        res = analyze_flow_sustainability(
            [self._flow("白酒", -1.5)],
            [self._flow("白酒", -2.0)],
            [self._flow("白酒", -1.6)])
        assert res["白酒"]["sustainability"] == "持续流出"

    def test_short_term_pullback(self):
        res = analyze_flow_sustainability(
            [self._flow("家电", -0.3)],
            [self._flow("家电", -0.5)],
            [self._flow("家电", 0.4)])
        assert res["家电"]["sustainability"] == "短期回撤"

    def test_oscillation(self):
        res = analyze_flow_sustainability(
            [self._flow("汽车", 0.9)],
            [self._flow("汽车", -0.4)],
            [self._flow("汽车", 0.3)])
        assert res["汽车"]["sustainability"] == "反复震荡"

    def test_single_day_fallback(self):
        """缺 3日/5日数据 → 按今日方向降级。"""
        res = analyze_flow_sustainability([self._flow("光伏", 0.6)])
        assert res["光伏"]["sustainability"] == "单日流入"
        assert res["光伏"]["pct_3d"] is None
        res2 = analyze_flow_sustainability([self._flow("银行", -2.8)])
        assert res2["银行"]["sustainability"] == "单日流出"


# ============================================================
# 5. full_hot_sector_analysis 集成
# ============================================================

class TestFullAnalysisV24:
    def _run(self, **kwargs):
        heat = [{"sector": "电子", "pct_change": 3.0, "turnover_rate": 4.0,
                 "up_count": 10, "down_count": 2, "leader_stock": "电A"}]
        flow = [{"sector": "电子", "main_net_inflow": 5e8, "main_net_pct": 4.0}]
        flow_3d = [{"sector": "电子", "main_net_inflow": 12e8, "main_net_pct": 2.5}]
        flow_5d = [{"sector": "电子", "main_net_inflow": 20e8, "main_net_pct": 1.8}]
        return full_hot_sector_analysis(
            heat, flow, _universe_two_sectors(),
            undervalued_results=[], top_n=5, min_heat_score=0.0,
            flow_3d_list=flow_3d, flow_5d_list=flow_5d, **kwargs)

    def test_new_keys_present(self):
        full = self._run()
        for key in ("divergences", "flow_sustainability", "sector_valuations"):
            assert key in full, f"返回值缺 {key}"
        assert full["flow_sustainability"]["电子"] == "持续流入"
        assert "电子" in full["sector_valuations"]

    def test_hot_sector_dict_has_valuation_fields(self):
        full = self._run()
        h = full["hot_sectors"][0]
        assert "quadrant" in h and "valuation_level" in h
        assert "pe_zscore" in h and "flow_sustainability" in h

    def test_divergence_filter_threshold(self):
        """min_divergence_score 过滤：超高阈值 → 偏离股名单为空。"""
        full = self._run(min_divergence_score=101.0)
        assert full["divergences"] == []

    def test_divergences_sorted_desc(self):
        full = self._run(min_divergence_score=0.0)
        scores = [d["divergence_score"] for d in full["divergences"]]
        assert scores == sorted(scores, reverse=True)
        for d in full["divergences"]:
            assert "divergence_level" in d


# ============================================================
# 6. 活跃度信号
# ============================================================

class TestActivitySignal:
    def test_active_by_volume_ratio(self):
        assert compute_activity_signal({"volume_ratio": 2.4, "turnover_rate": 1.0})["activity_signal"] == "放量活跃"

    def test_active_by_turnover(self):
        assert compute_activity_signal({"volume_ratio": 1.0, "turnover_rate": 9.0})["activity_signal"] == "放量活跃"

    def test_shrink(self):
        assert compute_activity_signal({"volume_ratio": 0.4, "turnover_rate": 0.5})["activity_signal"] == "缩量"

    def test_missing_fields_neutral(self):
        assert compute_activity_signal(None)["activity_signal"] == "中性"
        assert compute_activity_signal({})["activity_signal"] == "中性"

    def test_resonance_bonus(self):
        """净流入 + 放量活跃 → 聪明钱分 +5；无活跃度字段不加分。"""
        fund_flow = [
            {"date": "2026-08-14", "main_net_inflow": 1e7},
            {"date": "2026-08-15", "main_net_inflow": 1e7},
        ]
        stock_active = {"total_mcap": 1e10, "volume_ratio": 2.5, "turnover_rate": 9.0}
        stock_plain = {"total_mcap": 1e10}
        q_active = analyze_stock_quant("002230", fund_flow, None, stock=stock_active)
        q_plain = analyze_stock_quant("002230", fund_flow, None, stock=stock_plain)
        assert q_active.flow_signal == "净流入"
        assert q_active.activity_signal == "放量活跃"
        assert q_active.smart_money_score == pytest.approx(q_plain.smart_money_score + 5)
        assert any("共振" in n for n in q_active.notes)
        assert q_active.to_dict()["activity_signal"] == "放量活跃"


# ============================================================
# 7. 数据层：重试 / 缓存 / 多周期资金流 / 行情新字段
# ============================================================

class TestDataFetcherV24:
    def test_configure_applies(self):
        old_retry, old_timeout = data_fetcher._NET_CONFIG["retry"], data_fetcher._NET_CONFIG["timeout"]
        try:
            data_fetcher.configure({"retry": 5, "timeout": 3, "cache_ttl": 120})
            assert data_fetcher._NET_CONFIG["retry"] == 5
            assert data_fetcher._NET_CONFIG["timeout"] == 3
        finally:
            data_fetcher._NET_CONFIG["retry"] = old_retry
            data_fetcher._NET_CONFIG["timeout"] = old_timeout

    def test_with_retry_succeeds_after_failures(self, monkeypatch):
        monkeypatch.setattr(data_fetcher.time, "sleep", lambda s: None)
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("模拟网络抖动")
            return "ok"

        assert data_fetcher._with_retry(flaky) == "ok"
        assert calls["n"] == 3

    def test_with_retry_exhausts(self, monkeypatch):
        monkeypatch.setattr(data_fetcher.time, "sleep", lambda s: None)

        def always_fail():
            raise ConnectionError("持续失败")

        with pytest.raises(ConnectionError):
            data_fetcher._with_retry(always_fail)

    def test_cache_roundtrip(self, tmp_path, monkeypatch):
        monkeypatch.setattr(data_fetcher, "_CACHE_DIR", tmp_path)
        monkeypatch.setattr(data_fetcher, "_CACHE_TTL", 600)
        data_fetcher.cache_set("test_key", [{"a": 1}])
        assert data_fetcher.cache_get("test_key") == [{"a": 1}]

    def test_cache_miss_and_disabled(self, tmp_path, monkeypatch):
        monkeypatch.setattr(data_fetcher, "_CACHE_DIR", tmp_path)
        monkeypatch.setattr(data_fetcher, "_CACHE_TTL", 600)
        assert data_fetcher.cache_get("not_exist") is None
        monkeypatch.setattr(data_fetcher, "_CACHE_TTL", 0)
        data_fetcher.cache_set("disabled", {"x": 1})
        assert data_fetcher.cache_get("disabled") is None

    def test_mock_multi_period_flow(self):
        for period, expect in (("today", 13), ("3d", 13), ("5d", 13)):
            rows = data_fetcher.fetch_sector_fund_flow("mock", period)
            assert len(rows) == expect, f"{period} 周期样本数异常"
        flow_3d = data_fetcher.fetch_sector_fund_flow("mock", "3d")
        assert any(r.get("period") == "3d" for r in flow_3d)

    def test_mock_unknown_period_empty(self):
        assert data_fetcher.fetch_sector_fund_flow("mock", "10d") == []

    def test_universe_has_new_fields(self):
        universe = data_fetcher.fetch_universe("mock")
        for key in ("turnover_rate", "volume_ratio", "pct_change_60d"):
            assert key in universe[0], f"universe 缺 {key}"
        active = next(s for s in universe if s["code"] == "002230")
        assert compute_activity_signal(active)["activity_signal"] == "放量活跃"


# ============================================================
# 8. daily_scan 集成
# ============================================================

class TestDailyScanV24:
    def test_default_config_v24_keys(self):
        import daily_scan
        hs = daily_scan._DEFAULT_CONFIG["hot_sector"]
        assert "min_divergence_score" in hs
        assert hs["enable_flow_periods"] is True
        assert "cache_ttl" in daily_scan._DEFAULT_CONFIG.get("data_source", {}) \
            or daily_scan._DEFAULT_CONFIG["data_source"].get("retry", 0) >= 1

    def test_demo_run_returns_divergences(self, tmp_path):
        import daily_scan
        out = tmp_path / "v240.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert "hot_divergences" in result
        assert isinstance(result["hot_divergences"], int)
        assert result["hot_bargains"] > 0, "mock 数据应继续产出热门板块便宜股"


# ============================================================
# 9. Excel 报告：估值画像列 + 偏离股区块
# ============================================================

class TestExcelV24:
    def test_hot_sector_sheet_v24_columns(self, tmp_path):
        from reports_excel_reporter import ExcelReporter
        hot_data = {
            "hot_sectors": [{
                "sector": "电子", "heat_score": 80.0, "heat_level": "极热",
                "signal": "持续火热", "main_net_inflow": 5e8,
                "main_net_pct": 4.0, "pct_change": 3.0, "turnover_rate": 4.0,
                "leader_stock": "电A", "valuation_level": "低估",
                "pe_zscore": -0.8, "quadrant": "热门且便宜",
                "flow_sustainability": "持续流入",
            }],
            "leaders": {}, "cross_hits": [], "bargains": [],
            "divergences": [{
                "sector": "电子", "code": "1", "name": "电A",
                "divergence_score": 82.0, "divergence_level": "强偏离",
                "cheap_score": 78.0, "pe_dev_pct": -40.0, "heat_score": 80.0,
                "quality_note": "ROE 12.0% 优质", "flow_note": "聪明钱 65 分确认",
                "reason": "PE 折价",
            }],
            "signals": [],
        }
        out = tmp_path / "v240.xlsx"
        ExcelReporter().build([], output_path=str(out), include_charts=False,
                              hot_sector=hot_data)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        ws = wb["⑬热门板块"]
        text = " ".join(str(c.value or "") for row in ws.iter_rows() for c in row)
        assert "估值水平" in text and "热度×估值" in text
        assert "热门且便宜" in text and "持续流入" in text
        assert "估值偏离股" in text and "强偏离" in text
