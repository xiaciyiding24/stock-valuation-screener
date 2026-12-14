#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v3.0.0 回归测试套件。

聚焦「知识库/数据库交互 + 专业能力增强」：
- scan_store：SQLite 扫描历史库（幂等入库/查询/单股历史/跨日对比/统计/清理）
- kb_render：扫描结果 → 知识库 Markdown（渲染产物 = 读取端解析契约）
- kb_adapters：十一类知识库适配器（本地 5 类 + ima/dify/notion/yuque/siyuan/flomo）
  含 dify create/update/unchanged 三态、失败隔离、缺凭证明确报错
- kb_sync：目标管理 + bundle 构建 + 状态文件
- kb_reader：读回（股票卡/日报 roundtrip）+ 搜索
- signal_tracker：命中跟踪闭环（达标/失败/观察/数据不足 + 策略通过率）
- kb_cli：write/read/search/query/compare/track/stats/purge CLI
- daily_scan 集成：入库 + 跟踪 + 知识库写入 + save-json payload
- 版本一致性（自 v3.0 起由本文件接管）
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "scripts" / "strategies"))

import daily_scan  # noqa: E402
import knowledge_base_ima_client as ima_client
import knowledge_base_kb_adapters as kb_adapters
import knowledge_base_kb_http as kb_http
import knowledge_base_kb_reader as kb_reader
import knowledge_base_kb_render as kb_render
import knowledge_base_kb_sync as kb_sync
import knowledge_base_scan_store as scan_store
from utils_signal_tracker import format_tracking_summary
from utils_signal_tracker import track_previous_hits


# ============================================================
# 夹具：环境隔离（状态目录 / 数据库 / 凭证全部指向临时目录）
# ============================================================

