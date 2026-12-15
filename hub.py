"""JJRY · local-only prototype: staged assets, declared pipelines, human approval.

No model by default; opt-in KT receives the request and explicit anchor settings. A pipeline is a small DAG of deterministic text
nodes; the platform validates it, renders it, and only the workspace owner can
approve execution.
"""
import argparse, contextvars, hashlib, hmac, json, math, os, re, secrets, sqlite3, threading, time
from collections import defaultdict, deque
from contextlib import contextmanager, ExitStack
from pathlib import Path

import uvicorn
import planner
import sys, media, headless, handoff_package
KT_MODEL = None
# Optional one-shot pairing only for the freshly issued local demo, never an existing account.
PAIR = {}
KT_SLOT = threading.BoundedSemaphore(1)
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parent
_SITE_DIRS = (ROOT / 'data' / 'pilot', ROOT / 'data' / 'site')
DB = ROOT / 'review.sqlite3'
DATA = ROOT / 'data'
PORT = 8774
SITE = PILOT = False
PILOT_ORIGIN = None
TRUSTED_HOSTS = ['localhost', '127.0.0.1', 'testserver']
KINDS = ('image', 'entity', 'relation', 'composition')
MAX_ASSETS = 5
MAX_PIPELINES = 100
MAX_AGENT_INFLIGHT = 3
NODE_ID = re.compile(r'[a-z][a-z0-9_]{0,15}')
FAILS = defaultdict(deque)
FAIL_LIMIT, FAIL_WINDOW = 8, 60
# Per-process, independent budgets. Never hold the lock during work or wait for a slot.
RATE_WINDOW = 10
RATE_LIMITS = {'kt': 4, 'gbc': 4, 'batch': 4, 'export': 10, 'mcp': 24, 'web': 24}
RECENT = defaultdict(deque)
LIST_BATCHES = contextvars.ContextVar('list_batches', default=False)
INFLIGHT = defaultdict(int)
ILOCK = threading.Lock()
CLIENT = contextvars.ContextVar('client', default='-')

# Node catalogue: the only things an agent may wire together. Parameters are
# exact: unknown keys are rejected, so a proposal cannot smuggle hidden options.
CATALOG = {
    'select': {'params': set()},
    'kinds': {'params': {'keep'}},
    'linked': {'params': {'to'}},
    'match': {'params': {'terms'}},
    'exact': {'params': {'terms'}},
    'category': {'params': {'terms','value'}},
    'exclude': {'params': {'terms'}},
    'glossary': {'params': {'map'}},
    'limit': {'params': {'per_image'}},
    'sink': {'params': set()},
    'vision.recheck': {'blocked': '本版不提供视觉重跑；含该节点的提案会被拒绝，需另行走外发与预算授权'},
}


@contextmanager
def tx(*, write=True):
    db = sqlite3.connect(DB, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
    finally:
        db.close()


def use_lab():
    """Explicit opt-in for both the web host and local CLI tools."""
    global DB, DATA
    base = ROOT / 'data' / 'lab'
    DB, DATA = base / 'review.sqlite3', base / 'data'


def use_vision():
    """Separate local workstation; never point this mode at station or lab storage."""
    global DB, DATA
    base = ROOT / 'data' / 'vision'
    DB, DATA = base / 'review.sqlite3', base / 'data'
    media.VISION = True


def use_pilot():
    use_site(pilot=True)


def use_site(*, pilot=False):
    """Select the persistent site once, before setup and the first request."""
    global SITE, PILOT, PILOT_ORIGIN, DB, DATA, PORT, MAX_ASSETS, MAX_PIPELINES, site_auth, site_mcp, kt_settings, wallet, thread_store
    if SITE:
        if PILOT != pilot:
            raise RuntimeError('请为不同站点使用独立进程')
        return
    import site_auth, site_mcp, kt_settings
    if pilot:
        PILOT_ORIGIN = site_auth.pilot_origin()
        if PILOT_ORIGIN:
            TRUSTED_HOSTS.append(PILOT_ORIGIN.removeprefix('https://'))
    base = ROOT / 'data' / ('pilot' if pilot else 'site')
    DB, DATA = base / 'review.sqlite3', base / 'data'
    SITE, PILOT, media.VISION = True, pilot, True
    PORT = 8783 if pilot else 8782
    MAX_ASSETS, MAX_PIPELINES = 200, 2000
    hub = sys.modules[__name__]
    if PILOT:
        import wallet, thread_store
        # FastAPI runs the last middleware first: authenticate before MCP admission.
        modules = (site_mcp, kt_settings, wallet, thread_store, site_auth)

        @app.get('/wallet.js')
        def wallet_js():return FileResponse(ROOT/'wallet.js',media_type='application/javascript')

        @app.get('/wallet.css')
        def wallet_css():return FileResponse(ROOT/'wallet.css',media_type='text/css')
    else:
        modules = (site_auth, site_mcp, kt_settings)
    for module in modules:
        module.install(app, hub)
    media.install_site(app, hub)

    @app.get('/site.js')
    def site_js():return FileResponse(ROOT/'site.js',media_type='application/javascript')

    @app.get('/site.css')
    def site_css():return FileResponse(ROOT/'site.css',media_type='text/css')


def setup(*, site_startup=False):
    # Site selection resets both paths. Check each against the original roots without filesystem probes.
    if not (__name__ == '__main__' and SITE and site_startup):
        for path in (DB, DATA):
            target = Path(os.path.abspath(path))
            if any(target.is_relative_to(base) for base in _SITE_DIRS):
                raise RuntimeError('默认站点目录仅允许由 site/pilot 命令启动；测试请在选择站点后重设 DB 和 DATA')
    DATA.mkdir(exist_ok=True, parents=True)
    with sqlite3.connect(DB) as db:
        db.execute('PRAGMA journal_mode=WAL')
        media.setup(db)
        db.executescript('''
        CREATE TABLE IF NOT EXISTS space(id TEXT PRIMARY KEY, owner TEXT UNIQUE, agent TEXT UNIQUE,
          expires INTEGER, left_n INTEGER CHECK(left_n>=0), revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS asset(id TEXT PRIMARY KEY, space TEXT, name TEXT, sha TEXT, size INTEGER,
          images INTEGER, items INTEGER, created INTEGER);
        CREATE TABLE IF NOT EXISTS pipeline(id TEXT PRIMARY KEY, space TEXT, asset TEXT, graph TEXT,
          hash TEXT, role TEXT, created INTEGER);
        CREATE TABLE IF NOT EXISTS release(space TEXT, pid TEXT, sink TEXT, payload TEXT,
          PRIMARY KEY(space,pid,sink));
        CREATE TABLE IF NOT EXISTS reviewed(space TEXT,pid TEXT,PRIMARY KEY(space,pid));
        CREATE TABLE IF NOT EXISTS brief(space TEXT PRIMARY KEY, ticket TEXT UNIQUE, asset TEXT,
          text TEXT, expires INTEGER, revision INTEGER, latest TEXT);
        CREATE TABLE IF NOT EXISTS brief_anchor(space TEXT PRIMARY KEY, ticket TEXT, binding TEXT);
        CREATE TABLE IF NOT EXISTS approval(space TEXT, asset TEXT, hash TEXT, at INTEGER,
          PRIMARY KEY(space, asset, hash));
        ''')
        headless.setup(db)
        handoff_package.setup(db)
        if SITE:
            site_auth.setup(db, pilot=PILOT)
            site_mcp.setup(db)
            kt_settings.setup(db)
            if PILOT:
                wallet.setup(db)
                thread_store.setup(db)
        if db.execute('PRAGMA user_version').fetchone()[0]==0:
            db.execute('INSERT OR IGNORE INTO reviewed SELECT p.space,p.id FROM pipeline p JOIN approval a ON p.space=a.space AND p.asset=a.asset AND p.hash=a.hash')
            db.execute('PRAGMA user_version=1')
    db.close()
    if PILOT:
        # Startup only, before accepting work on the single pilot listener.
        with tx() as db:
            wallet.recover(db)
            # Keep each interrupted request's deduplication key; never auto-resend.
            db.execute("UPDATE visual_call SET state='unknown' WHERE state='running'")


def digest(x):
    return hashlib.sha256(x.encode()).hexdigest()


def issue(n=30):
    sid, owner, agent = secrets.token_hex(6), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    with tx() as db:
        db.execute('INSERT INTO space VALUES (?,?,?,?,?,0)',
                   (sid, digest(owner), digest(agent), int(time.time()) + 86400, n))
    return sid, owner, agent


def revoke(sid):
    with tx() as db:
        if not db.execute('UPDATE space SET revoked=1 WHERE id=?', (sid,)).rowcount:
            raise ValueError('未找到工作区')


def note_failure(ip):
    with ILOCK:
        now, q = time.monotonic(), FAILS[ip]
        while q and now - q[0] >= FAIL_WINDOW:
            q.popleft()
        if len(q)<FAIL_LIMIT:q.append(now)
        if len(q) >= FAIL_LIMIT:
            raise HTTPException(429, '凭证尝试次数过多，请稍后再试', headers={'Retry-After': str(FAIL_WINDOW)})


def identity(db, auth, owner=False):
    if SITE:
        return site_auth.identity(db, auth, owner)
    if not auth.startswith('Bearer ') or len(auth) > 200:
        note_failure(CLIENT.get())
        raise HTTPException(401, '凭证无效、已撤销或过期')
    h = digest(auth[7:])
    s = db.execute('SELECT * FROM space WHERE owner=? OR agent=?', (h, h)).fetchone()
    if not s or s['revoked'] or s['expires'] <= time.time():
        note_failure(CLIENT.get())
        raise HTTPException(401, '凭证无效、已撤销或过期')
    role = 'owner' if hmac.compare_digest(s['owner'], h) else 'agent'
    if owner and role != 'owner':
        raise HTTPException(403, '需要工作区持有者确认')
    return s, role


def get(db, table, key, s):
    row = db.execute(f'SELECT * FROM {table} WHERE id=? AND space=?', (key, s['id'])).fetchone()
    if not row:
        raise HTTPException(404, '未找到记录')
    return row


def asset_path(sid, aid):
    return DATA / sid / f'{aid}.jsonl'


def asset_rows(db, sid, aid):
    # Use the same digest and native newline rules for previews, approval and handoff.
    asset = get(db, 'asset', aid, {'id': sid})
    return headless._read(sys.modules[__name__], asset)


def rate_limit(sid, kind):
    with ILOCK:
        now = time.monotonic()
        cutoff = now - RATE_WINDOW
        for key in list(RECENT):
            if RECENT[key][-1] <= cutoff:
                del RECENT[key]
        q = RECENT[sid, kind]
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= RATE_LIMITS[kind]:
            wait = max(1, math.ceil(q[0] - cutoff))
            raise HTTPException(429, f'该工作区请求过于频繁，请 {wait} 秒后再试',
                                headers={'Retry-After': str(wait)})
        q.append(now)


@contextmanager
def agent_slot(sid, kind='mcp'):
    # headless.access also wraps the read-only batch listing, not a graph run.
    if LIST_BATCHES.get():
        yield
        return
    key = sid, kind
    with ILOCK:
        if INFLIGHT[key] >= MAX_AGENT_INFLIGHT:
            raise HTTPException(429, '该工作区并发已达上限，请稍后再试', headers={'Retry-After': '1'})
        INFLIGHT[key] += 1
    try:
        rate_limit(sid, kind)
        yield
    finally:
        with ILOCK:
            INFLIGHT[key] -= 1
            if not INFLIGHT[key]:
                del INFLIGHT[key]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class AssetForm(Strict):
    name: str = Field(min_length=1, max_length=60)
    jsonl: str = Field(min_length=1, max_length=400000)


class PipelineForm(Strict):
    asset: str = Field(pattern='^[0-9a-f]{16}$')
    graph: dict


def normalize(text):
    rows = []
    try:
        for i, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record,dict): raise ValueError
            if 'annotations' in record:
                annotations=record['annotations']
                if not isinstance(annotations,list) or len(annotations)>500: raise ValueError
                items=[]
                for v in annotations:
                    label=v['kind']; text=v['text']; vid=v.get('vertex',str(len(items)))
                    if label not in KINDS or not isinstance(text,str) or not text.strip() or len(text)>4096: raise ValueError
                    if not isinstance(vid,str) or len(vid)>256: raise ValueError
                    box=v.get('bbox')
                    if box is not None and (not isinstance(box,list) or len(box)!=4 or
                            not all(type(z) in (float,int) and 0<=z<=1 for z in box) or box[0]>box[2] or box[1]>box[3]): raise ValueError
                    items.append({'kind':label,'text':text,'vertex':vid,'bbox':box,'links':[]})
                key=record.get('key') or str(i)
                if len(rows)>=50 or not isinstance(key,str) or len(key)>256:raise ValueError
                rows.append({'line':i,'key':key,'items':items})
                continue
            if 'caption' in record and set(record) <= {'key','caption'}:
                graph={'vertices':[{'label':'image','vertex_id':'','descs':[{'text':record['caption']}]}]}
            else:
                graph = record.get('graph',record)
            vertices = graph['vertices']
            if not isinstance(vertices,list) or len(vertices)>150 or len(rows)>=50: raise ValueError
            ids={v['vertex_id'] for v in vertices}
            if len(ids)!=len(vertices):raise ValueError
            items = []
            for v in vertices:
                kind, vid, ds = v['label'], v['vertex_id'], v['descs']
                if kind not in KINDS or not isinstance(vid, str) or not isinstance(ds, list):
                    raise ValueError
                box = v.get('bbox')
                if box is not None:
                    box = [box[k] for k in ('left','top','right','bottom')]
                    if not all(type(z) in (float,int) and 0<=z<=1 for z in box) or box[0]>box[2] or box[1]>box[3]:raise ValueError
                links=[]
                for edge in v.get('out_edges') or []:
                    target=edge['target']; phrase=edge.get('text','')
                    if edge.get('source',vid)!=vid or target not in ids or not isinstance(phrase,str) or len(phrase)>512:raise ValueError
                    links.append({'target':target,'text':phrase})
                if len(links)>150:raise ValueError
                for desc in ds:
                    caption = desc['text']
                    if not isinstance(caption, str) or not caption.strip():
                        raise ValueError
                    if len(vid) > 256 or len(caption) > 4096 or len(items) >= 500:
                        raise ValueError
                    items.append({'kind':kind,'vertex':vid,'text':caption,'bbox':box,'links':links})
            if not items:
                raise ValueError
            key=record.get('key') or str(i)
            if not isinstance(key,str) or len(key)>256: raise ValueError
            rows.append({'line': i,'key':key, 'items': items,'has_graph':'caption' not in record and 'vertices' in graph})
        if not rows:
            raise ValueError
        if len({r['key'] for r in rows})!=len(rows):raise ValueError
        if sum(len(it['links']) for r in rows for it in r['items'])>6000:raise ValueError
        if len(json.dumps(rows,ensure_ascii=False).encode())>3000000:raise ValueError
    except (ValueError, KeyError, AttributeError, TypeError, RecursionError, UnicodeError):
        raise HTTPException(422, '需 1–50 行 GBC 图，每图最多 150 个节点，字段见样例')
    return rows


