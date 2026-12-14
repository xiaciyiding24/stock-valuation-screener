#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""4 类筛选策略单元测试。

覆盖：
- strategies.absolute_value.screen
- strategies.relative_value.screen
- strategies.historical_low.screen
- strategies.event_drive.screen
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


SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

import strategies_absolute_value as absolute_value
import strategies_relative_value as relative_value
import strategies_historical_low as historical_low
import strategies_event_drive as event_drive
# ---------------------------------------------------------------------------
# 测试夹具：标准股票画像
# ---------------------------------------------------------------------------

@pytest.fixture
def stock_low_pe():
    """低 PE 高 ROE 股票（绝对低估候选）。"""
    return {
        "code": "000001", "name": "测试银行", "industry": "银行",
        "price": 10.0, "pct_change": -1.0, "pe_ttm": 5.5, "pb": 0.6,
        "ps": 1.5, "total_mcap": 1000, "circ_mcap": 1000,
    }


@pytest.fixture
def fin_good():
    """财务画像：ROE 高、增速正常、分红中等。"""
    return {
        "roe": 15.0, "net_margin": 12.0,
        "revenue_yoy": 12.0, "profit_yoy": 10.0,
        "div_yield": 2.5, "div_payout_ratio": 30.0,
        "intrinsic_margin_pct": 30.0,
    }


@pytest.fixture
def fin_poor_roe():
    """财务画像：ROE 极低（垃圾股，价值陷阱）。"""
    return {
        "roe": 2.0, "net_margin": 1.0,
        "revenue_yoy": -5.0, "profit_yoy": -10.0,
        "div_yield": 0.5, "div_payout_ratio": 10.0,
        "intrinsic_margin_pct": 50.0,  # DCF 显示低估，但质量差
    }


@pytest.fixture
def history_declining():
    """历史序列：20 个季度，从高位下行。"""
    pe_series = [25 - i * 0.5 + (i % 3) * 0.3 for i in range(20)]
    pb_series = [4 - i * 0.1 for i in range(20)]
    mcap_series = [2000 - i * 50 for i in range(20)]
    return {
        "pe_series": pe_series,
        "pb_series": pb_series,
        "mcap_series": mcap_series,
    }


@pytest.fixture
def cfg_abs():
    return {
        "margin_pct": 20.0,
        "peg_max": 0.8,
        "ddm_min_div_yield": 3.0,
        "min_roe": 8.0,
    }


@pytest.fixture
def cfg_rel():
    return {
        "pe_percentile_max": 20,
        "pb_percentile_max": 20,
        "min_roe": 10.0,
        "min_revenue_cagr": 5.0,
        "min_peers": 3,
    }


@pytest.fixture
def cfg_hist():
    return {
        "lookback_years": 5,
        "pe_percentile_max": 10,
        "pb_percentile_max": 10,
        "mcap_percentile_max": 10,
        "min_samples": 8,
    }


@pytest.fixture
def cfg_evt():
    return {
        "lookback_days": 30,
        "severity_allowed": ["low", "medium"],
        "require_positive_earnings": True,
        "drop_days": 20,
        "drop_pct_min": 10.0,
        "negative_keywords": ["高管减持", "股东减持", "被监管警示"],
        "business_normal_keywords": ["主营稳健", "业绩预增"],
    }


# ============================================================================
# 策略 ①：绝对估值
# ============================================================================


class TestAbsoluteValue:
    def test_dcf_signal_triggers(self, stock_low_pe, fin_good, history_declining, cfg_abs):
        """DCF margin_pct > 20% 应触发。"""
        stock_low_pe["pe_ttm"] = 10  # 降低 PE 让 PEG 仍合理
        results = absolute_value.screen(stock_low_pe, fin_good, history_declining, [], cfg_abs)
        assert len(results) == 1
        r = results[0]
        assert r["strategy_id"] == 1
        assert "DCF" in r["reason"]
        assert r["score"] >= 40

    def test_peg_signal_triggers(self, stock_low_pe, fin_good, history_declining, cfg_abs):
        """PEG < 0.8 应触发。"""
        # PE=10, growth=15% => PEG = 0.67
        stock_low_pe["pe_ttm"] = 10
        fin_good["revenue_yoy"] = 15.0  # 提高增速使 PEG 降到 0.67
        fin_good["intrinsic_margin_pct"] = -5  # DCF 不触发
        fin_good["div_yield"] = 1  # DDM 不触发
        results = absolute_value.screen(stock_low_pe, fin_good, history_declining, [], cfg_abs)
        assert len(results) == 1
        assert "PEG" in results[0]["reason"]

    def test_ddm_signal_triggers(self, stock_low_pe, fin_good, history_declining, cfg_abs):
        """DDM 股息率 > 3% 应触发。"""
        stock_low_pe["pe_ttm"] = 30
        fin_good["revenue_yoy"] = 0  # 增长为 0 时 PEG 无意义（PEG = PE / 0 无效）
        fin_good["intrinsic_margin_pct"] = -5
        fin_good["div_yield"] = 4.5
        results = absolute_value.screen(stock_low_pe, fin_good, history_declining, [], cfg_abs)
        assert len(results) == 1
        assert "股息率" in results[0]["reason"]

    def test_poor_roe_filters_out(self, stock_low_pe, fin_poor_roe, history_declining, cfg_abs):
        """ROE < min_roe 时即使 DCF 显示低估也不应触发（价值陷阱）。"""
        results = absolute_value.screen(stock_low_pe, fin_poor_roe, history_declining, [], cfg_abs)
        assert results == []

    def test_no_signals_returns_empty(self, stock_low_pe, cfg_abs):
        """没有任何信号时不触发。"""
        fin = {"roe": 15.0, "net_margin": 12.0, "revenue_yoy": 0,
               "profit_yoy": 0, "div_yield": 0.5, "div_payout_ratio": 10.0,
               "intrinsic_margin_pct": -10.0}
        results = absolute_value.screen(stock_low_pe, fin, [], [], cfg_abs)
        assert results == []


