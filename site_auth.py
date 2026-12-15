"""Loopback-only single-owner site and separate invite-only pilot.

Trust the local OS account and other services on this host: HTTP cookies are not
port scoped. Bind only 127.0.0.1 with proxy_headers=False. Not for shared hosts,
arbitrary proxies or forwarded IPs. An optional HTTPS pilot origin requires
prior local setup and a same-host TLS proxy preserving Host and Origin.
"""
import hashlib
import hmac
import math
import os
import re
import secrets
from time import time

from fastapi import Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.routing import compile_path

PACKAGE_ZIP = compile_path('/packages/{package:uuid}/zip')[0]
COOKIE = 'jjry_site'
PILOT_COOKIE = 'jjry_pilot'
INVITE_TTL = 86400
TTL = 7 * 86400
LIMIT, BAN = 6, 300
PUBLIC = {'/', '/site.js', '/site.css', '/chat.js', '/chat.css', '/studio.js',
          '/studio.css', '/media.js', '/media.css', '/lookbook.png', '/auth/status'}


class Password(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=1, max_length=128, repr=False)


class Credentials(Password):
    username: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$')


class Registration(Credentials):
    invite: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$', repr=False)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    old_password: str = Field(min_length=1, max_length=128, repr=False)
    new_password: str = Field(min_length=15, max_length=128, repr=False)


class Invite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    credits: int = Field(ge=0, le=1000000)