def validate(graph):
    """Return (errors, canonical_graph). Errors are structured so an agent can repair."""
    errs = []

    def bad(code, node, message):
        errs.append({'code': code, 'node': node, 'message': message})

    if not isinstance(graph, dict) or set(graph) != {'nodes', 'edges'}:
        return [{'code': 'E_SHAPE', 'node': None, 'message': 'graph 必须是 {nodes, edges}'}], None
    nodes, edges = graph['nodes'], graph['edges']
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return [{'code': 'E_SHAPE', 'node': None, 'message': 'nodes 与 edges 必须是数组'}], None
    if not 1 <= len(nodes) <= planner.MAX_NODES:
        bad('E_SIZE', None, f'节点数需为 1–{planner.MAX_NODES}')
    if len(edges) > planner.MAX_EDGES:
        bad('E_SIZE', None, f'边数不得超过 {planner.MAX_EDGES}')
    if errs: return errs, None
    table = {}
    for n in nodes:
        if not isinstance(n, dict) or not {'id', 'type'} <= set(n) <= {'id', 'type', 'params'}:
            bad('E_SHAPE', None, '节点需为 {id, type, params?}')
            continue
        nid, typ, params = n['id'], n['type'], n.get('params', {})
        if not isinstance(nid, str) or not NODE_ID.fullmatch(nid):
            bad('E_NODE_ID', nid, 'id 需为小写字母开头的 1–16 位')
            continue
        if nid in table:
            bad('E_NODE_ID', nid, 'id 重复')
            continue
        if not isinstance(typ,str) or typ not in CATALOG:
            bad('E_TYPE', nid, f'未知节点类型 {typ!r}')
            continue
        if 'blocked' in CATALOG[typ]:
            bad('E_BLOCKED', nid, CATALOG[typ]['blocked'])
            continue
        if typ=='select' and isinstance(params,dict) and set(params)=={'lines'}:
            lines=params['lines']
            if not (isinstance(lines,list) and 1<=len(lines)<=50 and
                    all(type(i) is int and 0<i<=400000 for i in lines) and len(set(lines))==len(lines)):
                bad('E_PARAM',nid,'请选择 1–50 个不同的素材。');continue
            table[nid]={'id':nid,'type':typ,'params':{'lines':sorted(lines)}}
            continue
        if not isinstance(params, dict) or set(params) != CATALOG[typ]['params']:
            bad('E_PARAM', nid, f'{typ} 的参数需恰为 {sorted(CATALOG[typ]["params"]) or "{}"}')
            continue
        try:
            params = check_params(typ, params)
        except ValueError as exc:
            bad('E_PARAM', nid, str(exc))
            continue
        table[nid] = {'id': nid, 'type': typ, 'params': params}
    if errs:
        return errs, None

    incoming, outgoing, seen = defaultdict(list), defaultdict(list), set()
    for e in edges:
        if not isinstance(e, dict) or set(e) != {'from', 'to'}:
            bad('E_EDGE', None, '边需为 {from, to}')
            continue
        a, b = e['from'], e['to']
        if not isinstance(a,str) or not isinstance(b,str) or a not in table or b not in table:
            bad('E_EDGE_REF', None, f'边引用了不存在的节点：{a} → {b}')
            continue
        if (a, b) in seen:
            bad('E_EDGE_DUP', b, '重复边')
            continue
        seen.add((a, b))
        outgoing[a].append(b)
        incoming[b].append(a)
    if errs:
        return errs, None

    sources = [n for n in table if table[n]['type'] == 'select']
    sinks = [n for n in table if table[n]['type'] == 'sink']
    if len(sources) != 1:
        bad('E_SOURCE', None, '必须且只能有一个 select 节点')
    if not sinks:
        bad('E_SINK', None, '至少需要一个 sink 节点')
    elif len(sinks) > planner.MAX_OUTPUTS:
        bad('E_SIZE', None, f'最多允许 {planner.MAX_OUTPUTS} 路输出')
    for children in outgoing.values():children.sort()
    for nid, n in table.items():
        ins, outs = len(incoming[nid]), len(outgoing[nid])
        if n['type'] == 'select' and ins:
            bad('E_DEGREE', nid, 'select 不能有入边')
        elif n['type'] == 'sink' and outs:
            bad('E_DEGREE', nid, 'sink 不能有出边')
        elif n['type'] == 'select' and outs < 1:
            bad('E_DEGREE', nid, 'select 至少需要一条出边')
        elif n['type'] == 'sink' and ins != 1:
            bad('E_DEGREE', nid, 'sink 需要且仅需要一条入边')
        elif n['type'] not in ('select', 'sink') and (ins != 1 or outs < 1):
            bad('E_DEGREE', nid, f'{n["type"]} 需要恰好一条入边，至少一条出边')
    if errs:
        return errs, None

    order, indeg = [], {nid: len(incoming[nid]) for nid in table}
    queue = deque(n for n in table if not indeg[n])
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in outgoing[cur]:
            indeg[nxt] -= 1
            if not indeg[nxt]:
                queue.append(nxt)
    if len(order) != len(table):
        bad('E_CYCLE', None, '管线存在环，无法确定执行顺序')
        return errs, None
    if sources and set(order[:len(order)]) - {sources[0]}:
        reach, stack = set(), [sources[0]]
        while stack:
            cur = stack.pop()
            if cur in reach:
                continue
            reach.add(cur)
            stack.extend(outgoing[cur])
        missing = [n for n in table if n not in reach]
        if missing:
            return [{'code': 'E_UNREACHABLE', 'node': None,
                     'message': f'节点无法从 select 到达：{", ".join(sorted(missing))}'}], None

    # Single-parent DAG: count processing steps only, not select or sink.
    depths = {}
    for nid in order:
        depth = depths[incoming[nid][0]] if incoming[nid] else 0
        depths[nid] = depth + int(table[nid]['type'] not in ('select','sink'))
        if depths[nid] > planner.MAX_STEPS:
            bad('E_SIZE', nid, f'每路最多允许 {planner.MAX_STEPS} 个处理步骤')
            return errs, None
    canon = {'nodes': [table[n] for n in order], 'edges': [{'from': a, 'to': b} for a in order for b in outgoing[a]]}
    return [], canon


