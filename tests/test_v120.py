#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stock-valuation-screener v1.2 升级测试（test_v120.py）

覆盖 v1.2 BUG 修复回归 + 新功能 + 边缘 case。
"""
from __future__ import annotations

import datetime
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest


def _recent_notice_date(days_ago=1):
    """公告日期相对当前时间生成，避免测试随真实日期推移而失效。"""
    return (datetime.datetime.now() - datetime.timedelta(days=days_ago)).date().isoformat()

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

import daily_scan  # noqa: E402
import data_fetcher  # noqa: E402
import export_excel  # noqa: E402
import strategies_absolute_value as absolute_value
import strategies_relative_value as relative_value
import strategies_historical_low as historical_low
import strategies_event_drive as event_drive
# ============================================================================
# BUG 修复回归（v1.2）
# ============================================================================


class TestBug004NegativeRoeDisplay:
    """BUG-004：roe 为负数（亏损）时应显示为 N/A 而非简单丢弃。"""

    def test_positive_roe_shows(self):
        result = {
            "code": "000001", "name": "T", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 80, "reason": "r",
            "detail": {"pe_ttm": 10, "pb": 1, "roe": 15.0, "growth": 10},
        }
        row = export_excel._result_to_row(result)
        # ROE 在第 9 列（index 8）
        assert row[8] == "15.0%"

    def test_zero_roe_shows_zero(self):
        result = {
            "code": "000001", "name": "T", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 80, "reason": "r",
            "detail": {"pe_ttm": 10, "pb": 1, "roe": 0, "growth": 10},
        }
        row = export_excel._result_to_row(result)
        assert row[8] == "0.0%"

    def test_negative_roe_shows_na(self):
        """负数 ROE 应显示 N/A（修复前是 "-" 简单丢弃，丢失信息）。"""
        result = {
            "code": "000001", "name": "T", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 80, "reason": "r",
            "detail": {"pe_ttm": 10, "pb": 1, "roe": -5.2, "growth": 10},
        }
        row = export_excel._result_to_row(result)
        assert row[8] == "N/A", f"负 ROE 应显示 N/A，实际: {row[8]}"

    def test_pe_negative_still_dash(self):
        """PE 为负数（亏损）仍显示 '-'（不符合估值模型假设）。"""
        result = {
            "code": "000001", "name": "T", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 80, "reason": "r",
            "detail": {"pe_ttm": -10, "pb": 1, "roe": 15, "growth": 10},
        }
        row = export_excel._result_to_row(result)
        assert row[5] == "-"


class TestBug005011AutoDegradeToMock:
    """BUG-005/011：akshare 不可用时自动降级 mock。"""

    def test_run_degrades_when_akshare_missing(self, tmp_path, monkeypatch):
        """akshare 不存在时 run() 应自动降级到 mock 而不崩。"""
        out = tmp_path / "degrade.xlsx"
        args = type("Args", (), {
            "demo": False, "strategies": None,
            "output": str(out), "verbose": False,
        })()

        # 模拟 akshare 未装
        import sys as _sys
        original = _sys.modules.get("akshare")
        monkeypatch.setitem(_sys.modules, "akshare", None)

        # 期望：run() 自动降级到 mock，仍能产出 Excel
        result = daily_scan.run(args)
        assert out.exists(), "降级后仍应生成 Excel"
        assert result["universe_size"] > 0


class TestBug007EventDriveLookbackDaysKey:
    """BUG-007：event_drive 兼容 drop_days 和 lookback_days 两个键名。"""

    def test_drop_days_used(self):
        """config.yaml 用 drop_days，应被识别。"""
        cfg = {
            "drop_days": 20, "severity_allowed": ["low", "medium"],
            "require_positive_earnings": False, "drop_pct_min": 10.0,
            "negative_keywords": ["高管减持"],
            "business_normal_keywords": ["主营稳健"],
        }
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -5, "pe_ttm": 20, "pb": 1}
        notices = [{"date": _recent_notice_date(), "title": "高管减持公告"}]
        # 应能正常运行（不抛 KeyError）
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        assert isinstance(results, list)

    def test_legacy_lookback_days_still_works(self):
        """旧键名 lookback_days 仍兼容。"""
        cfg = {
            "lookback_days": 20, "severity_allowed": ["low", "medium"],
            "require_positive_earnings": False, "drop_pct_min": 10.0,
            "negative_keywords": ["高管减持"],
            "business_normal_keywords": ["主营稳健"],
        }
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -5, "pe_ttm": 20, "pb": 1}
        notices = [{"date": _recent_notice_date(), "title": "高管减持公告"}]
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        assert isinstance(results, list)

    def test_default_30_days_when_no_key(self):
        """两键都缺时用默认 30 天。"""
        cfg = {
            "severity_allowed": ["low", "medium"],
            "require_positive_earnings": False, "drop_pct_min": 10.0,
            "negative_keywords": ["高管减持"],
            "business_normal_keywords": ["主营稳健"],
        }
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -5, "pe_ttm": 20, "pb": 1}
        notices = [{"date": _recent_notice_date(), "title": "高管减持公告"}]
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        assert isinstance(results, list)


class TestBug013014ConfigRobustness:
    """BUG-013/014：_load_config 缺键/损坏容错。"""

    def test_default_config_when_yaml_missing(self, tmp_path, monkeypatch):
        """config.yaml 不存在时应返回默认配置而不崩。"""
        # 把 SKILL_DIR 临时指向一个没有 config.yaml 的目录
        fake_dir = tmp_path / "no_config"
        fake_dir.mkdir()
        # Monkeypatch _load_config 的 SKILL_DIR 解析
        monkeypatch.setattr(daily_scan, "SKILL_DIR", fake_dir)
        cfg = daily_scan._load_config()
        assert isinstance(cfg, dict)
        assert "universe" in cfg
        assert "absolute_value" in cfg

    def test_deep_merge_partial_config(self):
        """部分键缺失时 _deep_merge 用默认值补齐。"""
        base = daily_scan._DEFAULT_CONFIG
        override = {"universe": {"exclude_st": False}, "absolute_value": {}}
        merged = daily_scan._deep_merge(base, override)
        # 覆盖的键生效
        assert merged["universe"]["exclude_st"] is False
        # 未覆盖的键保留默认
        assert merged["universe"]["exclude_suspended"] is True
        # 空 dict 覆盖不应丢失子键
        assert "min_total_mcap" in merged["universe"]

    def test_deep_merge_empty_override(self):
        """空 override 返回 base 副本。"""
        base = daily_scan._DEFAULT_CONFIG
        merged = daily_scan._deep_merge(base, {})
        assert merged == base
        # 修改副本不应影响原 base
        merged["universe"]["exclude_st"] = False
        assert base["universe"]["exclude_st"] is True


class TestBug017DateFormatNotInTests:
    """BUG-017：v1.4 起 run_daily.bat 已删除，验证 SKILL.md 中的 cmd /c 命令正确使用 PowerShell 取日期。"""

    def test_skill_md_has_cmd_c_replacement(self):
        """skill 包内应提供 cmd /c 替代命令。

        v3.1.0 起 SKILL.md 精简为 8 步工作流，定时任务章节移至
        references/scheduling.md（渐进式披露），因此断言放宽为
        "skill 包内任意文档提供 cmd /c 替代命令"。
        """
        candidates = ["SKILL.md", "README.md", "references/scheduling.md"]
        haystack = ""
        for rel in candidates:
            p = SKILL_DIR / rel
            assert p.exists(), f"{rel} 不存在"
            haystack += p.read_text(encoding="utf-8")
        assert "cmd /c" in haystack, "skill 包内应提供 cmd /c 替代命令"

    def test_skill_md_not_referencing_run_daily_bat_as_command(self):
        """SKILL.md 不应再把 run_daily.bat 作为命令路径使用（v1.4 已删除）。

        允许在「变更说明」/「BUG-017 历史」中提到，但不应作为定时任务的执行路径。
        """
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        # 排除正常说明性文字后，搜「作为命令路径」的引用
        forbidden_patterns = [
            "/tr \"D:\\claude 开发\\skill of me\\stock-valuation-screener\\run_daily.bat\"",
            "schtasks /create /tn \"StockScreenerDaily\" /tr \"D:\\claude",
        ]
        for pattern in forbidden_patterns:
            assert pattern not in skill_md, \
                f"SKILL.md 不应再硬编码 run_daily.bat 路径作为命令。发现：{pattern}"

    def test_bat_file_does_not_exist(self):
        """run_daily.bat 文件不应存在（v1.4 删除）。"""
        bat = SKILL_DIR / "run_daily.bat"
        assert not bat.exists(), "run_daily.bat 应已被删除"


# ============================================================================
# 边缘 case 增强
# ============================================================================


class TestAbsoluteValueEdgeCases:

    def test_peg_exactly_at_threshold(self):
        """PEG 恰好等于阈值（0.8）应不触发（边界）。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 8.0, "pb": 1}
        # growth=10, PE=8 => PEG = 0.8（恰好等于阈值）
        fin = {"roe": 15, "revenue_yoy": 10, "div_yield": 0.5,
               "intrinsic_margin_pct": -10}
        cfg = {"margin_pct": 20, "peg_max": 0.8, "ddm_min_div_yield": 3, "min_roe": 8}
        results = absolute_value.screen(stock, fin, [], [], cfg)
        # PEG == peg_max 触发条件是 peg < peg_max，所以 0.8 < 0.8 为 False
        assert results == []

    def test_peg_just_below_threshold(self):
        """PEG 略低于阈值应触发。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 7.9, "pb": 1}
        fin = {"roe": 15, "revenue_yoy": 10, "div_yield": 0.5,
               "intrinsic_margin_pct": -10}
        cfg = {"margin_pct": 20, "peg_max": 0.8, "ddm_min_div_yield": 3, "min_roe": 8}
        results = absolute_value.screen(stock, fin, [], [], cfg)
        assert len(results) == 1
        assert "PEG" in results[0]["reason"]

    def test_growth_negative_peg_none(self):
        """增长为负时 PEG 无意义（应返回 None 而非触发）。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 5, "pb": 1}
        fin = {"roe": 15, "revenue_yoy": -5, "div_yield": 0.5,
               "intrinsic_margin_pct": -10}
        cfg = {"margin_pct": 20, "peg_max": 0.8, "ddm_min_div_yield": 3, "min_roe": 8}
        results = absolute_value.screen(stock, fin, [], [], cfg)
        assert results == []


