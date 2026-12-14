# -*- coding: utf-8 -*-
"""scan_store.py — 扫描历史 SQLite 数据库（v3.0「数据库交互」核心）

把每次扫描的命中结果/热门板块/异动告警/运行元数据落盘为结构化历史，
支持后续查询、趋势回溯、跨日对比与命中跟踪闭环。

设计要点：
  - 默认路径 ~/.stock-valuation-screener/db/scan_history.db（用户目录，不放 skill 包内
    —— .db 是二进制文件，历史上有"二进制上传被拒"问题）；
    环境变量 STOCK_SCREENER_DB_PATH 可覆盖。
  - 幂等：同一 scan_date 重跑 = 先删后写（事务内），不产生重复行。
  - 单事务批量写入（executemany），6000+ 命中也在亚秒级完成。

表结构：
  scan_runs       每日一条：backend/universe_size/hits/组合健康度/质量等级…
  stock_hits      逐命中行（日期×代码×策略 主键，天然去重）
  sector_hot      热门板块榜（日期×板块 主键）
  anomaly_alerts  底部异动告警（日期×代码×异动类型 主键）

CLI 探针：python scripts/knowledge_base/scan_store.py stats [--db 路径]
"""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
import sys

sys.dont_write_bytecode = True

DB_FILE = 'scan_history.db'
DEFAULT_DB_DIR = os.path.join(os.path.expanduser('~'), '.stock-valuation-screener', 'db')


def resolve_db_path(db_path=None) -> str:
    """db 路径解析优先级：入参 > 环境变量 STOCK_SCREENER_DB_PATH > 默认用户目录。"""
    p = db_path or os.environ.get('STOCK_SCREENER_DB_PATH') or \
        os.path.join(DEFAULT_DB_DIR, DB_FILE)
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return p