def check_params(typ, params):
    if typ=='linked':
        if not isinstance(params['to'],str) or not 1<=len(params['to'])<=256:raise ValueError('需指定目标节点 ID')
        return params
    if typ == 'kinds':
        keep = params['keep']
        if not isinstance(keep, list) or not 1 <= len(keep) <= 4 or not all(isinstance(k,str) for k in keep) or len(set(keep)) != len(keep):
            raise ValueError('keep 需为 1–4 个不重复的节点类型')
        if any(k not in KINDS for k in keep):
            raise ValueError(f'keep 只能取 {list(KINDS)}')
        return {'keep': [k for k in KINDS if k in keep]}
    if typ in ('exclude','match','exact','category'):
        terms = params['terms']
        if not isinstance(terms, list) or not 1 <= len(terms) <= 20:
            raise ValueError('terms 需为 1–20 项')
        out = []
        for t in terms:
            if not isinstance(t, str) or not t.strip() or len(t) > 60:
                raise ValueError('每个词需为 1–60 字')
            out.append(t if typ=='exact' else t.strip().casefold())
        clean={'terms': sorted(set(out))}
        if typ=='category':
            value=params['value']
            if not isinstance(value,str) or not 1<=len(value.strip())<=40:raise ValueError('品类名称须为 1–40 字')
            clean['value']=value.strip()
        return clean
    if typ == 'glossary':
        mapping = params['map']
        if not isinstance(mapping, dict) or len(mapping) > 30:
            raise ValueError('map 最多 30 项')
        clean = {}
        for a, b in mapping.items():
            if not isinstance(a, str) or not isinstance(b, str) or not a.strip() or not b.strip() or max(len(a), len(b)) > 40:
                raise ValueError('词表每项需为 1–40 字的非空字符串')
            clean[a.strip()] = b.strip()
        return {'map': clean}
    if typ == 'limit':
        n = params['per_image']
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 200:
            raise ValueError('per_image 需为 1–200 的整数')
        return {'per_image': n}
    return {}


def apply_node(node, items):
    typ, p = node['type'], node['params']
    if typ == 'linked':
        return [i for i in items if any(e['target']==p['to'] for e in i['links'])]
    if typ == 'kinds':
        return [i for i in items if i['kind'] in p['keep']]
    if typ == 'match':
        return [i for i in items if any(t in i['text'].casefold() for t in p['terms'])]
    if typ == 'exact':
        return [i for i in items if i['text'] in p['terms']]
    if typ == 'category':
        # Candidate metadata from existing entity tags, never from the file name or a caption guess.
        label='品类：'+p['value']
        prior=next((i for i in items if i['kind']=='entity' and i['text'].startswith('品类：')),None)
        evidence=next((i for i in items if i['kind']=='entity' and i['text'].strip().casefold() in p['terms']),None)
        if prior or not evidence:return items
        return [*items,dict(kind='entity',text=label,vertex=evidence['vertex'],links=[],bbox=None)]
    if typ == 'exclude':
        return [i for i in items if not any(t in i['text'].casefold() for t in p['terms'])]
    if typ == 'glossary':
        out = []
        for i in items:
            text = i['text']
            for a, b in p['map'].items():
                if len(text)+text.count(a)*(len(b)-len(a))>4096:raise HTTPException(422,'替换后单条描述超长')
                text = text.replace(a, b)
            out.append({**i, 'text': text, 'original':i.get('original',i['text'])})
        return out
    if typ == 'limit':
        return items[:p['per_image']]
    return items


def run(graph, rows, inspect_steps=False):
    nodes = {n['id']: n for n in graph['nodes']}
    incoming = defaultdict(list)
    for e in graph['edges']:
        incoming[e['to']].append(e['from'])
    values = {}
    selection=graph['nodes'][0]['params'].get('lines')
    if selection is not None:
        rows=[r for r in rows if r['line'] in selection]
        if len(rows)!=len(selection): raise HTTPException(422,'选中的素材不存在，请重新选择。')
    keys={r['line']:r['key'] for r in rows}
    budget=6000000
    for n in graph['nodes']:
        nid = n['id']
        if n['type'] == 'select':
            values[nid] = [{'line': r['line'], 'items': list(r['items'])} for r in rows]
        else:
            src = values[incoming[nid][0]]
            values[nid] = [{'line': r['line'], 'items': apply_node(n, r['items'])} for r in src]
        budget-=sum(len(item['text']) for r in values[nid] for item in r['items'])
        if budget<0:raise HTTPException(422,'管线中间结果过大，请拆分')
    inspection={}
    if inspect_steps:
        def visible(row):
            return [(a['vertex'],a['kind'],a['text']) for a in row['items']]
        for n in graph['nodes']:
            nid=n['id']
            current=values[nid]
            originals=values[incoming[nid][0]] if incoming[nid] else current
            inspection[nid]=dict(total=sum(len(r['items']) for r in current),
                empty=sum(not r['items'] for r in current),
                affected=[r['line'] for r,b in zip(current,originals) if visible(r)!=visible(b)],
                samples=[{'line':r['line'],'count':len(r['items']),
                          'sample': [v['text'] for v in r['items']]} for r in current])
    sinks, paths = [], []
    for n in graph['nodes']:
        if n['type'] != 'sink':
            continue
        out = [{'line': r['line'], 'key':keys[r['line']], 'annotations': r['items'], 'needs_review': not r['items']} for r in values[n['id']]]
        sinks.append({'id': n['id'], 'rows': len(out),
                       'annotations': sum(len(r['annotations']) for r in out),
                       'empty': sum(1 for r in out if r['needs_review'])})
        path, cur = [], n['id']
        while cur:
            path.append(cur)
            cur = incoming[cur][0] if incoming[cur] else None
        paths.append({'sink': n['id'], 'nodes': list(reversed(path))})
        values[n['id']] = out
    sinks.sort(key=lambda s:planner.sink_order(s['id']))
    paths.sort(key=lambda p:planner.sink_order(p['sink']))
    stats = {'images': len(rows), 'nodes': len(graph['nodes']),
             'vision_calls': 0, 'text_ops': sum(1 for n in graph['nodes'] if n['type'] not in ('select', 'sink'))}
    result={'sinks': sinks, 'paths': paths, 'stats': stats,'inspection':inspection,
            'results': {s['id']: values[s['id']] for s in sinks}}
    if inspect_steps:
        result['routing'],result['quality']={},{}
        for p in paths:
            sink=p['sink']
            path=[nodes[i] for i in p['nodes']]
            result['routing'][sink]=evidence_routes(rows,path,values[sink])
            result['quality'][sink]=sink_quality(path,values[sink])
    return result


