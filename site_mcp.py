"""Site-only stdio access: one rotatable, hashed agent credential per workspace.

site_auth separates the five agent routes from owner sessions, and deletes
pilot credentials on account suspension. Grants and ZIP shares are independent.
Only the site owner or pilot administrator receives local installation paths.
Pilot members supply their own trusted bridge.py and interpreter on this host.
"""
import hashlib
import secrets
import sys
import threading
import time
from importlib.util import find_spec
from pathlib import Path

from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

TTL = 24 * 60 * 60


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS site_mcp(
        space TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL,
        issued_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, last_used_at INTEGER)''')


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def require_agent(db, auth, *, touch=True):
    now = int(time.time())
    if auth.startswith('Bearer jjry_mcp_') and len(auth) <= 100:
        key = _digest(auth[7:])
        space = db.execute('''SELECT s.* FROM site_mcp m JOIN space s ON s.id=m.space
                              WHERE m.digest=? AND m.expires_at>? AND s.revoked=0''', (key, now)).fetchone()
        if space:
            if touch:
                db.execute('UPDATE site_mcp SET last_used_at=? WHERE digest=? AND last_used_at IS NOT ?',
                           (now, key, now))
            return space
    raise HTTPException(401, 'MCP 凭证无效、已撤销或已过期，请在站点设置中换发')


def _status(db, sid):
    row = db.execute('SELECT issued_at,expires_at,last_used_at FROM site_mcp WHERE space=?', (sid,)).fetchone()
    if not row:
        return dict(active=False, issued_at=None, expires_at=None, last_used_at=None)
    return dict(row, active=row['expires_at'] > time.time())


def _config(hub, token, *, local=False):
    env = dict(JJRY_SITE_URL=f'http://127.0.0.1:{hub.PORT}', JJRY_AGENT_TOKEN=token, PYTHONUTF8='1')
    server = dict(command='python', args=['-B', 'bridge.py'], env=env)
    if not hub.PILOT or local:
        # start.cmd may supply mcp via KT rather than a venv. Never export the
        # server environment; keep a venv's executable symlink unresolved.
        spec = find_spec('mcp')
        script = hub.ROOT / 'bridge.py'
        if not spec or not spec.origin or not script.is_file():
            raise HTTPException(503, '站点环境缺少 MCP 或 bridge.py，请检查安装')
        env['PYTHONPATH'] = str(Path(spec.origin).parent.parent.absolute())
        server.update(command=sys.executable, args=['-B', str(script)])
    return {'mcpServers': {'jjryhub': server}}


class _PilotAdmission:
    """Admit before SQLite's writer lock; hold through the ZIP response body."""
    def __init__(self, app, hub):
        self.app, self.hub = app, hub
        self.slots = threading.BoundedSemaphore(2 * hub.MAX_AGENT_INFLIGHT)

    def workspace(self, auth):
        # Only for accounting. Endpoints recheck authorization in their own transaction.
        with self.hub.tx(write=False) as db:
            return require_agent(db, auth, touch=False)['id']

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        auth = Headers(scope=scope).get('authorization', '')
        if not auth.startswith('Bearer ') or not self.hub.site_auth._agent_route(scope['method'], scope['path'], True):
            return await self.app(scope, receive, send)
        try:
            sid = await run_in_threadpool(self.workspace, auth)
            # The same three slots and rolling rate budget cover all five tools,
            # even after a token rotation. One workspace cannot fill the process.
            with self.hub.agent_slot(sid):
                if not self.slots.acquire(blocking=False):
                    raise HTTPException(429, 'MCP 并发已达上限，请稍后再试', headers={'Retry-After': '1'})
                try:
                    return await self.app(scope, receive, send)
                finally:
                    self.slots.release()
        except HTTPException as exc:
            response = JSONResponse({'detail': exc.detail}, exc.status_code, headers=exc.headers)
            return await response(scope, receive, send)


def _single_owner_admission(app, hub):
    # Keep the original site's graph-only admission policy.
    slots = threading.BoundedSemaphore(hub.MAX_AGENT_INFLIGHT)

    @app.middleware('http')
    async def admission(request, call_next):
        path = request.scope['path']
        if path != '/headless/runs' and not path.startswith('/headless/runs/'):
            return await call_next(request)
        if not slots.acquire(blocking=False):
            return JSONResponse({'detail': 'MCP 并发已达上限，请稍后再试'}, 429, headers={'Retry-After': '1'})
        try:
            return await call_next(request)
        finally:
            slots.release()


def install(app, hub):
    if hub.PILOT:
        app.add_middleware(_PilotAdmission, hub=hub)
    else:
        _single_owner_admission(app, hub)

    @app.get('/site/mcp')
    def status(authorization: str = Header('')):
        with hub.tx(write=False) as db:
            space, _ = hub.identity(db, authorization, True)
            return _status(db, space['id'])

    @app.post('/site/mcp')
    def issue(authorization: str = Header('')):
        with hub.tx() as db:
            space, _ = hub.identity(db, authorization, True)
            token = 'jjry_mcp_' + secrets.token_urlsafe(32)
            admin = hub.PILOT and hub.site_auth.user(db, space['id'])['admin']
            config = _config(hub, token, local=True) if admin else _config(hub, token)
            now = int(time.time())
            db.execute('''INSERT OR REPLACE INTO site_mcp(space,digest,issued_at,expires_at)
                          VALUES (?,?,?,?)''', (space['id'], _digest(token), now, now + TTL))
            return dict(_status(db, space['id']), config=config)

    @app.delete('/site/mcp')
    def revoke(authorization: str = Header('')):
        with hub.tx() as db:
            space, _ = hub.identity(db, authorization, True)
            db.execute('DELETE FROM site_mcp WHERE space=?', (space['id'],))
            return _status(db, space['id'])
