# -*- coding: utf-8 -*-
"""kb_sync.py — 知识库同步引擎：目标管理 + bundle 构建 + 失败隔离

状态文件 ~/.stock-valuation-screener/kb_state.json（环境变量
STOCK_SCREENER_STATE_DIR 可覆盖整个目录）：
  targets:    [{'name','type','path','options','created'}...]
  sync_state: {目标名: {notes/docs/memos/pages: {key: {hash,...}}}}（联网适配器幂等映射）
  last_sync:  日期

程序化入口（供 kb_cli / daily_scan 调用）：
  add_target / remove_target / list_targets
  build_bundle(payload)      # 扫描结果 dict → 渲染好的知识库 bundle
  run_sync(targets, bundle)  # 逐目标同步（失败隔离）
  sync(payload, target=...)  # 一站式：bundle + 同步 + 状态落盘
"""
from __future__ import annotations

import datetime
import json
import os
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

import knowledge_base_kb_adapters as kb_adapters
import knowledge_base_kb_render as kb_render
import knowledge_base_scan_store as scan_store
STATE_FILE = 'kb_state.json'
DEFAULT_STATE_DIR = os.path.join(os.path.expanduser('~'), '.stock-valuation-screener')


def state_dir() -> str:
    return os.environ.get('STOCK_SCREENER_STATE_DIR') or DEFAULT_STATE_DIR


def _state_path() -> str:
    return os.path.join(state_dir(), STATE_FILE)


def _today() -> str:
    return datetime.date.today().isoformat()


def load_state() -> Dict[str, Any]:
    p = _state_path()
    if not os.path.exists(p):
        return {'targets': [], 'sync_state': {}, 'last_sync': ''}
    try:
        with open(p, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, ValueError):
        return {'targets': [], 'sync_state': {}, 'last_sync': ''}
    if not isinstance(data, dict):
        return {'targets': [], 'sync_state': {}, 'last_sync': ''}
    data.setdefault('targets', [])
    data.setdefault('sync_state', {})
    return data


def save_state(state: Dict[str, Any]) -> None:
    p = _state_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 目标管理
