#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kb_cli.py — 知识库/数据库交互 CLI（v3.0）

写入（扫描结果 → 知识库）：
  python scripts/kb_cli.py add-target --name 本地库 --type markdown --path "D:/kb/估值扫描"
  python scripts/kb_cli.py add-target --name ima笔记 --type ima
  python scripts/kb_cli.py add-target --name dify库 --type dify --option dataset_id=xxx
  python scripts/kb_cli.py write --json outputs/scan_2026-09-01.json [--target ima]
  python scripts/kb_cli.py list-targets / remove-target --name x

读取（知识库/数据库 → 屏）：
  python scripts/kb_cli.py read  --code 600519 [--target 本地库]   # 读回股票卡
  python scripts/kb_cli.py read  --date 2026-09-01 [--target ...]  # 读回日报
  python scripts/kb_cli.py search --query 茅台 [--target ...]       # 全类型搜索
  python scripts/kb_cli.py query --code 600519                     # 本地库命中历史

数据库（SQLite 扫描历史）：
  python scripts/kb_cli.py compare          # 与上一期：新增/消失/连续命中
  python scripts/kb_cli.py track            # 命中跟踪回顾（验证达标率）
  python scripts/kb_cli.py stats            # 数据库总览
  python scripts/kb_cli.py purge --days 180 # 清理 N 天前历史

详见 references/knowledge-base.md（各知识库凭证与配置说明）。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True

SKILL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import data_fetcher
import knowledge_base_kb_reader as kb_reader
import knowledge_base_kb_sync as kb_sync
import knowledge_base_scan_store as scan_store
from utils_signal_tracker import format_tracking_summary
from utils_signal_tracker import track_from_db

# v3.2：策略名 → 数据库 strategy_id（与 daily_scan.STRATEGY_FUNCS 保持一致）
STRATEGY_IDS = {
    "absolute": 1, "relative": 2, "historical": 3,
    "event": 4, "etf": 5, "dividend": 6,
    "absolute_value": 1, "relative_value": 2, "historical_low": 3,
    "event_drive": 4, "etf_discount": 5, "dividend_yield": 6,
}


def _resolve_strategy(value):
    """把策略名/别名/数字统一解析为 strategy_id。"""
    if value is None:
        return None
    token = str(value).strip().lower()
    if token.isdigit():
        return int(token)
    if token in STRATEGY_IDS:
        return STRATEGY_IDS[token]
    raise ValueError(f"未知策略名 {value!r}；可用：{', '.join(sorted(STRATEGY_IDS))} 或 1-6")


def _tracking_cfg() -> dict | None:
    """从 config.yaml 读取命中跟踪阈值（缺失时用模块默认值）。"""
    try:
        import yaml
        cfg = yaml.safe_load((SKILL_DIR / "config.yaml").read_text(encoding="utf-8")) or {}
        return (cfg.get("knowledge_base") or {}).get("tracking")
    except Exception:
        return None


def _current_prices(demo: bool = False) -> dict[str, float]:
    """命中跟踪用现价：真实行情优先，失败降级 sample 内置价格。"""
    if not demo:
        # akshare 未统一设置请求超时，离线环境可能长时间挂起 → 有界等待后降级
        box: dict = {}
        def _fetch():
            try:
                box["prices"] = data_fetcher.get_spot_price_map()
            except Exception as e:
                box["error"] = str(e)

        worker = threading.Thread(target=_fetch, daemon=True)
        worker.start()
        worker.join(timeout=15.0)
        if worker.is_alive():
            print("⚠️ 实时行情等待超时（15s），改用 sample 内置价格（结果仅供参考）")
        else:
            prices = box.get("prices") or {}
            if prices:
                return prices
            reason = f"：{box['error']}" if box.get("error") else ""
            print(f"⚠️ 实时行情不可用{reason}，改用 sample 内置价格（结果仅供参考）")
    try:
        return {
            str(s.get("code")): float(s["price"])
            for s in data_fetcher.fetch_universe("mock")
            if s.get("price")
        }
    except Exception as e:
        print(f"⚠️ 内置样本价格读取失败：{e}")
        return {}


def _payload_from_json(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"扫描结果 JSON 不存在：{path}"
                                "（先 daily_scan.py --save-json 生成）")
    return json.loads(p.read_text(encoding="utf-8"))


