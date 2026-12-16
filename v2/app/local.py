"""Optional self-contained launch session using read-only local engine weights."""
import os
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from .store import ROOT, PROFILE


def wait_ready(child, url, expected):
    deadline = time.monotonic() + 90
    with httpx.Client(trust_env=False,timeout=2) as client:
        while child.poll() is None and time.monotonic() < deadline:
            try:
                if client.get(url).status_code == expected:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(.4)
    raise RuntimeError(f'本机组件未就绪：{url}，请检查上方日志')


@contextmanager
def engines():
    home = Path(os.getenv('JJRY_ENGINE_HOME', ROOT/'.runtime'/'engines')).resolve()
    exe = home/'lfm/b12977/llama-server.exe'
    py = home/'gbc/venv/Scripts/python.exe'
    llm = home/'models/LFM3-VL-2B-BF16.gguf'
    mm = home/'models/mmproj-LFM3-VL-2B-BF16.gguf'
    if not all(f.is_file() for f in (exe, py, llm, mm)):
        raise RuntimeError('未找到本机视觉模型，请指定 JJRY_ENGINE_HOME 或使用 start.cmd 离线整理')
    for port in (8792,8793):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',port))
    key = secrets.token_hex(32)
    children = []
    env = {k:v for k,v in os.environ.items() if k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','LOCALAPPDATA','APPDATA','COMSPEC','PROGRAMDATA')}
    env.update(JJRY_ENGINE_HOME=str(home), JJRY_GBC_KEY=key, JJRY_GBC_PROFILE=PROFILE)
    def launch(args):
        proc = subprocess.Popen(args, cwd=ROOT, env=env)
        children.append(proc)
        return proc
    try:
        vlm = launch([exe,'-m',llm,'--mmproj',mm,'--alias','LiquidAI/LFM3-VL-2B',
                      '--host','127.0.0.1','--port','8792','-ngl','all','-c','16384','-np','1','-t','4',
                      '--offline','--no-ui','--no-slots','--no-cache-prompt','--cache-ram','0',
                      '--reasoning','off','--no-reasoning-preserve','--temp','0.1','--top-p','1',
                      '--top-k','50','--min-p','0','--repeat-penalty','1.1','--log-disable'])
        wait_ready(vlm, 'http://127.0.0.1:8792/health', 200)
        worker = launch([py,'-IB','-X','utf8','local/gbc_adapter.py','--recipe','local/gbc_local.py','--port','8793'])
        wait_ready(worker,'http://127.0.0.1:8793/gbc/batch',405)
        yield key
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=12)