def add_target(name: str, type_: str, path: str = '',
               options: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    name = str(name or '').strip()
    if not name:
        return {'success': False, 'error': '目标名称不能为空'}
    if type_ not in kb_adapters.TARGET_TYPES:
        return {'success': False,
                'error': f'未知类型 {type_}，支持：{"/".join(kb_adapters.TARGET_TYPES)}'}
    if type_ not in kb_adapters.NET_TYPES and not path:
        return {'success': False, 'error': f'{type_} 目标需要 path（目录或 sqlite 文件）'}
    st = load_state()
    if any(t['name'] == name for t in st['targets']):
        return {'success': False, 'error': f'目标 {name} 已存在（remove 后可重建）'}
    st['targets'].append({'name': name, 'type': type_, 'path': path or '',
                          'options': dict(options or {}), 'created': _today()})
    save_state(st)
    return {'success': True, 'target': st['targets'][-1], 'total': len(st['targets'])}


def remove_target(name: str) -> Dict[str, Any]:
    st = load_state()
    before = len(st['targets'])
    st['targets'] = [t for t in st['targets'] if t['name'] != name]
    st['sync_state'].pop(name, None)
    if len(st['targets']) == before:
        return {'success': False, 'error': f'未找到目标 {name}'}
    save_state(st)
    return {'success': True, 'removed': name, 'total': len(st['targets'])}


def list_targets() -> List[Dict[str, Any]]:
    out = []
    for t in load_state()['targets']:
        out.append({'name': t['name'], 'type': t['type'],
                    'path': t.get('path') or '', 'options': t.get('options') or {},
                    'created': t.get('created', ''),
                    'net': t['type'] in kb_adapters.NET_TYPES})
    return out


# ---------------------------------------------------------------- bundle 构建
def build_bundle(payload: Dict, what: Optional[List[str]] = None) -> Dict[str, Any]:
    """扫描结果 dict → 渲染好的知识库 bundle。

    what 子集（默认全部）：stocks / digest / sectors / anomaly / moc。
    payload 兼容 daily_scan.run() 返回值 + --save-json 的 scan payload
    （需含 results；analyses/hot_sector/anomaly/portfolio 可选）。
    """
    what = what or ['stocks', 'digest', 'sectors', 'anomaly', 'moc']
    scan_date = payload.get('scan_date') or scan_store.today()
    meta = {'scan_date': scan_date, 'generated': _today(),
            'backend': payload.get('backend', '')}
    bundle: Dict[str, Any] = {'meta': meta, 'payload': payload}

    results = payload.get('results') or []
    analyses_map = {a.get('code'): a for a in (payload.get('analyses') or [])
                    if isinstance(a, dict) and a.get('code')}
    if 'stocks' in what:
        stocks = []
        for hit in kb_render.merge_hits_by_code(results)[:100]:  # 上限 100 张卡，防刷屏
            stocks.append({'code': str(hit.get('code', '')),
                           'name': hit.get('name', '') or '',
                           'md': kb_render.render_stock_card(
                               {**hit, 'scan_date': scan_date},
                               analyses_map.get(hit.get('code')))})
        bundle['stocks'] = stocks
    if 'digest' in what:
        compare = payload.get('compare')
        if compare is None and results:
            try:
                compare = scan_store.compare_with_previous(
                    current_codes={str(r.get('code')) for r in results},
                    current_date=scan_date)
            except Exception:
                compare = None
        bundle['digest'] = {'date': scan_date,
                            'md': kb_render.render_daily_digest(
                                {**meta, 'universe_size': payload.get('universe_size', 0),
                                 'portfolio': payload.get('portfolio')},
                                kb_render.merge_hits_by_code(results),
                                compare=compare,
                                tracking=payload.get('tracking'))}
    if 'sectors' in what and (payload.get('hot_sector') or payload.get('nav_sector')):
        bundle['sectors'] = {'md': kb_render.render_sector_note(
            payload.get('hot_sector'), payload.get('nav_sector'), scan_date)}
    if 'anomaly' in what and payload.get('anomaly'):
        bundle['anomaly'] = {'md': kb_render.render_anomaly_note(
            payload.get('anomaly'), scan_date)}
    if 'moc' in what:
        try:
            dates = scan_store.scan_dates()
        except Exception:
            dates = [scan_date]
        if scan_date not in dates:
            dates.append(scan_date)
        bundle['moc'] = {'md': kb_render.render_moc(
            dates, kb_render.merge_hits_by_code(results))}
    has_content = bool(bundle.get('stocks') or bundle.get('digest'))
    if not has_content:
        return {}
    return bundle


# ---------------------------------------------------------------- 同步
def run_sync(targets: List[Dict], bundle: Dict,
             sync_maps: Dict) -> Tuple[List[str], List[str], Dict[str, List[str]]]:
    """逐目标同步（失败隔离）。返回 (成功名, 失败名, {目标名: 写入明细})。"""
    ok, failed, details = [], [], {}
    for t in targets:
        try:
            files = kb_adapters.sync_target(t, bundle, sync_maps)
        except Exception as e:  # noqa: BLE001 - 失败隔离：单目标失败不拖垮其它目标
            failed.append(t['name'])
            details[t['name']] = [f'❌ {type(e).__name__}: {e}']
            continue
        ok.append(t['name'])
        details[t['name']] = [str(f) for f in files]
    return ok, failed, details


def sync(payload: Dict, target: str = '', what: Optional[List[str]] = None,
         targets_override: Optional[List[Dict]] = None) -> Dict[str, Any]:
    """程序化同步入口（kb_cli / daily_scan 用）。

    targets_override 供测试/临时目标注入；正常走 kb_state 里登记的目标。
    """
    if targets_override is None:
        st = load_state()
        all_targets = st['targets']
        if not all_targets:
            return {'success': False,
                    'error': '还没有知识库目标，先 kb_cli.py add-target 登记目标（类型支持 '
                             + '/'.join(kb_adapters.TARGET_TYPES) + '）'}
        targets = [t for t in all_targets if not target or t['name'] == target]
        if not targets:
            return {'success': False, 'error': f'未找到目标 {target}'}
    else:
        targets = [t for t in targets_override if not target or t['name'] == target]
        if not targets:
            return {'success': False, 'error': f'未找到目标 {target}'}
    bundle = build_bundle(payload, what)
    if not bundle:
        return {'success': False, 'error': '没有可写入的内容（payload 缺 results 或为空）'}
    st = load_state()
    sync_maps = st.setdefault('sync_state', {})
    ok, failed, details = run_sync(targets, bundle, sync_maps)
    if ok:
        st['last_sync'] = _today()
    save_state(st)
    return {'success': bool(ok), 'ok': ok, 'failed': failed, 'details': details,
            'what': what or ['stocks', 'digest', 'sectors', 'anomaly', 'moc'],
            'scan_date': bundle['meta']['scan_date'],
            'stocks': len(bundle.get('stocks', []))}