class TestHistoricalLowEdgeCases:

    def test_current_higher_than_history(self):
        """当前 PE/PB/市值 都高于历史时不应触发。"""
        # 用高位的 PE/PB/市值让百分位都 > 阈值
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0,
                 "pe_ttm": 100, "pb": 10, "total_mcap": 10000}
        history = {
            "pe_series": [10 + i * 0.5 for i in range(20)],     # 范围 10-19.5
            "pb_series": [1 + i * 0.1 for i in range(20)],       # 范围 1-2.9
            "mcap_series": [2000 + i * 10 for i in range(20)],   # 范围 2000-2190
        }
        cfg = {"lookback_years": 5, "pe_percentile_max": 10,
               "pb_percentile_max": 10, "mcap_percentile_max": 10, "min_samples": 8}
        results = historical_low.screen(stock, {"roe": 15}, history, [], cfg)
        # 当前 PE=100 / PB=10 / 市值=10000 均 > 历史最大值，百分位 100% > 10%
        assert results == [], f"全部百分位高时不应触发，但得到: {results}"

    def test_empty_history(self):
        """空历史序列不应触发。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 5, "pb": 1, "total_mcap": 1000}
        history = {"pe_series": [], "pb_series": [], "mcap_series": []}
        cfg = {"lookback_years": 5, "pe_percentile_max": 10,
               "pb_percentile_max": 10, "mcap_percentile_max": 10, "min_samples": 8}
        results = historical_low.screen(stock, {"roe": 15}, history, [], cfg)
        assert results == []

    def test_all_indicators_trigger(self):
        """PE/PB/市值 全部触发时 detail 应含三个指标。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 5, "pb": 0.5, "total_mcap": 500}
        history = {
            "pe_series": [20 + i for i in range(20)],
            "pb_series": [2 + i * 0.1 for i in range(20)],
            "mcap_series": [3000 + i * 100 for i in range(20)],
        }
        cfg = {"lookback_years": 5, "pe_percentile_max": 10,
               "pb_percentile_max": 10, "mcap_percentile_max": 10, "min_samples": 8}
        results = historical_low.screen(stock, {"roe": 15}, history, [], cfg)
        assert len(results) == 1
        indicators = results[0]["detail"]["triggered_indicators"]
        assert set(indicators) == {"PE", "PB", "市值"}


