"""Standalone setup regression. Copy only Python sources; never start a server."""
import os
import runpy
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SOURCES = ('hub', 'media', 'headless', 'handoff_package', 'site_auth', 'site_mcp',
           'kt_settings', 'wallet', 'thread_store')


def sandbox(root):
    def guard(event, args):
        if event.startswith(('socket.', 'subprocess.', 'os.spawn', 'os.exec', 'os.startfile')) or event == 'os.system':
            raise AssertionError(event)
        if event in ('sqlite3.connect', 'os.mkdir') or (
                event == 'open' and args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC)):
            if not Path(os.path.abspath(args[0])).is_relative_to(root):
                raise AssertionError(f'Non-fixture {event}')

    sys.addaudithook(guard)
    sys.dont_write_bytecode = True
    source = Path(__file__).absolute().parent
    for name in SOURCES:
        if name in sys.modules:
            raise RuntimeError(f'{name} already imported')
        shutil.copyfile(source / f'{name}.py', root / f'{name}.py')
    sys.path[:] = [str(root)] + [p for p in sys.path if p and Path(p).absolute() != source]
    os.environ = {}
    sys.modules['planner'] = SimpleNamespace(MAX_OUTPUTS=3)
    sys.modules['uvicorn'] = SimpleNamespace(Server=object, Config=lambda *a, **kw: None)


def startup(root, mode):
    # Exercise __main__ through bind and setup, stopping before server construction.
    class Ready(Exception):
        pass

    with patch('socket.socket') as socket, patch('sys.argv', ['hub.py', mode]), \
            patch('uvicorn.Config', side_effect=Ready), patch('builtins.print'), \
            patch.object(sqlite3, 'connect', wraps=sqlite3.connect) as connect, \
            patch.object(Path, 'mkdir', autospec=True, side_effect=Path.mkdir) as mkdir:
        def bind(address):
            assert address == ('127.0.0.1', 8783 if mode == 'pilot' else 8782)
            mkdir.assert_not_called()
            connect.assert_not_called()

        listener = socket.return_value.__enter__.return_value
        listener.bind.side_effect = bind
        try:
            runpy.run_path(str(root / 'hub.py'), run_name='__main__')
        except Ready:
            listener.bind.assert_called_once()
            connect.assert_called()
        else:
            raise AssertionError('CLI did not reach server configuration')


def state(db_path):
    with closing(sqlite3.connect(db_path)) as db:
        return (db.execute('SELECT left_n,used FROM space JOIN wallet_account ON id=space').fetchone(),
                db.execute('SELECT result,open_points FROM wallet_event ORDER BY id').fetchall(),
                db.execute('SELECT state FROM visual_call').fetchall())


def refused(hub, **kwargs):
    with patch.object(Path, 'mkdir', autospec=True, side_effect=Path.mkdir) as mkdir, \
            patch.object(sqlite3, 'connect', wraps=sqlite3.connect) as connect:
        try:
            hub.setup(**kwargs)
        except RuntimeError:
            mkdir.assert_not_called()
            connect.assert_not_called()
            return
    raise AssertionError(f'Unexpected setup: mkdir={mkdir.call_count}, connect={connect.call_count}')


def check(root):
    import wallet
    startup(root, 'pilot')
    default = root / 'data' / 'pilot' / 'review.sqlite3'
    with closing(sqlite3.connect(default)) as db, db:
        db.execute("INSERT INTO space(id,left_n) VALUES ('sentinel',0)")
        wallet.init(db, 'sentinel', 7)
        wallet.reserve(db, 'sentinel', 'gbc', 'hold')
        db.execute("INSERT INTO visual_call VALUES ('sentinel','sha','profile','running',NULL,0)")
    pending = ((7, 0), [('success', None), ('held', 1)], [('running',)])
    recovered = ((7, 0), [('success', None), ('held', None), ('unknown', None)], [('unknown',)])
    assert state(default) == pending
    for mode in ('pilot', 'site'):
        import hub
        assert hub.ROOT == root
        isolated = root / f'{mode}.sqlite3', root / f'{mode}-files'
        hub.DB, hub.DATA = isolated  # Original mistake: selection overwrites both.
        (hub.use_pilot if mode == 'pilot' else hub.use_site)()
        db, data = hub.DB, hub.DATA
        assert db.parent == data.parent == root / 'data' / mode
        refused(hub)
        assert state(default) == pending
        refused(hub, site_startup=True)
        hub.DB = isolated[0]
        refused(hub)
        hub.DB, hub.DATA = db, isolated[1]
        refused(hub)
        hub.DB, hub.DATA = isolated
        hub.setup()
        assert hub.DB.is_file() and hub.DATA.is_dir() and state(default) == pending
        del sys.modules['hub']  # Site selection is process-global.
    startup(root, 'site')
    assert (root / 'data' / 'site' / 'review.sqlite3').is_file()
    for _ in range(2):
        startup(root, 'pilot')
        assert state(default) == recovered
    print('PASS: Pilot/Site pre-I/O guard, isolated setup, mock CLI and repeat recovery')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        sandbox(root)
        check(root)