@pytest.fixture
def iso(tmp_path, monkeypatch):
    """知识库环境隔离：状态目录 + 数据库路径 + 清空联网凭证。"""
    state_dir = tmp_path / "state"
    db_path = tmp_path / "db" / "scan.db"
    monkeypatch.setenv("STOCK_SCREENER_STATE_DIR", str(state_dir))
    monkeypatch.setenv("STOCK_SCREENER_DB_PATH", str(db_path))
    for var in ("DIFY_API_KEY", "DIFY_BASE_URL", "NOTION_TOKEN", "YUQUE_TOKEN",
                "SIYUAN_TOKEN", "SIYUAN_ENDPOINT", "FLOMO_WEBHOOK",
                "IMA_CLIENT_ID", "IMA_API_KEY", "IMA_OPENAPI_CLIENTID",
                "IMA_OPENAPI_APIKEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(ima_client, "_read_file", lambda path: "")
    return {"state": state_dir, "db": str(db_path), "tmp": tmp_path}


def _mk_payload(scan_date=None, prices=True):
    """构造最小扫描 payload（3 股票命中 + 热门板块 + 异动）。"""
    d = scan_date or datetime.date.today().isoformat()
    def _hit(code, name, ind, sid, sname, score, price):
        return {"code": code, "name": name, "industry": ind,
                "strategy_id": sid, "strategy_name": sname, "score": score,
                "price": price if prices else None,
                "reason": f"测试触发 {code}", "detail": {"pe_ttm": 15.0, "pb": 1.5},
                "deviation": {"composite_score": 55.0, "trigger_chain": ["历史 PE 分位 5%"]},
                "risk": {"total_risk": 25.0, "risk_level": "low"}}
    return {
        "scan_date": d, "backend": "mock", "universe_size": 100,
        "results": [
            _hit("600519", "贵州茅台", "白酒", 1, "绝对估值低估", 70, 100.0),
            _hit("000001", "平安银行", "银行", 3, "历史分位低估", 60, 50.0),
            _hit("510300", "沪深300ETF", "", 5, "ETF 折溢价机会", 80, 4.0),
        ],
        "analyses": [{"code": "600519", "name": "贵州茅台", "industry": "白酒",
                      "quant": {"smart_money_score": 66.0,
                                "fund_flow_direction": "净流入",
                                "momentum_signal": "动量向上", "notes": []}}],
        "portfolio": {"hhi_index": 1500.0, "concentration_level": "中度",
                      "health_level": "良", "health_score": 75.0,
                      "weighted_deviation": 55.0, "alerts": []},
        "quality": {"avg_score": 88.0, "by_grade": {"A": 3}},
        "hot_sector": {"hot_sectors": [{"sector": "白酒", "heat_score": 77.0,
                                        "main_net_inflow": 2.5e8, "heat_level": "热门",
                                        "signal": "持续火热", "valuation_level": "低估",
                                        "quadrant": "热门且低估", "leader_stock": "贵州茅台"}],
                       "divergences": []},
        "anomaly": {"alerts": [{"code": "000001", "name": "平安银行",
                                "anomaly_type": "放量异动", "anomaly_score": 61.0,
                                "level": "中", "bottom_score": 50.0,
                                "volume_ratio": 2.5, "turnover_rate": 9.0,
                                "fund_signal": "底部吸筹"}],
                    "fund_monitor": {}, "summary": {"total": 1, "strong": 0,
                                                    "medium": 1, "weak": 0,
                                                    "with_fund_resonance": 1}},
    }


# ============================================================
# 1. scan_store：SQLite 扫描历史库
# ============================================================

class TestScanStore:
    def test_resolve_db_path_env_override(self, iso):
        assert scan_store.resolve_db_path() == iso["db"]

    def test_resolve_db_path_default_user_dir(self, monkeypatch):
        monkeypatch.delenv("STOCK_SCREENER_DB_PATH", raising=False)
        p = scan_store.resolve_db_path()
        assert ".stock-valuation-screener" in p and p.endswith(".db")

    def test_save_and_query_roundtrip(self, iso):
        r = scan_store.save_scan(_mk_payload())
        assert r["hits"] == 3 and r["sectors"] == 1 and r["alerts"] == 1
        rows = scan_store.query_hits()
        assert len(rows) == 3
        top = rows[0]
        assert top["scan_date"] and top["code"].isdigit()

    def test_save_idempotent_same_date(self, iso):
        scan_store.save_scan(_mk_payload())
        scan_store.save_scan(_mk_payload())  # 同日重跑
        assert len(scan_store.query_hits()) == 3
        assert len(scan_store.scan_dates()) == 1

    def test_query_filters(self, iso):
        scan_store.save_scan(_mk_payload())
        assert len(scan_store.query_hits(code="600519")) == 1
        assert len(scan_store.query_hits(strategy="5")) == 1
        assert len(scan_store.query_hits(min_score=75)) == 1
        assert scan_store.query_hits(code="999999") == []
        with pytest.raises(ValueError):
            scan_store.query_hits(strategy="abc")

    def test_stock_history_ordered(self, iso):
        today = datetime.date.today()
        scan_store.save_scan(_mk_payload(scan_date=(today - datetime.timedelta(days=7)).isoformat()))
        scan_store.save_scan(_mk_payload(scan_date=today.isoformat()))
        hist = scan_store.stock_history("600519")
        assert len(hist) == 2
        assert hist[0]["scan_date"] < hist[1]["scan_date"]

    def test_previous_hits_aggregation(self, iso):
        old = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        recent = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=old))
        scan_store.save_scan(_mk_payload(scan_date=recent))
        rows = scan_store.previous_hits(datetime.date.today().isoformat())
        by_code = {r["code"]: r for r in rows}
        assert by_code["600519"]["hit_count"] == 2
        assert by_code["600519"]["first_hit_date"] == old
        assert by_code["600519"]["first_price"] == 100.0

    def test_compare_with_previous(self, iso):
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=yesterday))
        cmp = scan_store.compare_with_previous(
            current_codes={"600519", "000858"},
            current_date=datetime.date.today().isoformat())
        assert cmp["prev_date"] == yesterday
        assert cmp["new"] == ["000858"]
        assert cmp["repeat"] == ["600519"]
        assert cmp["gone"] == ["000001", "510300"]  # ETF 也是命中行

    def test_compare_first_run(self, iso):
        cmp = scan_store.compare_with_previous(current_codes={"600519"})
        assert cmp["prev_date"] is None

    def test_stats(self, iso):
        scan_store.save_scan(_mk_payload())
        s = scan_store.stats()
        assert s["scan_days"] == 1 and s["total_hits"] == 3
        assert s["unique_codes"] == 3
        assert {x["strategy_id"] for x in s["by_strategy"]} == {1, 3, 5}

    def test_purge(self, iso):
        old = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=old))
        scan_store.save_scan(_mk_payload())
        r = scan_store.purge(365)
        assert r["deleted"]["stock_hits"] == 3
        assert len(scan_store.query_hits()) == 3

    def test_num_safety(self):
        assert scan_store._num(None) is None
        assert scan_store._num(float("nan")) is None
        assert scan_store._num("3.5") == 3.5
        assert scan_store._num("abc", 0) == 0


# ============================================================
# 2. kb_render：渲染契约
# ============================================================