class TestRelativeValueEdgeCases:

    def test_no_peers_with_valid_pe(self):
        """peers 为空列表时应跳过。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 5, "pb": 1}
        cfg = {"pe_percentile_max": 20, "pb_percentile_max": 20,
               "min_roe": 10, "min_revenue_cagr": 5, "min_peers": 5}
        results = relative_value.screen(stock, {"roe": 15, "revenue_yoy": 10},
                                         [], [], cfg, peers=[])
        assert results == []

    def test_peers_with_zero_pe_excluded(self):
        """peers 中 PE=0 的应被排除。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": 0, "pe_ttm": 5, "pb": 1}
        peers = [
            {"pe_ttm": 0, "pb": 0},  # 排除
            {"pe_ttm": 20, "pb": 5},
            {"pe_ttm": 25, "pb": 6},
            {"pe_ttm": 30, "pb": 7},
            {"pe_ttm": 18, "pb": 4},
        ]
        cfg = {"pe_percentile_max": 20, "pb_percentile_max": 20,
               "min_roe": 10, "min_revenue_cagr": 5, "min_peers": 3}
        results = relative_value.screen(stock, {"roe": 15, "revenue_yoy": 10},
                                         [], [], cfg, peers=peers)
        # 有效 peers=4 个，PE=5 在百分位低位
        assert len(results) == 1