# ============================================================================
# 策略 ②：相对估值
# ============================================================================


class TestRelativeValue:
    def test_low_percentile_triggers(self, stock_low_pe, fin_good, history_declining, cfg_rel):
        """PE 百分位 < 阈值时触发。"""
        peers = [
            {"pe_ttm": 20, "pb": 5.0}, {"pe_ttm": 25, "pb": 6.0},
            {"pe_ttm": 30, "pb": 7.0}, {"pe_ttm": 18, "pb": 4.0},
            {"pe_ttm": 22, "pb": 5.5},
        ]
        # 自己的 PE=5.5 处于最低 10% 百分位
        results = relative_value.screen(stock_low_pe, fin_good, history_declining, [], cfg_rel, peers=peers)
        assert len(results) == 1
        r = results[0]
        assert r["strategy_id"] == 2
        assert "板块" in r["reason"]

    def test_too_few_peers_skips(self, stock_low_pe, fin_good, cfg_rel):
        """peers 数量 < min_peers 时跳过（小样本偏差）。"""
        peers = [{"pe_ttm": 20, "pb": 5.0}, {"pe_ttm": 25, "pb": 6.0}]
        results = relative_value.screen(stock_low_pe, fin_good, [], [], cfg_rel, peers=peers)
        assert results == []

    def test_poor_roe_filters_out(self, stock_low_pe, fin_poor_roe, cfg_rel):
        """ROE 不达标时跳过。"""
        peers = [{"pe_ttm": 20, "pb": 5.0}] * 5
        results = relative_value.screen(stock_low_pe, fin_poor_roe, [], [], cfg_rel, peers=peers)
        assert results == []

    def test_high_percentile_no_trigger(self, stock_low_pe, fin_good, cfg_rel):
        """PE 百分位高于阈值时不触发。"""
        peers = [
            {"pe_ttm": 3, "pb": 0.5}, {"pe_ttm": 4, "pb": 0.6},
            {"pe_ttm": 5, "pb": 0.7}, {"pe_ttm": 6, "pb": 0.8},
            {"pe_ttm": 2, "pb": 0.4},
        ]
        # 自己的 PE=5.5 处于中位数附近，百分位较高
        results = relative_value.screen(stock_low_pe, fin_good, [], [], cfg_rel, peers=peers)
        assert results == []


# ============================================================================
# 策略 ③：历史分位
# ============================================================================


class TestHistoricalLow:
    def test_pe_low_triggers(self, stock_low_pe, cfg_hist):
        """PE 在历史 10% 分位以下触发。"""
        stock_low_pe["pe_ttm"] = 5.0  # 历史最低约 5
        history = {
            "pe_series": [10 + i * 0.5 for i in range(20)],
            "pb_series": [1 + i * 0.05 for i in range(20)],
            "mcap_series": [2000 + i * 100 for i in range(20)],
        }
        results = historical_low.screen(stock_low_pe, {"roe": 15.0}, history, [], cfg_hist)
        assert len(results) == 1
        assert "PE" in results[0]["reason"]

    def test_pb_low_triggers(self, stock_low_pe, cfg_hist):
        """PB 在历史最低分位触发。"""
        stock_low_pe["pb"] = 0.2
        history = {
            "pe_series": [15 + i for i in range(20)],
            "pb_series": [1.5 + i * 0.05 for i in range(20)],
            "mcap_series": [2000 + i * 100 for i in range(20)],
        }
        results = historical_low.screen(stock_low_pe, {"roe": 15.0}, history, [], cfg_hist)
        assert len(results) == 1

    def test_too_few_samples_skips(self, stock_low_pe, cfg_hist):
        """历史样本 < min_samples 时跳过。"""
        history = {
            "pe_series": [10, 11, 12],
            "pb_series": [1, 1.1, 1.2],
            "mcap_series": [2000, 2100, 2200],
        }
        results = historical_low.screen(stock_low_pe, {"roe": 15.0}, history, [], cfg_hist)
        assert results == []

    def test_history_as_list_format(self, stock_low_pe, cfg_hist):
        """history 支持 list[dict] 格式（真实 akshare 接口）。"""
        history = [{"date": "2025-Q1", "pe": 10 + i * 0.5, "pb": 1 + i * 0.05, "mcap": 2000 + i * 100} for i in range(20)]
        stock_low_pe["pe_ttm"] = 5
        results = historical_low.screen(stock_low_pe, {"roe": 15.0}, history, [], cfg_hist)
        assert len(results) == 1


