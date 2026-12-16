"""真实 stdio 收件验收：python -m tests.check_client 或 pytest tests/check_client.py。"""
import asyncio
import hashlib
import io
import json
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.server import create_app

# 独立的示例预期：中间的茶未选中，不能把第二份标注错配给它。
EXPECTED = [('0001', '01-boat.png', '纸船, 石桥, 夜景'), ('0003', '03-flowers.png', '花束, 逆光')]


def _consume(saved, entry, previews):
    with ZipFile(saved) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        assert manifest['format'] == 'jjry-hub/bundle/1' and manifest['media'] is True
        assert manifest['label'] == 'tags'
        for key in ('lane', 'rev', 'ready', 'total'):
            assert manifest[key] == entry[key]
        lines = archive.read('annotations.jsonl').splitlines()
        names = ['manifest.json', 'annotations.jsonl']
        for row, line, (index, name, text) in zip(manifest['items'], lines, EXPECTED, strict=True):
            txt, webp = f'items/{index}.txt', f'items/{index}.webp'
            names.extend([txt, webp])
            assert (row['index'], row['file'], row['media']) == (index, txt, webp)
            payload = archive.read(txt)
            assert payload.decode() == text and hashlib.sha256(payload).hexdigest() == row['text_sha256']
            assert json.loads(line) == dict(index=index, file=txt, text=text)
            media = archive.read(webp)
            assert media == previews[name] and hashlib.sha256(media).hexdigest() == row['media_sha256']
            with Image.open(io.BytesIO(media)) as image:
                image.load()
                assert image.format == 'WEBP' and min(image.size) > 0
        assert sorted(archive.namelist()) == sorted(names)


async def _pair(web, path, folder):
    folder.mkdir()
    from app.desk import sample_files
    sample = dict(sample_files(Path(__file__).resolve().parents[1] / 'sample'))
    for _, name, _ in EXPECTED:
        (folder / name).write_bytes(sample[name])
    uploads = [('files', (name, (folder / name).read_bytes())) for _, name, _ in reversed(EXPECTED)]
    wrong = [('files', (uploads[0][1][0], uploads[1][1][1])), uploads[1]]
    assert (await web.post(path + '/pair', files=wrong)).status_code == 422
    response = (await web.post(path + '/pair', files=uploads)).raise_for_status()
    assert 'train.jsonl' in response.headers['Content-Disposition']
    train = folder / 'train.jsonl'
    train.write_bytes(response.content)
    # 下游只有 train.jsonl 和自己的原件，不需要任务、ZIP 或预览图。
    with train.open(encoding='utf-8') as stream:
        for line, (_, name, text) in zip(stream, EXPECTED, strict=True):
            row = json.loads(line)
            assert (row['image'], row['text'], row['format']) == (name, text, 'tags')
            source = folder / row['image']
            assert hashlib.sha256(source.read_bytes()).hexdigest() == row['sha256']
            with Image.open(source) as image:
                image.load()
                assert image.format == 'PNG' and min(image.size) > 0


@asynccontextmanager
async def _client(web, path, inbox):
    grant = (await web.post(path + '/share')).raise_for_status().json()
    config = grant['config']['mcpServers']['jjry']
    if config['env']['JJRY_URL'] != str(web.base_url).rstrip('/'):
        raise AssertionError('授权配置未指向本次临时服务')
    config['env']['JJRY_INBOX'] = str(inbox)
    async with stdio_client(StdioServerParameters(**config)) as streams, ClientSession(*streams) as session:
        await session.initialize()
        assert {t.name for t in (await session.list_tools()).tools} == {'list_packages', 'fetch_package'}

        async def call(tool, args=None, error=None):
            result = await session.call_tool(tool, args or {})
            if config['env']['JJRY_TOKEN'] in result.model_dump_json():
                raise AssertionError('工具响应含授权凭据')
            assert len(result.content) == 1
            text = result.content[0].text
            if error:
                assert result.isError and error in text
            else:
                assert not result.isError
                return json.loads(text)

        yield call


async def _receive(web, inbox, before_zip):
    task = (await web.post('/api/sample')).raise_for_status().json()
    previews = {item['name']: (await web.get('/api/images/' + item['id'])).raise_for_status().content
                for item in task['items']}
    freeze = f"/api/tasks/{task['id']}/freeze"
    form = dict(rev=task['rev'], lane='A', media=True)
    package = (await web.post(freeze, json=form)).raise_for_status().json()
    assert (package['ready'], package['total']) == (2, 3)
    path = f"/api/deliveries/{package['id']}"
    frozen = (await web.get(path + '/zip')).raise_for_status().content
    assert hashlib.sha256(frozen).hexdigest() == package['sha256']
    await _pair(web, path, inbox.parent / 'originals')

    args = {'package': package['id']}
    async with _client(web, path, inbox) as old:
        entry, = await old('list_packages')
        for key in ('id', 'lane', 'rev', 'ready', 'total', 'sha256'):
            assert entry[key] == package[key]
        summary = await old('fetch_package', args)
        saved, = inbox.iterdir()
        assert summary['id'] == entry['id'] and summary['sha256'] == entry['sha256']
        assert Path(summary['path']) == saved and saved.read_bytes() == frozen
        _consume(saved, entry, previews)

        other = (await web.post(freeze, json=form | {'lane': 'B', 'media': False})).raise_for_status().json()
        other_args = {'package': other['id']}
        await old('fetch_package', other_args, error='不一致')
        # 同包换发，原 stdio 会话不能再列出或下载；新会话在两次 GET 间被撤权。
        async with _client(web, path, inbox / 'renewed') as renewed:
            await old('list_packages', error='403')
            await old('fetch_package', args, error='403')
            assert await renewed('list_packages') == [entry]
            before_zip.append(path + '/share')
            await renewed('fetch_package', args, error='403')
            assert not before_zip and not (inbox / 'renewed').exists()
            await renewed('list_packages', error='403')
            await renewed('fetch_package', args, error='403')

        # B 单独授权、可实际领取，但旧 A 会话不能继承。
        async with _client(web, f"/api/deliveries/{other['id']}", inbox.parent / 'other') as fresh:
            listed, = await fresh('list_packages')
            assert listed['id'] == other['id']
            assert (await fresh('fetch_package', other_args))['sha256'] == other['sha256']
            await fresh('fetch_package', args, error='不一致')
            await old('list_packages', error='403')
            await old('fetch_package', other_args, error='403')
        assert list(inbox.iterdir()) == [saved] and saved.read_bytes() == frozen


async def _check(tmp_path):
    app = create_app(tmp_path, testing=True)
    before_zip = []

    @app.middleware('http')
    async def revoke_on_download(request, call_next):
        # 仅控制时序；撤回与两次 GET 全走真实 API，不用 sleep 或模拟授权。
        if request.url.path == '/api/shared/zip' and before_zip:
            (await web.delete(before_zip.pop())).raise_for_status()
        return await call_next(request)

    with socket.create_server(('127.0.0.1', 0)) as sock:
        url = f'http://127.0.0.1:{sock.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with httpx.AsyncClient(base_url=url, trust_env=False, headers={'X-JJRY': '1'}) as web:
                await _receive(web, tmp_path / 'inbox', before_zip)
        finally:
            server.should_exit = True
            await serving


def test_mcp(tmp_path):
    asyncio.run(asyncio.wait_for(_check(tmp_path), timeout=45))


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        test_mcp(Path(directory))
    print('MCP OK: WebP/text/JSONL matched, originals loaded, rotation/revocation/isolation verified.')