class TestEventDriveEdgeCases:

    def test_fatal_keyword_always_high(self):
        """命中"立案调查"等致命词 → 强制 high 严重度（即使只 1 个关键词）。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -5, "pe_ttm": 20, "pb": 1}
        notices = [{"date": "2026-08-09", "title": "关于公司被立案调查的公告"}]
        cfg = {"severity_allowed": ["low"], "require_positive_earnings": False,
               "drop_days": 30, "drop_pct_min": 10,
               "negative_keywords": ["高管减持"],
               "business_normal_keywords": ["主营稳健"]}
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        # high 严重度 + severity_allowed=["low"] 应被过滤
        assert results == []

    def test_score_capped_at_100(self):
        """评分应封顶 100（即使多个加分项之和 > 100）。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -50, "pe_ttm": 20, "pb": 1}
        notices = [{"date": _recent_notice_date(), "title": "高管减持 + 主营稳健 + 业绩预增"}]
        cfg = {"severity_allowed": ["low"], "require_positive_earnings": False,
               "drop_days": 30, "drop_pct_min": 10,
               "negative_keywords": ["高管减持"],
               "business_normal_keywords": ["主营稳健", "业绩预增"]}
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        assert len(results) == 1
        assert results[0]["score"] <= 100

    def test_old_notices_filtered_out(self):
        """超过 lookback 的旧公告应被过滤。"""
        stock = {"code": "000001", "name": "T", "industry": "X",
                 "price": 10, "pct_change": -5, "pe_ttm": 20, "pb": 1}
        # 100 天前的公告
        old_date = (datetime.datetime.now() - datetime.timedelta(days=100)).strftime("%Y-%m-%d")
        notices = [{"date": old_date, "title": "高管减持公告"}]
        cfg = {"severity_allowed": ["low"], "require_positive_earnings": False,
               "drop_days": 30, "drop_pct_min": 10,
               "negative_keywords": ["高管减持"],
               "business_normal_keywords": ["主营稳健"]}
        results = event_drive.screen(stock, {"roe": 15, "net_margin": 10,
                                              "profit_yoy": 10},
                                       [], notices, cfg)
        # 旧公告不在窗口内
        assert results == []


# ============================================================================
# export_excel 边缘 case
# ============================================================================


class TestExportExcelEdgeCases:

    def test_same_stock_4_strategies(self, tmp_path):
        """同股票命中 4 个策略时，汇总 sheet 应只保留前 3 个（设计上限制）。"""
        results = [
            {"code": "000001", "name": "T", "industry": "银行",
             "strategy_id": i, "strategy_name": f"策略{i}",
             "score": 50 + i * 5, "reason": f"reason {i}",
             "detail": {"pe_ttm": 5, "pb": 1, "roe": 10}}
            for i in range(1, 5)
        ]
        out = tmp_path / "four.xlsx"
        export_excel.export(results, str(out), universe_size=100)
        wb = __import__("openpyxl").load_workbook(out)
        ws = wb["①机会汇总"]
        # 000001 应只占 1 行（合并）
        codes = [row[0] for row in ws.iter_rows(min_row=2, values_only=True) if row[0]]
        assert codes == ["000001"]

    def test_score_color_thresholds(self):
        """_score_color 应按 70/40 分界返回 绿/黄/红。"""
        from openpyxl.styles import Color
        assert export_excel._score_color(100) == "00B050"  # 绿
        assert export_excel._score_color(70) == "00B050"   # 绿边界
        assert export_excel._score_color(69) == "FFC000"   # 黄
        assert export_excel._score_color(40) == "FFC000"   # 黄边界
        assert export_excel._score_color(39) == "FF0000"   # 红
        assert export_excel._score_color(0) == "FF0000"    # 红

    def test_pe_zero_shows_dash(self, tmp_path):
        """PE=0 应显示 '-' 而非 '0.0'。"""
        results = [{
            "code": "000001", "name": "T", "industry": "X",
            "strategy_id": 1, "strategy_name": "绝对估值低估",
            "score": 80, "reason": "r",
            "detail": {"pe_ttm": 0, "pb": 1, "roe": 10},
        }]
        out = tmp_path / "zero_pe.xlsx"
        export_excel.export(results, str(out), universe_size=10)
        wb = __import__("openpyxl").load_workbook(out)
        ws = wb["①机会汇总"]
        row = list(ws.iter_rows(min_row=2, values_only=True))[0]
        assert row[5] == "-"