def sink_quality(path,outputs):
    """Structural checks only. Count affected source lines, not occurrences."""
    kinds=set(KINDS)
    for node in path:
        if node['type']=='kinds':kinds.intersection_update(node['params']['keep'])
    suggested='tags' if kinds=={'entity'} else 'caption' if kinds=={'image'} else None
    quality=dict(scope='structure',suggested=suggested)
    def tally(lines):return dict(count=len(lines),lines=lines)
    for fmt,kind in (('tags','entity'),('caption','image')):
        options=handoff_package.Options(format=fmt,clean=True)
        reasons={key:[] for key in ('missing','wrong_kind','duplicate','unsafe')}
        usable,repairable,preview=[],[],{}
        for row in outputs:
            line,items=row['line'],row['annotations']
            text,problem=handoff_package.render(row,options)
            preview[str(line)]=text
            issues=set()
            if not items:issues.add('missing')
            if problem=='unsafe':issues.add('unsafe')
            seen=set()
            for item in items:
                if item['kind']!=kind:issues.add('wrong_kind')
                parts=re.split('[,，、]',item['text']) if fmt=='tags' else [item['text']]
                tokens=[' '.join(v.split()).casefold() for v in parts if v.strip()]
                if not tokens:issues.add('missing')
                for token in tokens:
                    if token in seen:issues.add('duplicate')
                    seen.add(token)
            if not issues:usable.append(line)
            if issues=={'duplicate'}:repairable.append(line)
            for issue in issues:reasons[issue].append(line)
        quality[fmt]=dict(kind=kind,total=len(outputs),usable=len(usable),lines=usable,
                          coverage=len(usable)/len(outputs) if outputs else 0,preview=preview,
                          repairable=tally(repairable),reasons={k:tally(v) for k,v in reasons.items()})
    return quality


def evidence_routes(rows,path,outputs):
    """Partition each preview using actual observations. Never schedule a vision job here."""
    routes={k:[] for k in ('reuse','keep','review','missing')}
    category=next((n['params'] for n in reversed(path) if n['type']=='category'),None)
    search=any(n['type'] in ('match','exact') for n in path)
    for row,out in zip(rows,outputs,strict=True):
        items=row['items']; result=out['annotations']
        if not items: group='missing'
        elif category:
            expected='品类：'+category['value']
            if any(i['kind']=='entity' and i['text'].startswith('品类：') for i in items):group='keep'
            elif any(i['text']==expected for i in result):group='reuse'
            elif not any(i['kind']=='entity' for i in items):group='review'
            else:group='keep'
        elif not result: group='keep' if search else 'review'
        elif any(n['type']=='glossary' for n in path) and [i['text'] for i in items]==[i['text'] for i in result]:group='keep'
        else:group='reuse'
        routes[group].append(row['line'])
    return dict(**routes,vision_calls=0,vision_available=bool(media.endpoint()))


def inventory(rows,lines):
    selected=[r for r in rows if lines is None or r['line'] in lines]
    return {'tagged':sum(any(i['kind']=='entity' for i in r['items']) for r in selected),
            'relations':sum(any(i['kind']=='relation' or i['links'] for i in r['items']) for r in selected),
            'regions':sum(any(i['bbox'] is not None for i in r['items']) for r in selected),
            'missing':sum(not r['items'] for r in selected),'vision_available':bool(media.endpoint())}


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=TRUSTED_HOSTS)


