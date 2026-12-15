"""Local-only deterministic annotation runs. The Hub supplies identity, graph and storage."""
import json
import os
import secrets
import time
from contextlib import contextmanager, nullcontext

from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from planner import MAX_OUTPUTS


class Run(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    batch: str = Field(default='sample', pattern='^(sample|[0-9a-f]{16})$')
    lines: list[int] | None = Field(default=None, min_length=1, max_length=50)
    outputs: list[list[dict]] = Field(default_factory=lambda: [[]], min_length=1, max_length=MAX_OUTPUTS)


def setup(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS headless_grant(
        space TEXT, asset TEXT, PRIMARY KEY(space, asset));
    CREATE TABLE IF NOT EXISTS headless_run(
        space TEXT, pid TEXT, batch TEXT, PRIMARY KEY(space, pid));
    CREATE TRIGGER IF NOT EXISTS headless_drop AFTER DELETE ON asset BEGIN
        DELETE FROM headless_grant WHERE space=OLD.space AND asset=OLD.id;
    END;
    ''')


def _grants(db, sid):
    return [r[0] for r in db.execute('SELECT asset FROM headless_grant WHERE space=? ORDER BY asset', (sid,))]


def _read(hub, asset):
    # upload_asset writes in text mode; undo native newline conversion before checking the original SHA.
    path = hub.asset_path(asset['space'], asset['id'])
    try:
        text = path.read_bytes().decode('utf8').replace(os.linesep, '\n')
    except (OSError, UnicodeError):
        raise HTTPException(409, '标注文件不可用')
    if hub.digest(text) != asset['sha']:
        raise HTTPException(409, '标注文件已改变，请重新导入并授权')
    return hub.normalize(text)


def _new_sample(hub, db, sid, rows):
    # Only the built-in literal may enter the asset store via the agent channel.
    text = hub.example_input()
    sha = hub.digest(text)
    if db.execute('SELECT COUNT(*) FROM asset WHERE space=?', (sid,)).fetchone()[0] >= hub.MAX_ASSETS:
        raise HTTPException(429, '素材库已满，无法存入公开样例')
    aid = secrets.token_hex(8)
    path = hub.asset_path(sid, aid)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as f:
        f.write(text)
    db.execute('INSERT INTO asset VALUES (?,?,?,?,?,?,?,?)',
               (aid, sid, '午后静物', sha, path.stat().st_size, len(rows),
                sum(len(r['items']) for r in rows), int(time.time())))
    return aid


def _draft(hub, db, s, batch, graph, rows):
    # Same canonical bytes, origin and unreviewed-only reuse rule as Hub._propose.
    # Save inside the authorization transaction, without impersonating the owner.
    sid = s['id']
    blob = json.dumps(graph, ensure_ascii=False)
    sha = hub.digest(blob)
    if batch == 'sample':
        prior = db.execute('SELECT * FROM asset WHERE space=? AND sha=?',
                           (sid, hub.digest(hub.example_input()))).fetchone()
        if prior:
            _read(hub, prior)
        aid = prior['id'] if prior else None
    else:
        aid = batch
    draft = db.execute('''SELECT id FROM pipeline p WHERE space=? AND asset=? AND hash=? AND role='agent'
                          AND NOT EXISTS (SELECT 1 FROM reviewed r WHERE r.space=p.space AND r.pid=p.id)''',
                       (sid, aid, sha)).fetchone()
    if draft:
        pid = draft[0]
    else:
        if db.execute('SELECT COUNT(*) FROM pipeline WHERE space=?', (sid,)).fetchone()[0] >= hub.MAX_PIPELINES:
            raise HTTPException(429, '管线提案已达上限')
        pid = secrets.token_hex(8)
        if aid is None:
            aid = _new_sample(hub, db, sid, rows)
        db.execute('INSERT INTO pipeline VALUES (?,?,?,?,?,?,?)',
                   (pid, sid, aid, blob, sha, 'agent', int(time.time())))
    db.execute('INSERT OR REPLACE INTO headless_run VALUES (?,?,?)', (sid, pid, batch))
    return pid


def _result(hub, graph, rows, batch):
    out = hub.run(graph, rows)
    results = {}
    for sink, records in out['results'].items():
        results[sink] = [dict(line=r['line'], needs_review=r['needs_review'],
                              annotations=[dict(kind=a['kind'], text=a['text']) for a in r['annotations']])
                         for r in records]
    payload = dict(ok=True, pipeline='0' * 16, batch=batch, charged=0, stats=out['stats'],
                   sinks=out['sinks'], results=results)
    if len(JSONResponse(payload).body) > 64000:
        raise HTTPException(413, '结果超过 64 KB，请缩小 lines、减少分支或使用 limit')
    return payload


def install(app, hub):
    @app.get('/headless/grants')
    def grants(authorization: str = Header('')):
        with hub.tx() as db:
            s, _ = hub.identity(db, authorization, True)
            return dict(assets=_grants(db, s['id']))

    @app.post('/headless/grants/{aid}')
    def grant(aid: str, options: dict | None = None, authorization: str = Header('')):
        with hub.tx() as db:
            s, _ = hub.identity(db, authorization, True)
            if options:
                raise HTTPException(422, '仅支持整批授权，不接受范围或其他参数')
            asset = hub.get(db, 'asset', aid, s)
            if asset['sha'] == hub.digest(hub.example_input()):
                raise HTTPException(409, '内置样例始终通过 sample 公开可用')
            db.execute('INSERT OR IGNORE INTO headless_grant VALUES (?,?)', (s['id'], aid))
            return dict(asset=aid, granted=True)

    @app.delete('/headless/grants/{aid}')
    def withdraw(aid: str, authorization: str = Header('')):
        with hub.tx() as db:
            s, _ = hub.identity(db, authorization, True)
            hub.get(db, 'asset', aid, s)
            db.execute('DELETE FROM headless_grant WHERE space=? AND asset=?', (s['id'], aid))
            db.execute('DELETE FROM headless_run WHERE space=? AND batch=?', (s['id'], aid))
            return dict(asset=aid, granted=False)

    @contextmanager
    def access(auth):
        # Pilot admits all five tools before the writer lock in site_mcp.
        slot = nullcontext()
        if not hub.PILOT:
            with hub.tx() as db:
                space = hub.require_agent(db, auth)
            slot = hub.agent_slot(space['id'])
        with slot, hub.tx() as db:
            # Same BEGIN IMMEDIATE as withdrawal: no authorization gap before a read or a save.
            yield db, hub.require_agent(db, auth)
            hub.require_agent(db, auth)

    def load(db, s, batch):
        if batch == 'sample':
            return hub.normalize(hub.example_input())
        if batch not in _grants(db, s['id']):
            raise HTTPException(403, '该批次未授权或已撤回')
        return _read(hub, hub.get(db, 'asset', batch, s))

    @app.get('/headless/batches')
    def batches(authorization: str = Header('')):
        with access(authorization) as (db, s):
            choices = []
            for batch in ['sample', *_grants(db, s['id'])]:
                try:
                    rows = load(db, s, batch)
                except HTTPException as exc:
                    if batch != 'sample' and exc.status_code in (409, 422):
                        continue
                    raise
                choices.append(dict(batch=batch, lines=[r['line'] for r in rows], images=len(rows),
                                    items=sum(len(r['items']) for r in rows)))
            return dict(batches=choices)

    @app.post('/headless/runs')
    def execute(form: Run, authorization: str = Header('')):
        with access(authorization) as (db, s):
            rows = load(db, s, form.batch)
            target, _ = hub.bind(hub.Anchor(lines=form.lines), rows)
            try:
                graph = hub.planner.anchored_graph({'outputs': form.outputs}, **target)
            except ValueError as exc:
                raise HTTPException(422, str(exc)[:160])
            errors, graph = hub.validate(graph)
            if errors:
                return JSONResponse({'ok': False, 'errors': errors}, 422)
            result = _result(hub, graph, rows, form.batch)
            result['pipeline'] = _draft(hub, db, s, form.batch, graph, rows)
            return result

    @app.get('/headless/runs/{pid}')
    def lookup(pid: str, authorization: str = Header('')):
        with access(authorization) as (db, s):
            mark = db.execute('SELECT batch FROM headless_run WHERE space=? AND pid=?', (s['id'], pid)).fetchone()
            if not mark:
                raise HTTPException(404, '未找到可回查的无头运行')
            p = hub.get(db, 'pipeline', pid, s)
            batch = mark['batch']
            rows = load(db, s, batch)
            if batch == 'sample' and hub.get(db, 'asset', p['asset'], s)['sha'] != hub.digest(hub.example_input()):
                raise HTTPException(409, '内置样例版本已改变，请重新运行')
            result = _result(hub, json.loads(p['graph']), rows, batch)
            result['pipeline'] = pid
            return result
