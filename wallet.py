"""Pilot trial points. All changes join the caller's BEGIN IMMEDIATE transaction.

space.left_n is the balance including holds. A hold admits one call (possibly
many images); only delivery spends points. Never keep a transaction over I/O.
"""
from time import time
from uuid import UUID

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

GBC_COST = 1
GBC_IMAGES_PER_HOUR = 120
DEEPSEEK_COST = 1
MAX_CHANGE = 1_000_000
MAX_CONCURRENCY = 4


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS wallet_account(
        space TEXT PRIMARY KEY, concurrency INTEGER NOT NULL DEFAULT 1 CHECK(concurrency BETWEEN 1 AND 4),
        used INTEGER NOT NULL DEFAULT 0 CHECK(used>=0))''')
    # Only open_points is mutable. Keep the original admission and a separate
    # terminal event so an interrupted call never vanishes from the audit trail.
    db.execute('''CREATE TABLE IF NOT EXISTS wallet_event(
        id INTEGER PRIMARY KEY, space TEXT NOT NULL, action TEXT NOT NULL, request_key TEXT,
        at INTEGER NOT NULL, qty INTEGER NOT NULL, result TEXT NOT NULL, delta INTEGER NOT NULL,
        balance INTEGER NOT NULL CHECK(balance>=0), open_points INTEGER CHECK(open_points>=0))''')
    db.execute('CREATE INDEX IF NOT EXISTS wallet_history ON wallet_event(space,id)')
    db.execute('''CREATE INDEX IF NOT EXISTS wallet_active ON wallet_event(space)
                  WHERE open_points IS NOT NULL''')
    db.execute('''CREATE INDEX IF NOT EXISTS wallet_attempts ON wallet_event(space,action,at)
                  WHERE result='held' ''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS wallet_once ON wallet_event(
                  space,action,request_key,(result='held'))''')


def _event(db, sid, action, key, qty, result, delta=0, hold=None):
    if delta:
        db.execute('UPDATE space SET left_n=left_n+? WHERE id=?', (delta, sid))
    db.execute('''INSERT INTO wallet_event(space,action,request_key,at,qty,result,delta,balance,open_points)
                  SELECT id,?,?,?,?,?,?,left_n,? FROM space WHERE id=?''',
               (action, key, int(time()), qty, result, delta, hold, sid))


def init(db, sid, credits):
    """Only for a newly created, zero-balance pilot space. Never top up on login."""
    if type(credits) is not int or not 0 <= credits <= MAX_CHANGE:
        raise HTTPException(422, '初始点数不正确')
    if not db.execute('''INSERT OR IGNORE INTO wallet_account(space)
                         SELECT id FROM space WHERE id=? AND left_n=0''', (sid,)).rowcount:
        raise HTTPException(409, '账户不存在或已初始化')
    _event(db, sid, 'initial', None, credits, 'success', credits)


def summary(db, sid):
    account = db.execute('''SELECT s.left_n,w.used,w.concurrency FROM wallet_account w
                            JOIN space s ON s.id=w.space WHERE w.space=?''', (sid,)).fetchone()
    if not account:
        raise HTTPException(404, '未找到账户')
    balance, used, concurrency = account
    active, held = db.execute('''SELECT count(*),coalesce(sum(open_points),0) FROM wallet_event
                                WHERE space=? AND open_points IS NOT NULL''', (sid,)).fetchone()
    return dict(balance=balance, available=balance-held, held=held, used=used,
                active=active, concurrency=concurrency, prices=dict(gbc=GBC_COST, deepseek=DEEPSEEK_COST))


def history(db, sid, limit=50):
    """Show one row per call. Closed holds remain available for rate limits and audit."""
    return [dict(row) for row in db.execute('''SELECT at,action,qty,result,delta,balance FROM wallet_event
                                              WHERE space=? AND (result!='held' OR open_points IS NOT NULL)
                                              ORDER BY id DESC LIMIT ?''', (sid, limit))]


def _latest(db, sid, action, key):
    if not isinstance(key, str) or not 1 <= len(key) <= 128 or not key.strip():
        raise HTTPException(422, '请提供有效的请求号')
    return db.execute('''SELECT result,qty,delta,open_points FROM wallet_event
                         WHERE space=? AND action=? AND request_key=? ORDER BY id DESC LIMIT 1''',
                      (sid, action, key)).fetchone()


def reserve(db, sid, action, key, qty=1):
    """Admit once, including across restarts. qty is unique pending images or one call."""
    if action not in ('gbc', 'deepseek', 'deepseek_test') or type(qty) is not int or not 1 <= qty <= (20 if action == 'gbc' else 1):
        raise HTTPException(422, '资源或请求数量不正确')
    if _latest(db, sid, action, key):
        raise HTTPException(409, '该请求号已提交，未再次调用')
    account = summary(db, sid)
    if not db.execute('SELECT 1 FROM space WHERE id=? AND revoked=0', (sid,)).fetchone():
        raise HTTPException(403, '账户不可用')
    if account['active'] >= account['concurrency']:
        raise HTTPException(429, '已达到个人并发上限，请稍后再试', headers={'Retry-After': '2'})
    points = 0 if action == 'deepseek_test' else qty * account['prices'][action]
    if points > account['available']:
        raise HTTPException(409, '可用点数不足，未发起调用')
    if action == 'gbc':
        # Newest first: the crossing batch must expire before this entire request fits.
        now, total = int(time()), qty
        for at, count in db.execute('''SELECT at,qty FROM wallet_event WHERE space=? AND action='gbc'
                                       AND result='held' AND at>? ORDER BY at DESC''', (sid, now-3600)):
            total += count
            if total > GBC_IMAGES_PER_HOUR:
                wait = at + 3600 - now
                raise HTTPException(429, f'GBC 每小时最多尝试 {GBC_IMAGES_PER_HOUR} 张新图（含失败和未知）。'
                                    f'本批未发送，请在 {wait} 秒后再试。', headers={'Retry-After': str(wait)})
    _event(db, sid, action, key, qty, 'held', hold=points)


def finish(db, sid, action, key, used, result):
    """Settle exactly once. used counts delivered units; admin tests are free."""
    if action not in ('gbc', 'deepseek', 'deepseek_test') or type(used) is not int:
        raise HTTPException(422, '结算参数不正确')
    previous = _latest(db, sid, action, key)
    if not previous:
        raise HTTPException(409, '未找到预占记录')
    state, qty, delta, hold = previous
    if not ((result in ('failed', 'unknown') and used == 0) or
            (result == 'no_plan' and action == 'deepseek' and used == 0) or
            (result == 'success' and used == (0 if action == 'deepseek_test' else qty)) or
            (result == 'partial' and 0 < used < qty)):
        raise HTTPException(422, '结算数量与结果不符')
    if state != 'held':
        if state == result and delta == -used:
            return
        raise HTTPException(409, '该请求已结算，不能更改结果')
    spent = used * (hold // qty)
    db.execute('''UPDATE wallet_event SET open_points=NULL
                  WHERE space=? AND action=? AND request_key=? AND open_points IS NOT NULL''',
               (sid, action, key))
    db.execute('UPDATE wallet_account SET used=used+? WHERE space=?', (spent, sid))
    _event(db, sid, action, key, qty, result, -spent)


def recover(db):
    """Only at single-process startup, before accepting requests. Do not retry."""
    pending = db.execute('''SELECT space,action,request_key FROM wallet_event
                            WHERE open_points IS NOT NULL''').fetchall()
    for sid, action, key in pending:
        finish(db, sid, action, key, 0, 'unknown')


def adjust(db, sid, delta, key):
    if type(delta) is not int or not 1 <= abs(delta) <= MAX_CHANGE:
        raise HTTPException(422, '请填写非零整数，单次最多调整 1000000 点')
    prior = _latest(db, sid, 'adjust', key)
    if prior:
        if prior[2] != delta:
            raise HTTPException(409, '该请求号已用于另一笔调整')
        return
    if summary(db, sid)['available'] + delta < 0:
        raise HTTPException(409, '可用点数不足，不可调减已占用点数')
    _event(db, sid, 'adjust', key, abs(delta), 'success', delta)


def set_limit(db, sid, limit):
    if type(limit) is not int or not 1 <= limit <= MAX_CONCURRENCY:
        raise HTTPException(422, '并发上限须为 1–4')
    if summary(db, sid)['concurrency'] != limit:
        # Already admitted work may finish; new calls wait for a free slot.
        db.execute('UPDATE wallet_account SET concurrency=? WHERE space=?', (limit, sid))
        _event(db, sid, 'concurrency', None, limit, 'success')


class Adjustment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    delta: int = Field(strict=True, ge=-MAX_CHANGE, le=MAX_CHANGE)
    key: UUID


class Concurrency(BaseModel):
    model_config = ConfigDict(extra='forbid')
    limit: int = Field(strict=True, ge=1, le=MAX_CONCURRENCY)


def install(app, hub):
    import site_auth

    @app.get('/wallet')
    def mine(authorization: str = Header('')):
        with hub.tx(write=False) as db:
            space, _ = hub.identity(db, authorization, True)
            sid = space['id']
            return dict(**summary(db, sid), history=history(db, sid))

    @app.post('/admin/users/{space}/adjust')
    def change(space: str, form: Adjustment, authorization: str = Header('')):
        with hub.tx() as db:
            site_auth.require_admin(db, authorization)
            adjust(db, space, form.delta, str(form.key))
            return summary(db, space)

    @app.post('/admin/users/{space}/concurrency')
    def configure(space: str, form: Concurrency, authorization: str = Header('')):
        with hub.tx() as db:
            site_auth.require_admin(db, authorization)
            set_limit(db, space, form.limit)
            return summary(db, space)
