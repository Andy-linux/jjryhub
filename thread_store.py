"""Bounded, owner-only Pilot dialogue receipts. All writes join hub's delivery tx."""
import json
import time

from fastapi import Header, HTTPException


MAX_THREADS = 50  # per asset
MAX_TURNS = 30
HISTORY = 6
SUMMARY = 'conversation,asset,lines,title,updated,key,pipeline'


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS chat_thread(
        space TEXT NOT NULL, conversation TEXT NOT NULL, asset TEXT NOT NULL, sha TEXT NOT NULL,
        lines TEXT NOT NULL, title TEXT NOT NULL, updated INTEGER NOT NULL, key TEXT NOT NULL,
        pipeline TEXT, turns TEXT NOT NULL, PRIMARY KEY(space,conversation))''')
    db.execute('CREATE INDEX IF NOT EXISTS chat_asset ON chat_thread(space,asset)')


def _summary(row):
    return {**dict(row), 'lines': json.loads(row['lines'])}


def install(app, hub):
    @app.get('/threads')
    def threads(asset: str, authorization: str = Header('')):
        with hub.tx(write=False) as db:
            s, _ = hub.identity(db, authorization, True)
            batch = hub.get(db, 'asset', asset, s)
            rows = db.execute(f'''SELECT {SUMMARY} FROM chat_thread
                WHERE space=? AND asset=? AND sha=? ORDER BY rowid DESC LIMIT ?''',
                (s['id'], asset, batch['sha'], MAX_THREADS))
            return dict(threads=[_summary(row) for row in rows])

    @app.get('/threads/{conversation}')
    def detail(conversation: str, authorization: str = Header('')):
        with hub.tx(write=False) as db:
            s, _ = hub.identity(db, authorization, True)
            row = db.execute(f'''SELECT {SUMMARY},turns FROM chat_thread t
                WHERE space=? AND conversation=? AND EXISTS (
                    SELECT 1 FROM asset a WHERE a.space=t.space AND a.id=t.asset AND a.sha=t.sha)''',
                (s['id'], conversation)).fetchone()
            if not row:
                raise HTTPException(404, '未找到该对话')
            # Receipt provenance is private bookkeeping, never a restored choice.
            turns = json.loads(row['turns'])
            for turn in turns:
                turn.pop('kt_route', None)
                turn.pop('route_bound', None)
            return dict(_summary(row), turns=turns)


def _pair(turn):
    # Preserve numbering so a short follow-up such as “第二个” is unambiguous.
    choices = turn['choices']
    suffix = '\n选项：' + '；'.join(f'{i}. {v}' for i, v in enumerate(choices, 1)) if choices else ''
    return dict(user=turn['user'], assistant=turn['assistant'][:600-len(suffix)] + suffix)


def _require_bound_route(turns):
    if any(t.get('route_bound') for t in turns):
        raise HTTPException(412, '此对话需要确认规划目标，未发送、未扣点。请刷新目标并重新确认。')


def check_legacy_id(db, sid, conversation):
    # Dropping *all* thread fields must not downgrade an explicitly bound dialogue.
    row = db.execute('SELECT turns FROM chat_thread WHERE space=? AND conversation=?',
                     (sid, conversation)).fetchone()
    if row:
        _require_bound_route(json.loads(row[0]))


class Delivery:
    """Snapshot taken inside the KT slot. Never hold a transaction over provider I/O."""
    def __init__(self, db, sid, form, lines, route):
        self.sid, self.form, self.lines = sid, form, json.dumps(lines)
        self.route = route
        batch = db.execute('SELECT sha FROM asset WHERE space=? AND id=?', (sid, form.asset)).fetchone()
        if not batch:
            raise HTTPException(404, '未找到素材')
        self.sha = batch['sha']
        row = db.execute('SELECT * FROM chat_thread WHERE space=? AND conversation=?',
                         (sid, form.conversation)).fetchone()
        if row and (row['asset'], row['sha'], row['lines']) != (form.asset, self.sha, self.lines):
            raise HTTPException(409, '对话与当前素材或选区不符，请重新选择或新开对话。')
        self.parent = row['key'] if row else None
        self.pipeline = row['pipeline'] if row else None
        self.base = form.flow or form.anchor.base
        if self.parent != form.parent_key:
            raise HTTPException(409, '对话已更新或过期，请重新读取后再发送。')
        if row and self.base != self.pipeline:
            raise HTTPException(409, '当前方案未加载或版本不符，请重新读取最新版本或从该图新开对话。')
        self.title = row['title'] if row else ' '.join(form.text.split())[:40]
        self.turns = json.loads(row['turns']) if row else []
        if form.fork_from:
            if row or not self.base or not form.history_consent:
                raise HTTPException(409, '从旧版继续需要新对话、原图和明确的近文授权。')
            origin = db.execute('''SELECT turns FROM chat_thread WHERE space=? AND asset=? AND sha=?
                                   AND lines=? AND conversation=?''',
                                (sid, form.asset, self.sha, self.lines, form.fork_from.conversation)).fetchone()
            turns = json.loads(origin[0]) if origin else []
            if not form.kt_route:
                _require_bound_route(turns)
            for end, turn in enumerate(turns, 1):
                if turn['key'] == form.fork_from.key and turn['pipeline'] == self.base:
                    self.turns = turns[max(0, end-HISTORY):end]
                    break
            else:
                raise HTTPException(409, '找不到匹配的旧版记录，请重新读取或仅从此图新聊。')

        if not form.kt_route:
            _require_bound_route(self.turns)
            # Legacy clients may only share known, same-target server receipts.
            if form.history_consent and any(t.get('kt_route') != route for t in self.turns[-HISTORY:]):
                raise HTTPException(412, '以往问答的规划目标未知或已变更，未发送、未扣点。请刷新目标并重新确认。')

    def history(self):
        if not self.form.history_consent:
            return []
        return [_pair(t) for t in self.turns[-HISTORY:]]

    def save(self, db, message, pipeline=None):
        form = self.form
        latest = db.execute('SELECT key FROM chat_thread WHERE space=? AND conversation=?',
                            (self.sid, form.conversation)).fetchone()
        batch = db.execute('SELECT sha FROM asset WHERE space=? AND id=?', (self.sid, form.asset)).fetchone()
        if not batch or batch[0] != self.sha or (latest[0] if latest else None) != self.parent:
            raise HTTPException(409, '对话或素材已更新，未保存本轮，未扣点。')
        turn = dict(key=form.key, user=form.text, assistant=message['message'], kind=message['kind'],
                    choices=message['choices'], pipeline=pipeline, focus_output=message.get('focus_output'),
                    base=self.base, node=form.anchor.node, kt_route=self.route, route_bound=bool(form.kt_route))
        # Replace assigns a fresh rowid, giving a total order even within one second.
        db.execute('''INSERT OR REPLACE INTO chat_thread
            (space,conversation,asset,sha,lines,title,updated,key,pipeline,turns)
            VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (self.sid, form.conversation, form.asset, self.sha, self.lines, self.title,
             int(time.time()), form.key, pipeline or self.base or self.pipeline,
             json.dumps((self.turns + [turn])[-MAX_TURNS:], ensure_ascii=False)))
        db.execute('''DELETE FROM chat_thread WHERE rowid IN (
            SELECT rowid FROM chat_thread WHERE space=? AND asset=? ORDER BY rowid DESC LIMIT -1 OFFSET ?)''',
            (self.sid, form.asset, MAX_THREADS))