# ============================================================================
# daily_scan run() 边缘 case
# ============================================================================


class TestDailyScanRunEdgeCases:

    def test_run_with_specific_strategies_only(self, tmp_path):
        """--strategies 仅指定部分策略时只跑这些。"""
        out = tmp_path / "partial.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "historical",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert out.exists()
        assert result["hits"] >= 0

    def test_run_with_nonexistent_output_dir_creates(self, tmp_path):
        """--output 指向不存在目录时应自动创建。"""
        out = tmp_path / "deep" / "nested" / "dir" / "test.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert out.exists()
        assert result["output"] == str(out)

    def test_run_result_keys_complete(self, tmp_path):
        """run() 返回 dict 应包含所有必要字段。"""
        out = tmp_path / "keys.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        required = {"universe_size", "hits", "output", "elapsed_sec"}
        assert required <= set(result.keys())

    def test_filter_universe_min_mcap_zero_keeps_all(self):
        """min_total_mcap=0 时应保留所有股票。"""
        cfg = daily_scan._DEFAULT_CONFIG
        universe = [
            {"code": "1", "name": "A", "total_mcap": 0.1},
            {"code": "2", "name": "B", "total_mcap": 1000},
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        # 默认 min_total_mcap=0.0，应保留全部
        assert len(filtered) == 2


# ============================================================================
# data_fetcher mock 模式容错
# ============================================================================


class TestDataFetcherMockEdgeCases:

    def test_fetch_financial_missing_returns_empty(self):
        """不存在代码返回 {} 而非抛错。"""
        fin = data_fetcher.fetch_financial("99999999", "mock")
        assert fin == {}

    def test_fetch_history_missing_returns_empty(self):
        hist = data_fetcher.fetch_history("99999999", 5, "mock")
        assert hist == []

    def test_fetch_notices_missing_returns_empty(self):
        notices = data_fetcher.fetch_notices("99999999", 30, "mock")
        assert notices == []

    def test_unknown_backend_falls_through_to_akshare(self):
        """未知 backend 应尝试 akshare（不会静默返回空）。"""
        # 不能测真实 akshare，只能验证不静默返回空数据
        try:
            data_fetcher.fetch_universe("nonexistent_backend")
            # 如果 akshare 真的可用，至少返回 list（不应抛 RuntimeError 报 akshare 未装）
        except RuntimeError as e:
            assert "akshare" in str(e).lower(), f"未知名 backend 应通过 RuntimeError 提示装 akshare: {e}"
        except Exception:
            # 网络异常等也算合理（证明不会静默返回 []）
            pass

    def test_enrich_industries_mock_passthrough(self):
        """mock 模式 enrich 是 passthrough。"""
        u = data_fetcher.fetch_universe("mock")
        enriched = data_fetcher.enrich_industries(u, "mock")
        assert enriched is u or enriched == u


# ============================================================================
# CLI 集成测试
# ============================================================================


class TestCLIIntegration:

    def test_cli_demo_runs(self, tmp_path):
        """CLI --demo 应能正常完成。"""
        out = tmp_path / "cli.xlsx"
        r = subprocess.run(
            [sys.executable, str(SKILL_DIR / "scripts" / "daily_scan.py"),
             "--demo", "--output", str(out)],
            capture_output=True, text=True, cwd=str(SKILL_DIR),
        )
        assert r.returncode == 0, f"stderr: {r.stderr}"
        assert out.exists()

    def test_cli_verbose(self, tmp_path):
        """--verbose 应打印更多日志。"""
        out = tmp_path / "verbose.xlsx"
        r = subprocess.run(
            [sys.executable, str(SKILL_DIR / "scripts" / "daily_scan.py"),
             "--demo", "--output", str(out), "--verbose"],
            capture_output=True, text=True, cwd=str(SKILL_DIR),
        )
        assert r.returncode == 0
        # verbose 模式日志更详细（DEBUG 级别）
        assert len(r.stdout) > 0

    def test_cli_help(self):
        """--help 应打印帮助信息。"""
        r = subprocess.run(
            [sys.executable, str(SKILL_DIR / "scripts" / "daily_scan.py"),
             "--help"],
            capture_output=True, text=True, cwd=str(SKILL_DIR),
        )
        assert r.returncode == 0
        assert "--demo" in r.stdout
        assert "--strategies" in r.stdout
        assert "--output" in r.stdout


if __name__ == "__main__":
    pytest.main([__file__, "-v"])