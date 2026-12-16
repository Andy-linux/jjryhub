"""Explicit, at-most-once submission to the local batch adapter."""

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import httpx

from . import ingest

URL = 'http://127.0.0.1:8793/gbc/batch'
_MAX_ITEM = 2 * 1024 * 1024 + 4096
_UNKNOWN = '本机 GBC 结果未核实，请先核对服务记录，未再次发送。'
_REJECTED = {
    403: '本机 GBC 凭据不匹配，请核对服务配置。',
    409: '本机 GBC 配方不匹配，请核对服务配置。',
    413: '本机 GBC 拒收过大的预览。',
    422: '本机 GBC 无法接收这批预览。',
    429: '本机 GBC 服务正忙，请稍后重试。',
}


def setup(db: sqlite3.Connection) -> None:
    """Once at startup, inside the application's setup transaction."""
    db.execute('''CREATE TABLE IF NOT EXISTS vision (
        sha TEXT, url TEXT, profile TEXT, state TEXT NOT NULL, raw TEXT, attempt TEXT,
        PRIMARY KEY (sha, url, profile))''')
    if 'attempt' not in {r[1] for r in db.execute('PRAGMA table_info(vision)')}:
        db.execute('ALTER TABLE vision ADD COLUMN attempt TEXT')
    db.execute('UPDATE vision SET attempt=lower(hex(randomblob(16))) WHERE attempt IS NULL')
    db.execute("UPDATE vision SET state='unknown' WHERE state='running'")
    db.execute('CREATE TABLE IF NOT EXISTS vision_count (id INTEGER PRIMARY KEY, n INTEGER NOT NULL)')
    db.execute('INSERT OR IGNORE INTO vision_count VALUES (1, 0)')


def calls(db: sqlite3.Connection) -> int:
    """Batch attempts, counted on reservation, including connection failures."""
    return db.execute('SELECT n FROM vision_count WHERE id=1').fetchone()[0]


def pending(db: sqlite3.Connection, sha: str, url: str, profile: str) -> str | None:
    """Unresolved calls block the original across recipe changes, unlike success cache hits."""
    row = db.execute("SELECT state FROM vision WHERE sha=? AND state IN ('running','unknown')",
                     (sha,)).fetchone()
    return row[0] if row else None


def pending_key(db: sqlite3.Connection, sha: str) -> str:
    row = db.execute("SELECT attempt FROM vision WHERE sha=? AND state IN ('running','unknown')",
                     (sha,)).fetchone()
    return row[0] if row else ''


def reconcile(db: sqlite3.Connection, sha: str, key: str) -> None:
    """Only release the attempt the user saw, within the caller's transaction."""
    result = db.execute("DELETE FROM vision WHERE sha=? AND attempt=? AND state='unknown'", (sha, key))
    if not result.rowcount:
        raise ValueError('只能核销当前待核结果，请先刷新标注状态。')