@app.middleware('http')
async def local(request: Request, call_next):
    CLIENT.set(request.client.host if request.client else '-')
    LIST_BATCHES.set(request.method == 'GET' and request.url.path == '/headless/batches')
    if request.headers.get('origin') not in (None, PILOT_ORIGIN, f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}'):
        return JSONResponse({'detail': '仅支持本机工作台'}, 403)
    if request.method == 'POST':
        size = request.headers.get('content-length', '')
        maximum = 1200000
        if request.url.path == '/media/import':
            maximum = media.MAX_FILE + media.MAX_RESULT + 8192
        elif request.url.path == '/media/batch':
            maximum = media.MAX_BATCH
        if size and (not size.isascii() or not size.isdecimal() or len(size)>8 or int(size)>maximum):
            return JSONResponse({'detail': '请求过大'}, 413)
        if request.headers.get('transfer-encoding') or (request.url.path == '/media/batch' and not size):
            return JSONResponse({'detail': '请声明内容长度'}, 411)
    r = await call_next(request)
    for k, v in (('Cache-Control', 'no-store'), ('X-Frame-Options', 'DENY'), ('X-Content-Type-Options', 'nosniff'),
                 ('Referrer-Policy', 'no-referrer'),
                 ('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                                             "img-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")):
        r.headers[k] = v
    return r


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({'detail': '字段无效或超出限制'}, 422)


@app.get('/')
def page():
    if SITE:
        template = (ROOT/'index.html').read_text(encoding='utf-8')
        assets = '<link rel="stylesheet" href="/site.css"><script defer src="/site.js"></script>'
        if PILOT:
            assets = '<link rel="stylesheet" href="/wallet.css"><script src="/wallet.js" defer></script>' + assets
        mode = 'site pilot threads' if PILOT else 'site'
        return HTMLResponse(template.replace('<html lang="zh-CN">', f'<html lang="zh-CN" class="{mode}">', 1)
                            .replace('<!--SITE-->', assets, 1))
    return FileResponse(ROOT / 'index.html')


class PairRequest(Strict):
    code: str = Field(pattern='^[0-9a-f]{48}$')


@app.post('/pair')
def pair(form:PairRequest):
    if SITE:raise HTTPException(404,'站点不支持临时配对')
    with ILOCK:
        entry=PAIR.pop(digest(form.code),None)
    if not entry or time.monotonic()>entry[0]:raise HTTPException(403,'本次连接已过期，请使用 WEB 凭证。')
    return dict(token=entry[1])


@app.get('/chat.js')
def chat_js():return FileResponse(ROOT/'chat.js',media_type='application/javascript')


@app.get('/chat.css')
def chat_css():return FileResponse(ROOT/'chat.css',media_type='text/css')


@app.get('/studio.js')
def studio_js():return FileResponse(ROOT/'studio.js',media_type='application/javascript')

@app.get('/studio.css')
def studio_css():return FileResponse(ROOT/'studio.css',media_type='text/css')

@app.get('/lookbook.png')
def lookbook():
    from fastapi.responses import Response
    from gallery import lookbook as sheet
    return Response(sheet(), media_type='image/png')


# Public example gallery is static input, not an anonymous user or a shared workspace.
EXAMPLES = [
    ('晨光里的蓝杯', '蓝色马克杯与银匙放在阳光下。', ['马克杯','茶匙','钴蓝色']),
    ('落日台灯', '橙色蘑菇灯在柔和的粉色墙前。', ['台灯','橙色','圆顶']),
    ('小白花', '墨绿花瓶里插着几枝白花。', ['花瓶','白花','墨绿']),
    ('条纹上的甜橙', '切开的橙子放在蓝白条纹布上。', ['甜橙','条纹','柑橘']),
    ('窗边咖啡', '白瓷咖啡杯放在窗边的木桌上。', ['咖啡杯','白瓷','木桌']),
    ('弯木椅', '斑驳的光影落在弯木椅上。', ['木椅','盆栽','原木色']),
    ('蓝天下的拱门', '白色拱门框住一片蓝天。', ['建筑','拱门','晴天']),
    ('胶片时光', '银黑相机放在红色的背景前。', ['相机','胶片','红色']),
    ('黄昏阅读', '琥珀色的玻璃台灯挨着一摞书。', ['台灯','书本','琥珀色']),
]


def example_input():
    docs=[]
    for index,(name,caption,tags) in enumerate(EXAMPLES,1):
        # The demo includes a genuinely empty record and a caption-only record.
        if index==7:
            docs.append(json.dumps(dict(key=name,annotations=[]),ensure_ascii=False))
            continue
        if index==8:tags=[]
        vertices=[dict(label='image',vertex_id='',descs=[dict(text=caption)])]
        vertices += [dict(label='entity',vertex_id=str(i),descs=[dict(text=t)]) for i,t in enumerate(tags)]
        if index==1:
            vertices[1]['bbox']=dict(left=.232,top=.246,right=.855,bottom=.80)
            vertices[2]['bbox']=dict(left=.39,top=.704,right=.92,bottom=.90)
        if index==5:vertices[1]['bbox']=dict(left=.126,top=.189,right=.844,bottom=.79)
        if index==2:vertices[1]['bbox']=dict(left=.135,top=.068,right=.819,bottom=.922)
        if name==EXAMPLES[0][0]:
            vertices.append(dict(label='relation',vertex_id='near',descs=[dict(text='茶匙在杯子右侧')],
                                 out_edges=[dict(target='0',text='杯子'),dict(target='1',text='茶匙')]))
        docs.append(json.dumps(dict(key=name,vertices=vertices),ensure_ascii=False))
    return '\n'.join(docs)


@app.get('/examples')
def examples():
    return dict(rows=normalize(example_input()),kt_enabled=bool(KT_MODEL))


@app.post('/examples/preview')
def sample_preview(graph:dict):
    # No model, disk writes, keys, or access to any user's data on this route.
    errors,canon=validate(graph)
    if errors:return JSONResponse({'errors':errors},422)
    rows=normalize(example_input())
    return dict(asset=dict(name='午后静物',images=len(rows)),graph=canon,
                **run(canon,rows,inspect_steps=True))


class Anchor(Strict):
    lines: list[int] | None = Field(default=None,min_length=1,max_length=50)
    base: str | None = Field(default=None,pattern='^[0-9a-f]{16}$')
    node: str | None = Field(default=None,pattern='^[a-z][a-z0-9_]{0,15}$')


def bind(anchor,rows,graph=None):
    """An anchor belongs to a single immutable batch, or to one exact draft node."""
    lines=anchor.lines
    step=None
    if bool(anchor.node)!=(graph is not None):raise HTTPException(422,'请重新选中流程步骤。')
    if graph:
        if lines is not None:raise HTTPException(422,'流程沿用原有选区，请勿混用新选区。')
        step=next((n for n in graph['nodes'] if n['id']==anchor.node),None)
        if not step or step['type']=='select':raise HTTPException(422,'请选中处理步骤或输出。')
        lines=graph['nodes'][0]['params'].get('lines')
    if lines is not None:
        if len(set(lines))!=len(lines) or not set(lines)<={r['line'] for r in rows}:
            raise HTTPException(422,'选区已失效，请重选。')
        lines=sorted(lines)
    context={'count':len(lines or rows)}
    if step:context['step']={'type':step['type'],'params':step['params']}
    return dict(lines=lines,base=graph,node=anchor.node),context


def binding(db,s,asset,anchor):
    rows=asset_rows(db,s['id'],asset)
    graph=None
    if anchor.base:
        p=get(db,'pipeline',anchor.base,s)
        if p['asset']!=asset:raise HTTPException(409,'这一步不属于当前素材集。')
        graph=json.loads(p['graph'])
    return bind(anchor,rows,graph)


class SampleBrief(Strict):
    anchor: Anchor = Field(default_factory=Anchor)
    graph: dict | None = None
    text: str = Field(min_length=1,max_length=600)


@app.post('/examples/draft')
def sample_draft(form:SampleBrief):
    try:
        base=None
        if form.anchor.base:raise HTTPException(422,'示例不读取私有方案。')
        if form.graph is not None:
            errs,base=validate(form.graph)
            if errs:raise HTTPException(422,'示例方案已过期。')
        target,context=bind(form.anchor,normalize(example_input()),base)
        graph=planner.anchored_graph(planner.interpret(form.text,context.get('step')),**target)
    except ValueError as exc:
        raise HTTPException(422,str(exc)[:160])
    return sample_preview(graph)


@app.get('/asset/{aid}/items')
def asset_items(aid:str,authorization:str=Header('')):
    with tx(write=False) as db:
        s,_=identity(db,authorization,True)
        rows=asset_rows(db,s['id'],aid)
        media.attach(sys.modules[__name__],s['id'],aid,rows,db=db)
        return dict(rows=rows,media=rows[0]['media'] if len(rows)==1 else None)


def reusable(graph):
    # Vertex IDs are scoped to the original observations, not portable filters.
    return all(n['type']!='linked' for n in graph['nodes'])


def single_output(graph,sink):
    # Stored graphs are validated single-parent DAGs. Keep shared ancestors and original IDs.
    if not any(n['id']==sink and n['type']=='sink' for n in graph['nodes']):
        raise HTTPException(422,'请选择原方案中的出口。')
    parent={e['to']:e['from'] for e in graph['edges']}
    keep={sink}
    while sink in parent:
        sink=parent[sink]
        keep.add(sink)
    return dict(nodes=[n for n in graph['nodes'] if n['id'] in keep],
                edges=[e for e in graph['edges'] if e['to'] in keep])


def reuse_options(graph):
    sinks=sorted((n['id'] for n in graph['nodes'] if n['type']=='sink'),key=planner.sink_order)
    full=reusable(graph)
    allowed=sinks if full else [k for k in sinks if reusable(single_output(graph,k))]
    return dict(reusable=full,sinks=sinks,reusable_sinks=allowed)


def planning_enabled(db, sid):
    if PILOT:
        return kt_settings.enabled(db, sid, sys.modules[__name__])
    return kt_settings.enabled(db, sid) if SITE else bool(KT_MODEL)


@app.get('/state')
def state(authorization: str = Header('')):
    with tx(write=False) as db:
        s, role = identity(db, authorization)
        assets = db.execute('SELECT id,name,images,items,sha FROM asset WHERE space=? ORDER BY created DESC,rowid DESC', (s['id'],)).fetchall()
        pipes = db.execute('SELECT id,asset,role,hash,graph FROM pipeline WHERE space=? ORDER BY created DESC,rowid DESC LIMIT 100', (s['id'],)).fetchall()
        approved = {r[0] for r in db.execute('SELECT pid FROM reviewed WHERE space=?', (s['id'],))}
        if role == 'agent':
            return dict(role=role, assets=[a['id'] for a in assets], pipelines=[p['id'] for p in pipes])
        generated={r[0] for r in db.execute(
            "SELECT asset FROM image_line WHERE space=? AND json_extract(metadata,'$.gbc_state')='complete'",
            (s['id'],))} if media.VISION else set()
        active=active_brief(db,s['id'])
        handoff=dict(active) if active else None
        if active:
            # Owner-only navigation metadata; never supplied by the planning agent.
            saved=db.execute('SELECT binding FROM brief_anchor WHERE space=? AND ticket=?',
                             (s['id'],active['ticket'])).fetchone()
            if saved:
                loc=json.loads(saved['binding'])
                handoff.update(focus=loc.get('node'),sink=loc.get('sink'),question=loc.get('question'))
        account = {}
        if PILOT:
            account = dict(pilot=True, user=site_auth.user(db,s['id']), wallet=wallet.summary(db,s['id']),
                           kt_route=kt_settings.route(db,s['id'],sys.modules[__name__]))
        remaining = account['wallet']['available'] if PILOT else s['left_n']
        return dict(space=s['id'], role=role, remaining=remaining,handoff=handoff, **account,
                    vision=media.VISION,gbc_local=media.VISION and bool(media.endpoint()),
                    assets=[dict(id=a['id'],name=a['name'],images=a['images'],items=a['items'],
                                 generated=a['id'] in generated,example=a['sha']==digest(example_input())) for a in assets],
                    kt_enabled=bool(account['kt_route']) if PILOT else planning_enabled(db,s['id']),
                    pipelines=[dict(id=p['id'],asset=p['asset'],role=p['role'],hash=p['hash'],
                        lines=graph['nodes'][0]['params'].get('lines'),approved=p['id'] in approved,
                        **reuse_options(graph)) for p in pipes for graph in [json.loads(p['graph'])]],
                    limits=dict(assets=MAX_ASSETS, pipelines=MAX_PIPELINES, agent_inflight=MAX_AGENT_INFLIGHT))


@app.post('/asset')
def upload_asset(form: AssetForm, authorization: str = Header('')):
    name = form.name.strip()
    if not name or any(ord(c) < 32 for c in name):
        raise HTTPException(422, '名称不可为空或含控制字符')
    with tx() as db: identity(db, authorization, True)
    rows = normalize(form.jsonl)
    sha = hashlib.sha256(form.jsonl.encode()).hexdigest()
    with tx() as db:
        s, _ = identity(db, authorization, True)
        dup = db.execute('SELECT id FROM asset WHERE space=? AND sha=?', (s['id'], sha)).fetchone()
        if dup:
            return dict(asset=dup['id'], dedup=True, images=len(rows))
        if db.execute('SELECT COUNT(*) FROM asset WHERE space=?', (s['id'],)).fetchone()[0] >= MAX_ASSETS:
            raise HTTPException(429, f'暂存资产上限 {MAX_ASSETS} 份')
        aid = secrets.token_hex(8)
        folder = DATA / s['id']
        folder.mkdir(parents=True, exist_ok=True)
        target = asset_path(s['id'], aid)
        target.write_text(form.jsonl, encoding='utf-8')
        db.execute('INSERT INTO asset VALUES (?,?,?,?,?,?,?,?)',
                   (aid, s['id'], name, sha, target.stat().st_size, len(rows), sum(len(r['items']) for r in rows), int(time.time())))
        return dict(asset=aid, dedup=False, images=len(rows))


@app.post('/examples/copy')
def copy_example(authorization:str=Header('')):
    return upload_asset(AssetForm(name='午后静物',jsonl=example_input()), authorization)


@app.delete('/asset/{aid}')
def drop_asset(aid: str, authorization: str = Header('')):
    with tx() as db:
        s, _ = identity(db, authorization, True)
        get(db, 'asset', aid, s)
        if db.execute('SELECT 1 FROM pipeline WHERE space=? AND asset=? LIMIT 1', (s['id'], aid)).fetchone():
            raise HTTPException(409, '已有提案引用该资产，当前版本仅支持删除未引用资产')
        db.execute('DELETE FROM brief WHERE space=? AND asset=?',(s['id'],aid))
        if PILOT:db.execute('DELETE FROM chat_thread WHERE space=? AND asset=?',(s['id'],aid))
        media.detach(sys.modules[__name__],db,s['id'],aid)
        db.execute('DELETE FROM asset WHERE id=? AND space=?', (aid, s['id']))
        asset_path(s['id'], aid).unlink(missing_ok=True)
        return dict(deleted=aid)


class Turn(Strict):
    user: str = Field(min_length=1,max_length=600)
    assistant: str = Field(min_length=1,max_length=600)


class Assignment(Strict):
    dialogue: list[Turn] = Field(default_factory=list,max_length=6)
    anchor: Anchor = Field(default_factory=Anchor)
    sink: str | None = Field(default=None,pattern='^[a-z][a-z0-9_]{0,15}$')
    asset: str = Field(pattern='^[0-9a-f]{16}$')
    text: str = Field(min_length=1,max_length=600)


class Revision(Strict):
    ticket: str = Field(pattern='^[0-9a-f]{24}$')
    revision: int = Field(ge=0,le=10000)
    outputs: list[list[dict]] = Field(default_factory=list,max_length=planner.MAX_OUTPUTS)
    question: str | None = Field(default=None,min_length=1,max_length=300)


def active_brief(db,space):
    return db.execute('SELECT ticket,asset,text,expires,revision,latest FROM brief WHERE space=? AND expires>?',
                      (space,int(time.time()))).fetchone()


@app.post('/handoff')
def assign(form:Assignment,authorization:str=Header('')):
    if not form.text.strip():raise HTTPException(422,'请填写本次需求')
    with tx() as db:
        s,_=identity(db,authorization,True)
        target,context=binding(db,s,form.asset,form.anchor)
        if form.sink:
            graph=target['base']
            if not graph or not any(n['id']==form.sink and n['type']=='sink' for n in graph['nodes']):
                raise HTTPException(422,'输出不属于此方案。')
            parents={e['to']:e['from'] for e in graph['edges']}
            at=form.sink
            while at!=form.anchor.node:
                at=parents.get(at)
                if not at:raise HTTPException(422,'所选步骤不在这个输出的路径上。')
        ticket=secrets.token_hex(12)
        expires=min(int(time.time())+900,s['expires'])
        db.execute('INSERT OR REPLACE INTO brief VALUES (?,?,?,?,?,0,NULL)',
                   (s['id'],ticket,form.asset,form.text,expires))
        db.execute('INSERT OR REPLACE INTO brief_anchor VALUES(?,?,?)',
                   (s['id'],ticket,json.dumps(dict(form.anchor.model_dump(),sink=form.sink,dialogue=[t.model_dump() for t in form.dialogue]))))
        return dict(ticket=ticket,expires=expires,anchor=context)


@app.delete('/handoff/{ticket}')
def stop_assignment(ticket:str,authorization:str=Header('')):
    with tx() as db:
        s,_=identity(db,authorization,True)
        db.execute('DELETE FROM brief WHERE space=? AND ticket=?',(s['id'],ticket))
        db.execute('DELETE FROM brief_anchor WHERE space=? AND ticket=?',(s['id'],ticket))
        return {'ok':True}


def require_agent(db,authorization):
    s,role=identity(db,authorization)
    if role!='agent':raise HTTPException(403,'请使用 Agent 凭证')
    return s


def assigned_target(db,s,row):
    found=db.execute('SELECT binding FROM brief_anchor WHERE space=? AND ticket=?',
                     (s['id'],row['ticket'])).fetchone()
    loc=json.loads(found[0]) if found else {}
    anchor=Anchor.model_validate({k:v for k,v in loc.items() if k in Anchor.model_fields})
    target,context=binding(db,s,row['asset'],anchor)
    if loc.get('dialogue'):context['dialogue']=loc['dialogue']
    return target,context


@app.get('/handoff')
def assignment(authorization:str=Header('')):
    with tx() as db:
        s=require_agent(db,authorization)
        row=active_brief(db,s['id'])
        if not row:return dict(role='agent',brief=None)
        _,context=assigned_target(db,s,row)
        return dict(role='agent',brief=dict(row,anchor=context))


@app.post('/handoff/submit')
def submit(form:Revision,authorization:str=Header('')):
    with tx() as db:
        s=require_agent(db,authorization)
        b=active_brief(db,s['id'])
        if not b or b['ticket']!=form.ticket or b['revision']!=form.revision:
            raise HTTPException(409,'委托已结束或版本发生变化，请重新领取')
        target,_=assigned_target(db,s,b)
        if form.question is not None:
            if form.outputs or not form.question.strip() or any(c in form.question for c in ('```','{"','<ui>')):
                raise HTTPException(422,'请只发送一句澄清问题。')
            updated=db.execute("UPDATE brief_anchor SET binding=json_set(binding,'$.question',?) WHERE space=? AND ticket=?",
                               (form.question,s['id'],form.ticket))
            if not updated.rowcount:raise HTTPException(409,'请重新领取需求')
            db.execute('UPDATE brief SET revision=revision+1,latest=NULL WHERE space=? AND ticket=?',(s['id'],form.ticket))
            return dict(ok=True,revision=form.revision+1,role='agent',awaiting_reply=True)
        if not form.outputs:raise HTTPException(422,'请返回方案或提出一个问题。')
    try: graph=planner.anchored_graph({'outputs':form.outputs},**target)
    except (ValueError,RecursionError):raise HTTPException(422,'不能识别该规划，请缩小变更范围')
    with agent_slot(s['id']):
        result=_propose(s,PipelineForm(asset=b['asset'],graph=graph),'agent',authorization,form)
        if isinstance(result,dict):
            result['revision']=form.revision+1
            result['instant_ui']=planner.kt_card(graph)
        return result


UUID_PATTERN = '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'


class ForkFrom(Strict):
    conversation: str = Field(pattern=UUID_PATTERN)
    key: str = Field(pattern=UUID_PATTERN)


class KTRoute(Strict):
    source: str = Field(pattern='^(installed|site)$')
    id: str = Field(pattern='^[0-9a-f]{32}$')


class Brief(Strict):
    flow: str | None = Field(default=None,pattern='^[0-9a-f]{16}$')
    dialogue: list[Turn] | None = Field(default=None,max_length=6)
    anchor: Anchor = Field(default_factory=Anchor)
    asset: str = Field(pattern='^[0-9a-f]{16}$')
    text: str = Field(min_length=1,max_length=600)
    engine: str = Field(pattern='^(local|kt)$')
    consent: bool=False
    key: str | None = Field(default=None, pattern=UUID_PATTERN)
    conversation: str | None = Field(default=None, pattern=UUID_PATTERN)
    parent_key: str | None = Field(default=None, pattern=UUID_PATTERN)
    history_consent: bool = False
    kt_route: KTRoute | None = None
    fork_from: ForkFrom | None = None
    viewed_output: int | None = Field(default=None,ge=1,le=planner.MAX_OUTPUTS)


def planning_op(op, hosted):
    if op['op']=='kinds':return 'kinds:'+','.join(op['keep'])
    if hosted and op['op']=='limit':return 'limit:'+str(op['per_image'])
    return op['op']


@app.post('/draft')
async def draft(form:Brief,authorization:str=Header('')):
    from starlette.concurrency import run_in_threadpool
    hub=sys.modules[__name__]
    route=None
    with tx(write=False) as db:
        s,_=identity(db,authorization,True)
        target,context=binding(db,s,form.asset,form.anchor)
        hosted = PILOT and form.engine=='kt'
        # A legacy UUID is a transport correlation id only, not a thread write.
        threaded = bool({'parent_key','history_consent','fork_from'} & form.model_fields_set)
        if 'kt_route' in form.model_fields_set and (not hosted or not form.kt_route):
            raise HTTPException(422,'请提供有效的托管规划目标。')
        if not hosted and (threaded or {'key','conversation'} & form.model_fields_set):
            raise HTTPException(422,'该模式不接受请求号或对话号')
        if threaded and not (hosted and form.conversation and form.dialogue is not None):
            raise HTTPException(422,'续聊需要有效的对话号和对话模式。')
        if form.engine=='kt':
            if hosted:
                route=kt_settings.route(db,s['id'],hub)
                if form.kt_route:
                    kt_settings.require_route(route,form.kt_route.model_dump())
            if not form.consent or not (route if hosted else planning_enabled(db,s['id'])):
                raise HTTPException(403,'须启用规划并同意发送本次需求文本')
            if hosted and not form.key:
                raise HTTPException(422,'请提供本次规划的请求号')
        if hosted and 'step' in context:
            step=context['step']
            if step['type'] not in ('kinds','limit'):step['params']={}
        branches=[]
        if form.viewed_output is not None and not (hosted and form.flow):
            raise HTTPException(422,'查看的路号只能用于当前整图。')
        if form.flow and (form.engine!='kt' or form.dialogue is None or form.anchor.node):
            raise HTTPException(422,'整图和选中节点不能混用。')
        if form.dialogue is not None:
            rows=asset_rows(db,s['id'],form.asset)
            context['inventory']=inventory(rows,target['lines'])
            all_lines=[r['line'] for r in rows]
            if form.flow:
                current=get(db,'pipeline',form.flow,s)
                graph=json.loads(current['graph'])
                saved=graph['nodes'][0]['params'].get('lines',all_lines)
                if current['asset']!=form.asset or saved!=(target['lines'] or all_lines):
                    raise HTTPException(409,'当前方案与选区不一致，请重新选择。')
                branches=planner.output_chains(graph)
                if form.viewed_output is not None:
                    if form.viewed_output>len(branches):
                        raise HTTPException(422,'查看的路号不属于当前方案，请重新选择。')
                    # A reference for “这一路”, not a node edit or a new graph scope.
                    context['viewed_output']=form.viewed_output
                # Expose operation types, never sibling glossaries, text or media IDs.
                context['branches']=[[planning_op(op,hosted) for op in chain] for chain in branches]
    message=None
    settle=receipt=None
    with agent_slot(s['id'],'web'), ExitStack() as delivery:
        try:
            if form.engine=='kt':
                if not KT_SLOT.acquire(False):raise HTTPException(429,'KT 正在规划，请稍后重试',headers={'Retry-After':'2'})
                # Keep the existing single KT slot through the atomic hand-off: a second
                # tab cannot dispatch against an outdated parent while a graph is saved.
                delivery.callback(KT_SLOT.release)
                if hosted:
                    with tx(write=False) as db:
                        identity(db,authorization,True)
                        kt_settings.require_route(kt_settings.route(db,s['id'],hub),route)
                        if threaded:
                            receipt=thread_store.Delivery(db,s['id'],form,target['lines'] or all_lines,route)
                        elif form.conversation and not form.kt_route:
                            thread_store.check_legacy_id(db,s['id'],form.conversation)
                rate_limit(s['id'],'kt')
                # Local admission failures must not consume a hosted attempt.
                history=None
                if hosted:
                    settle=delivery.enter_context(kt_settings.billing(hub,s['id'],form.key,route=route))
                    if form.dialogue is not None:history=receipt.history() if receipt else []
                elif form.dialogue is not None:
                    history=[turn.model_dump() for turn in form.dialogue]
                try:
                    if SITE:
                        thread = {'conversation':form.conversation} if hosted and form.conversation else {}
                        if threaded or form.kt_route:thread['route']=route
                        spec=await kt_settings.plan(hub,s['id'],form.text,context,history,**thread)
                    else:
                        spec=await planner.kt_spec(form.text,KT_MODEL,context,history)
                except Exception as exc:
                    if hosted and isinstance(exc, HTTPException):raise
                    raise HTTPException(502,'KT 规划失败或返回格式不正确，未执行')
                if form.dialogue is not None:
                    # Legacy site/demo treats unqualified outputs as a complete plan.
                    # Pilot requires explicit reset; targeted changes always need branches.
                    if not PILOT and isinstance(spec,dict) and 'outputs' in spec and 'change' not in spec:
                        branches=[]
                    message,spec=planner.chat_response(spec,branches,request=form.text,validate_plan=validate if hosted and threaded and not form.anchor.node else None)
                    if receipt:message.update(conversation=form.conversation,key=form.key)
                    if spec is None:
                        with tx() as db:
                            identity(db,authorization,True)
                            if hosted:
                                get(db,'asset',form.asset,s)
                                if receipt:receipt.save(db,message)
                                settle(db, delivered=False)
                        return message
            else:spec=planner.interpret(form.text,context.get('step'))
            graph=planner.anchored_graph(spec,**target)
        except (ValueError,RecursionError) as exc: raise HTTPException(422,str(exc)[:180])
        response=await run_in_threadpool(_propose,s,PipelineForm(asset=form.asset,graph=graph),form.engine,
                                         authorization,settle=settle,receipt=receipt,message=message)
        if message and isinstance(response,dict):response.update(message)
        return response


@app.post('/flow/sample')
def flow_sample(form:Strict,authorization:str=Header('')):
    """Exercise the ordinary media importer with generated files only."""
    from io import BytesIO
    from contextlib import ExitStack
    from starlette.datastructures import FormData, UploadFile
    with tx(write=False) as db:
        s,_=identity(db,authorization,True)
        prior=db.execute("SELECT id,asset FROM pipeline WHERE space=? AND role='sample'",(s['id'],)).fetchone()
        if prior:return dict(ok=True,asset=prior['asset'],pipeline=prior['id'],dedup=True)
        if db.execute('SELECT COUNT(*) FROM pipeline WHERE space=?',(s['id'],)).fetchone()[0]>=MAX_PIPELINES:
            raise HTTPException(429,'管线提案已达上限')
    graph=planner.compile_graph({'outputs':[[{'op':'kinds','keep':['entity']},{'op':'exclude','terms':['水印']}],
                                            [{'op':'kinds','keep':['image']}]]})
    records=example_input().splitlines()
    with agent_slot(s['id'],'batch'):
        try:
            with ExitStack() as files:
                parts=[]
                for i in (1,2,3):
                    image=media.sample_bytes(sys.modules[__name__],i)
                    parts.append(('images',UploadFile(files.enter_context(BytesIO(image)),filename=f'{i}.png')))
                    if i!=2:  # Leave one gap for review.
                        data=records[i-1].encode()
                        parts.append(('sidecars',UploadFile(files.enter_context(BytesIO(data)),filename=f'{i}.json')))
                asset=media.import_files(sys.modules[__name__],authorization,FormData(parts),True)['asset']
        except (OSError,ValueError,RecursionError):
            raise HTTPException(422,'内置示例生成或导入失败。')
        return _propose(s,PipelineForm(asset=asset,graph=graph),'sample',authorization)


class ReuseForm(Strict):
    asset:str=Field(pattern='^[0-9a-f]{16}$')
    sink:str | None=Field(default=None,pattern='^[a-z][a-z0-9_]{0,15}$')
    lines:list[int] | None=Field(default=None,min_length=1,max_length=50)


@app.post('/pipeline/{pid}/reuse')
def reuse_flow(pid:str,form:ReuseForm,authorization:str=Header('')):
    with tx(write=False) as db:
        s,_=identity(db,authorization,True)
        graph=json.loads(get(db,'pipeline',pid,s)['graph'])
    if form.sink is not None:graph=single_output(graph,form.sink)
    if not reusable(graph):raise HTTPException(422,'含原素材专用的关联编号，请为新选区重新规划。')
    # Copy only the immutable operations, never the original selection or permissions.
    graph['nodes'][0]['params']={} if form.lines is None else {'lines':form.lines}
    with agent_slot(s['id'],'web'):
        return _propose(s,PipelineForm(asset=form.asset,graph=graph),'reuse',authorization)


@app.post('/pipeline')
def propose(form: PipelineForm, authorization: str = Header('')):
    with tx() as db:
        s, role = identity(db, authorization)
    with agent_slot(s['id'], 'mcp' if role == 'agent' else 'web'):
        return _propose(s, form, role, authorization)


def _propose(s, form, role, authorization,assignment=None,*,settle=None,receipt=None,message=None):
    with tx(write=False) as db:
        identity(db,authorization,owner=settle is not None)
        rows = asset_rows(db, s['id'], form.asset)
    errs, canon = validate(form.graph)
    if errs:
        if settle is not None:
            error=errs[0]
            reason=''
            if error['code']=='E_PARAM':
                where=planner.graph_location(form.graph,error['node'])
                node=next(n for n in form.graph['nodes'] if n['id']==error['node'])
                op,params=node['type'],node.get('params',{})
                required=CATALOG[op]['params']
                # Never echo model-supplied keys/values or silently prune an invalid step.
                location=where.rstrip('：') or '当前步骤'
                status='已保留上版、未扣点' if receipt and receipt.base else '未生成方案、未扣点'
                if not isinstance(params,dict) or params.keys()-required or any(
                        isinstance(v,dict) and k!='map' or
                        isinstance(v,list) and any(isinstance(item,(dict,list)) for item in v)
                        for k,v in params.items()):
                    raise HTTPException(422,f'模型把其他步骤混进了{location}，{status}；请让它分开这一路。')
                if required-params.keys():
                    raise HTTPException(422,f'模型漏掉了{location}所需的参数，{status}；请让它补全这一步。')
                hint={'limit':'每项保留条数必须为 1–200 的整数','kinds':'请指定有效且不重复的标注类型',
                      'glossary':'替换词表最多 30 对，原词和新词各 1–40 字',
                      'linked':'需要一个有效的关联目标编号','category':'请检查匹配词和品类名称'}.get(op,
                      '请给出 1–20 个非空匹配词，每个最多 60 字')
                reason=where+hint+'。'
            elif error['code']=='E_SIZE':reason=error['message']+'。'
            raise HTTPException(422,'规划结果未通过校验，未扣点。'+reason+'请检查步骤或缩小变更范围。')
        return JSONResponse({'ok': False, 'errors': errs}, 422)
    out=run(canon,rows)
    # Mapping replacement order is meaningful; preserve it in the approval identity.
    blob = json.dumps(canon,ensure_ascii=False)
    h = hashlib.sha256(blob.encode()).hexdigest()
    with tx() as db:
        identity(db,authorization,owner=settle is not None)
        get(db,'asset',form.asset,s)
        # Only the fixed sample opens its original record; proposals never inherit review.
        prior = db.execute('''SELECT id FROM pipeline p WHERE p.space=? AND asset=? AND hash=? AND role=?
                              AND (role='sample' OR NOT EXISTS (SELECT 1 FROM reviewed r WHERE r.space=p.space AND r.pid=p.id))''',
                           (s['id'],form.asset,h,role)).fetchone()
        pid=prior['id'] if prior else secrets.token_hex(8)
        if assignment:
            changed=db.execute('UPDATE brief SET revision=revision+1,latest=? WHERE space=? AND ticket=? AND asset=? AND revision=? AND expires>?',
                               (pid,s['id'],assignment.ticket,form.asset,assignment.revision,int(time.time())))
            if not changed.rowcount:raise HTTPException(409,'委托已过期、撤回或已被更新')
            db.execute("UPDATE brief_anchor SET binding=json_remove(binding,'$.question') WHERE space=? AND ticket=?",(s['id'],assignment.ticket))
        response=dict(ok=True, pipeline=pid, dedup=bool(prior), role=role, paths=out['paths'], stats=out['stats'])
        if role in ('reuse','sample'):response['asset']=form.asset
        if not prior:
            if db.execute('SELECT COUNT(*) FROM pipeline WHERE space=?', (s['id'],)).fetchone()[0] >= MAX_PIPELINES:
                raise HTTPException(429, '管线提案已达上限')
            db.execute('INSERT INTO pipeline VALUES (?,?,?,?,?,?,?)',
                       (pid, s['id'], form.asset, blob, h, role, int(time.time())))
        # One charge per delivered request, including a valid reuse of a previous graph.
        if settle is not None:
            if receipt:receipt.save(db,message,pid)
            settle(db)
    return response


@app.get('/pipeline/{pid}')
def read_pipeline(pid: str, authorization: str = Header('')):
    with tx(write=False) as db:
        s, _ = identity(db, authorization, True)
        p = get(db, 'pipeline', pid, s)
        asset = get(db, 'asset', p['asset'], s)
        rows = asset_rows(db, s['id'], p['asset'])
    graph = json.loads(p['graph'])
    out = run(graph, rows,inspect_steps=True)
    with tx(write=False) as db:
        identity(db, authorization, True)
        approved = bool(db.execute('SELECT 1 FROM reviewed WHERE space=? AND pid=?',(s['id'],pid)).fetchone())
        paid = bool(db.execute('SELECT 1 FROM approval WHERE space=? AND asset=? AND hash=?',
                               (s['id'], p['asset'], p['hash'])).fetchone())
        shared=[r[0] for r in db.execute('SELECT sink FROM release WHERE space=? AND pid=?',(s['id'],pid))]
    return dict(ok=True, pipeline=pid, role=p['role'], shared=shared, charge=0 if PILOT or paid else out['stats']['images'], asset=dict(id=asset['id'], name=asset['name'], images=asset['images']),
                graph=graph, approved=approved, **out)


@app.post('/pipeline/{pid}/approve')
async def approve(pid: str, request: Request, authorization: str = Header('')):
    with tx() as db:
        identity(db, authorization, True)
    if await request.body():
        raise HTTPException(422, '确认时不接受参数变更；请另提交一份提案')
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_approve, pid, authorization)


def _approve(pid, authorization):
    with tx() as db:
        s, _ = identity(db, authorization, True)
        p = get(db, 'pipeline', pid, s)
        rows = asset_rows(db, s['id'], p['asset'])
        graph = json.loads(p['graph'])
        out = run(graph, rows)
        paid = db.execute('SELECT 1 FROM approval WHERE space=? AND asset=? AND hash=?',
                          (s['id'], p['asset'], p['hash'])).fetchone()
        charged = 0 if PILOT or paid else out['stats']['images']
        if charged:
            if not db.execute('UPDATE space SET left_n=left_n-? WHERE id=? AND left_n>=?',
                              (charged, s['id'], charged)).rowcount:
                raise HTTPException(409, '本批超出剩余导出图数，未扣减')
        if charged or (PILOT and not paid):
            db.execute('INSERT OR IGNORE INTO approval VALUES (?,?,?,?)', (s['id'], p['asset'], p['hash'], int(time.time())))
        db.execute('INSERT OR IGNORE INTO reviewed VALUES (?,?)',(s['id'],pid))
        remaining = wallet.summary(db,s['id'])['available'] if PILOT else s['left_n'] - charged
        return dict(ok=True, pipeline=pid, charged=charged, remaining=remaining, **out)


@app.get('/progress/{pid}')
def progress(pid:str,authorization:str=Header('')):
    with tx() as db:
        s,role=identity(db,authorization)
        p=get(db,'pipeline',pid,s)
        approved=bool(db.execute('SELECT 1 FROM reviewed WHERE space=? AND pid=?',(s['id'],pid)).fetchone())
        shared=[r[0] for r in db.execute('SELECT sink FROM release WHERE space=? AND pid=?',(s['id'],pid))]
        return dict(role=role,approved=approved,shared=shared)


@app.post('/release/{pid}/{sink}')
def release(pid:str,sink:str,authorization:str=Header('')):
    with tx() as db:
        s,_=identity(db,authorization,True)
        p=get(db,'pipeline',pid,s)
        if not db.execute('SELECT 1 FROM reviewed WHERE space=? AND pid=?',(s['id'],pid)).fetchone():
            raise HTTPException(409,'先确认该版本，再单独共享结果')
        rows=run(json.loads(p['graph']),asset_rows(db,s['id'],p['asset']))['results'].get(sink)
        if rows is None:raise HTTPException(404,'未找到输出')
        # Only publish final texts; never original captions, ids, paths or graph evidence.
        payload=json.dumps([dict(line=r['line'],texts=[a['text'] for a in r['annotations']]) for r in rows],ensure_ascii=False)
        if len(payload.encode())>64000:raise HTTPException(413,'结果超过 64 KB，请缩小交付范围')
        db.execute('INSERT OR IGNORE INTO release VALUES (?,?,?,?)',(s['id'],pid,sink,payload))
        return {'shared':True}


@app.delete('/release/{pid}/{sink}')
def unshare(pid:str,sink:str,authorization:str=Header('')):
    with tx() as db:
        s,_=identity(db,authorization,True)
        get(db,'pipeline',pid,s)
        db.execute('DELETE FROM release WHERE space=? AND pid=? AND sink=?',(s['id'],pid,sink))
        return {'shared':False}


@app.get('/release/{pid}/{sink}')
def collect(pid:str,sink:str,authorization:str=Header('')):
    with tx() as db:
        s,role=identity(db,authorization)
        if role!='agent':raise HTTPException(403,'仅 MCP 身份可领取')
        get(db,'pipeline',pid,s)
        row=db.execute('SELECT payload FROM release WHERE space=? AND pid=? AND sink=?',(s['id'],pid,sink)).fetchone()
        if not row:raise HTTPException(403,'当前输出未授权')
        return dict(role=role,rows=json.loads(row[0]))


@app.get('/download/{pid}/{sink}')
def download(pid: str, sink: str, authorization: str = Header('')):
    with tx() as db:
        s, _ = identity(db, authorization, True)
        p = get(db, 'pipeline', pid, s)
        if not db.execute('SELECT 1 FROM reviewed WHERE space=? AND pid=?',(s['id'],pid)).fetchone():
            raise HTTPException(403, '该管线尚未确认，不能导出')
        rows = asset_rows(db, s['id'], p['asset'])
    out = run(json.loads(p['graph']), rows)
    if sink not in out['results']:
        raise HTTPException(404, '未找到该输出')
    # Export the selected view only, not original captions hidden by replacement.
    for r in out['results'][sink]:
        r['annotations']=[{k:v for k,v in a.items() if k not in ('original','links')} for a in r['annotations']]
    body = '\n'.join(json.dumps(r, ensure_ascii=False) for r in out['results'][sink]) + '\n'
    return PlainTextResponse(body, media_type='application/x-ndjson')


media.install(app,sys.modules[__name__])
headless.install(app,sys.modules[__name__])
handoff_package.install(app,sys.modules[__name__])

if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('action', choices=['issue', 'revoke', 'serve','demo','site','pilot'])
    cli.add_argument('--limit', type=int, default=30)
    cli.add_argument('--space')
    cli.add_argument('--kt-model',help='Explicit KT profile for optional one-turn planning')
    cli.add_argument('--port',type=int,help='Local loopback port')
    cli.add_argument('--pair-browser',action='store_true',help='Connect the opened local demo tab once')
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument('--lab', action='store_true', help='Use isolated workspace files under data/lab')
    mode.add_argument('--vision', action='store_true', help='Local GBC workstation under data/vision (port 8781)')
    args = cli.parse_args()
    if args.lab:use_lab()
    if args.vision:use_vision()
    PORT=args.port if args.port is not None else (8781 if args.vision else PORT)
    KT_MODEL=None if args.vision else args.kt_model
    if args.action in ('site','pilot'):
        if len(sys.argv)!=2:
            fixed = 8783 if args.action=='pilot' else 8782
            cli.error(f'{args.action} 仅支持固定的 127.0.0.1:{fixed}，不接受附加参数。')
        if args.action=='pilot':
            use_pilot()
        else:
            use_site()
    if args.action in ('demo','site','pilot'):
        import socket, webbrowser
        with socket.socket() as listener:
            try:
                listener.bind(('127.0.0.1',PORT))
            except OSError:
                cli.error(f'无法绑定 127.0.0.1:{PORT}，请检查端口是否已占用。')
            setup(site_startup=args.action in ('site', 'pilot'))
            launch_url=f'http://127.0.0.1:{PORT}/'
            print(f'Local only: {launch_url}  (Ctrl+C to stop)',flush=True)
            if not SITE:
                sid, owner, agent=issue(30)
                print(f'SPACE={sid}\nWEB={owner}\nMCP={agent}',flush=True)
                if args.pair_browser:
                    code=secrets.token_hex(24)
                    PAIR[digest(code)]=(time.monotonic()+90,owner)
                    launch_url+='#pair='+code
            class DemoServer(uvicorn.Server):
                async def startup(self,sockets=None):
                    await super().startup(sockets=sockets)
                    if self.started:webbrowser.open(launch_url)
            DemoServer(uvicorn.Config(app,access_log=False,proxy_headers=not SITE)).run(sockets=[listener])
        raise SystemExit(0)
    setup()
    if args.action == 'issue':
        if not 1 <= args.limit <= 10000:
            cli.error('limit 1..10000')
        sid, owner, agent = issue(args.limit)
        print(f'SPACE={sid}\nWEB={owner}\nMCP={agent}')
    elif args.action == 'revoke':
        revoke(args.space)
    else:
        uvicorn.run(app, host='127.0.0.1', port=PORT, access_log=False)
