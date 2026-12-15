"""Offline site smoke test: in-process requests, disposable database, no model calls."""
import gc
from io import BytesIO
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from PIL import Image

import hub


def check():
    with TemporaryDirectory() as tmp:
        hub.use_site()
        hub.DB = Path(tmp) / 'review.sqlite3'
        hub.DATA = Path(tmp) / 'data'
        hub.setup()
        origin = f'http://127.0.0.1:{hub.PORT}'
        with TestClient(hub.app, base_url=origin, headers={'origin': origin}) as c:
            for path in ('/', '/site.js', '/site.css', '/studio.js', '/studio.css',
                         '/media.js', '/media.css', '/chat.js', '/chat.css'):
                c.get(path).raise_for_status()
            with Image.open(BytesIO(c.get('/lookbook.png').content)) as im:
                assert im.size == (1254, 1254)
                im.verify()
            assert c.post('/flow/sample', json={}).status_code == 401
            pw = {'password': secrets.token_urlsafe(24)}
            c.post('/auth/setup', json=pw).raise_for_status()
            assert len(c.get('/examples').json()['rows']) == 9
            c.post('/examples/copy').raise_for_status()
            run = c.post('/flow/sample', json={}).raise_for_status().json()
            assert c.post('/flow/sample', json={}).json()['dedup']
            pid = run['pipeline']
            result = c.get(f'/pipeline/{pid}').json()
            assert result['asset']['images'] == 3 and len(result['sinks']) == 2
            assert [bool(r['annotations']) for r in result['results']['out1']] == [True, False, True]
            download = f'/download/{pid}/out1'
            assert c.get(download).status_code == 403
            c.post(f'/pipeline/{pid}/approve').raise_for_status()
            assert len(c.get(download).raise_for_status().text.splitlines()) == 3
            c.post('/auth/logout').raise_for_status()
            assert c.get(download).status_code == 401
            c.post('/auth/login', json=pw).raise_for_status()
            c.get(download).raise_for_status()
        gc.collect()  # Release SQLite handles before temporary directory cleanup on Windows.
    print('OK: site, gallery, sample batch, approval, export and session isolation')


if __name__ == '__main__':
    check()