def _print_read_result(r: dict) -> bool:
    """打印读回结果，返回是否成功（v3.2：供 CLI 退出码使用）。"""
    if not r.get("success"):
        print(f"❌ {r.get('error')}")
        return False
    print(f"✅ 来源：{r.get('source')}")
    card = r.get("card")
    if isinstance(card, dict) and card.get("meta") is not None and "reason" in card:
        print(f"   {card.get('code')} {card.get('name')}（{card.get('industry', '-')}）"
              f" 扫描日 {card.get('scan_date')} 策略 {card.get('strategies')}"
              f" 评分 {card.get('score')} 偏离 {card.get('deviation')}"
              f" 风险 {card.get('risk_level')}")
        if card.get("reason"):
            print(f"   触发理由：{card['reason'][:200]}")
        for qk, qv in (card.get("quant") or {}).items():
            print(f"   {qk}: {qv}")
        for rk in (card.get("risks") or [])[:3]:
            print(f"   ⚠️ {rk}")
    elif card:
        for k, v in list(card.items())[:12]:
            print(f"   {k}: {v}")
    digest = r.get("digest")
    if digest:
        print(f"   {digest.get('scan_date')} 命中 {digest.get('hits')} 只")
        for row in (digest.get("rows") or [])[:10]:
            print(f"   - {row.get('code')} {row.get('name')} 策略{row.get('strategies')}"
                  f" 评分 {row.get('score')}")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="估值扫描 · 知识库/数据库交互")
    ap.add_argument("action", choices=[
        "add-target", "list-targets", "remove-target", "write",
        "read", "search", "query", "compare", "track", "stats", "purge"])
    ap.add_argument("--name")
    ap.add_argument("--type", dest="type_", choices=kb_sync.kb_adapters.TARGET_TYPES)
    ap.add_argument("--path", help="目标路径（目录或 sqlite 文件）")
    ap.add_argument("--option", action="append", default=[], help="附加选项 key=value")
    ap.add_argument("--target", help="只操作指定名称的目标（默认全部/自动选择）")
    ap.add_argument("--json", dest="json_path", help="扫描结果 JSON（--save-json 产物）")
    ap.add_argument("--what", help="写入子集（stocks,digest,sectors,anomaly,moc）")
    ap.add_argument("--code")
    ap.add_argument("--date")
    ap.add_argument("--strategy")
    ap.add_argument("--query")
    ap.add_argument("--days", default=365, help="purge 保留天数")
    ap.add_argument("--demo", action="store_true",
                    help="v3.2：track 用 sample 内置价格代替实时行情（离线可跑）")
    ap.add_argument("--db", default=None, help="SQLite 历史库路径（默认 ~/.stock-valuation-screener）")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args(argv)
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if args.action == "add-target":
        options = {}
        for kv in args.option:
            k, _, v = kv.partition("=")
            options[k] = v
        r = kb_sync.add_target(args.name or "", args.type_ or "", args.path or "", options)
        if not r["success"]:
            print(f"❌ {r['error']}")
            return 1
        print(f"✅ 已添加知识库目标 {r['target']['name']}（{r['target']['type']}）。"
              "运行 write 开始写入。")
        return 0

    if args.action == "list-targets":
        targets = kb_sync.list_targets()
        if not targets:
            print("还没有配置知识库目标。用 add-target 添加（类型支持 "
                  + "/".join(kb_sync.kb_adapters.TARGET_TYPES) + "）。")
            return 0
        for t in targets:
            dest = t["path"] or t.get("options", {})
            net = "联网" if t["net"] else "本地"
            print(f"- {t['name']}（{t['type']}，{net}）→ {dest}")
        return 0

    if args.action == "remove-target":
        r = kb_sync.remove_target(args.name or "")
        print(("✅ 已删除。" if r["success"] else f"❌ {r['error']}"))
        return 0 if r["success"] else 1

    if args.action == "write":
        if not args.json_path:
            print("❌ write 需要 --json <扫描结果 JSON>（daily_scan.py --save-json 产物；"
                  "扫描时也可直接加 --kb 一步写入）")
            return 1
        try:
            payload = _payload_from_json(args.json_path)
        except (FileNotFoundError, ValueError) as e:
            print(f"❌ {e}")
            return 1
        what = args.what.split(",") if args.what else None
        r = kb_sync.sync(payload, target=args.target or "", what=what)
        if not r.get("success"):
            print(f"❌ {r.get('error')}")
            return 1
        for name in r["ok"]:
            print(f"✅ {name}：写入 {len(r['details'].get(name, []))} 项")
            for line in r["details"].get(name, [])[:15]:
                print(f"   {line}")
        for name in r["failed"]:
            print(f"❌ {name}：{'；'.join(r['details'].get(name, []))}")
        return 1 if r["failed"] else 0

    if args.action == "read":
        if args.date:
            target = (kb_reader.get_target(args.target) if args.target
                      else _auto_target(("markdown", "obsidian", "json", "sqlite", "ima",
                                         "dify", "yuque", "siyuan")))
            if not target:
                print("❌ 未找到可读回日报的知识库目标（先 add-target）")
                return 1
            return 0 if _print_read_result(kb_reader.read_digest(args.date, target)) else 1
        if not args.code:
            print("❌ read 需要 --code <6位代码> 或 --date <YYYY-MM-DD>")
            return 1
        target = (kb_reader.get_target(args.target) if args.target
                  else _auto_target(("markdown", "obsidian", "json", "sqlite", "ima",
                                     "dify", "yuque", "siyuan")))
        if not target:
            print("❌ 未找到可读回的知识库目标（先 add-target）")
            return 1
        return 0 if _print_read_result(kb_reader.read_stock(args.code, target)) else 1

    if args.action == "search":
        if not args.query:
            print("❌ search 需要 --query <关键词或代码>")
            return 1
        targets = ([kb_reader.get_target(args.target)] if args.target
                   else kb_sync.list_targets())
        exit_code = 0
        for t in targets:
            t = kb_reader.get_target(t["name"]) if t else None
            if not t:
                continue
            r = kb_reader.search_kb(args.query, t)
            if not r.get("success"):
                print(f"❌ {t['name']}：{r.get('error')}")
                exit_code = 1
                continue
            hits = r.get("hits", [])
            print(f"✅ {t['name']}（{t['type']}）：{len(hits)} 条")
            for h in hits[:10]:
                extra = f"  {h.get('snippet', '')}" if h.get("snippet") else ""
                print(f"   - {h.get('title')}{extra}")
        return exit_code

    if args.action == "query":
        try:
            strategy_id = _resolve_strategy(args.strategy)
        except ValueError as e:
            print(f"❌ {e}")
            return 1
        try:
            rows = scan_store.query_hits(code=args.code, scan_date=args.date,
                                         strategy=strategy_id, min_score=args.min_score,
                                         limit=args.limit, db_path=args.db)
        except Exception as e:
            print(f"❌ 查询失败：{e}")
            return 1
        if not rows:
            print("（无命中记录——先跑 daily_scan.py，或 --code/--date 换个条件）")
            return 0
        for r in rows[:args.limit]:
            print(f"{r['scan_date']}  {r['code']} {r['name']:<8} 策略{r['strategy_id']} "
                  f"分 {r['score']}  偏离 {r['deviation']}  "
                  f"{(r['reason'] or '')[:40]}")
        print(f"\n共 {len(rows)} 条（数据库：{scan_store.resolve_db_path(args.db)}）")
        return 0

    if args.action == "compare":
        r = scan_store.compare_with_previous(
            current_codes=None,
            current_date=args.date,
            db_path=args.db)
        if not r.get("prev_date"):
            print("（数据库不足两期扫描，暂无法对比）")
            return 0
        print(f"上一期：{r['prev_date']}")
        print(f"🆕 新增命中（{len(r['new'])}）：{'、'.join(r['new'][:30]) or '无'}")
        print(f"🔁 连续命中（{len(r['repeat'])}）：{'、'.join(r['repeat'][:30]) or '无'}")
        print(f"👻 消失命中（{len(r['gone'])}）：{'、'.join(r['gone'][:30]) or '无'}")
        return 0

    if args.action == "track":
        # v3.2：此前固定传空 price_map，导致所有历史命中都被判「数据不足」
        price_map = _current_prices(demo=args.demo)
        tracking = track_from_db(
            price_map=price_map, db_path=args.db,
            cfg=_tracking_cfg(), before_date=args.date)
        print(format_tracking_summary(tracking))
        if not tracking.get("summary", {}).get("tracked"):
            return 0
        print(f"（现价来源：{'sample 内置' if args.demo else '实时/内置兜底'}，"
              f"{len(price_map)} 只；离线可加 --demo）")
        for it in tracking.get("items", [])[:15]:
            ret = (f"{it['return_pct']:+.1f}%" if it.get("return_pct") is not None else "—")
            print(f"   {it['code']} {it['name']:<8} 首命中 {it['first_hit_date']} "
                  f"→ {ret}（{it['outcome']}）")
        return 0

    if args.action == "stats":
        s = scan_store.stats(db_path=args.db)
        print(f"📊 数据库：{s['db']}")
        print(f"   扫描天数 {s['scan_days']}  最新 {s['latest_date']}  "
              f"命中 {s['total_hits']} 条 / {s['unique_codes']} 只")
        for st in s["by_strategy"]:
            print(f"   策略{st['strategy_id']} {st['strategy_name']}: {st['n']} 条")
        for t in s["top_stocks"][:5]:
            print(f"   常客: {t['code']} {t['name']} 命中 {t['days']} 天 "
                  f"均分 {t['avg_score']:.0f}")
        return 0

    if args.action == "purge":
        r = scan_store.purge(args.days, db_path=args.db)
        print(f"🧹 已清理 {r['cutoff']} 之前的数据：{r['deleted']}")
        return 0
    return 0


def _auto_target(preferred_types):
    """没有指定 --target 时按类型偏好自动选第一个已登记目标。"""
    targets = kb_sync.list_targets()
    for t in preferred_types:
        for item in targets:
            if item["type"] == t:
                return kb_reader.get_target(item["name"])
    return (kb_reader.get_target(targets[0]["name"]) if targets else None)


if __name__ == "__main__":
    sys.exit(main())
