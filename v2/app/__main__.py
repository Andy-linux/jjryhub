import argparse
import os
import socket
import threading
import webbrowser
from contextlib import nullcontext

import uvicorn

from .local import engines
from .server import create_app
from .store import HOME, ROOT


def main():
    parser = argparse.ArgumentParser(description='JJRY Hub · 本机工作台')
    parser.add_argument('--vision', action='store_true', help='同时启动独立本机视觉实例')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if not (ROOT/'web/dist/index.html').exists():
        raise SystemExit('前端尚未构建。请在 web 下执行 npm ci 和 npm run build。')
    with socket.socket() as listener:
        try:
            listener.bind(('127.0.0.1', 8798))
        except OSError:
            raise SystemExit('8798 已占用，请返回已有窗口，不会启动第二份实例。') from None
        with (engines() if args.vision else nullcontext()) as key:
            if args.vision and not os.environ.get('JJRY_BASE_URL') and not os.environ.get('JJRY_MODEL'):
                os.environ.update(JJRY_BASE_URL='http://127.0.0.1:8792/v1',JJRY_MODEL='LiquidAI/LFM3-VL-2B',JJRY_API_KEY='')
            app = create_app(HOME, gbc_key=key)
            url = 'http://127.0.0.1:8798/open/' + app.state.ticket
            print('JJRY Hub 本次入口（请勿转发）:', url, '\n保持窗口打开；按 Ctrl+C 关闭。', flush=True)
            if not args.no_browser:
                threading.Timer(1, webbrowser.open, args=(url,)).start()
            config = uvicorn.Config(app, access_log=False, proxy_headers=False, log_level='warning')
            uvicorn.Server(config).run(sockets=[listener])


if __name__ == '__main__':
    main()
