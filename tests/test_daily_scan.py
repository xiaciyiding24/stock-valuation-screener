#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""daily_scan.py 端到端测试。

覆盖：
- 完整 demo 流程
- 仅指定策略
- 输出文件存在性
- universe 过滤（ST / 停牌 / 市值过小）
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import daily_scan
from datetime import datetime
from datetime import timedelta


class TestDemoMode:
    def test_demo_end_to_end(self, tmp_path):
        """demo 模式端到端流程。"""
        out = tmp_path / "demo.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out),
            "verbose": False,
        })()
        result = daily_scan.run(args)
        assert out.exists()
        assert result["hits"] >= 0
        assert result["output"] == str(out)
        assert result["universe_size"] > 0

    def test_specific_strategies(self, tmp_path):
        """仅跑指定策略时输出应只含这些策略。"""
        out = tmp_path / "specific.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "absolute",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert out.exists()
        # 命中应只来自策略 ①
        from openpyxl import load_workbook
        wb = load_workbook(out)
        # v2.0 起 ExcelReporter 的机会汇总 sheet 无 ① 前缀
        ws = wb["机会汇总"]
        trigger_types = [str(r[3]) for r in ws.iter_rows(min_row=2, values_only=True) if r[0]]
        for t in trigger_types:
            assert "1" in t, f"非策略①命中: {t}"

    def test_universe_filter_st(self):
        """ST 股应被过滤。"""
        cfg = daily_scan._load_config()
        universe = [
            {"code": "000001", "name": "正常股票", "st": False, "total_mcap": 100},
            {"code": "000002", "name": "ST 股", "st": True, "total_mcap": 100},
            {"code": "000003", "name": "*ST 股", "st": True, "total_mcap": 100},
        ]
        cfg["universe"]["exclude_st"] = True
        filtered = daily_scan._filter_universe(universe, cfg)
        assert len(filtered) == 1
        assert filtered[0]["code"] == "000001"

    def test_universe_filter_suspended(self):
        """停牌股应被过滤。"""
        cfg = daily_scan._load_config()
        universe = [
            {"code": "000001", "name": "正常", "suspend": False, "total_mcap": 100},
            {"code": "000002", "name": "停牌", "suspend": True, "total_mcap": 100},
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        assert len(filtered) == 1
        assert filtered[0]["code"] == "000001"

    def test_universe_filter_min_mcap(self):
        """市值过小应被过滤。"""
        cfg = daily_scan._load_config()
        cfg["universe"]["min_total_mcap"] = 50.0
        universe = [
            {"code": "000001", "name": "大盘", "total_mcap": 100},
            {"code": "000002", "name": "小盘", "total_mcap": 10},
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        assert len(filtered) == 1
        assert filtered[0]["code"] == "000001"

    def test_universe_filter_industry(self):
        """行业包含/排除过滤。"""
        cfg = daily_scan._load_config()
        cfg["universe"]["include_industries"] = ["银行"]
        universe = [
            {"code": "000001", "name": "银行A", "industry": "银行", "total_mcap": 100},
            {"code": "000002", "name": "白酒A", "industry": "白酒", "total_mcap": 100},
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        assert len(filtered) == 1
        assert filtered[0]["code"] == "000001"

    def test_universe_filter_new_ipo(self):
        """上市未满 N 天的次新股应被过滤。"""
        cfg = daily_scan._load_config()
        cfg["universe"]["exclude_new_ipo_days"] = 365
        recent_ipo = (datetime.now() - timedelta(days=30)).isoformat()
        old_ipo = (datetime.now() - timedelta(days=400)).isoformat()
        universe = [
            {"code": "000001", "name": "老股", "total_mcap": 100, "ipo_date": old_ipo},
            {"code": "000002", "name": "次新股", "total_mcap": 100, "ipo_date": recent_ipo},
            {"code": "000003", "name": "无IPO日期", "total_mcap": 100},  # 无 ipo_date 不过滤
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        codes = [s["code"] for s in filtered]
        assert "000001" in codes, "老股应保留"
        assert "000002" not in codes, "次新股应过滤"
        assert "000003" in codes, "无 IPO 日期不应对滤"

    def test_universe_filter_new_ipo_disabled(self):
        """exclude_new_ipo_days=0 时不过滤次新股。"""
        cfg = daily_scan._load_config()
        cfg["universe"]["exclude_new_ipo_days"] = 0
        recent_ipo = (datetime.now() - timedelta(days=30)).isoformat()
        universe = [
            {"code": "000001", "name": "老股", "total_mcap": 100, "ipo_date": recent_ipo},
        ]
        filtered = daily_scan._filter_universe(universe, cfg)
        assert len(filtered) == 1


class TestIndustryGrouping:

    def test_group_by_industry(self):
        """按行业分组。"""
        universe = [
            {"code": "000001", "industry": "银行"},
            {"code": "000002", "industry": "银行"},
            {"code": "000003", "industry": "白酒"},
            {"code": "000004", "industry": ""},  # 应归到"未知"
        ]
        groups = daily_scan._group_by_industry(universe)
        assert len(groups["银行"]) == 2
        assert len(groups["白酒"]) == 1
        assert len(groups["未知"]) == 1


class TestRunResult:
    def test_run_returns_dict(self, tmp_path):
        """run() 返回 dict 含必要字段。"""
        out = tmp_path / "test.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None, "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert "universe_size" in result
        assert "hits" in result
        assert "output" in result
        assert "elapsed_sec" in result


class TestV320Enhancements:
    """v3.2 功能强化回归测试。"""

    def test_quant_signal_is_wired(self, monkeypatch):
        """量化信号此前因缺少 import 被静默吞掉，必须进入分析结果。"""
        import data_fetcher
        monkeypatch.setattr(
            daily_scan.data_fetcher, "fetch_stock_fund_flow",
            lambda *a, **k: [],
        )
        stock = data_fetcher.fetch_universe("mock")[0]
        task = daily_scan._scan_one_stock(
            stock, daily_scan._load_config(), [], {}, "mock")
        assert task["error"] is None
        assert task["analysis"] is not None
        assert "quant" in task["analysis"]

    def test_data_validator_is_wired(self):
        """异常字段应被校验器捕获并随任务返回。"""
        import data_fetcher
        stock = dict(data_fetcher.fetch_universe("mock")[0])
        stock["pe_ttm"] = 2000.0  # 超过 PE 异常阈值
        task = daily_scan._scan_one_stock(
            stock, daily_scan._load_config(), [], {}, "mock")
        assert task["error"] is None
        assert any("PE" in w for w in task["validation_warnings"])

    def test_doctor_reports_recommended_command(self, capsys):
        """环境自检应给出建议命令，且不执行扫描。"""
        assert daily_scan.run_doctor() in (0, 1)
        out = capsys.readouterr().out
        assert "环境自检" in out
        assert "建议命令" in out


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