class TestKbRender:
    def test_merge_hits_multi_strategy(self):
        results = [
            {"code": "600519", "name": "茅台", "strategy_id": 1, "score": 60,
             "reason": "r1", "detail": {}, "deviation": {}, "risk": {}},
            {"code": "600519", "name": "茅台", "strategy_id": 3, "score": 80,
             "reason": "r3", "detail": {}, "deviation": {}, "risk": {}},
        ]
        merged = kb_render.merge_hits_by_code(results)
        assert len(merged) == 1
        assert merged[0]["score"] == 80      # 取最高分
        assert merged[0]["strategies"] == "1+3"
        assert merged[0]["reason"] == "r3"   # 理由取最高分项

    def test_stock_card_frontmatter_and_sections(self):
        hit = {**_mk_payload()["results"][0], "scan_date": "2026-09-01",
               "strategies": "1", "strategy_name": "绝对估值低估"}
        md = kb_render.render_stock_card(hit, {"quant": {
            "smart_money_score": 66.0, "fund_flow_direction": "净流入",
            "momentum_signal": "动量向上", "notes": ["共振"]}})
        assert md.startswith("---")
        assert "type: stock_card" in md and "code: 600519" in md
        assert "## 估值指标" in md and "## 触发理由" in md
        assert "聪明钱综合分：66.0" in md and "## 量化信号" in md
        assert "不构成投资建议" in md

    def test_fm_escapes_special_chars(self):
        fm = kb_render._fm({"a": "含: 冒号", "b": '含"引号', "c": ["x", "y"]})
        assert '"含: 冒号"' in fm
        assert "c:" in fm and "  - x" in fm

    def test_digest_contains_table_compare_tracking(self):
        payload = _mk_payload()
        merged = kb_render.merge_hits_by_code(payload["results"])
        md = kb_render.render_daily_digest(
            {"scan_date": "2026-09-01", "backend": "mock", "universe_size": 100,
             "portfolio": payload["portfolio"]},
            merged,
            compare={"prev_date": "2026-08-31", "new": ["000858"],
                     "repeat": ["600519"], "gone": ["000001"]},
            tracking={"items": [{"code": "600519", "name": "贵州茅台",
                                 "first_hit_date": "2026-08-18", "days_elapsed": 10,
                                 "first_price": 100.0, "current_price": 108.0,
                                 "return_pct": 8.0, "outcome": "验证达标"}],
                      "summary": {"tracked": 1, "passed": 1, "failed": 0,
                                  "watching": 0, "pass_rate": 100.0}})
        assert "| 代码 | 名称 | 板块 | 策略 | 评分 | PE | PB | ROE | 风险 |" in md
        assert "| 600519 | 贵州茅台" in md
        assert "## 与上一期对比" in md and "🆕 新增命中（1个）" in md
        assert "## 命中跟踪回顾" in md and "验证达标" in md
        assert "HHI 行业集中度" in md

    def test_sector_and_anomaly_notes(self):
        payload = _mk_payload()
        sec = kb_render.render_sector_note(payload["hot_sector"], None, "2026-09-01")
        assert "type: sector_note" in sec and "| 白酒 | 77.0" in sec
        ano = kb_render.render_anomaly_note(payload["anomaly"], "2026-09-01")
        assert "type: anomaly_note" in ano and "底部吸筹" in ano

    def test_moc_wikilinks(self):
        moc = kb_render.render_moc(["2026-09-01"],
                                   kb_render.merge_hits_by_code(_mk_payload()["results"]),
                                   wikilinks=True)
        assert "[[600519-贵州茅台|600519]]" in moc


# ============================================================
# 3. kb_reader：读回契约（roundtrip）
# ============================================================

class TestKbReader:
    def test_stock_card_roundtrip(self):
        hit = {**_mk_payload()["results"][0], "scan_date": "2026-09-01",
               "strategies": "1", "strategy_name": "绝对估值低估"}
        md = kb_render.render_stock_card(hit, {"quant": {
            "smart_money_score": 66.0, "fund_flow_direction": "净流入",
            "momentum_signal": "动量向上", "notes": []}})
        card = kb_reader.parse_stock_card_md(md)
        assert card["code"] == "600519" and card["name"] == "贵州茅台"
        assert card["scan_date"] == "2026-09-01"
        assert card["score"] == "70.0"
        assert "测试触发 600519" in card["reason"]
        assert card["quant"]["聪明钱综合分"] == "66.0"
        assert card["trigger_chain"] == ["历史 PE 分位 5%"]

    def test_digest_roundtrip(self):
        payload = _mk_payload()
        md = kb_render.render_daily_digest(
            {"scan_date": "2026-09-01", "backend": "mock", "universe_size": 100},
            kb_render.merge_hits_by_code(payload["results"]))
        d = kb_reader.parse_digest_md(md)
        assert d["scan_date"] == "2026-09-01"
        assert d["hits"] == 3
        codes = {r["code"] for r in d["rows"]}
        assert codes == {"600519", "000001", "510300"}
        assert d["rows"][0]["score"] is not None

    def test_read_stock_markdown_target(self, iso):
        vault = iso["tmp"] / "vault"
        target = {"name": "v", "type": "markdown", "path": str(vault), "options": {}}
        payload = _mk_payload()
        bundle = kb_sync.build_bundle(payload, what=["stocks"])
        kb_adapters.sync_markdown(target, bundle)
        r = kb_reader.read_stock("600519", target)
        assert r["success"] and r["card"]["code"] == "600519"
        miss = kb_reader.read_stock("999999", target)
        assert not miss["success"]

    def test_read_stock_json_target(self, iso):
        jdir = iso["tmp"] / "j"
        target = {"name": "j", "type": "json", "path": str(jdir), "options": {}}
        kb_adapters.sync_json(target, kb_sync.build_bundle(_mk_payload()))
        r = kb_reader.read_stock("000001", target)
        assert r["success"] and r["card"]["code"] == "000001"

    def test_read_digest_markdown_target(self, iso):
        vault = iso["tmp"] / "vault2"
        target = {"name": "v2", "type": "markdown", "path": str(vault), "options": {}}
        kb_adapters.sync_markdown(target, kb_sync.build_bundle(_mk_payload()))
        r = kb_reader.read_digest(datetime.date.today().isoformat(), target)
        assert r["success"] and r["digest"]["hits"] == 3

    def test_read_stock_sqlite_target(self, iso):
        target = {"name": "s", "type": "sqlite", "path": iso["db"], "options": {}}
        scan_store.save_scan(_mk_payload())
        r = kb_reader.read_stock("600519", target)
        assert r["success"] and r["card"]["code"] == "600519"
        assert len(r["rows"]) == 1

    def test_read_unsupported(self):
        r = kb_reader.read_stock("600519", {"name": "n", "type": "flomo", "path": ""})
        assert not r["success"] and "不支持读回" in r["error"]

    def test_search_kb_local_types(self, iso):
        vault = iso["tmp"] / "vault3"
        target = {"name": "v3", "type": "markdown", "path": str(vault), "options": {}}
        kb_adapters.sync_markdown(target, kb_sync.build_bundle(_mk_payload()))
        r = kb_reader.search_kb("茅台", target)
        assert r["success"] and any("600519" in h["title"] for h in r["hits"])
        jdir = iso["tmp"] / "j3"
        jtarget = {"name": "j3", "type": "json", "path": str(jdir), "options": {}}
        kb_adapters.sync_json(jtarget, kb_sync.build_bundle(_mk_payload()))
        r2 = kb_reader.search_kb("平安", jtarget)
        assert r2["success"] and any("000001" in h["title"] for h in r2["hits"])

    def test_search_kb_sqlite(self, iso):
        scan_store.save_scan(_mk_payload())
        target = {"name": "s3", "type": "sqlite", "path": iso["db"], "options": {}}
        r = kb_reader.search_kb("茅台", target)
        assert r["success"] and any("600519" in h["title"] for h in r["hits"])


