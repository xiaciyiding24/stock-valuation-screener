# -*- coding: utf-8 -*-
"""kb_reader.py — 从知识库读回扫描结果（读取端）

支持读取的类型：
  markdown / obsidian  解析 frontmatter + 正文（股票卡按 code 定位文件名；
                       日报解析 TOP 命中表）
  json                 读 scan_bundle.json
  csv                  读 hits.csv
  sqlite               查 stock_hits / sector_hot / anomaly_alerts 表（= scan_store）
  ima                  sync_state 映射 → get_doc_content；退化标题搜索（联网）
  dify                 retrieve 检索接口按 query 搜索（联网）
  yuque / siyuan       按 sync_state 映射拉原文再解析（联网）
  notion / flomo       不支持读回（notion 块结构不适合全文契约；flomo 无读取 API），
                       调用时返回明确错误说明。

解析契约 = kb_render 的渲染格式（frontmatter / TOP 命中表 / 触发理由段）。
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re
import sys
from typing import Any
from typing import Dict
from typing import List
from typing import Optional
from typing import Tuple

sys.dont_write_bytecode = True

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import knowledge_base_kb_http as kb_http
import knowledge_base_kb_render as kb_render
import knowledge_base_kb_sync as kb_sync
import knowledge_base_scan_store as scan_store
# ---------------------------------------------------------------- Markdown 解析
def parse_frontmatter(md: str) -> Tuple[Dict[str, Any], str]:
    """解析 kb_render._fm 产出的极简 frontmatter。返回 (meta, 正文)。"""
    meta: Dict[str, Any] = {}
    if not md.startswith('---'):
        return meta, md
    end = md.find('\n---', 3)
    if end == -1:
        return meta, md
    body = md[end + 4:].lstrip('\n')
    key = None
    for line in md[3:end].strip().splitlines():
        if line.startswith('  - ') and key:
            if not isinstance(meta.get(key), list):
                meta[key] = []
            meta[key].append(line[4:].strip())
            continue
        m = re.match(r'^([A-Za-z_][\w]*):\s*(.*)$', line)
        if m:
            key = m.group(1)
            val = m.group(2).strip().strip('"')
            meta[key] = [] if val == '' else val
    return meta, body


def _parse_hits_table(body: str) -> List[Dict[str, Any]]:
    """解析日报 TOP 命中表 `| 代码 | 名称 | 板块 | 策略 | 评分 | PE | PB | ROE | 风险 |`。"""
    rows = []
    for line in body.splitlines():
        line = line.strip()
        if not (line.startswith('|') and line.endswith('|')):
            continue
        cells = [c.strip() for c in line.strip('|').split('|')]
        if len(cells) < 5 or cells[0] in ('代码',):
            continue
        if set(cells[0]) <= set('-: '):
            continue
        if not re.fullmatch(r'\d{6}', cells[0]):
            continue

        def _f(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        rows.append({'code': cells[0], 'name': cells[1], 'industry': cells[2],
                     'strategies': cells[3], 'score': _f(cells[4]),
                     'pe_ttm': _f(cells[5]) if len(cells) > 5 else None,
                     'pb': _f(cells[6]) if len(cells) > 6 else None,
                     'roe': _f(cells[7]) if len(cells) > 7 else None,
                     'risk_level': cells[8] if len(cells) > 8 else ''})
    return rows


def _section(body: str, title: str) -> str:
    """取 `## <title>` 到下一个 `## ` 之间的正文。"""
    m = re.search(rf'## {re.escape(title)}\s*\n(.*?)(?=\n## |\Z)', body, re.S)
    return m.group(1).strip() if m else ''


def parse_stock_card_md(md: str) -> Dict[str, Any]:
    """解析股票卡：frontmatter + 触发理由 + 量化信号。"""
    meta, body = parse_frontmatter(md)
    quant: Dict[str, Any] = {}
    for line in _section(body, '量化信号').splitlines():
        m = re.match(r'^- ([^：]+)：(.*)$', line.strip())
        if m:
            quant[m.group(1).strip()] = m.group(2).strip()
    risks = [l.lstrip('- ').strip() for l in _section(body, '风险提示').splitlines()
             if l.strip().startswith('-')]
    chain = [l.lstrip('- ').strip() for l in _section(body, '触发逻辑链').splitlines()
             if l.strip().startswith('-')]
    return {'code': str(meta.get('code', '')).zfill(6), 'name': meta.get('name', ''),
            'industry': meta.get('industry', ''), 'scan_date': meta.get('scan_date', ''),
            'strategies': meta.get('strategies', ''), 'score': meta.get('score', ''),
            'deviation': meta.get('deviation', ''), 'risk_level': meta.get('risk_level', ''),
            'reason': _section(body, '触发理由') or '',
            'trigger_chain': chain, 'quant': quant, 'risks': risks, 'meta': meta}


def parse_digest_md(md: str) -> Dict[str, Any]:
    """解析每日日报：frontmatter + TOP 命中表 + 对比段。"""
    meta, body = parse_frontmatter(md)
    return {'scan_date': meta.get('scan_date', ''),
            'backend': meta.get('backend', ''),
            'hits': len(_parse_hits_table(body)),
            'rows': _parse_hits_table(body),
            'compare': _section(body, '与上一期对比'),
            'tracking': _section(body, '命中跟踪回顾（历史命中 → 现价验证）'),
            'meta': meta}


# ---------------------------------------------------------------- 本地目标读取
def _read_local_md(target: Dict, rel_parts: List[str]) -> Optional[str]:
    p = os.path.join(target.get('path') or '', *rel_parts)
    if not os.path.exists(p):
        return None
    with open(p, 'r', encoding='utf-8') as f:
        return f.read()


def _find_stock_card(target: Dict, code: str) -> Optional[str]:
    root = target.get('path') or ''
    for p in glob.glob(os.path.join(root, '股票卡', f'{code}*.md')):
        with open(p, 'r', encoding='utf-8') as f:
            return f.read()
    return None


def _read_json_bundle(target: Dict) -> Optional[Dict]:
    p = os.path.join(target.get('path') or '', 'scan_bundle.json')
    if not os.path.exists(p):
        return None
    try:
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError, ValueError):
        return None


def _read_csv_rows(target: Dict, fname: str) -> List[Dict[str, str]]:
    p = os.path.join(target.get('path') or '', fname)
    if not os.path.exists(p):
        return []
    with open(p, 'r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- 读取 API
UNSUPPORTED_READ = ('notion', 'flomo')


def _unsupported(target: Dict) -> Dict[str, Any]:
    return {'success': False,
            'error': f'{target.get("type")} 目标不支持读回'
                     '（notion 为块结构、flomo 无读取 API）；'
                     '请用 markdown/json/sqlite/csv/dify/ima 等类型'}


def read_stock(code: str, target: Dict) -> Dict[str, Any]:
    """按股票代码从目标知识库读回股票卡。"""
    code = str(code or '').strip().zfill(6)
    t = target.get('type')
    if t in UNSUPPORTED_READ:
        return _unsupported(target)
    if t in ('markdown', 'obsidian'):
        md = _find_stock_card(target, code)
        if md is None:
            return {'success': False,
                    'error': f'目标 {target.get("name")} 中未找到股票 {code} 的卡片'}
        return {'success': True, 'source': t, 'card': parse_stock_card_md(md)}
    if t == 'json':
        bundle = _read_json_bundle(target) or {}
        for s in bundle.get('stocks', []):
            if str(s.get('code', '')).zfill(6) == code:
                return {'success': True, 'source': 'json',
                        'card': parse_stock_card_md(s.get('md', ''))}
        return {'success': False, 'error': f'bundle 中无股票 {code}'}
    if t == 'csv':
        for row in _read_csv_rows(target, 'hits.csv'):
            if str(row.get('code', '')).zfill(6) == code:
                return {'success': True, 'source': 'csv', 'card': dict(row)}
        return {'success': False, 'error': f'hits.csv 中无股票 {code}'}
    if t == 'sqlite':
        rows = scan_store.query_hits(code=code, db_path=target.get('path'))
        if not rows:
            return {'success': False, 'error': f'sqlite 中无股票 {code} 的命中记录'}
        return {'success': True, 'source': 'sqlite', 'card': rows[0], 'rows': rows}
    md = _fetch_remote_doc(target, f'stock:{code}', code)
    if md is None:
        return {'success': False,
                'error': f'未能从 {t} 读到股票 {code}（需先 write 过，或有检索权限）'}
    return {'success': True, 'source': t, 'card': parse_stock_card_md(md)}


def read_digest(date: str, target: Dict) -> Dict[str, Any]:
    """按日期从目标知识库读回每日日报。"""
    t = target.get('type')
    if t in UNSUPPORTED_READ:
        return _unsupported(target)
    if t in ('markdown', 'obsidian'):
        md = _read_local_md(target, ['日报', f'{date}.md'])
        if md is None:
            return {'success': False,
                    'error': f'目标 {target.get("name")} 中未找到 {date} 的日报'}
        return {'success': True, 'source': t, 'digest': parse_digest_md(md)}
    if t == 'json':
        bundle = _read_json_bundle(target) or {}
        d = bundle.get('digest') or {}
        if str(d.get('date')) == str(date):
            return {'success': True, 'source': 'json',
                    'digest': parse_digest_md(d.get('md', ''))}
        return {'success': False, 'error': f'bundle 中无 {date} 的日报'}
    if t == 'sqlite':
        rows = scan_store.query_hits(scan_date=date, db_path=target.get('path'))
        if not rows:
            return {'success': False, 'error': f'sqlite 中无 {date} 的命中记录'}
        return {'success': True, 'source': 'sqlite',
                'digest': {'scan_date': date, 'rows': rows,
                           'hits': len(rows), 'meta': {}}}
    md = _fetch_remote_doc(target, f'digest:{date}', f'扫描日报 {date}')
    if md is None:
        return {'success': False, 'error': f'未能从 {t} 读到 {date} 的日报'}
    return {'success': True, 'source': t, 'digest': parse_digest_md(md)}


# ---------------------------------------------------------------- 联网目标读取
def _fetch_remote_doc(target: Dict, map_key: str, query: str) -> Optional[str]:
    """联网目标取 markdown 正文：优先 sync_state 里的幂等映射，退化到搜索。"""
    t = target.get('type')
    sm = (kb_sync.load_state().get('sync_state') or {}).get(target.get('name'), {})
    if t == 'ima':
        import knowledge_base_ima_client as ima_client
        client = ima_client.ImaClient()
        rec = (sm.get('notes') or {}).get(map_key) or {}
        if rec.get('note_id'):
            try:
                md = client.get_doc_content(rec['note_id'], plain=False)
                if md:
                    return md
            except ima_client.ImaError:
                pass
        # 退化：标题搜索（订阅库正文禁拉，个人笔记可读）
        try:
            hits = client.search_note(query)
        except ima_client.ImaError:
            return None
        if not hits:
            return None
        nid = hits[0].get('note_id') or hits[0].get('id')
        if not nid:
            return None
        try:
            return client.get_doc_content(nid, plain=False)
        except ima_client.ImaError:
            return None
    if t == 'dify':
        r = dify_retrieve(query, target)
        if r.get('success') and r.get('records'):
            # 取最高分记录的段落拼回（segment 级检索，正文近似还原）
            best = max(r['records'], key=lambda x: x.get('score') or 0)
            return best.get('content') or None
        return None
    if t == 'yuque':
        from urllib.parse import quote
        token = os.environ.get('YUQUE_TOKEN')
        repo = (target.get('options') or {}).get('repo')
        rec = (sm.get('docs') or {}).get(map_key) or {}
        if not (token and repo and rec.get('slug')):
            return None
        try:
            _status, obj = kb_http.get_json(
                f'https://www.yuque.com/api/v2/repos/{quote(repo, safe="")}/docs/{rec["slug"]}',
                {'X-Auth-Token': token}, timeout=30)
        except (kb_http.HttpError, OSError):
            return None
        return ((obj.get('data') or {}).get('body') if isinstance(obj, dict) else None)
    if t == 'siyuan':
        opts = target.get('options') or {}
        endpoint = (opts.get('endpoint') or os.environ.get('SIYUAN_ENDPOINT')
                    or 'http://127.0.0.1:6806').rstrip('/')
        rec = (sm.get('docs') or {}).get(map_key) or {}
        if not rec.get('doc_id'):
            return None
        headers = {}
        token = opts.get('token') or os.environ.get('SIYUAN_TOKEN')
        if token:
            headers['Authorization'] = f'Token {token}'
        try:
            _status, obj = kb_http.post_json(endpoint + '/api/export/exportMdContent',
                                             {'id': rec['doc_id']}, headers, timeout=15)
        except (kb_http.HttpError, OSError):
            return None
        if isinstance(obj, dict) and obj.get('code') == 0:
            return (obj.get('data') or {}).get('content')
    return None


def dify_retrieve(query: str, target: Dict, top_k: int = 5) -> Dict[str, Any]:
    """Dify 知识库检索（Dataset retrieve 接口）。"""
    api_key = os.environ.get('DIFY_API_KEY')
    base = (os.environ.get('DIFY_BASE_URL') or 'https://api.dify.ai/v1').rstrip('/')
    opts = target.get('options') or {}
    dataset_id = opts.get('dataset_id')
    if not api_key or not dataset_id:
        return {'success': False,
                'error': 'dify 检索需要：环境变量 DIFY_API_KEY + '
                         'add-target 时 --option dataset_id=xxx'}
    try:
        _status, obj = kb_http.post_json(
            f'{base}/datasets/{dataset_id}/retrieve',
            {'query': query,
             'retrieval_model': {'search_method': opts.get('search_method', 'hybrid_search'),
                                 'reranking_enable': True, 'top_k': top_k,
                                 'score_threshold_enabled': False}},
            {'Authorization': f'Bearer {api_key}'}, timeout=30)
    except (kb_http.HttpError, OSError) as e:
        return {'success': False, 'error': str(e)}
    records = obj.get('records') or [] if isinstance(obj, dict) else []
    out = []
    for rec in records:
        seg = rec.get('segment') or {}
        doc = seg.get('document') or {}
        out.append({'score': rec.get('score'), 'content': seg.get('content', ''),
                    'doc_id': doc.get('id', ''), 'doc_name': doc.get('name', ''),
                    'position': seg.get('position')})
    return {'success': True, 'source': 'dify', 'records': out}


# ---------------------------------------------------------------- 搜索
def search_kb(query: str, target: Dict) -> Dict[str, Any]:
    """知识库搜索：本地类型按文件名/内容 grep，sqlite 查表，ima 标题搜索，
    dify 走 retrieve 语义检索。"""
    t = target.get('type')
    if t in ('markdown', 'obsidian'):
        root = target.get('path') or ''
        hits = []
        for p in glob.glob(os.path.join(root, '**', '*.md'), recursive=True):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    text = f.read()
            except OSError:
                continue
            if query in text or query in os.path.basename(p):
                hits.append({'path': p,
                             'title': os.path.splitext(os.path.basename(p))[0]})
        return {'success': True, 'source': t, 'hits': hits}
    if t == 'json':
        bundle = _read_json_bundle(target) or {}
        hits = []
        for s in bundle.get('stocks', []):
            if query in (s.get('md', '') + str(s.get('code', '')) + (s.get('name') or '')):
                hits.append({'key': f'stock:{s["code"]}',
                             'title': kb_render.stock_label(str(s.get('code')),
                                                            s.get('name') or '')})
        if 'digest' in bundle and query in (bundle['digest'] or {}).get('md', ''):
            hits.append({'key': f'digest:{bundle["digest"]["date"]}',
                         'title': f'扫描日报 {bundle["digest"]["date"]}'})
        return {'success': True, 'source': 'json', 'hits': hits}
    if t == 'sqlite':
        if not os.path.exists(target.get('path') or ''):
            return {'success': False, 'error': f'sqlite 文件不存在：{target.get("path")}'}
        rows = scan_store.query_hits(code=query if query.isdigit() else None,
                                     db_path=target.get('path'))
        if not rows and not query.isdigit():
            import sqlite3
            conn = sqlite3.connect(target['path'])
            conn.row_factory = sqlite3.Row
            try:
                rows = [dict(r) for r in conn.execute(
                    'SELECT DISTINCT code, name FROM stock_hits WHERE name LIKE ? '
                    'OR industry LIKE ? LIMIT 50',
                    (f'%{query}%', f'%{query}%')).fetchall()]
            finally:
                conn.close()
        return {'success': True, 'source': 'sqlite',
                'hits': [{'key': f'stock:{r["code"]}',
                          'title': f'{r["code"]} {r.get("name", "")}'} for r in rows]}
    if t == 'csv':
        seen = set()
        hits = []
        for r in _read_csv_rows(target, 'hits.csv'):
            if query in (r.get('name', '') + r.get('code', '') + r.get('industry', '')):
                key = f'stock:{r.get("code")}'
                if key not in seen:
                    seen.add(key)
                    hits.append({'key': key,
                                 'title': kb_render.stock_label(str(r.get('code')),
                                                                r.get('name') or '')})
        return {'success': True, 'source': 'csv', 'hits': hits}
    if t == 'ima':
        import knowledge_base_ima_client as ima_client
        try:
            client = ima_client.ImaClient()
            notes = client.search_note(query)
        except ima_client.ImaError as e:
            return {'success': False, 'error': str(e)}
        return {'success': True, 'source': 'ima',
                'hits': [{'key': n.get('note_id') or n.get('id', ''),
                          'title': n.get('title', '')} for n in notes]}
    if t == 'dify':
        r = dify_retrieve(query, target)
        if not r.get('success'):
            return r
        return {'success': True, 'source': 'dify',
                'hits': [{'key': rec['doc_id'], 'title': rec['doc_name'],
                          'score': rec['score'], 'snippet': (rec['content'] or '')[:200]}
                         for rec in r.get('records', [])]}
    return {'success': False,
            'error': f'{t} 目标暂不支持搜索（试试 markdown/json/sqlite/csv/ima/dify）'}


def get_target(name: str) -> Optional[Dict]:
    """按名称取已登记目标。"""
    for t in kb_sync.list_targets():
        if t['name'] == name:
            return t
    return None