def connect(db_path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(resolve_db_path(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    init_db(conn)  # 查询 API 在空库上也要可用（CREATE IF NOT EXISTS 幂等）
    return conn


def today() -> str:
    return datetime.date.today().isoformat()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS scan_runs(
        scan_date TEXT PRIMARY KEY,
        backend TEXT, universe_size INTEGER, hits INTEGER,
        portfolio_hhi REAL, health_level TEXT,
        quality_avg REAL, quality_by_grade TEXT,
        anomaly_total INTEGER, output_path TEXT,
        generated_at TEXT, extra TEXT);
    CREATE TABLE IF NOT EXISTS stock_hits(
        scan_date TEXT, code TEXT, name TEXT, industry TEXT,
        strategy_id INTEGER, strategy_name TEXT, score REAL,
        price REAL, pe_ttm REAL, pb REAL, roe REAL, total_mcap REAL,
        deviation REAL, risk REAL, risk_level TEXT, reason TEXT,
        PRIMARY KEY(scan_date, code, strategy_id));
    CREATE INDEX IF NOT EXISTS idx_hits_code ON stock_hits(code);
    CREATE INDEX IF NOT EXISTS idx_hits_date ON stock_hits(scan_date);
    CREATE INDEX IF NOT EXISTS idx_hits_strategy ON stock_hits(strategy_id);
    CREATE TABLE IF NOT EXISTS sector_hot(
        scan_date TEXT, sector TEXT, heat_score REAL, main_net_inflow REAL,
        heat_level TEXT, signal TEXT, valuation_level TEXT, quadrant TEXT,
        flow_sustainability TEXT, leader_stock TEXT,
        PRIMARY KEY(scan_date, sector));
    CREATE TABLE IF NOT EXISTS anomaly_alerts(
        scan_date TEXT, code TEXT, name TEXT, anomaly_type TEXT,
        anomaly_score REAL, level TEXT, bottom_score REAL,
        volume_ratio REAL, turnover_rate REAL, fund_signal TEXT,
        PRIMARY KEY(scan_date, code, anomaly_type));
    """)


def _num(v, default=None):
    """安全转 float；None/NaN/非数值返回 default。"""
    try:
        f = float(v)
        return default if f != f else f  # NaN != NaN
    except (TypeError, ValueError):
        return default


def _hit_row(scan_date: str, r: dict) -> tuple:
    detail = r.get('detail') or {}
    dev = r.get('deviation') or {}
    risk = r.get('risk') or {}
    return (
        scan_date, str(r.get('code', '')), r.get('name', '') or '',
        r.get('industry', '') or '',
        r.get('strategy_id'), r.get('strategy_name', '') or '',
        _num(r.get('score'), 0.0),
        _num(detail.get('price') or r.get('price')),
        _num(detail.get('pe_ttm') or r.get('pe_ttm')),
        _num(detail.get('pb') or r.get('pb')),
        _num(detail.get('roe') or r.get('roe')),
        _num(detail.get('total_mcap') or r.get('total_mcap')),
        _num(dev.get('composite_score')),
        _num(risk.get('total_risk')),
        risk.get('risk_level', '') or '',
        str(r.get('reason', ''))[:1000],
    )


HIT_COLUMNS = ('scan_date, code, name, industry, strategy_id, strategy_name, score, '
               'price, pe_ttm, pb, roe, total_mcap, deviation, risk, risk_level, reason')


def save_scan(result: dict, db_path=None, conn: sqlite3.Connection | None = None) -> dict:
    """把 run()/JSON 回放的扫描结果整体入库（同日重跑=替换，幂等）。

    result 兼容两类来源：
      - daily_scan.run() 的返回值（results 在独立入参传入）
      - save-json 的 scan payload（含 results/analyses/hot_sector/anomaly/portfolio/quality）
    返回统计 {'scan_date', 'hits', 'sectors', 'alerts', 'db'}。
    """
    scan_date = result.get('scan_date') or today()
    own_conn = conn is None
    conn = conn or connect(db_path)
    try:
        init_db(conn)
        cur = conn.cursor()
        cur.execute('BEGIN')
        # scan_runs：同日重跑替换
        cur.execute('DELETE FROM scan_runs WHERE scan_date=?', (scan_date,))
        cur.execute('DELETE FROM stock_hits WHERE scan_date=?', (scan_date,))
        cur.execute('DELETE FROM sector_hot WHERE scan_date=?', (scan_date,))
        cur.execute('DELETE FROM anomaly_alerts WHERE scan_date=?', (scan_date,))

        results = result.get('results') or []
        rows = [_hit_row(scan_date, r) for r in results]
        if rows:
            cur.executemany(
                f'INSERT OR REPLACE INTO stock_hits({HIT_COLUMNS}) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', rows)

        portfolio = result.get('portfolio') or {}
        quality = result.get('quality') or {}
        anomaly = result.get('anomaly') or {}
        anomaly_summary = anomaly.get('summary') or {}
        cur.execute(
            'INSERT OR REPLACE INTO scan_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (scan_date, result.get('backend', ''), result.get('universe_size', 0),
             len(rows),
             _num(portfolio.get('hhi_index')), portfolio.get('health_level', '') or '',
             _num(quality.get('avg_score')),
             json.dumps(quality.get('by_grade') or {}, ensure_ascii=False),
             _num(anomaly_summary.get('total'), 0),
             result.get('output', '') or '',
             result.get('generated_at') or datetime.datetime.now().isoformat(timespec='seconds'),
             json.dumps({k: result.get(k) for k in
                         ('etf_hits', 'hot_sectors', 'hot_cross_hits', 'hot_bargains',
                          'hot_divergences', 'nav_cheap_sectors', 'nav_cross_sectors',
                          'confidence') if result.get(k) is not None},
                        ensure_ascii=False, default=str)))

        sector_rows = []
        for h in (result.get('hot_sector') or {}).get('hot_sectors', []) or []:
            sector_rows.append((
                scan_date, h.get('sector', '') or '',
                _num(h.get('heat_score')), _num(h.get('main_net_inflow')),
                h.get('heat_level', '') or '', h.get('signal', '') or '',
                h.get('valuation_level', '') or '', h.get('quadrant', '') or '',
                h.get('flow_sustainability', '') or '', h.get('leader_stock', '') or ''))
        if sector_rows:
            cur.executemany(
                'INSERT OR REPLACE INTO sector_hot VALUES(?,?,?,?,?,?,?,?,?,?)', sector_rows)

        alert_rows = []
        for a in anomaly.get('alerts', []) or []:
            alert_rows.append((
                scan_date, str(a.get('code', '')), a.get('name', '') or '',
                a.get('anomaly_type', '') or '',
                _num(a.get('anomaly_score'), 0.0), a.get('level', '') or '',
                _num(a.get('bottom_score')), _num(a.get('volume_ratio')),
                _num(a.get('turnover_rate')), a.get('fund_signal', '') or ''))
        if alert_rows:
            cur.executemany(
                'INSERT OR REPLACE INTO anomaly_alerts VALUES(?,?,?,?,?,?,?,?,?,?)', alert_rows)

        conn.commit()
        return {'scan_date': scan_date, 'hits': len(rows), 'sectors': len(sector_rows),
                'alerts': len(alert_rows), 'db': resolve_db_path(db_path)}
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if own_conn:
            conn.close()


# ---------------------------------------------------------------- 查询 API
def query_hits(code=None, scan_date=None, strategy=None, min_score=None,
               limit=200, db_path=None, conn=None) -> list[dict]:
    """按 代码/日期/策略/分数 过滤命中记录（默认最近 200 条，按日期降序）。"""
    sql = f'SELECT {HIT_COLUMNS} FROM stock_hits WHERE 1=1'
    args: list = []
    if code:
        sql += ' AND code=?'
        args.append(str(code).zfill(6))
    if scan_date:
        sql += ' AND scan_date=?'
        args.append(scan_date)
    if strategy:
        sql += ' AND strategy_id=?'
        try:
            args.append(int(strategy))
        except ValueError:
            raise ValueError(f'strategy 需为数字 1-6，收到 {strategy!r}')
    if min_score is not None:
        sql += ' AND score>=?'
        args.append(float(min_score))
    sql += ' ORDER BY scan_date DESC, score DESC LIMIT ?'
    args.append(int(limit))
    own = conn is None
    conn = conn or connect(db_path)
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        if own:
            conn.close()


def stock_history(code, db_path=None, conn=None) -> list[dict]:
    """单只股票的全部命中历史（按日期升序）→ 趋势回溯。"""
    own = conn is None
    conn = conn or connect(db_path)
    try:
        return [dict(r) for r in conn.execute(
            f'SELECT {HIT_COLUMNS} FROM stock_hits WHERE code=? ORDER BY scan_date, strategy_id',
            (str(code).zfill(6),)).fetchall()]
    finally:
        if own:
            conn.close()


def latest_scan_date(db_path=None, conn=None) -> str | None:
    own = conn is None
    conn = conn or connect(db_path)
    try:
        row = conn.execute('SELECT MAX(scan_date) AS d FROM scan_runs').fetchone()
        return row['d'] if row and row['d'] else None
    finally:
        if own:
            conn.close()


def scan_dates(db_path=None, conn=None) -> list[str]:
    own = conn is None
    conn = conn or connect(db_path)
    try:
        return [r['scan_date'] for r in conn.execute(
            'SELECT scan_date FROM scan_runs ORDER BY scan_date').fetchall()]
    finally:
        if own:
            conn.close()


def previous_hits(before_date, db_path=None, conn=None) -> list[dict]:
    """某日期之前的全部历史命中，按代码聚合：首次/最近命中、命中次数、首次价格、策略集。

    供 signal_tracker 做命中后走势验证。
    """
    sql = """
    WITH first_hits AS (
        SELECT code, MIN(scan_date) AS first_date
        FROM stock_hits WHERE scan_date < ? GROUP BY code
    )
    SELECT h.code, MAX(h.name) AS name, MAX(h.industry) AS industry,
           f.first_date AS first_hit_date, MAX(h.scan_date) AS last_hit_date,
           COUNT(*) AS hit_count,
           (SELECT h2.score FROM stock_hits h2
            WHERE h2.code = f.code AND h2.scan_date = f.first_date
            ORDER BY h2.score DESC LIMIT 1) AS first_score,
           (SELECT h2.price FROM stock_hits h2
            WHERE h2.code = f.code AND h2.scan_date = f.first_date
              AND h2.price IS NOT NULL LIMIT 1) AS first_price,
           GROUP_CONCAT(DISTINCT h.strategy_id) AS strategies,
           AVG(h.deviation) AS avg_deviation
    FROM stock_hits h JOIN first_hits f ON f.code = h.code
    GROUP BY h.code ORDER BY last_hit_date DESC
    """
    own = conn is None
    conn = conn or connect(db_path)
    try:
        return [dict(r) for r in conn.execute(sql, (before_date,)).fetchall()]
    finally:
        if own:
            conn.close()


def compare_with_previous(current_codes=None, current_date=None, db_path=None, conn=None) -> dict:
    """与上一次扫描对比：新增命中 / 消失命中 / 连续命中。"""
    own = conn is None
    conn = conn or connect(db_path)
    try:
        cur_date = current_date or today()
        row = conn.execute('SELECT MAX(scan_date) AS d FROM scan_runs WHERE scan_date<?',
                           (cur_date,)).fetchone()
        prev_date = row['d'] if row else None
        if not prev_date:
            return {'prev_date': None, 'new': [], 'gone': [], 'repeat': []}

        def codes_of(date, exclude_etf=False):
            sql = 'SELECT DISTINCT code FROM stock_hits WHERE scan_date=?'
            if exclude_etf:
                sql += ' AND strategy_id != 5'
            rows = conn.execute(sql, (date,)).fetchall()
            return {r['code'] for r in rows}

        prev_codes = codes_of(prev_date)
        cur_codes = set(current_codes) if current_codes is not None else codes_of(cur_date)
        return {
            'prev_date': prev_date,
            'new': sorted(cur_codes - prev_codes),
            'gone': sorted(prev_codes - cur_codes),
            'repeat': sorted(cur_codes & prev_codes),
        }
    finally:
        if own:
            conn.close()


def stats(db_path=None, conn=None) -> dict:
    """数据库总览：扫描天数/命中总数/各策略分布/最常命中股/最新日期。"""
    own = conn is None
    conn = conn or connect(db_path)
    try:
        def one(sql, args=()):
            row = conn.execute(sql, args).fetchone()
            return list(row)[0] if row else None

        by_strategy = [dict(r) for r in conn.execute(
            'SELECT strategy_id, strategy_name, COUNT(*) AS n FROM stock_hits '
            'GROUP BY strategy_id, strategy_name ORDER BY strategy_id').fetchall()]
        top_stocks = [dict(r) for r in conn.execute(
            'SELECT code, MAX(name) AS name, COUNT(DISTINCT scan_date) AS days, '
            'AVG(score) AS avg_score FROM stock_hits GROUP BY code '
            'ORDER BY days DESC, avg_score DESC LIMIT 10').fetchall()]
        return {
            'db': resolve_db_path(db_path),
            'scan_days': one('SELECT COUNT(*) FROM scan_runs') or 0,
            'latest_date': latest_scan_date(conn=conn),
            'total_hits': one('SELECT COUNT(*) FROM stock_hits') or 0,
            'unique_codes': one('SELECT COUNT(DISTINCT code) FROM stock_hits') or 0,
            'by_strategy': by_strategy,
            'top_stocks': top_stocks,
        }
    finally:
        if own:
            conn.close()


def purge(retention_days, db_path=None, conn=None) -> dict:
    """清理 N 天前的历史（数据保留策略），返回删除量。"""
    cutoff = (datetime.date.today() - datetime.timedelta(days=int(retention_days))).isoformat()
    own = conn is None
    conn = conn or connect(db_path)
    try:
        cur = conn.cursor()
        out = {}
        for table in ('stock_hits', 'sector_hot', 'anomaly_alerts', 'scan_runs'):
            cur.execute(f'DELETE FROM {table} WHERE scan_date<?', (cutoff,))
            out[table] = cur.rowcount
        conn.commit()
        return {'cutoff': cutoff, 'deleted': out}
    finally:
        if own:
            conn.close()


# ---------------------------------------------------------------- CLI 探针
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='扫描历史数据库探针')
    ap.add_argument('action', nargs='?', default='stats',
                    choices=['stats', 'query', 'purge'])
    ap.add_argument('--db', default=None, help='数据库文件路径')
    ap.add_argument('--code', default=None)
    ap.add_argument('--date', default=None)
    ap.add_argument('--strategy', default=None)
    ap.add_argument('--days', default=365, help='purge 保留天数')
    args = ap.parse_args(argv)
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
    except Exception:  # noqa: BLE001
        pass
    if args.action == 'stats':
        s = stats(db_path=args.db)
        print(f"📊 数据库：{s['db']}")
        print(f"   扫描天数 {s['scan_days']}  最新 {s['latest_date']}  "
              f"命中 {s['total_hits']} 条 / {s['unique_codes']} 只")
        for st in s['by_strategy']:
            print(f"   策略{st['strategy_id']} {st['strategy_name']}: {st['n']} 条")
        for t in s['top_stocks'][:5]:
            print(f"   常客: {t['code']} {t['name']} 命中 {t['days']} 天 均分 {t['avg_score']:.0f}")
        return 0
    if args.action == 'query':
        rows = query_hits(code=args.code, scan_date=args.date, strategy=args.strategy,
                          db_path=args.db)
        for r in rows[:50]:
            print(f"{r['scan_date']}  {r['code']} {r['name']:<8} 策略{r['strategy_id']} "
                  f"分 {r['score']}  {r['reason'][:40]}")
        print(f"\n共 {len(rows)} 条")
        return 0
    r = purge(args.days, db_path=args.db)
    print(f"🧹 已清理 {r['cutoff']} 之前的数据：{r['deleted']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
