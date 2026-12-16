"""Run from root: python -m tests.browser. Chrome talks to a real temporary workspace."""
from pathlib import Path
import socket
import subprocess
import threading
import time
from tempfile import TemporaryDirectory
import json
import zipfile

import uvicorn
from app.server import create_app
from app.store import ROOT


def main():
    with TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        url = 'http://127.0.0.1:' + str(sock.getsockname()[1])
        app = create_app(Path(tmp), testing=True)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False,log_level='warning'))
        thread = threading.Thread(target=server.run, kwargs=dict(sockets=[sock]), daemon=True)
        thread.start()
        try:
            while not server.started:
                if not thread.is_alive():
                    raise RuntimeError('Server did not start')
                time.sleep(.05)
            (ROOT/'.work').mkdir(exist_ok=True)
            subprocess.run(['node','test.mjs',url],cwd=ROOT/'web',check=True,timeout=75)
            with zipfile.ZipFile(ROOT/'.work/browser-download.zip') as z:
                m = json.loads(z.read('manifest.json'))
                assert (m['lane'], m['ready'], m['total']) == ('A',2,3)
                assert z.read('items/0001.txt').decode() == '纸船, 石桥, 夜景'
                assert z.read('items/0003.txt').decode() == '花束, 逆光'
                print('ZIP matches reviewed text and missing #2')
        finally:
            server.should_exit=True
            thread.join(5)


if __name__ == '__main__':
    main()