class AccountStatus(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    disabled: bool


def pilot_origin():
    """One exact HTTPS DNS origin, default port, no credentials/path/wildcard."""
    origin = os.environ.get('JJRY_PILOT_ORIGIN')
    if not origin:
        return None
    label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    if len(origin) > 261 or not re.fullmatch(rf'https://(?:{label}\.)+[a-z]{{2,63}}', origin):
        raise ValueError('JJRY_PILOT_ORIGIN 必须为精确 HTTPS 小写域名，不能含路径或端口')
    return origin


def setup(db, pilot=False):
    other = 'site_owner' if pilot else 'pilot_user'
    if db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (other,)).fetchone():
        raise RuntimeError('单人站与邀请站不能共用数据库')
    if pilot:
        if pilot_origin() and not (
                db.execute("SELECT 1 FROM sqlite_master WHERE name='pilot_user'").fetchone()
                and db.execute('''SELECT 1 FROM pilot_user u JOIN space s ON s.id=u.space
                                  WHERE u.admin=1 AND s.revoked=0''').fetchone()):
            raise RuntimeError('请先取消 JJRY_PILOT_ORIGIN 并在本机设置首位管理员')
        db.execute('''CREATE TABLE IF NOT EXISTS pilot_user(
            space TEXT PRIMARY KEY NOT NULL REFERENCES space(id),
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            admin INTEGER NOT NULL DEFAULT 0 CHECK(admin IN (0,1)),
            salt BLOB NOT NULL, verifier BLOB NOT NULL,
            failures INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0)''')
        db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS pilot_one_admin
                      ON pilot_user(admin) WHERE admin=1''')
        db.execute('''CREATE TABLE IF NOT EXISTS pilot_invite(
            digest TEXT PRIMARY KEY NOT NULL, expires_at INTEGER NOT NULL,
            credits INTEGER NOT NULL CHECK(credits BETWEEN 0 AND 1000000))''')
        return
    db.execute('''CREATE TABLE IF NOT EXISTS site_owner(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), space TEXT NOT NULL UNIQUE,
        salt BLOB NOT NULL, verifier BLOB NOT NULL,
        failures INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0)''')


def _derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1,
                          maxmem=192 * 1024**2, dklen=32)


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _session(db, token):
    if re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        # identity() is also used outside HTTP. Choose by DB, not process state
        # or a client-supplied scheme. setup() makes these tables exclusive.
        pilot = db.execute("SELECT 1 FROM sqlite_master WHERE name='pilot_user'").fetchone()
        table = 'pilot_user' if pilot else 'site_owner'
        return db.execute(f'''SELECT s.* FROM space s JOIN {table} a ON a.space=s.id
                             WHERE s.owner=? AND s.revoked=0 AND s.expires>?''',
                          (_digest(token), time())).fetchone()


def identity(db, auth, owner=False):
    # The Site scheme is internal only; the HTTP boundary rejects it on the wire.
    if auth.startswith('Site '):
        space = _session(db, auth[5:])
        if space:
            return space, 'owner'
    elif auth.startswith('Bearer ') and not owner:
        import site_mcp
        return site_mcp.require_agent(db, auth), 'agent'
    raise HTTPException(401, '请重新登录')


def _throttled(seconds):
    return JSONResponse({'detail': '尝试过于频繁，请稍后再试'}, 429,
                        headers={'Retry-After': str(math.ceil(seconds))})


def _verify(db, account, password, *, pilot=False, changing=False):
    wait = account['retry_at'] - time()
    if wait > 0:
        return _throttled(wait)
    table = 'pilot_user' if pilot else 'site_owner'
    if not hmac.compare_digest(_derive(password, account['salt']), account['verifier']):
        count = account['failures'] + 1 if account['failures'] < LIMIT else 1
        delay = BAN if count == LIMIT else 2 ** (count - 1)
        db.execute(f'UPDATE {table} SET failures=?,retry_at=? WHERE space=?',
                   (count, time() + delay, account['space']))
        if count == LIMIT:
            return _throttled(delay)
        detail = '账号或密码不正确' if pilot and not changing else '密码不正确'
        return JSONResponse({'detail': detail}, 400 if changing else 401,
                            headers={'Retry-After': str(delay)})
    db.execute(f'UPDATE {table} SET failures=0,retry_at=0 WHERE space=?', (account['space'],))


def _new_password(password):
    if len(password) < 15 or not password.strip():
        raise HTTPException(422, '请设置 15–128 个字符的密码，可用中文长句')
    salt = secrets.token_bytes(16)
    return salt, _derive(password, salt)


def _start_session(db, sid, *, pilot=False, secure=False):
    token = secrets.token_urlsafe(32)
    if not db.execute('UPDATE space SET owner=?,expires=? WHERE id=? AND revoked=0',
                      (_digest(token), int(time()) + TTL, sid)).rowcount:
        raise HTTPException(403, '工作区不可用')
    data = dict(configured=True, authenticated=True)
    if pilot:
        data.update(pilot=True, **user(db, sid))
    result = JSONResponse(data)
    result.set_cookie(PILOT_COOKIE if pilot else COOKIE, token, max_age=TTL,
                      secure=secure, httponly=True, samesite='strict')
    return result


def _login(hub, password, create):
    # BEGIN IMMEDIATE serializes first claim, expensive verification and the
    # failure counter across threads. Return failure responses to COMMIT counts.
    with hub.tx() as db:
        account = db.execute('SELECT * FROM site_owner').fetchone()
        if create:
            if account or db.execute('SELECT 1 FROM space LIMIT 1').fetchone():
                raise HTTPException(409, '已设置密码，请登录')
            sid = secrets.token_hex(6)
            db.execute('INSERT INTO site_owner(singleton,space,salt,verifier) VALUES(1,?,?,?)',
                       (sid, *_new_password(password)))
            db.execute('INSERT INTO space(id,left_n) VALUES(?,?)', (sid, 10000))
        else:
            if not account:
                raise HTTPException(409, '请先设置密码')
            failure = _verify(db, account, password)
            if failure:
                return failure
            sid = account['space']
        return _start_session(db, sid)


def _agent_route(method, path, has_auth):
    if method == 'GET':
        # Package reads also support owner cookies; shared=1 is checked by handoff_package.
        if path == '/packages' or PACKAGE_ZIP.fullmatch(path):
            return has_auth
        return path == '/headless/batches' or bool(re.fullmatch(r'/headless/runs/[^/]+', path))
    return method == 'POST' and path == '/headless/runs'


def _reject(code, detail):
    return JSONResponse({'detail': detail}, code, headers={'Cache-Control': 'no-store'})


def user(db, sid):
    row = db.execute('''SELECT u.username,u.admin FROM pilot_user u JOIN space s ON s.id=u.space
                        WHERE u.space=? AND s.revoked=0''', (sid,)).fetchone()
    if not row:
        raise HTTPException(401, '请重新登录')
    return dict(username=row['username'], admin=bool(row['admin']), space=sid)


def require_admin(db, auth):
    space, _ = identity(db, auth, owner=True)
    if not user(db, space['id'])['admin']:
        raise HTTPException(403, '仅限站点管理员操作')
    return space


def _create_user(db, form, *, admin, credits, secure=False):
    import wallet
    if db.execute('SELECT 1 FROM pilot_user WHERE username=?', (form.username,)).fetchone():
        raise HTTPException(409, '账号已存在')
    sid = secrets.token_hex(6)
    db.execute('INSERT INTO space(id,left_n) VALUES(?,0)', (sid,))
    db.execute('INSERT INTO pilot_user(space,username,admin,salt,verifier) VALUES(?,?,?,?,?)',
               (sid, form.username, admin, *_new_password(form.password)))
    wallet.init(db, sid, credits)
    return _start_session(db, sid, pilot=True, secure=secure)


def _install_pilot(app, hub):
    import wallet

    @app.post('/auth/setup')
    def setup_admin(form: Credentials):
        with hub.tx() as db:
            if db.execute('SELECT 1 FROM space LIMIT 1').fetchone():
                raise HTTPException(409, '站点已初始化，请登录')
            return _create_user(db, form, admin=True, credits=10000)

    @app.post('/auth/register')
    def register(form: Registration, request: Request):
        # BEGIN IMMEDIATE covers redemption, user, wallet and session. Any
        # exception rolls back the deletion; a competing valid claim waits.
        with hub.tx() as db:
            key = _digest(form.invite)
            row = db.execute('SELECT credits FROM pilot_invite WHERE digest=? AND expires_at>?',
                             (key, time())).fetchone()
            if not row:
                raise HTTPException(400, '邀请码无效、已使用或已过期')
            db.execute('DELETE FROM pilot_invite WHERE digest=?', (key,))
            return _create_user(db, form, admin=False, credits=row['credits'],
                                secure=request.state.edge)

    @app.post('/auth/login')
    def login(form: Credentials, request: Request):
        with hub.tx() as db:
            account = db.execute('SELECT * FROM pilot_user WHERE username=?',
                                 (form.username,)).fetchone()
            if not account:
                raise HTTPException(401, '账号或密码不正确')
            failure = _verify(db, account, form.password, pilot=True)
            if failure:
                return failure
            return _start_session(db, account['space'], pilot=True, secure=request.state.edge)

    @app.post('/auth/password')
    def password(form: PasswordChange, request: Request, authorization: str = Header('')):
        with hub.tx() as db:
            space, _ = identity(db, authorization, owner=True)
            sid = space['id']
            account = db.execute('SELECT * FROM pilot_user WHERE space=?', (sid,)).fetchone()
            failure = _verify(db, account, form.old_password, pilot=True, changing=True)
            if failure:
                return failure
            db.execute('UPDATE pilot_user SET salt=?,verifier=? WHERE space=?',
                       (*_new_password(form.new_password), sid))
            return _start_session(db, sid, pilot=True, secure=request.state.edge)

    @app.post('/admin/invites')
    def invite(form: Invite, authorization: str = Header('')):
        with hub.tx() as db:
            require_admin(db, authorization)
            now, token = int(time()), secrets.token_urlsafe(32)
            db.execute('DELETE FROM pilot_invite WHERE expires_at<=?', (now,))
            db.execute('INSERT INTO pilot_invite(digest,expires_at,credits) VALUES(?,?,?)',
                       (_digest(token), now + INVITE_TTL, form.credits))
            return dict(invite=token, expires_at=now + INVITE_TTL)

    @app.get('/admin/users')
    def users(authorization: str = Header('')):
        with hub.tx(write=False) as db:
            require_admin(db, authorization)
            rows = db.execute('''SELECT u.username,u.space,u.admin,s.revoked,s.left_n
                                 FROM pilot_user u JOIN space s ON s.id=u.space
                                 ORDER BY u.admin DESC,u.username''')
            return dict(users=[dict(username=row['username'], space=row['space'],
                                    admin=bool(row['admin']), disabled=bool(row['revoked']),
                                    left_n=row['left_n'], wallet=wallet.summary(db, row['space']))
                               for row in rows])

    @app.post('/admin/users/{space}/status')
    def change_status(space: str, form: AccountStatus, authorization: str = Header('')):
        with hub.tx() as db:
            require_admin(db, authorization)
            account = db.execute('SELECT admin FROM pilot_user WHERE space=?', (space,)).fetchone()
            if not account:
                raise HTTPException(404, '账号不存在')
            if account['admin']:
                raise HTTPException(403, '不能停用管理员')
            if form.disabled:
                db.execute('UPDATE space SET revoked=1,owner=NULL,expires=0 WHERE id=?', (space,))
                db.execute('DELETE FROM site_mcp WHERE space=?', (space,))
            else:
                db.execute('UPDATE space SET revoked=0 WHERE id=?', (space,))
            return dict(space=space, disabled=form.disabled)


def install(app, hub):
    pilot = getattr(hub, 'PILOT', False)
    external = hub.PILOT_ORIGIN if pilot else None
    cookie = PILOT_COOKIE if pilot else COOKIE
    public = PUBLIC | {'/wallet.css', '/wallet.js'} if pilot else PUBLIC
    entry = {'/auth/setup', '/auth/login'}
    if pilot:
        entry.add('/auth/register')
        _install_pilot(app, hub)

    def signed_in(token):
        with hub.tx(write=False) as db:
            return bool(_session(db, token))

    @app.middleware('http')
    async def site_boundary(request: Request, call_next):
        headers, method, path = request.headers, request.method, request.scope['path']
        # The ASGI peer is the socket address (or TestClient's non-network label).
        if not request.client or request.client.host not in ('127.0.0.1', '::1', 'testclient'):
            return _reject(403, '仅支持本机访问')
        hosts = headers.getlist('host')
        edge = bool(external and hosts == [external.removeprefix('https://')])
        if not edge and hosts != [f'127.0.0.1:{hub.PORT}']:
            return _reject(403, '请使用指定站点地址')
        request.state.edge = edge
        if external and path.rstrip('/') == '/auth/setup':
            return _reject(403, '首设仅限本机模式')
        if edge:
            # The same-host TLS terminator must pin Host and strip forwarding
            # headers. Never infer scheme or client address from those headers.
            if path == '/admin' or path.startswith('/admin/'):
                return _reject(403, '成员管理仅限本机访问')
            if path.startswith('/site/mcp') or 'authorization' in headers:
                return _reject(403, 'MCP 仅限本机访问')
            request.scope['scheme'] = 'https'
        if pilot and any(k in ('forwarded', 'x-real-ip') or k.startswith('x-forwarded-')
                         for k in headers):
            return _reject(403, '不支持转发头')
        auth = headers.getlist('authorization')
        agent = _agent_route(method, path, bool(auth))
        origins = headers.getlist('origin')
        if origins or (not agent and method not in ('GET', 'HEAD')):
            expected = external if edge else f'http://127.0.0.1:{hub.PORT}'
            if origins != [expected]:
                return _reject(403, '请从本站操作')
        if agent:
            if ('cookie' in headers or len(auth) != 1 or not auth[0].startswith('Bearer ')
                    or not 7 < len(auth[0]) <= 200):
                return _reject(401, '请使用独立的 MCP 凭证')
        elif auth:
            return _reject(401, '请使用站点登录')
        elif not ((method == 'GET' and path in public) or
                  (method == 'POST' and path in entry)):
            token = request.cookies.get(cookie, '')
            if not token or not await run_in_threadpool(signed_in, token):
                return _reject(401, '请重新登录')
            request.scope['headers'].append((b'authorization', b'Site ' + token.encode()))
        response = await call_next(request)
        if agent and response.status_code == 401:
            try:
                hub.note_failure(request.client.host)
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, exc.status_code, headers=exc.headers)
        if path == '/':
            # Unlike no-referrer, preserve Origin on same-origin browser writes.
            response.headers['Referrer-Policy'] = 'same-origin'
        return response

    @app.get('/auth/status')
    def status(request: Request):
        with hub.tx(write=False) as db:
            space = _session(db, request.cookies.get(cookie, ''))
            if pilot:
                configured = bool(db.execute('SELECT 1 FROM pilot_user WHERE admin=1').fetchone())
                profile = user(db, space['id']) if space else dict(username=None, admin=False)
                return dict(pilot=True, configured=configured, authenticated=bool(space), **profile)
            return dict(configured=bool(db.execute('SELECT 1 FROM site_owner').fetchone()),
                        authenticated=bool(space))

    if not pilot:
        @app.post('/auth/setup')
        def register(form: Password):
            return _login(hub, form.password, True)

        @app.post('/auth/login')
        def login(form: Password):
            return _login(hub, form.password, False)

    @app.post('/auth/logout')
    def logout(request: Request, response: Response):
        with hub.tx() as db:
            db.execute('UPDATE space SET owner=NULL, expires=0 WHERE owner=?',
                       (_digest(request.cookies[cookie]),))
        response.delete_cookie(cookie, secure=request.state.edge, httponly=True, samesite='strict')
        if pilot:
            return dict(pilot=True, configured=True, authenticated=False, username=None, admin=False)
        return dict(configured=True, authenticated=False)