# ============================================================================
# 策略 ④：舆情事件
# ============================================================================


class TestEventDrive:
    def test_high_severity_filtered_out(self, stock_low_pe, fin_good, history_declining, cfg_evt):
        """high 严重度（命中致命词）应被过滤。"""
        notices = [
            {"date": _recent_notice_date(), "title": "关于公司被立案调查的公告", "type": "公告"},
        ]
        stock_low_pe["pct_change"] = -5  # 大跌
        results = event_drive.screen(stock_low_pe, fin_good, history_declining, notices, cfg_evt)
        # high 严重度被过滤掉
        assert results == []

    def test_low_severity_with_drop_triggers(self, stock_low_pe, fin_good, history_declining, cfg_evt):
        """低严重度 + 短期超跌应触发。"""
        notices = [
            {"date": _recent_notice_date(), "title": "关于公司股东减持股份计划的公告", "type": "股份减持"},
        ]
        stock_low_pe["pct_change"] = -5
        results = event_drive.screen(stock_low_pe, fin_good, history_declining, notices, cfg_evt)
        assert len(results) == 1
        assert "舆情事件机会" in results[0]["reason"]
        assert results[0]["detail"]["severity"] == "low"

    def test_negative_earnings_filtered_out(self, stock_low_pe, cfg_evt):
        """净利润为负的应被过滤（业务面有问题）。"""
        fin = {"roe": 15.0, "net_margin": -5.0, "profit_yoy": -10.0,
               "revenue_yoy": -10.0, "div_yield": 2.0}
        notices = [{"date": _recent_notice_date(), "title": "股东减持公告", "type": "公告"}]
        stock_low_pe["pct_change"] = -5
        results = event_drive.screen(stock_low_pe, fin, [], notices, cfg_evt)
        assert results == []

    def test_no_negative_keyword_skips(self, stock_low_pe, fin_good, cfg_evt):
        """无负面舆情时不触发。"""
        notices = [{"date": _recent_notice_date(), "title": "2026 年半年度报告", "type": "定期报告"}]
        stock_low_pe["pct_change"] = -5
        results = event_drive.screen(stock_low_pe, fin_good, [], notices, cfg_evt)
        assert results == []

    def test_business_normal_bonus(self, stock_low_pe, fin_good, cfg_evt):
        """命中 business_normal_keywords 应获得加分。"""
        notices = [
            {"date": _recent_notice_date(), "title": "关于股东减持 + 主营稳健业绩预增的公告", "type": "公告"},
        ]
        # BUG-031 修复后：超跌判断用 history 的近 N 日跌幅。
        # 提供近 20 日 mcap 从 100 跌到 85（-15% > drop_pct_min=10）以触发。
        history = {"mcap_series": [100e8] * 5 + [95e8, 90e8, 88e8, 85e8]}
        stock_low_pe["pct_change"] = -5
        results = event_drive.screen(stock_low_pe, fin_good, history, notices, cfg_evt)
        assert len(results) == 1
        assert results[0]["detail"]["business_normal"] is True

    def test_positive_change_skips(self, stock_low_pe, fin_good, cfg_evt):
        """当日上涨或平盘不应触发（不构成"超跌"）。"""
        notices = [
            {"date": _recent_notice_date(), "title": "关于公司股东减持股份计划的公告", "type": "股份减持"},
        ]
        stock_low_pe["pct_change"] = 3.0  # 涨 3%，不是超跌
        results = event_drive.screen(stock_low_pe, fin_good, [], notices, cfg_evt)
        assert results == [], f"上涨不应触发，但得到: {results}"

    def test_flat_price_skips(self, stock_low_pe, fin_good, cfg_evt):
        """当日平盘（涨跌幅=0）不应触发。"""
        notices = [
            {"date": _recent_notice_date(), "title": "关于公司股东减持股份计划的公告", "type": "股份减持"},
        ]
        stock_low_pe["pct_change"] = 0.0
        results = event_drive.screen(stock_low_pe, fin_good, [], notices, cfg_evt)
        assert results == [], f"平盘不应触发，但得到: {results}"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

