#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2.3.0 回归测试套件。

聚焦两大新功能 + 全项目烟囱测试：
- 热门板块估值便宜股分析（hot_sector.compute_bargain_score / analyze_hot_sector_bargains）
- 净值便宜板块分析（nav_discount.*）
- daily_scan 集成 / 四报告端 nav_sector 接线
- 烟囱测试：全项目编译无警告 + 无裸 except
"""
import json
import re
import sys
import warnings
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import strategies_hot_sector as hot_sector
import strategies_nav_discount as nav_discount
from strategies_hot_sector import SectorHeatStats
from strategies_hot_sector import compute_bargain_score
from strategies_hot_sector import analyze_hot_sector_bargains
from strategies_hot_sector import full_hot_sector_analysis
from strategies_hot_sector import _median
from strategies_nav_discount import extract_sector_from_etf_name
from strategies_nav_discount import group_etfs_by_sector
from strategies_nav_discount import analyze_nav_discount_sectors
from strategies_nav_discount import full_nav_discount_analysis


# ============================================================
# 测试数据夹具
# ============================================================

def _stock(code, name, industry, pe, pb, mcap_yi, pct=0.0):
    """构造个股快照（total_mcap 单位：元，与主流程口径一致）。"""
    return {
        "code": code, "name": name, "industry": industry,
        "pe_ttm": pe, "pb": pb,
        "total_mcap": mcap_yi * 1e8, "pct_change": pct,
    }


def _peers():
    """电子板块 5 只成分股：PE 中位数 30，PB 中位数 3.0。"""
    return [
        _stock("1", "便宜股A", "电子", 15, 1.5, 800),     # 深便宜
        _stock("2", "便宜股B", "电子", 25, 2.5, 300),     # 温和便宜
        _stock("3", "中位股", "电子", 30, 3.0, 200),      # 中位
        _stock("4", "贵的股", "电子", 45, 4.5, 150),      # 偏贵
        _stock("5", "追高股", "电子", 15, 1.5, 800, pct=9.8),  # 便宜但追高
    ]


def _etf(code, name, discount, volume, etf_type=""):
    return {"code": code, "name": name, "discount_rate": discount,
            "volume": volume, "type": etf_type,
            "price": 1.0, "iopv": 1.0}


# ============================================================
# 1. 热门板块估值便宜股：compute_bargain_score
# ============================================================

class TestBargainScore:
    def test_deep_discount_high_score(self):
        """PE/PB 显著低于板块中位数 → 便宜分高。"""
        info = compute_bargain_score(_peers()[0], _peers())
        assert info["eligible"] is True
        assert info["cheap_score"] >= 70
        assert info["pe_dev_pct"] < 0
        assert info["pb_dev_pct"] < 0

    def test_expensive_stock_low_score(self):
        """估值高于板块中位 → PE/PB 折价分为 0。"""
        info = compute_bargain_score(_peers()[3], _peers())
        assert info["cheap_score"] < 50
        assert info["pe_dev_pct"] > 0

    def test_invalid_pe_not_eligible(self):
        """亏损股（PE<=0）不参与评分。"""
        bad = _stock("9", "亏损股", "电子", -5, 1.0, 100)
        info = compute_bargain_score(bad, _peers())
        assert info["eligible"] is False
        assert info["cheap_score"] == 0.0
        assert info["reason"]

    def test_chase_risk_penalized(self):
        """当日涨幅 ≥9% 标记追高风险且扣追高分。"""
        cheap_low_rise = compute_bargain_score(_peers()[0], _peers())
        chase = compute_bargain_score(_peers()[4], _peers())
        assert chase["chase_risk"] is True
        assert cheap_low_rise["chase_risk"] is False
        assert chase["cheap_score"] < cheap_low_rise["cheap_score"]

    def test_median_helper(self):
        assert _median([]) == 0.0
        assert _median([1, 2, 3]) == 2
        assert _median([1, 2, 3, 4]) == 2.5


# ============================================================
# 2. 热门板块估值便宜股：analyze_hot_sector_bargains
# ============================================================

class TestAnalyzeBargains:
    def test_finds_cheap_stocks_in_hot_sectors(self):
        hot = [SectorHeatStats(sector="电子", heat_score=80.0)]
        hits = analyze_hot_sector_bargains(_peers(), hot, top_per=5, min_score=0.0)
        assert len(hits) >= 2
        assert all(h["sector"] == "电子" for h in hits)
        assert all(h["heat_score"] == 80.0 for h in hits)
        # 按便宜分降序
        scores = [h["cheap_score"] for h in hits]
        assert scores == sorted(scores, reverse=True)

    def test_min_score_filter(self):
        hot = [SectorHeatStats(sector="电子", heat_score=80.0)]
        hits = analyze_hot_sector_bargains(_peers(), hot, top_per=5, min_score=95.0)
        assert hits == []

    def test_top_per_limit(self):
        hot = [SectorHeatStats(sector="电子", heat_score=80.0)]
        hits = analyze_hot_sector_bargains(_peers(), hot, top_per=1, min_score=0.0)
        assert len(hits) == 1

    def test_small_sector_skipped(self):
        """板块内不足 2 只成分股 → 无法对比，跳过。"""
        hot = [SectorHeatStats(sector="独苗", heat_score=80.0)]
        hits = analyze_hot_sector_bargains(
            [_stock("1", "独苗股", "独苗", 10, 1.0, 100)], hot, min_score=0.0)
        assert hits == []

    def test_full_analysis_contains_bargains(self):
        """full_hot_sector_analysis 返回值应含 bargains 键。"""
        heat = [{"sector": "电子", "pct_change": 3.0, "turnover_rate": 4.0,
                 "up_count": 10, "down_count": 2, "leader_stock": "便宜股A"}]
        flow = [{"sector": "电子", "main_net_inflow": 5e8, "main_net_pct": 4.0}]
        full = full_hot_sector_analysis(heat, flow, _peers(),
                                        undervalued_results=[],
                                        top_n=5, min_heat_score=0.0)
        assert "bargains" in full
        assert isinstance(full["bargains"], list)


# ============================================================
# 3. 净值便宜板块：板块提取与归组
# ============================================================

class TestSectorExtraction:
    @pytest.mark.parametrize("name,expected", [
        ("芯片ETF", "半导体"),
        ("半导体ETF", "半导体"),
        ("券商ETF", "证券"),
        ("证券ETF", "证券"),
        ("房地产ETF", "房地产"),
        ("地产ETF龙头", "房地产"),
        ("人工智能AI ETF", "人工智能"),
        ("创新药ETF", "医药"),      # 长词优先 + 同义词归一
        ("新能源车ETF", "汽车"),
        ("纳指ETF", ""),            # 跨境无法识别板块
        ("", ""),
    ])
    def test_extract(self, name, expected):
        assert extract_sector_from_etf_name(name) == expected

    def test_group_excludes_non_sector_types(self):
        etfs = [
            _etf("1", "医药ETF", -1.0, 100000),
            _etf("2", "银华日利货币ETF", 0.0, 100000, "货币"),
            _etf("3", "国债ETF", 0.0, 100000, "债券"),
            _etf("4", "黄金ETF", 0.0, 100000, "商品"),
            _etf("5", "纳指ETF", 0.0, 100000, "跨境"),
            _etf("6", "无法识别名称", 0.0, 100000),
        ]
        groups = group_etfs_by_sector(etfs)
        assert set(groups.keys()) == {"医药"}
        assert len(groups["医药"]) == 1


# ============================================================
# 4. 净值便宜板块：分析与交叉
# ============================================================

class TestNavDiscountAnalysis:
    def test_discount_sector_identified(self):
        etfs = [
            _etf("1", "医药ETF", -1.2, 500000),
            _etf("2", "医疗ETF", -0.8, 300000),
        ]
        res = analyze_nav_discount_sectors(etfs)
        assert len(res) == 1
        s = res[0]
        assert s["sector"] == "医药"
        assert s["etf_count"] == 2
        assert s["avg_discount"] == pytest.approx(-1.0, abs=0.01)
        assert s["max_discount"] == pytest.approx(-1.2, abs=0.01)
        assert s["signal"] == "深度净值折价"
        assert 0 <= s["nav_score"] <= 100
        assert s["best_etf_code"] == "1"
        assert s["reason"]

    def test_premium_sector_excluded(self):
        etfs = [_etf("1", "白酒ETF", 0.8, 500000),
                _etf("2", "食品饮料ETF", 0.4, 300000)]
        assert analyze_nav_discount_sectors(etfs) == []

    def test_sorted_by_discount_depth(self):
        etfs = [
            _etf("1", "医药ETF", -1.5, 500000),
            _etf("2", "军工ETF", -0.6, 500000),
        ]
        res = analyze_nav_discount_sectors(etfs)
        assert [s["sector"] for s in res] == ["医药", "军工"]

    def test_low_volume_filtered(self):
        etfs = [_etf("1", "医药ETF", -2.0, 10)]  # 成交量不足
        res = analyze_nav_discount_sectors(etfs, cfg={"min_volume": 100000})
        assert res == []

    def test_deep_discount_only_trigger(self):
        """平均折价未达标但存在深折价 ETF → 局部深折价信号。"""
        etfs = [
            _etf("1", "半导体ETF", -1.2, 500000),
            _etf("2", "芯片ETF", 0.3, 500000),   # 芯片归一到半导体，同板块
        ]
        res = analyze_nav_discount_sectors(etfs)
        assert len(res) == 1
        assert res[0]["signal"] == "局部深折价"

    def test_full_analysis_cross_with_hot(self):
        etfs = [
            _etf("1", "人工智能ETF", -1.4, 500000),
            _etf("2", "医药ETF", -1.2, 500000),
        ]
        res = full_nav_discount_analysis(etfs, hot_sector_names=["人工智能"])
        assert res["summary"]["sector_count"] == 2
        assert res["summary"]["cross_count"] == 1
        ai = next(s for s in res["nav_sectors"] if s["sector"] == "人工智能")
        assert ai["is_hot"] is True
        assert ai["signal"] == "热门+净值折价双重信号"
        assert [c["sector"] for c in res["cross_sectors"]] == ["人工智能"]

    def test_empty_input(self):
        res = full_nav_discount_analysis([], hot_sector_names=["电子"])
        assert res["nav_sectors"] == []
        assert res["summary"]["sector_count"] == 0

    def test_sample_etf_json_valid(self):
        """sample/etf.json 应可解析且含折价样本。"""
        p = SKILL_DIR / "sample" / "etf.json"
        assert p.exists(), "v2.3 应提供 sample/etf.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert len(data) >= 20
        res = analyze_nav_discount_sectors(data)
        assert len(res) >= 3, "样本数据应能产出多个净值便宜板块"


# ============================================================
# 5. daily_scan 集成
# ============================================================

class TestDailyScanIntegration:
    def test_default_config_has_nav_sector(self):
        import daily_scan
        cfg = daily_scan._DEFAULT_CONFIG
        assert "nav_sector" in cfg
        assert cfg["nav_sector"]["enabled"] is True
        assert cfg["nav_sector"]["avg_discount_threshold"] < 0
        assert "bargain_top_per_sector" in cfg["hot_sector"]
        assert "min_bargain_score" in cfg["hot_sector"]

    def test_demo_run_returns_nav_fields(self, tmp_path):
        import daily_scan
        out = tmp_path / "v230.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": None,
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        for key in ("hot_bargains", "nav_cheap_sectors", "nav_cross_sectors",
                    "nav_sector"):
            assert key in result, f"返回值缺 {key}"
        assert result["hot_bargains"] > 0, "mock 数据应产出热门板块便宜股"
        assert result["nav_cheap_sectors"] > 0, "sample/etf.json 应产出净值便宜板块"
        assert result["nav_sector"]["summary"]["etf_scanned"] > 0

    def test_strategy_filter_excludes_nav(self, tmp_path):
        """--strategies absolute 时不做净值便宜板块分析。"""
        import daily_scan
        out = tmp_path / "v230_abs.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "absolute",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result["nav_sector"] is None
        assert result["nav_cheap_sectors"] == 0

    def test_strategy_nav_alone(self, tmp_path):
        """--strategies nav 单独跑应产出净值便宜板块。"""
        import daily_scan
        out = tmp_path / "v230_nav.xlsx"
        args = type("Args", (), {
            "demo": True, "strategies": "nav",
            "output": str(out), "verbose": False,
        })()
        result = daily_scan.run(args)
        assert result["nav_cheap_sectors"] > 0
        assert result["hits"] == 0  # 不跑个股策略


# ============================================================
# 6. 报告端接线（Excel/Word/PPT/HTML nav_sector 参数）
# ============================================================

class TestReportersNavSector:
    @pytest.fixture()
    def nav_data(self):
        etfs = [_etf("1", "医药ETF", -1.4, 500000),
                _etf("2", "医疗ETF", -0.9, 300000)]
        return full_nav_discount_analysis(etfs)

    @pytest.fixture()
    def hot_data(self):
        return {
            "hot_sectors": [{"sector": "电子", "heat_score": 80.0,
                             "heat_level": "极热", "signal": "持续火热",
                             "main_net_inflow": 5e8, "main_net_pct": 4.0,
                             "pct_change": 3.0, "turnover_rate": 4.0,
                             "leader_stock": "便宜股A"}],
            "leaders": {}, "cross_hits": [],
            "bargains": [{
                "sector": "电子", "code": "1", "name": "便宜股A",
                "cheap_score": 82.0, "pe_ttm": 15.0, "pb": 1.5,
                "pe_dev_pct": -50.0, "pb_dev_pct": -50.0,
                "total_mcap_yi": 800.0, "chase_risk": False,
                "reason": "PE 折价",
            }],
            "signals": [],
        }

    def test_excel_nav_sheet(self, tmp_path, nav_data, hot_data):
        from reports_excel_reporter import ExcelReporter
        out = tmp_path / "nav.xlsx"
        ExcelReporter().build([], output_path=str(out), include_charts=False,
                              hot_sector=hot_data, nav_sector=nav_data)
        from openpyxl import load_workbook
        wb = load_workbook(out)
        assert "⑭净值便宜板块" in wb.sheetnames
        assert "⑬热门板块" in wb.sheetnames
        ws = wb["⑬热门板块"]
        text = " ".join(str(c.value or "") for row in ws.iter_rows() for c in row)
        assert "估值便宜股" in text
        assert "便宜股A" in text

    def test_word_nav_section(self, tmp_path, nav_data, hot_data):
        docx = pytest.importorskip("docx")
        from reports_word_reporter import WordReporter
        out = tmp_path / "nav.docx"
        WordReporter().build([], output_path=str(out), include_charts=False,
                             hot_sector=hot_data, nav_sector=nav_data)
        doc = docx.Document(out)
        heads = [p.text for p in doc.paragraphs
                 if p.style.name.startswith("Heading")]
        assert any("净值便宜板块" in h for h in heads)
        assert any("便宜股" in h for h in heads)

    def test_ppt_nav_page(self, tmp_path, nav_data, hot_data):
        pytest.importorskip("pptx")
        from reports_ppt_reporter import PPTReporter
        out = tmp_path / "nav.pptx"
        PPTReporter().build([], output_path=str(out), include_charts=False,
                            hot_sector=hot_data, nav_sector=nav_data)
        from pptx import Presentation
        prs = Presentation(out)
        texts = []
        for s in prs.slides:
            for sh in s.shapes:
                if sh.has_text_frame:
                    texts.append(sh.text_frame.text)
        joined = "\n".join(texts)
        assert "净值便宜板块" in joined
        assert "热门板块估值便宜股" in joined

    def test_html_nav_panel(self, tmp_path, nav_data, hot_data):
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "nav.html"
        HTMLReporter().build([], output_path=str(out),
                             hot_sector=hot_data, nav_sector=nav_data)
        html = Path(out).read_text(encoding="utf-8")
        assert "热门板块估值便宜股（v2.3）" in html
        assert "净值便宜板块（ETF 折价聚合 · v2.3）" in html

    def test_html_without_nav_ok(self, tmp_path):
        """无 nav 数据时 HTML 正常生成（不含面板）。"""
        from reports_html_reporter import HTMLReporter
        out = tmp_path / "plain.html"
        HTMLReporter().build([], output_path=str(out))
        html = Path(out).read_text(encoding="utf-8")
        assert "净值便宜板块（ETF 折价聚合 · v2.3）" not in html


# ============================================================
# 7. 烟囱测试：全项目编译无警告 + 无裸 except
# ============================================================

class TestCompileSmoke:
    def test_all_modules_compile_without_warnings(self):
        """所有 .py 文件必须可编译且无 SyntaxWarning/DeprecationWarning。"""
        failures = []
        count = 0
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            warnings.simplefilter("error", DeprecationWarning)
            for path in sorted(SKILL_DIR.rglob("*.py")):
                count += 1
                try:
                    compile(path.read_text(encoding="utf-8"), str(path), "exec")
                except Exception as e:  # noqa: BLE001
                    failures.append(f"{path.relative_to(SKILL_DIR)}: {e}")
        assert count >= 40, f"应扫描至少 40 个 py 文件，实际 {count}"
        assert not failures, "\n".join(failures)

    def test_no_bare_except_in_active_code(self):
        """活跃代码禁止裸 except（必须指定异常类型）。"""
        pat = re.compile(r"^\s*except\s*:")
        offenders = []
        for path in sorted(SKILL_DIR.rglob("*.py")):
            for i, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                if pat.match(line):
                    offenders.append(f"{path.relative_to(SKILL_DIR)}:{i}")
        assert not offenders, "\n".join(offenders)

    def test_version_consistent(self):
        """SKILL.md frontmatter 版本断言自 v2.6 起移交 test_v260.py（最新测试接管）。"""
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", skill_md, re.M)
        assert m, "SKILL.md frontmatter 缺 version"
