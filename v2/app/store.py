"""One private workspace per data directory. A frozen package is one SQLite commit."""
import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from . import flow, vision

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / '.runtime' / 'workspace'
PROFILE = 'kohaku-lfm3-owlv2-mini-v1'


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def digest(body):
    return hashlib.sha256(body).hexdigest()


@contextmanager
def transaction(path, write=False):
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db


def setup(root: Path, testing: bool):
    root = Path(root).resolve()
    if testing:
        temp = Path(tempfile.gettempdir()).resolve()
        if root == temp or not root.is_relative_to(temp) or root.is_relative_to(HOME.resolve()):
            raise ValueError('测试只能使用独立临时子目录')
    elif root != HOME.resolve():
        raise ValueError('本机实例只能使用项目自己的工作区')
    root.mkdir(parents=True, exist_ok=True)
    path = root / 'jjry-v2.sqlite3'
    if path.is_symlink():
        raise ValueError('不能使用链接数据库')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS images(id TEXT PRIMARY KEY, preview BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, rev INTEGER NOT NULL,
            count INTEGER NOT NULL, body TEXT NOT NULL, raw TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS deliveries(
            id TEXT PRIMARY KEY,task_id TEXT NOT NULL,rev INTEGER NOT NULL,lane TEXT NOT NULL,
            media INTEGER NOT NULL,summary TEXT NOT NULL,snapshot TEXT NOT NULL,
            content BLOB NOT NULL,grant_hash TEXT UNIQUE,UNIQUE(task_id,rev,lane,media));
        CREATE TABLE IF NOT EXISTS planning_calls(id INTEGER PRIMARY KEY, task_id TEXT, rev INTEGER);
        CREATE TABLE IF NOT EXISTS activity(
            id INTEGER PRIMARY KEY, task_id TEXT, rev INTEGER, action TEXT, details TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        ''')
        vision.setup(db)
    return path


def create_task(db, name, records):
    items, raw = [], {}
    for rec in records:
        iid = uuid4().hex
        db.execute('INSERT INTO images VALUES (?, ?)', (iid, rec.pop('preview')))
        raw[iid] = rec.pop('raw')
        items.append(dict(rec, id=iid, starred=False, error='',
                          state='imported' if rec['annotations'] else 'missing'))
    task = dict(id=uuid4().hex, name=name, rev=1, items=items, messages=[], planner='manual')
    calculate(task, flow.Config())
    db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?)',
               (task['id'], name, 1, len(items), dump(task), dump(raw)))
    return task


def calculate(task, cfg):
    task.pop('proposal',None)
    task['results'] = flow.run(task['items'], cfg)
    task['config'] = cfg.model_dump()


def get_task(db, tid, rev=None):
    row = db.execute('SELECT body,rev FROM tasks WHERE id=?', (tid,)).fetchone()
    if not row:
        raise HTTPException(404, '未找到任务')
    if rev is not None and row['rev'] != rev:
        raise HTTPException(409, '任务已被修改，请重新打开最新版本。未覆盖新内容。')
    return json.loads(row['body'])


def record(db, task, action, details):
    db.execute('INSERT INTO activity(task_id,rev,action,details) VALUES(?,?,?,?)',
               (task['id'],task['rev'],action,details))


def save(db, task, raw=None):
    rev = task['rev']
    # Keep one compact comparison baseline across reloads, never a recursive chain.
    before = get_task(db, task['id'], rev)
    if before['config'] != task['config'] or before['results'] != task['results']:
        task['previous'] = {k:before[k] for k in ('rev','config','results')}
    task['rev'] += 1
    changed = db.execute('UPDATE tasks SET rev=?, body=?, raw=coalesce(?,raw) WHERE id=? AND rev=?',
                         (rev + 1, dump(task), dump(raw) if raw is not None else None, task['id'], rev))
    if not changed.rowcount:
        raise HTTPException(409, '任务已更新，请重新打开记录。')
    return task


def get_raw(db, tid):
    return json.loads(db.execute('SELECT raw FROM tasks WHERE id=?', (tid,)).fetchone()[0])


def preview(db, iid):
    row = db.execute('SELECT preview FROM images WHERE id=?', (iid,)).fetchone()
    if not row:
        raise HTTPException(404, '预览不存在')
    return row[0]


def describe(row):
    return dict(json.loads(row['summary']), shared=bool(row['grant_hash']))


def package(db, did):
    row = db.execute('SELECT * FROM deliveries WHERE id=?', (did,)).fetchone()
    if not row:
        raise HTTPException(404, '没有此交付版本')
    if digest(row['content']) != json.loads(row['summary'])['sha256']:
        raise HTTPException(409, '冻结文件已损坏，不能领取')
    return row
