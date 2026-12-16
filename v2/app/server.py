"""Local owner API. MCP grants can only read the two /shared endpoints."""
import json
import os
import secrets
import sys
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import assistant, bundle, desk, flow, gallery, ingest, store, vision
from .store import ROOT, PROFILE, digest, dump, get_task, transaction


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    rev: int = Field(ge=1)


class Edit(Change):
    config: flow.Config


class One(Change):
    item_id: str


class Reconcile(One):
    pending_key: str


class Mark(Change):
    ids: list[str] = Field(min_length=1, max_length=20)


class Ask(Change):
    text: str = Field(min_length=1, max_length=800)
    model: bool = False
    samples: bool = False
    route: str | None = None


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    mode: Literal['startup','custom','off']
    base: str = Field('',max_length=350)
    name: str = Field('',max_length=120)
    key: str = Field('',max_length=512)
    route: str


class Decision(Change):
    accept: bool


class Freeze(Change):
    lane: Literal['A', 'B']
    media: bool = False


def inputs(files):
    return [(f.filename or '', f.file.read()) for f in files]


def attachment(body, name, sha=None):
    headers = {'Content-Disposition': f'attachment; filename="{name}"'}
    if sha:
        headers['X-Zip-SHA256'] = sha
    return Response(body, media_type='application/zip' if name.endswith('.zip') else 'application/x-ndjson', headers=headers)


def find_item(task, iid):
    for item in task['items']:
        if item['id'] == iid:
            return item
    raise HTTPException(422, '素材不在本任务内')


def selected(task):
    selection = task['config']['selection']
    return [i for i in task['items'] if selection is None or i['id'] in selection]


