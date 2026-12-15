"""Immutable local handoff ZIPs and source-time evidence checks. No vision or original files."""
import hashlib
import json
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi import Header, HTTPException, Request, Response
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator

import media


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class Options(Strict):
    media: bool = False
    clean: bool = False
    format: Literal['tags', 'caption'] = 'caption'


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS handoff_file(
        id TEXT PRIMARY KEY, space TEXT, pid TEXT, sink TEXT, options TEXT,
        summary TEXT, shared INTEGER DEFAULT 0, size INTEGER,
        UNIQUE(space,pid,sink,options))''')


def render(row, options):
    # Only public sink text. Never serialize the annotation, graph, source keys or names.
    parts, seen = [], set()
    for item in row['annotations']:
        value = item['text']
        if re.search(r'[/\\\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|(?i:%2f|%5c)', value):
            return '', 'unsafe'
        values = re.split('[,，、]', value) if options.format == 'tags' else [value]
        for text in values:
            text = ' '.join(text.split()) if options.clean else text.strip()
            if not text or (options.clean and text.casefold() in seen):
                continue
            seen.add(text.casefold())
            parts.append(text)
    return (', ' if options.format == 'tags' else ' ').join(parts), None if parts else 'empty'


def archive(hub, db, sid, pipeline, sink, options):
    aid = pipeline['asset']
    rows = hub.asset_rows(db, sid, aid)
    selected = hub.run(json.loads(pipeline['graph']), rows)['results'].get(sink)
    if selected is None:
        raise HTTPException(404, '未找到输出')
    output, records, missing, preview = BytesIO(), [], [], []
    bindings = {}  # local DB only; no names, mount IDs or original digests in the ZIP
    with ZipFile(output, 'w') as z:
        for row in selected:
            line = row['line']
            stem = f'items/{line:04d}'
            text, reason = render(row, options)
            if reason:
                missing.append(dict(line=line, reason=reason))
                continue
            item = dict(line=line, txt=stem+'.txt', text=text)
            sample = dict(line=line, text=text[:160])
            if options.media:
                try:
                    data = media.preview_bytes(hub, sid, aid, line, db=db)
                    with Image.open(BytesIO(data), formats=['WEBP']) as im:
                        if im.is_animated or max(im.size) > 1280 or any(im.info.get(k) for k in ('exif','xmp','icc_profile')):
                            raise ValueError
                        im.load()
                        sample.update(width=im.width, height=im.height)
                        item.update(image=stem+'.webp', width=im.width, height=im.height,
                                    sha256=hashlib.sha256(data).hexdigest(), derivative='preview')
                except (HTTPException, OSError, ValueError, Image.DecompressionBombError) as exc:
                    if isinstance(exc, HTTPException) and exc.status_code not in (404, 409):
                        raise
                    missing.append(dict(line=line, reason='media'))
                    continue
                z.writestr(item['image'], data)
            ref = media.metadata(hub, sid, aid, line, db)
            if ref and ref.get('mount_id'):
                bindings[str(line)] = dict(id=ref['mount_id'], sha=ref['version'],
                                           kinds=sorted({a['kind'] for a in row['annotations']}))
            z.writestr(item['txt'], text)
            records.append(item)
            if len(preview) < 3:
                preview.append(sample)
        summary = dict(package=str(uuid4()), pipeline=pipeline['id'], sink=sink, **options.model_dump(),
                       ready=len(records), total=len(selected), missing=missing)
        manifest = dict(**summary, items=[{k:v for k,v in r.items() if k != 'text'} for r in records],
                        purpose='仅供选材、核对标注。图片为 WebP 预览衍生图，非原件、非训练原图。' if options.media else '仅标注文本')
        z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr('annotations.jsonl', ''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in records))
    body = output.getvalue()
    summary.update(preview=preview, sha256=hashlib.sha256(body).hexdigest(), bytes=len(body))
    if bindings:
        summary['_bindings'] = bindings
    return summary, body


Identifier = Annotated[str, Field(pattern=r'^[\w.-]{1,80}$')]
Tick = Annotated[int, Field(ge=0, le=9007199254740991)]


class Span(Strict):
    source: Identifier
    version: Identifier | Tick
    start: Tick
    end: Tick
    action: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode='after')
    def ordered(self):
        if self.end <= self.start:
            raise ValueError('源区间必须起点早于终点')
        return self


class CutSheet(Strict):
    cuts: list[Span] = Field(min_length=1, max_length=100)
    evidence: list[Span] = Field(max_length=500)


def check_cuts(sheet: CutSheet):
    """Preserve cut order; complement of clipped evidence union in source ms, [start,end)."""
    results = []
    for cut in sheet.cuts:
        same = [e for e in sheet.evidence if e.source == cut.source]
        current = [e for e in same if e.version == cut.version]
        cursor, gaps = cut.start, []
        for e in sorted(current, key=lambda x: x.start):
            if cut.action is not None and e.action != cut.action:
                continue
            left, right = max(cut.start, e.start), min(cut.end, e.end)
            if left >= right:
                continue
            if left > cursor:
                gaps.append([cursor, left])
            cursor = max(cursor, right)
        if cursor < cut.end:
            gaps.append([cursor, cut.end])
        covered = cut.end - cut.start - sum(b-a for a,b in gaps)
        reason = 'version' if same and not current else 'gap' if gaps else None
        results.append(dict(**cut.model_dump(exclude_none=True), covered=covered, gaps=gaps, reason=reason))
    return dict(unit='ms', total=len(results), ready=sum(not c['gaps'] for c in results), cuts=results)


def describe(row):
    summary = json.loads(row['summary'])
    summary.pop('_bindings', None)
    return dict(**summary, shared=bool(row['shared']))


def read_zip(hub, sid, summary):
    """Read only a server-frozen package after the caller has checked access."""
    path = hub.DATA / sid / (summary['package']+'.zip')
    try:
        with path.open('rb') as f:
            body = f.read(summary['bytes'] + 1)
    except OSError:
        raise HTTPException(409, '工作包文件缺失或不可读')
    if hashlib.sha256(body).hexdigest() != summary['sha256']:
        raise HTTPException(409, '工作包校验不符，已停止交付')
    return body


def install(app, hub):
    @app.post('/cuts/check')
    def verify(sheet: CutSheet, authorization: str = Header('')):
        with hub.tx() as db:
            hub.identity(db, authorization, True)
        return check_cuts(sheet)

    @app.get('/packages')
    def listing(pipeline: str | None = None, authorization: str = Header('')):
        with hub.tx() as db:
            space, role = hub.identity(db, authorization)
            rows = db.execute('''SELECT summary,shared FROM handoff_file WHERE space=?
                AND (? IS NULL OR pid=?) AND (shared=1 OR ?='owner') ORDER BY rowid DESC''',
                (space['id'], pipeline, pipeline, role))
            packages = [describe(row) for row in rows]
        if role == 'agent':
            for item in packages:
                del item['preview'], item['missing']
        return dict(role=role, packages=packages)

    def authorized(package, authorization):
        with hub.tx() as db:
            space, role = hub.identity(db, authorization)
            row = hub.get(db, 'handoff_file', str(package), space)
            if role == 'agent' and not row['shared']:
                raise HTTPException(403, '该工作包未授权或已撤回')
            return space['id'], role, describe(row)

    @app.get('/packages/{package:uuid}/zip')
    def download(package: UUID, authorization: str = Header('')):
        sid, role, summary = authorized(package, authorization)
        body = read_zip(hub, sid, summary)
        authorized(package, authorization)  # withdrawal during file I/O
        return Response(body, media_type='application/zip', headers={
            'Content-Disposition': f'attachment; filename="jjry-{package}.zip"',
            'Cache-Control': 'no-store', 'X-JJRY-Role': role, 'X-Zip-SHA256': summary['sha256']})

    @app.api_route('/packages/{package:uuid}/share', methods=['POST','DELETE'])
    def share(package: UUID, request: Request, authorization: str = Header('')):
        if request.headers.get('content-length','0') != '0' or request.headers.get('transfer-encoding'):
            raise HTTPException(422, '授权不接受附加参数')
        shared = request.method == 'POST'
        with hub.tx() as db:
            space, _ = hub.identity(db, authorization, True)
            row = hub.get(db, 'handoff_file', str(package), space)
            db.execute('UPDATE handoff_file SET shared=? WHERE space=? AND id=?', (shared, space['id'], str(package)))
            return {**describe(row), 'shared': shared}

    @app.post('/packages/{pid}/{sink}')
    def create(pid: str, sink: str, options: Options, authorization: str = Header('')):
        with hub.tx() as db:
            space, _ = hub.identity(db, authorization, True)
            sid = space['id']
            p = hub.get(db, 'pipeline', pid, space)
            if not db.execute('SELECT 1 FROM reviewed WHERE space=? AND pid=?', (sid,pid)).fetchone():
                raise HTTPException(403, '先确认该版本再打包')
            key = (sid, pid, sink, options.model_dump_json())
            lookup = 'SELECT summary,shared FROM handoff_file WHERE space=? AND pid=? AND sink=? AND options=?'
            prior = db.execute(lookup, key).fetchone()
            if prior:
                return describe(prior)
            hub.rate_limit(sid, 'export')
        # Read immutable sources without a writer lock. Only publish a complete file.
        with closing(sqlite3.connect(hub.DB)) as reader:
            reader.row_factory = sqlite3.Row
            reader.execute('BEGIN')
            summary, body = archive(hub, reader, sid, p, sink, options)
        root = hub.DATA / sid
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
                temp = Path(f.name)
                f.write(body)
            with hub.tx() as db:
                hub.identity(db, authorization, True)
                prior = db.execute(lookup, key).fetchone()  # concurrent identical request
                if prior:
                    return describe(prior)
                count, used = db.execute('SELECT count(*),total(size) FROM handoff_file WHERE space=?', (sid,)).fetchone()
                if count >= 100 or used + len(body) > 128*1024*1024:
                    raise HTTPException(413, '工作包累计上限 100 份 / 128 MiB，请缩小范围')
                db.execute('INSERT INTO handoff_file(id,space,pid,sink,options,summary,size) VALUES(?,?,?,?,?,?,?)',
                           (summary['package'], *key, json.dumps(summary, ensure_ascii=False), len(body)))
                temp.replace(root / (summary['package']+'.zip'))
            summary.pop('_bindings', None)
            return dict(**summary, shared=False)
        except OSError:
            raise HTTPException(409, '无法写入工作包')
        finally:
            if temp:
                temp.unlink(missing_ok=True)