@contextmanager
def _write(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        yield db


def reset(db_path: Path, sha: str, url: str, profile: str) -> None:
    """The caller must explicitly reconcile an ambiguous attempt first."""
    with _write(db_path) as db:
        reconcile(db, sha, pending_key(db, sha))


def _batch(url, profile, key, previews):
    files = [('image', (f'{i:02d}.webp', p, 'image/webp')) for i, p in enumerate(previews)]
    headers = {'Authorization': 'Bearer ' + key} if key else {}
    timeout = httpx.Timeout(3600, connect=8)
    with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        with client.stream('POST', url, headers=headers, data={'profile': profile}, files=files) as response:
            response.raise_for_status()
            buf = bytearray()
            for chunk in response.iter_bytes():
                if len(buf) + len(chunk) > len(files) * _MAX_ITEM:
                    raise ValueError('批回执过大')
                buf.extend(chunk)
    return json.loads(buf)


def _fault(obj):
    return 'error' in obj or obj.get('errors') or obj.get('fault') or obj.get('faults')


def _grounded(graph):
    """Adapter guarantees beyond permissive sidecar imports: a caption alone is not a graph."""
    vertices = graph['vertices']
    if not isinstance(vertices, list) or graph.get('img_path') is not None or _fault(graph):
        return False
    ids = {v['vertex_id'] for v in vertices}
    if len(ids) != len(vertices) or sum(v['label'] == 'image' for v in vertices) != 1:
        return False
    entities = 0
    for v in vertices:
        if _fault(v) or not isinstance(v['descs'], list) or not any(d['text'].strip() for d in v['descs']):
            return False
        if not isinstance(v['out_edges'], list) or any(
                e['target'] not in ids or e['source'] != v['vertex_id'] for e in v['out_edges']):
            return False
        if v['label'] == 'entity':
            box = v['bbox']
            if not (0 <= box['left'] < box['right'] <= 1 and 0 <= box['top'] < box['bottom'] <= 1):
                return False
            if not isinstance(v['in_edges'], list) or not any(
                    e['source'] in ids and e['target'] == v['vertex_id'] and e['text'].strip()
                    for e in v['in_edges']):
                return False
            entities += 1
    return entities > 0


def _empty(state='unknown', error=_UNKNOWN):
    return dict(state=state, annotations=[], raw=None, error=error, reused=False)


def _checked(item, preview, profile, *, cached=False):
    # Recheck even cached records against the bytes that would actually be sent.
    try:
        if cached:
            item = json.loads(item)
        receipt = item['receipt']
        if (_fault(item) or _fault(receipt) or receipt['complete'] is not True
                or receipt['profile'] != profile
                or receipt['input_sha256'] != hashlib.sha256(preview).hexdigest()
                or not _grounded(item['graph'])):
            return _empty(), None
        raw = {'graph': item['graph'], 'receipt': receipt}
        encoded = json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if len(encoded.encode()) <= _MAX_ITEM:
            annotations = ingest.normalize({'graph': raw['graph']})
            # Only out_edges survive as links, and rounding may collapse a tiny region.
            linked = {e['target'] for a in annotations for e in a['links']
                      if e['target'] != a['vertex'] and e['text'].strip()}
            for a in annotations:
                if a['kind'] == 'entity':
                    left, top, right, bottom = a['bbox']
                    if a['vertex'] not in linked or left >= right or top >= bottom:
                        return _empty(), None
            if {'entity', 'image'} <= {a['kind'] for a in annotations}:
                return dict(state='gbc', annotations=annotations, raw=raw, error='', reused=cached), encoded
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        pass
    return _empty(), None


def _submit(url, profile, key, previews):
    # Only failures known to precede inference can release the reservation.
    try:
        data = _batch(url, profile, key, previews)
        if isinstance(data, dict) and not _fault(data) and isinstance(data.get('items'), list):
            return data['items'], None
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return [], '未连上本机 GBC 服务，请启动服务后重试。'
    except httpx.HTTPStatusError as exc:
        return [], _REJECTED.get(exc.response.status_code)
    except (httpx.HTTPError, ValueError, RecursionError, OSError):
        pass
    return [], None


def annotate(db_path: Path, targets: list[tuple[str, bytes]], url: str, profile: str,
             key: str = '') -> dict[str, dict]:
    if url != URL or not profile.strip():
        raise ValueError('请配置本机 GBC 批接口和配方。')
    previews = {}
    for sha, preview in targets:
        if not preview or previews.setdefault(sha, preview) != preview:
            raise ValueError('预览为空或同一原图的预览不一致。')
    if not 1 <= len(previews) <= 20:
        raise ValueError('请选择 1–20 张图片。')

    # Reserve in input order. The writer lock ends before HTTP or graph validation.
    cached, fresh = {}, []
    with _write(db_path) as db:
        for sha in previews:
            blocked = pending(db, sha, url, profile)
            row = (blocked, None) if blocked else db.execute(
                'SELECT state, raw FROM vision WHERE sha=? AND url=? AND profile=?',
                (sha, url, profile)).fetchone()
            if row:
                cached[sha] = row
            else:
                fresh.append(sha)
        if fresh:
            db.executemany("INSERT INTO vision VALUES (?,?,?,'running',NULL,lower(hex(randomblob(16))))",
                           [(sha, url, profile) for sha in fresh])
            db.execute('UPDATE vision_count SET n=n+1 WHERE id=1')

    results, updates = {}, []
    for sha, (state, raw) in cached.items():
        if state == 'gbc':
            results[sha], _ = _checked(raw, previews[sha], profile, cached=True)
            if results[sha]['state'] == 'unknown':
                updates.append(('unknown', None, sha, url, profile, 'gbc'))
        elif state == 'running':
            results[sha] = _empty('running', '本机 GBC 正在标注，未重复发送。')
        else:
            results[sha] = _empty()

    if fresh:
        items, rejection = _submit(url, profile, key, [previews[s] for s in fresh])
        for i, sha in enumerate(fresh):
            if rejection:
                results[sha] = _empty('failed', rejection)
                continue
            # Never shift replies to fill a hole, even if another digest looks right.
            item = items[i] if i < len(items) else None
            results[sha], raw = _checked(item, previews[sha], profile)
            updates.append((results[sha]['state'], raw, sha, url, profile, 'running'))

    if fresh or updates:
        with _write(db_path) as db:
            if fresh and rejection:
                db.executemany("DELETE FROM vision WHERE sha=? AND url=? AND profile=? AND state='running'",
                               [(sha, url, profile) for sha in fresh])
            db.executemany('UPDATE vision SET state=?, raw=? WHERE sha=? AND url=? AND profile=? AND state=?',
                           updates)
    return {sha: results[sha] for sha in previews}