# ============================================================
# 4. kb_adapters：本地 + 联网适配器
# ============================================================

class TestLocalAdapters:
    def test_markdown_tree(self, iso):
        target = {"name": "v", "type": "markdown", "path": str(iso["tmp"] / "vm"),
                  "options": {}}
        files = kb_adapters.sync_markdown(target, kb_sync.build_bundle(_mk_payload()))
        assert len(files) >= 6  # 3 卡 + 日报 + 板块 + 异动 + MOC
        names = {Path(f).name for f in files}
        assert "600519-贵州茅台.md" in names and "估值扫描MOC.md" in names

    def test_csv_outputs(self, iso):
        target = {"name": "c", "type": "csv", "path": str(iso["tmp"] / "vc"),
                  "options": {}}
        files = kb_adapters.sync_csv(target, kb_sync.build_bundle(_mk_payload()))
        names = {Path(f).name for f in files}
        assert {"hits.csv", "sectors.csv", "anomalies.csv"} <= names

    def test_sqlite_target_uses_scan_store(self, iso):
        db = iso["tmp"] / "t.db"
        target = {"name": "s", "type": "sqlite", "path": str(db), "options": {}}
        kb_adapters.sync_sqlite(target, kb_sync.build_bundle(_mk_payload()))
        rows = scan_store.query_hits(db_path=str(db))
        assert len(rows) == 3

    def test_unknown_type_rejected(self):
        with pytest.raises(RuntimeError):
            kb_adapters.sync_target({"name": "x", "type": "nope", "path": ""}, {})