def create_app(data_dir: Path, *, testing=False, gbc_key=None, planner=None):
    path = store.setup(data_dir, testing)
    if gbc_key is None:
        gbc_key = '' if testing else os.environ.get('JJRY_GBC_KEY', '')
    if planner is None and not testing:
        planner = assistant.from_env()
    startup_planner = planner
    route_id = secrets.token_hex(8)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ticket = secrets.token_urlsafe(32)
    cookie = secrets.token_urlsafe(32)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'] + (['testserver'] if testing else []))
    vision_slot, planning_slot = Lock(), Lock()

    @app.middleware('http')
    async def guard(request: Request, call_next):
        route = request.url.path
        origin = request.headers.get('origin')
        if origin and origin != f'{request.url.scheme}://{request.headers.get("host")}':
            return JSONResponse({'detail': '仅允许本站请求'}, 403)
        if route not in ('/api/shared', '/api/shared/zip') and route.startswith('/api/'):
            if request.headers.get('authorization') or (not testing and request.cookies.get('jjry_session') != cookie):
                return JSONResponse({'detail': '请通过本次启动窗口提供的地址进入'}, 401)
            if request.method not in ('GET', 'HEAD') and request.headers.get('x-jjry') != '1':
                return JSONResponse({'detail': '请从工作台发起操作'}, 403)
        if request.method == 'POST':
            n = request.headers.get('content-length', '')
            if not n.isdecimal() or len(n) > 10 or int(n) > 64 * 1024**2:
                return JSONResponse({'detail': '请求需提供长度且不超过 64 MiB'}, 413)
        result = await call_next(request)
        result.headers.update({'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
                               'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY'})
        return result

    @app.get('/open/{ticket}')
    def login(ticket: str):
        if not secrets.compare_digest(ticket.encode(), app.state.ticket.encode()):
            raise HTTPException(403, '请使用本次启动地址')
        res = RedirectResponse('/')
        res.set_cookie('jjry_session', cookie, httponly=True, samesite='strict')
        return res

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def bad_input(_, exc):
        err = exc.errors()[0]
        return JSONResponse({'detail': '请检查参数：' + '.'.join(map(str,err['loc'])) + ' · ' + err['msg']}, 422)

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse({'detail': str(exc)[:350] or '无法处理此输入'}, 422)

    def unresolved(db, item):
        return vision.pending(db, item['sha'], vision.URL, PROFILE)

    def present(db, task):
        # Attempt state is shared by hash. Never persist this overlay as evidence.
        pending = False
        for item in task['items']:
            if status := unresolved(db, item):
                pending = True
                item.update(state=status, pending_key=vision.pending_key(db, item['sha']),
                            error='视觉请求未核实，请先检查本机记录。')
        if pending:
            task['results'] = flow.run(task['items'],flow.Config.model_validate(task['config']))
        return task

    @app.get('/api/state')
    def state():
        with transaction(path) as db:
            return dict(tasks=[dict(r) for r in db.execute('''SELECT id,name,rev,count,
                        json_extract(body,'$.items[0].id') AS cover FROM tasks ORDER BY rowid DESC''')],
                        deliveries=[store.describe(r) for r in db.execute('SELECT summary,grant_hash FROM deliveries ORDER BY rowid DESC')],
                        calls=dict(vision=vision.calls(db), plans=db.execute('SELECT count(*) FROM planning_calls').fetchone()[0]),
                        gbc=bool(gbc_key), model=planner.label if planner else '', route=route_id,
                        startup= startup_planner.label if startup_planner else '')

    @app.get('/api/activity')
    def activity():
        with transaction(path) as db:
            return [dict(r) for r in db.execute('''SELECT t.name,a.rev,a.action,a.details,a.created_at
                      FROM activity a JOIN tasks t ON a.task_id=t.id ORDER BY a.id DESC LIMIT 60''')]

    @app.post('/api/settings')
    def settings(form: Settings):
        nonlocal planner, route_id
        if not planning_slot.acquire(False):
            raise HTTPException(409,'请等本轮助手完成再切换通道')
        try:
            if form.route != route_id:
                raise HTTPException(409,'连接已更改，请刷新后重试')
            if form.mode == 'custom':
                from urllib.parse import urlsplit
                base = form.base.strip().rstrip('/')
                p = urlsplit(base)
                local = p.scheme == 'http' and p.hostname in ('127.0.0.1','localhost','::1')
                if (not form.name.strip() or not p.hostname or p.username or p.password or p.query or p.fragment
                        or (not local and p.scheme != 'https') or '\\' in base or any(c.isspace() for c in base)):
                    raise ValueError('请填写模型名及 HTTPS 或本机回环 HTTP 的 API 根地址')
                if not form.key.isascii() or any(c.isspace() for c in form.key):
                    raise ValueError('密钥格式错误')
                planner = assistant.Planner(base+'/chat/completions',form.name.strip(),form.key)
            else:
                planner = startup_planner if form.mode == 'startup' else None
            route_id = secrets.token_hex(8)
            return state()
        finally:
            planning_slot.release()

    @app.post('/api/import')
    def upload(files: list[UploadFile] = File(), name: str = Form('', max_length=80)):
        records = ingest.parse_files(inputs(files))
        with transaction(path, True) as db:
            return present(db, store.create_task(db, name.strip() or records[0]['name'][:50] + f' 等 {len(records)} 张', records))

    @app.post('/api/sample')
    def sample():
        records = ingest.parse_files(desk.sample_files(ROOT/'sample'))
        with transaction(path, True) as db:
            return present(db, store.create_task(db, '纸船与花束 · 示例', records))

    @app.get('/api/contact-sheet')
    def contact_sheet():
        return Response(gallery.lookbook(),media_type='image/png')

    @app.post('/api/stills')
    def stills():
        records = desk.still_life()
        with transaction(path,True) as db:
            return present(db,store.create_task(db,'午后静物 · 示例',records))

    @app.get('/api/images/{iid}')
    def image(iid: str):
        with transaction(path) as db:
            return Response(store.preview(db, iid), media_type='image/webp')

    @app.get('/api/tasks/{tid}')
    def read_task(tid: str):
        with transaction(path) as db:
            return present(db, get_task(db, tid))

    @app.post('/api/tasks/{tid}/edit')
    def edit(tid: str, form: Edit):
        with transaction(path, True) as db:
            task = get_task(db, tid, form.rev)
            store.calculate(task, form.config)
            task['planner'] = 'manual'
            return present(db, store.save(db, task))

    @app.post('/api/tasks/{tid}/star')
    def star(tid: str, form: One):
        with transaction(path, True) as db:
            task = get_task(db, tid, form.rev)
            item = find_item(task, form.item_id)
            item['starred'] = not item['starred']
            return present(db, store.save(db, task))

    @app.post('/api/tasks/{tid}/reset')
    def reset(tid: str, form: Reconcile):
        with transaction(path, True) as db:
            task = get_task(db, tid, form.rev)
            sha = find_item(task, form.item_id)['sha']
            vision.reconcile(db, sha, form.pending_key)
            return present(db, store.save(db, task))

    @app.post('/api/tasks/{tid}/annotate')
    def annotate(tid: str, form: Mark):
        if not gbc_key:
            raise HTTPException(409, '本机 GBC 未配置，已有标注仍可整理')
        if not vision_slot.acquire(False):
            raise HTTPException(409, '已有视觉请求进行中，未重复提交')
        try:
            with transaction(path) as db:
                task = get_task(db, tid, form.rev)
                ids = {i['id'] for i in selected(task)}
                if len(set(form.ids)) != len(form.ids) or not set(form.ids) <= ids:
                    raise ValueError('请核对选区，不能跨任务提交或重复提交同一行')
                targets = [(find_item(task, iid)['sha'], store.preview(db, iid)) for iid in form.ids]
            response = vision.annotate(path, targets, vision.URL, PROFILE, gbc_key)
            with transaction(path, True) as db:
                task = get_task(db, tid, form.rev)
                raw = store.get_raw(db, tid)
                seen = set()
                for iid in form.ids:
                    i = find_item(task, iid)
                    result = response[i['sha']]
                    if result['state'] == 'gbc':
                        if i['state'] == 'imported':
                            raw['source:'+iid] = raw[iid]
                        i.update(state='gbc', annotations=result['annotations'], error='', reused=result['reused'] or i['sha'] in seen)
                        seen.add(i['sha'])
                        raw[iid] = result['raw']
                    elif result['state'] == 'failed':
                        i.update(state=i['state'] if i['annotations'] else 'failed',error=result['error'])
                store.calculate(task, flow.Config.model_validate(task['config']))
                generated = sum(x['state']=='gbc' and not x['reused'] for x in response.values())
                reused = sum(1 for sha,_ in targets if response[sha]['state']=='gbc') - generated
                uncertain = sum(1 for sha,_ in targets if response[sha]['state'] in ('unknown','running'))
                task['batch'] = dict(rev=task['rev']+1, total=len(targets), generated=generated, reused=reused,
                                     waiting=uncertain, failed=len(targets)-generated-reused-uncertain)
                store.record(db,task,'GBC',f'{len(targets)} 张 · 新生成 {generated} · 复用 {reused} · 待核 {uncertain} · 失败 {task["batch"]["failed"]}')
                return present(db, store.save(db, task, raw))
        finally:
            vision_slot.release()

    @app.get('/api/tasks/{tid}/annotations.zip')
    def annotations(tid: str):
        with transaction(path) as db:
            task, raw = get_task(db, tid), store.get_raw(db, tid)
        data = BytesIO()
        with ZipFile(data, 'w') as archive:
            records = []
            for k, i in enumerate(task['items'], 1):
                name = f'{k:04d}.json' if raw[i['id']] is not None else None
                if name:
                    archive.writestr(name, dump(raw[i['id']]))
                if 'source:'+i['id'] in raw:
                    archive.writestr(f'sources/{k:04d}.json',dump(raw['source:'+i['id']]))
                records.append(dict(name=i['name'],file=name,state=i['state'],sha256=i['sha']))
            archive.writestr('manifest.json', dump(dict(items=records, rev=task['rev'])))
        return attachment(data.getvalue(), 'annotations.zip')

    @app.post('/api/tasks/{tid}/ask')
    def ask(tid: str, form: Ask):
        if not planning_slot.acquire(False):
            raise HTTPException(409, '已有规划请求，未重复提交')
        try:
            if form.model and not planner:
                raise HTTPException(409, '模型未配置，请改用本地规则')
            if form.model and (form.route is not None or not testing) and form.route != route_id:
                raise HTTPException(412, '模型通道已更改，请刷新并确认发送对象')
            with transaction(path) as db:
                task = get_task(db, tid, form.rev)
            task.pop('trace',None)
            def count_call():
                with transaction(path, True) as db:
                    get_task(db, tid, form.rev)
                    db.execute('INSERT INTO planning_calls(task_id,rev) VALUES(?,?)', (tid, form.rev))
                    store.record(db,task,'模型请求',planner.label+(' · 允许样本' if form.samples else ' · 不含样本'))
            cfg, reply = assistant.propose(task, form.text.strip(), planner if form.model else None, form.samples, count_call)
            if cfg and form.model:
                task['proposal'] = dict(config=cfg.model_dump(),results=flow.run(task['items'],cfg),summary=reply)
            elif cfg:
                store.calculate(task, cfg)
                task['planner'] = 'local_rules'
            task['messages'] = task['messages'][-38:] + [dict(role='user',text=form.text),dict(role='assistant',text=reply)]
            with transaction(path, True) as db:
                return present(db, store.save(db, task))
        finally:
            planning_slot.release()

    @app.post('/api/tasks/{tid}/decide')
    def decide(tid: str, form: Decision):
        with transaction(path, True) as db:
            task = get_task(db, tid, form.rev)
            proposal = task.pop('proposal',None)
            if not proposal:
                raise HTTPException(409, '没有待确认的提案')
            if form.accept:
                task.update(config=proposal['config'], results=proposal['results'], planner='model')
            task['messages'].append(dict(role='assistant',text='已应用提案' if form.accept else '已放弃提案'))
            return present(db, store.save(db, task))

    @app.post('/api/tasks/{tid}/freeze')
    def freeze(tid: str, form: Freeze):
        lane = form.lane
        with transaction(path, True) as db:
            task = get_task(db, tid, form.rev)
            if task.get('proposal'):
                raise HTTPException(409, '请先应用或放弃助手提案')
            result = task['results'][lane]
            previous = db.execute('SELECT summary,grant_hash FROM deliveries WHERE task_id=? AND rev=? AND lane=? AND media=?',
                                  (tid,form.rev,lane,form.media)).fetchone()
            if previous:
                return store.describe(previous)
            if any(unresolved(db,i) for i in selected(task)):
                raise HTTPException(409, '选区仍有视觉请求待核，请先核对或取消选中相关素材')
            if not result['ready']:
                raise HTTPException(409, '这一套没有可交付的内容')
            previews = {i['id']:store.preview(db,i['id']) for i in selected(task)} if form.media else {}
            body = bundle.build_bundle(task, lane, previews, form.media)
            did = uuid4().hex
            summary = dict(id=did, name=task['name'], lane=lane, rev=form.rev, media=form.media, task_id=tid,
                           ready=result['ready'], total=result['total'], sha256=digest(body))
            db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,?,?,?,NULL)',
                       (did, tid, form.rev, lane, form.media, dump(summary), dump(task), body))
            store.record(db,task,'冻结',f'{lane} 路 · {result["ready"]}/{result["total"]} 张')
            return dict(summary, shared=False)

    @app.get('/api/deliveries/{did}/zip')
    def download(did: str):
        with transaction(path) as db:
            row = store.package(db, did)
            return attachment(row['content'], f'jjry-{did}.zip', store.describe(row)['sha256'])

    @app.post('/api/deliveries/{did}/pair')
    def pair(did: str, files: list[UploadFile] = File()):
        with transaction(path) as db:
            row = store.package(db, did)
        return attachment(bundle.verify_originals(json.loads(row['snapshot']), row['lane'], inputs(files)), 'train.jsonl')

    @app.post('/api/deliveries/{did}/share')
    def share(did: str, request: Request):
        token = secrets.token_urlsafe(32)
        with transaction(path, True) as db:
            store.package(db, did)
            db.execute('UPDATE deliveries SET grant_hash=? WHERE id=?', (digest(token.encode()),did))
        env = dict(JJRY_TOKEN=token, JJRY_URL=f'http://127.0.0.1:{request.url.port or 8798}')
        server = dict(command=sys.executable, args=['-I',str(ROOT/'bridge.py')], env=env)
        return dict(token=token, config={'mcpServers':{'jjry':server}})

    @app.delete('/api/deliveries/{did}/share')
    def revoke(did: str):
        with transaction(path, True) as db:
            if not db.execute('UPDATE deliveries SET grant_hash=NULL WHERE id=?', (did,)).rowcount:
                raise HTTPException(404, '交付版本不存在')
        return dict(ok=True)

    def authorized(request):
        auth = request.headers.get('authorization', '')
        if not auth.startswith('Bearer '):
            raise HTTPException(401, '需要单包授权')
        with transaction(path) as db:
            row = db.execute('SELECT id,summary FROM deliveries WHERE grant_hash=?', (digest(auth[7:].encode()),)).fetchone()
            if not row:
                raise HTTPException(403, '授权已失效')
            return json.loads(row['summary'])

    @app.get('/api/shared')
    def shared(request: Request):
        s = authorized(request)
        return {**{k:s[k] for k in ('id','lane','rev','ready','total','sha256')}, 'name':'JJRY · ' + s['lane']}

    @app.get('/api/shared/zip')
    def fetch(request: Request):
        s = authorized(request)
        with transaction(path) as db:
            body = store.package(db, s['id'])['content']
        if authorized(request) != s:
            raise HTTPException(403, '交付已变更')
        return attachment(body, f"jjry-{s['id']}.zip", s['sha256'])

    dist = ROOT/'web'/'dist'
    if dist.is_dir():
        app.mount('/', StaticFiles(directory=dist, html=True))
    return app