class TestNetAdapters:
    def test_dify_missing_key_clear_error(self, iso):
        target = {"name": "d", "type": "dify", "path": "",
                  "options": {"dataset_id": "ds1"}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_dify(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "DIFY_API_KEY" in str(e.value)

    def test_dify_missing_dataset(self, iso, monkeypatch):
        monkeypatch.setenv("DIFY_API_KEY", "test-key")
        target = {"name": "d", "type": "dify", "path": "", "options": {}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_dify(target, {"meta": {"scan_date": "x"}, "stocks": []}, {})
        assert "dataset_id" in str(e.value)

    def test_dify_create_then_unchanged_then_update(self, iso, monkeypatch):
        monkeypatch.setenv("DIFY_API_KEY", "test-key")
        calls = []

        def fake_post(url, body=None, headers=None, timeout=30):
            calls.append((url, body))
            if "/retrieve" in url:
                return 200, {"records": [{"score": 0.9, "segment": {
                    "content": "600519 测试", "document": {"id": "doc1",
                                                           "name": "股票卡 600519"},
                    "position": 1}}]}
            return 200, {"document": {"id": f"doc{len(calls)}"}, "batch": "b"}

        monkeypatch.setattr(kb_http, "post_json", fake_post)
        target = {"name": "d", "type": "dify", "path": "",
                  "options": {"dataset_id": "ds1"}}
        payload = _mk_payload()
        sm = {}
        out1 = kb_adapters.sync_dify(target, kb_sync.build_bundle(payload), sm)
        assert all(o.startswith(("created", "unchanged")) for o in out1)
        creates = [c for c in calls if "create-by-text" in c[0]]
        assert len(creates) >= 4  # 3 卡 + 日报
        assert creates[0][1]["name"].startswith("股票卡")
        n_calls_after_create = len(calls)
        # 内容未变 → 全部 unchanged，零请求
        out2 = kb_adapters.sync_dify(target, kb_sync.build_bundle(payload), sm)
        assert all(o.startswith("unchanged") for o in out2)
        assert len(calls) == n_calls_after_create
        # 内容变化 → update-by-text
        payload["results"][0]["score"] = 99
        out3 = kb_adapters.sync_dify(target, kb_sync.build_bundle(payload), sm)
        assert any(o.startswith("updated") for o in out3)
        assert any("update-by-text" in c[0] for c in calls)

    def test_dify_retrieve_search(self, iso, monkeypatch):
        monkeypatch.setenv("DIFY_API_KEY", "test-key")
        monkeypatch.setattr(kb_http, "post_json", lambda url, body=None, headers=None,
                            timeout=30: (200, {"records": [
                                {"score": 0.8, "segment": {
                                    "content": "贵州茅台 低估",
                                    "document": {"id": "d1", "name": "股票卡 600519"},
                                    "position": 1}}]}))
        target = {"name": "d", "type": "dify", "path": "",
                  "options": {"dataset_id": "ds1"}}
        r = kb_reader.dify_retrieve("茅台", target)
        assert r["success"] and r["records"][0]["doc_name"] == "股票卡 600519"
        r2 = kb_reader.search_kb("茅台", target)
        assert r2["success"] and r2["hits"][0]["key"] == "d1"

    def test_dify_read_back_via_retrieve(self, iso, monkeypatch):
        monkeypatch.setenv("DIFY_API_KEY", "test-key")
        card_md = kb_render.render_stock_card(
            {**_mk_payload()["results"][0], "scan_date": "2026-09-01",
             "strategies": "1", "strategy_name": "绝对估值低估"})
        monkeypatch.setattr(kb_http, "post_json", lambda url, body=None, headers=None,
                            timeout=30: (200, {"records": [
                                {"score": 0.9, "segment": {
                                    "content": card_md,
                                    "document": {"id": "d1", "name": "x"},
                                    "position": 1}}]}))
        target = {"name": "d", "type": "dify", "path": "",
                  "options": {"dataset_id": "ds1"}}
        r = kb_reader.read_stock("600519", target)
        assert r["success"] and r["card"]["code"] == "600519"

    def test_ima_missing_credentials(self, iso):
        target = {"name": "i", "type": "ima", "path": "", "options": {}}
        with pytest.raises(Exception) as e:
            kb_adapters.sync_ima(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "IMA" in str(e.value)

    def test_ima_write_path_with_fake_client(self, iso, monkeypatch):
        class FakeClient:
            def __init__(self, *a, **k):
                self.notes = {}

            def write_note(self, title, md, prev=None, today=None, folder_id=None):
                import hashlib
                h = hashlib.md5(md.encode()).hexdigest()
                if prev and prev.get("note_id"):
                    if prev.get("hash") == h:
                        return "unchanged", prev["note_id"], h
                    return "updated", prev["note_id"], h
                return "created", f"n{len(self.notes)}", h

            def add_note_to_kb(self, note_id, title, kb_id):
                return "m1"

        monkeypatch.setattr(ima_client, "ImaClient", FakeClient)
        target = {"name": "i", "type": "ima", "path": "",
                  "options": {"kb_id": "kb1"}}
        payload = _mk_payload()
        sm = {}
        out1 = kb_adapters.sync_ima(target, kb_sync.build_bundle(payload), sm)
        assert sum(o.startswith("created") for o in out1) >= 4
        out2 = kb_adapters.sync_ima(target, kb_sync.build_bundle(payload), sm)
        assert all(o.startswith(("unchanged", "created")) for o in out2)
        # 变更 → ima 追加更新段
        payload["results"][0]["score"] = 95
        out3 = kb_adapters.sync_ima(target, kb_sync.build_bundle(payload), sm)
        assert any(o.startswith("updated") for o in out3)

    def test_notion_missing_config(self, iso):
        target = {"name": "n", "type": "notion", "path": "",
                  "options": {"database_id": "db"}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_notion(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "NOTION_TOKEN" in str(e.value)

    def test_yuque_missing_config(self, iso, monkeypatch):
        monkeypatch.setenv("YUQUE_TOKEN", "tk")
        target = {"name": "y", "type": "yuque", "path": "", "options": {}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_yuque(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "repo" in str(e.value)

    def test_siyuan_missing_notebook(self, iso, monkeypatch):
        monkeypatch.setenv("SIYUAN_ENDPOINT", "http://127.0.0.1:1")
        target = {"name": "sy", "type": "siyuan", "path": "", "options": {}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_siyuan(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "notebook" in str(e.value)

    def test_flomo_missing_webhook(self, iso):
        target = {"name": "f", "type": "flomo", "path": "", "options": {}}
        with pytest.raises(RuntimeError) as e:
            kb_adapters.sync_flomo(target, kb_sync.build_bundle(_mk_payload()), {})
        assert "FLOMO_WEBHOOK" in str(e.value)

    def test_flomo_push_digest_only(self, iso, monkeypatch):
        posted = []

        def fake_post(url, body=None, headers=None, timeout=15):
            posted.append(body)
            return 200, {"code": 0}

        monkeypatch.setenv("FLOMO_WEBHOOK", "https://flomoapp.com/iwh/x")
        monkeypatch.setattr(kb_http, "post_json", fake_post)
        target = {"name": "f", "type": "flomo", "path": "", "options": {}}
        out = kb_adapters.sync_flomo(target, kb_sync.build_bundle(_mk_payload()), {})
        assert len(posted) == 2  # 日报 + MOC（不逐股推送）
        assert "#估值扫描" in posted[0]["content"]


# ============================================================
# 5. kb_sync：目标管理 + 失败隔离
# ============================================================

class TestKbSync:
    def test_add_list_remove_target(self, iso):
        r = kb_sync.add_target("本地", "markdown", str(iso["tmp"] / "v"))
        assert r["success"]
        assert kb_sync.add_target("本地", "markdown", "/x")["success"] is False
        assert len(kb_sync.list_targets()) == 1
        assert kb_sync.remove_target("本地")["success"]
        assert kb_sync.list_targets() == []

    def test_add_target_validation(self, iso):
        assert not kb_sync.add_target("", "markdown", "/x")["success"]
        assert not kb_sync.add_target("x", "nope", "/x")["success"]
        assert not kb_sync.add_target("x", "markdown", "")["success"]  # 本地类型需要 path
        assert kb_sync.add_target("x", "ima", "")["success"]           # 联网类型免 path

    def test_build_bundle_subsets(self, iso):
        b = kb_sync.build_bundle(_mk_payload())
        assert {"stocks", "digest", "sectors", "anomaly", "moc"} <= set(b)
        assert len(b["stocks"]) == 3 and b["digest"]["date"]
        b2 = kb_sync.build_bundle(_mk_payload(), what=["digest"])
        assert "stocks" not in b2 and b2["digest"]

    def test_build_bundle_empty_payload(self, iso):
        b = kb_sync.build_bundle({"results": []})
        assert b["stocks"] == [] and b["digest"]  # 0 命中日也产出日报

    def test_sync_failure_isolation(self, iso):
        kb_sync.add_target("好的", "markdown", str(iso["tmp"] / "good"))
        kb_sync.add_target("坏的", "dify", "", {"dataset_id": "x"})  # 无凭证必失败
        r = kb_sync.sync(_mk_payload())
        assert r["success"] is True
        assert "好的" in r["ok"] and "坏的" in r["failed"]
        assert any("DIFY_API_KEY" in d for d in r["details"]["坏的"])
        # 失败目标重跑可续传（好的目标幂等 unchanged）
        r2 = kb_sync.sync(_mk_payload(), target="好的")
        assert r2["success"]

    def test_sync_without_targets(self, iso):
        r = kb_sync.sync(_mk_payload())
        assert not r["success"] and "add-target" in r["error"]

    def test_state_persisted(self, iso):
        kb_sync.add_target("s", "markdown", str(iso["tmp"] / "v"))
        st = kb_sync.load_state()
        assert st["targets"][0]["name"] == "s"
        assert (iso["state"] / "kb_state.json").exists()


# ============================================================
# 6. signal_tracker：命中跟踪闭环
# ============================================================

class TestSignalTracker:
    def _rows(self):
        return [
            {"code": "600519", "name": "贵州茅台", "industry": "白酒",
             "first_hit_date": "2026-08-18", "last_hit_date": "2026-08-18",
             "hit_count": 1, "first_price": 100.0, "strategies": "1",
             "avg_deviation": 60.0},
            {"code": "000001", "name": "平安银行", "industry": "银行",
             "first_hit_date": "2026-08-18", "last_hit_date": "2026-08-18",
             "hit_count": 1, "first_price": 100.0, "strategies": "3",
             "avg_deviation": 50.0},
            {"code": "510300", "name": "沪深300ETF", "industry": "",
             "first_hit_date": "2026-08-18", "last_hit_date": "2026-08-18",
             "hit_count": 1, "first_price": 4.0, "strategies": "5",
             "avg_deviation": None},
        ]

    def test_pass_fail_and_etf_excluded(self):
        t = track_previous_hits(self._rows(), {"600519": 108.0, "000001": 88.0},
                                today="2026-09-01")
        assert t["summary"]["tracked"] == 2  # ETF 排除
        items = {i["code"]: i for i in t["items"]}
        assert items["600519"]["outcome"] == "验证达标"
        assert items["600519"]["return_pct"] == 8.0
        assert items["000001"]["outcome"] == "验证失败"
        assert t["summary"]["pass_rate"] == 50.0

    def test_include_etf_flag(self):
        t = track_previous_hits(self._rows(), {"510300": 4.5},
                                cfg={"include_etf": True}, today="2026-09-01")
        assert t["summary"]["tracked"] == 3

    def test_watching_within_hold_window(self):
        rows = [dict(self._rows()[0], first_hit_date="2026-08-28")]
        t = track_previous_hits(rows, {"600519": 130.0}, today="2026-09-01")
        assert t["items"][0]["outcome"] == "观察中"
        assert "未到验证窗口" in t["items"][0]["note"]

    def test_no_price_data(self):
        t = track_previous_hits(self._rows()[:1], {}, today="2026-09-01")
        assert t["items"][0]["outcome"] == "数据不足"

    def test_by_strategy_pass_rate(self):
        t = track_previous_hits(self._rows(), {"600519": 108.0, "000001": 88.0},
                                today="2026-09-01")
        by = t["by_strategy"]
        assert by["策略1"]["pass_rate"] == 100.0
        assert by["策略3"]["pass_rate"] == 0.0

    def test_format_summary_empty(self):
        assert "暂无历史命中" in format_tracking_summary({"summary": {"tracked": 0}})

    def test_format_summary_lines(self):
        t = track_previous_hits(self._rows(), {"600519": 108.0, "000001": 88.0},
                                today="2026-09-01")
        text = format_tracking_summary(t)
        assert "命中跟踪" in text and "策略验证" in text and "验证达标" in text

    def test_track_from_db_integration(self, iso):
        old = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=old))
        t = scan_store  # noqa: F841
        from utils_signal_tracker import track_from_db
        r = track_from_db({"600519": 110.0}, db_path=iso["db"],
                          before_date=datetime.date.today().isoformat())
        assert r["summary"]["tracked"] >= 1
        items = {i["code"]: i for i in r["items"]}
        assert items["600519"]["return_pct"] == 10.0


# ============================================================
# 7. kb_cli：CLI 各子命令
# ============================================================

class TestKbCli:
    def test_target_lifecycle_cli(self, iso, capsys):
        import kb_cli
        assert kb_cli.main(["add-target", "--name", "cli库", "--type", "markdown",
                            "--path", str(iso["tmp"] / "cv")]) == 0
        out = capsys.readouterr().out
        assert "已添加" in out
        assert kb_cli.main(["list-targets"]) == 0
        assert kb_cli.main(["remove-target", "--name", "cli库"]) == 0
        assert kb_cli.main(["remove-target", "--name", "cli库"]) == 1

    def test_write_read_cli_roundtrip(self, iso, tmp_path, capsys):
        import kb_cli
        kb_cli.main(["add-target", "--name", "r", "--type", "markdown",
                     "--path", str(tmp_path / "rv")])
        capsys.readouterr()
        scan_json = tmp_path / "scan.json"
        scan_json.write_text(json.dumps(_mk_payload(), ensure_ascii=False),
                             encoding="utf-8")
        assert kb_cli.main(["write", "--json", str(scan_json)]) == 0
        capsys.readouterr()
        assert kb_cli.main(["read", "--code", "600519"]) == 0
        out = capsys.readouterr().out
        assert "600519" in out and "贵州茅台" in out and "触发理由" in out
        assert kb_cli.main(["search", "--query", "茅台"]) == 0
        assert "600519" in capsys.readouterr().out

    def test_query_compare_stats_purge_cli(self, iso, capsys):
        import kb_cli
        scan_store.save_scan(_mk_payload())
        assert kb_cli.main(["query", "--code", "600519", "--db", iso["db"]]) == 0
        assert "600519" in capsys.readouterr().out
        assert kb_cli.main(["compare", "--db", iso["db"]]) == 0
        assert "不足两期" in capsys.readouterr().out
        assert kb_cli.main(["stats", "--db", iso["db"]]) == 0
        assert "扫描天数" in capsys.readouterr().out
        # v3.2：--demo 避免测试访问实时行情
        assert kb_cli.main(["track", "--db", iso["db"], "--demo"]) == 0
        assert "命中跟踪" in capsys.readouterr().out
        assert kb_cli.main(["purge", "--days", "365", "--db", iso["db"]]) == 0

    def test_query_accepts_strategy_name(self, iso, capsys):
        """v3.2：query --strategy 接受策略名，不再只收数字。"""
        import kb_cli
        scan_store.save_scan(_mk_payload())
        assert kb_cli.main(["query", "--strategy", "absolute", "--db", iso["db"]]) == 0
        assert "600519" in capsys.readouterr().out
        assert kb_cli.main(["query", "--strategy", "unknown", "--db", iso["db"]]) == 1

    def test_track_uses_prices_in_demo(self, iso, capsys):
        """v3.2：track 不再传空 price_map，历史命中应能得出收益结论。"""
        import kb_cli
        old = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=old))
        assert kb_cli.main(["track", "--db", iso["db"], "--demo"]) == 0
        out = capsys.readouterr().out
        assert "验证达标" in out  # 至少一只历史命中拿到了现价并得出结论
        assert "现价来源：sample 内置" in out

    def test_compare_two_periods_cli(self, iso, capsys):
        import kb_cli
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=yesterday))
        capsys.readouterr()
        import kb_cli as kc
        kc.main(["compare", "--db", iso["db"]])
        out = capsys.readouterr().out
        assert "上一期" in out and "连续命中" in out


# ============================================================
# 8. daily_scan 集成：入库 + 跟踪 + 知识库写入
# ============================================================

class TestDailyScanIntegration:
    def _args(self, **kw):
        base = dict(demo=True, strategies="absolute", output=None,
                    report_format="excel", no_charts=True, workers=1,
                    html_report=False, save_json=False, save_csv=False,
                    backtest=False, benchmark=False, voice=False, kb=False,
                    kb_only=None, no_db=False, verbose=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_run_records_db_and_tracking(self, iso):
        result = daily_scan.run(self._args())
        assert result["db"] and result["db"]["hits"] > 0
        assert result["db"]["db"] == iso["db"]
        # 首次运行无历史命中 → 跟踪为空但不报错
        assert result["tracking"] is None or \
            result["tracking"]["summary"]["tracked"] >= 0
        rows = scan_store.query_hits()
        assert len(rows) == result["db"]["hits"]

    def test_run_tracking_with_history(self, iso):
        old = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        scan_store.save_scan(_mk_payload(scan_date=old))
        result = daily_scan.run(self._args())
        assert result["tracking"] is not None
        assert result["tracking"]["summary"]["tracked"] >= 1
        assert result["tracking"]["by_strategy"]

    def test_run_no_db_flag(self, iso):
        result = daily_scan.run(self._args(no_db=True))
        assert result["db"] is None
        assert not Path(iso["db"]).exists()

    def test_run_kb_flag_writes_targets(self, iso):
        kb_sync.add_target("集成库", "markdown", str(iso["tmp"] / "iv"))
        result = daily_scan.run(self._args(kb=True, save_json=True))
        assert result["kb"] and "集成库" in (result["kb"]["ok"] or [])
        assert (iso["tmp"] / "iv" / "日报").exists()

    def test_save_json_payload_complete(self, iso, tmp_path):
        out = tmp_path / "o.xlsx"
        result = daily_scan.run(self._args(save_json=True, output=str(out)))
        payload = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        assert payload["scan_date"] == result["db"]["scan_date"]
        assert payload["results"] and payload["results"][0].get("price")
        assert "tracking" in payload and "db" in payload

    def test_kb_only_replay(self, iso, tmp_path, capsys):
        import kb_cli
        kb_sync.add_target("回放库", "markdown", str(iso["tmp"] / "pv"))
        scan_json = tmp_path / "replay.json"
        scan_json.write_text(json.dumps(_mk_payload(), ensure_ascii=False),
                             encoding="utf-8")
        assert daily_scan.main(["--kb-only", str(scan_json)]) == 0
        assert (iso["tmp"] / "pv" / "日报").exists()
        # 缺文件报错
        assert daily_scan.main(["--kb-only", str(tmp_path / "nope.json")]) == 1


# ============================================================
# 9. ima_client 单元（零依赖客户端行为）
# ============================================================

class TestImaClient:
    def test_write_note_three_states(self):
        class FakeSleep:
            def __call__(self, s):
                pass
        calls = {"import": [], "append": []}
        client = ima_client.ImaClient(client_id="c", api_key="k",
                                      base_url="https://x", pace=0, sleep=FakeSleep())
        monkey_post = {
            "openapi/note/v1/import_doc": {"note_id": "n1"},
            "openapi/note/v1/append_doc": {"note_id": "n1"},
        }
        seen = []

        def fake_post(path, body=None):
            seen.append(path)
            return monkey_post[path]

        client.post = fake_post
        md = "a" * 70000  # 触发分块
        action, nid, h = client.write_note("t", md)
        assert action == "created" and nid == "n1"
        assert seen[0].endswith("import_doc") and seen[1].endswith("append_doc")
        # 未变 → unchanged（零请求）
        seen.clear()
        action2, _, _ = client.write_note("t", md, prev={"note_id": nid, "hash": h})
        assert action2 == "unchanged" and not seen
        # 变更 → 追加更新段
        action3, _, _ = client.write_note("t", md + "改", prev={"note_id": nid, "hash": h})
        assert action3 == "updated" and "append_doc" in seen[0]

    def test_content_hash_stable(self):
        assert ima_client.ImaClient.content_hash("abc") == \
            ima_client.ImaClient.content_hash("abc")


# ============================================================
# 10. 版本一致性（自 v3.0 起由本文件接管）
# ============================================================

class TestVersion:
    def test_skill_version_is_30x(self):
        import re
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        m = re.search(r"^version:\s*(\d+\.\d+\.\d+)", skill_md, re.M)
        assert m, "SKILL.md frontmatter 缺 version"
        # v3.1.0 起严格断言移交 test_v310.py（最新测试接管，沿用既有移交模式）
        assert m.group(1).startswith(("3.0", "3.1", "3.2")), f"版本应为 3.0+/3.1+/3.2+，实际 {m.group(1)}"

    def test_kb_package_exists(self):
        # v3.0.1 适配扁平化目录结构：knowledge_base/utils 模块平铺到 scripts 根目录
        for f in ("knowledge_base_kb_http.py", "knowledge_base_ima_client.py",
                  "knowledge_base_kb_render.py", "knowledge_base_kb_adapters.py",
                  "knowledge_base_scan_store.py", "knowledge_base_kb_sync.py",
                  "knowledge_base_kb_reader.py"):
            assert (SKILL_DIR / "scripts" / f).exists()
        assert (SKILL_DIR / "scripts" / "kb_cli.py").exists()
        assert (SKILL_DIR / "scripts" / "utils_signal_tracker.py").exists()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
