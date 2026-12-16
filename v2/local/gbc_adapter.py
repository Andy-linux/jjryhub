"""Optional, loopback-only adapter run INSIDE the existing KohakuGBC environment.

Requires the operator's own machine config and key. The client never supplies a
config path, model, command or filesystem destination. POST /gbc keeps the
single-image contract. With gbc_local.py, POST /gbc/batch accepts one profile
and 1–20 repeated image files, sharing one build per batch; items follow input
order, not completion order. Do not run an untrusted recipe (it is Python code).
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import hashlib
import hmac
import json
import os
import threading
from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware


LOCAL_RECIPE = Path(__file__).resolve().with_name('gbc_local.py')
LOCAL_PROFILE = 'kohaku-lfm3-owlv2-mini-v1'
MAX_BATCH = 20
MAX_IMAGE = 10 * 1024 * 1024
MAX_GRAPH = 390000


def local_environment():
    """Process-local cache paths, no proxy or model downloads during inference."""
    root = LOCAL_RECIPE.parent.parent / '.runtime' / 'gbc'
    tmp = root / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp),
                      HF_HOME=str(root / 'hf'), HF_HUB_OFFLINE='1',
                      MPLCONFIGDIR=str(root / 'mpl'), TORCH_HOME=str(root / 'torch'),
                      NO_PROXY='127.0.0.1,localhost', OMP_NUM_THREADS='6')


def grounded(graph):
    """A root caption alone is not a region graph. Relations depend on the scene."""
    vertices = graph['vertices']
    ids = {v['vertex_id'] for v in vertices}
    if len(ids) != len(vertices) or sum(v['label']=='image' for v in vertices) != 1:
        return False
    entities = 0
    for v in vertices:
        if not any(d['text'].strip() for d in v['descs']):
            return False
        if any(e['target'] not in ids or e['source'] != v['vertex_id'] for e in v['out_edges']):
            return False
        if v['label']=='entity':
            b = v['bbox']
            if not (0 <= b['left'] < b['right'] <= 1 and 0 <= b['top'] < b['bottom'] <= 1):
                return False
            if not any(e['source'] in ids and e['target']==v['vertex_id'] and e['text'].strip()
                       for e in v['in_edges']):
                return False
            entities += 1
    return entities > 0


def webp(content):
    return content[:4] == b'RIFF' and content[8:12] == b'WEBP'


def run_stats(root):
    summary = json.loads((root / 'report' / 'summary.json').read_text(encoding='utf8'))
    if summary['machine_errors']:
        raise ValueError('GBC machine failure')
    stats = {name: summary['lanes'][name]['submitted'] for name in ('vlm','detect','embed')}
    stats['faults'] = summary['events'].get('fault.taken', 0)
    stats['retries'] = summary['lanes']['vlm']['retries']
    return stats


def infer(recipe, content):
    from kohakugbc.machine import build
    with TemporaryDirectory(prefix='jjry-single-') as tmp:
        root = Path(tmp)
        folder = root / 'input'
        folder.mkdir()
        (folder / 'image.webp').write_bytes(content)
        target = root / 'graphs.jsonl'
        machine, source, sink = build(str(recipe), {
            'source': {'kind': 'folder', 'path': str(folder)},
            'sink': {'kind': 'graphs', 'path': str(target)},
            'machine': {'report': str(root / 'report')},
        })
        with machine:
            machine.run(source, sink)
        if recipe.resolve() == LOCAL_RECIPE:
            # KIR catches failed chat calls as empty replies. A finished job alone
            # cannot attest that the pipeline finished without a model fault.
            stats = run_stats(root)
            if stats['faults']:
                raise ValueError('GBC model or machine failure')
        if sink.counts != {'ok': 1, 'failed': 0} or not target.is_file():
            raise ValueError('expected one successful GBC job')
        if target.stat().st_size > MAX_GRAPH:
            raise ValueError('graph too large')
        record = json.loads(target.read_text(encoding='utf8'))
        if not isinstance(record.get('vertices'),list) or not record['vertices']:
            raise ValueError('expected exactly one graph')
        if recipe.resolve() == LOCAL_RECIPE:
            record['img_path'] = None  # never disclose temporary paths to Hub
            return dict(graph=record, stats=stats, receipt=dict(profile=LOCAL_PROFILE, complete=grounded(record),
                        input_sha256=hashlib.sha256(content).hexdigest()))
        return record


def batch_item(record, path, content):
    # Togeari retains fault_origin even when a KIR handler catches the failure
    # and returns an otherwise successful JobRecord. Never sign that graph.
    if not record.ok or record.failure is not None or record.missing:
        return {'error': 'GBC job failed'}
    if 'fault_origin' in record.stats:
        return {'error': 'GBC model fault'}
    try:
        text = record.outputs['graph']
        if not isinstance(text, str) or len(text.encode()) > MAX_GRAPH:
            return {'error': 'Missing or oversized graph'}
        graph = json.loads(text)
        # to_gbc passes the exact Folder input path to the graph resolver.
        if graph['img_path'] != str(path):
            return {'error': 'GBC input mismatch'}
        graph['img_path'] = None
        if not isinstance(graph['vertices'], list) or not grounded(graph):
            return {'error': 'Incomplete graph'}
        # Reject non-finite numbers and unpaired surrogates before sending the batch.
        json.dumps(graph, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {'error': 'Invalid graph'}
    return dict(graph=graph, receipt=dict(profile=LOCAL_PROFILE, complete=True,
                input_sha256=hashlib.sha256(content).hexdigest()))


def infer_batch(recipe, contents):
    """One Folder job per position, including identical files. Memory keeps job keys."""
    from kohakugbc.machine import build
    if recipe.resolve() != LOCAL_RECIPE or not 1 <= len(contents) <= MAX_BATCH:
        raise ValueError('Invalid GBC batch')
    with TemporaryDirectory(prefix='jjry-batch-') as tmp:
        root = Path(tmp)
        folder = root / 'input'
        folder.mkdir()
        items = [{'error': 'Expected WEBP'} for _ in contents]
        positions = {}
        for i, content in enumerate(contents):
            if not webp(content):
                continue
            key = f'{i:02d}.webp'
            positions[key] = i
            (folder / key).write_bytes(content)
            items[i] = {'error': 'Missing GBC job'}
        if not positions:
            raise ValueError('Expected WEBP')
        machine, source, sink = build(str(recipe), {
            'source': {'kind': 'folder', 'path': str(folder)},
            'sink': {'kind': 'memory'},
            'machine': {'report': str(root / 'report')},
        })
        with machine:
            machine.run(source, sink)
        stats = run_stats(root)
        if stats['faults'] and not any('fault_origin' in r.stats for r in sink.records):
            raise ValueError('Unattributed GBC fault')
        seen = set()
        for record in sink.records:
            key = record.key
            if key not in positions:
                raise ValueError('Unexpected GBC job')
            i = positions[key]
            if key in seen:
                items[i] = {'error': 'Duplicate GBC job'}
            else:
                seen.add(key)
                items[i] = batch_item(record, folder / key, contents[i])
        ok = sum('receipt' in item for item in items)
        stats.update(builds=1, ok=ok, failed=len(items)-ok)
        return dict(items=items, stats=stats)


def create_app(recipe, profile, key, runner=infer):
    if not key or not profile or not recipe.is_file():
        raise ValueError('Set JJRY_GBC_KEY and point --recipe to your trusted local machine config')
    if recipe.resolve() == LOCAL_RECIPE and profile != LOCAL_PROFILE:
        raise ValueError('This recipe requires JJRY_GBC_PROFILE=' + LOCAL_PROFILE)
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1','testserver'])
    slot=threading.Lock()

    def check_request(request, limit):
        if not hmac.compare_digest(request.headers.get('authorization','').encode(),('Bearer '+key).encode()):
            raise HTTPException(403,'Access denied')
        n=request.headers.get('content-length','')
        if not n.isdecimal() or len(n)>10 or int(n)>limit:raise HTTPException(413,'Invalid input size')

    @app.post('/gbc')
    async def single(request:Request):
        check_request(request, MAX_IMAGE)
        if not slot.acquire(False):raise HTTPException(429,'Single-image worker busy')
        try:
            async with request.form(max_files=1,max_fields=1) as fields:
                if fields.get('profile')!=profile:raise HTTPException(409,'Profile changed')
                upload=fields.get('image')
                if not getattr(upload,'filename',None):raise HTTPException(422,'Image required')
                content=await upload.read()
                if not webp(content):raise HTTPException(422,'Expected WEBP')
            try:
                return await run_in_threadpool(runner,recipe,content)
            except (ValueError, OSError, RuntimeError) as exc:
                raise HTTPException(502,'GBC inference failed') from exc
        finally:
            slot.release()

    @app.post('/gbc/batch')
    async def batch(request:Request):
        check_request(request, MAX_BATCH * MAX_IMAGE)
        if recipe.resolve() != LOCAL_RECIPE:raise HTTPException(409,'Local profile required')
        if not slot.acquire(False):raise HTTPException(429,'GBC worker busy')
        try:
            async with request.form(max_files=MAX_BATCH,max_fields=1) as fields:
                if fields.get('profile')!=profile:raise HTTPException(409,'Profile changed')
                uploads=fields.getlist('image')
                if set(fields)!={'profile','image'} or not 1 <= len(uploads) <= MAX_BATCH:
                    raise HTTPException(422,'Expected 1 to 20 images')
                contents=[]
                for upload in uploads:
                    if not getattr(upload,'filename',None):raise HTTPException(422,'Image required')
                    if upload.size>MAX_IMAGE:raise HTTPException(413,'Invalid image size')
                    contents.append(await upload.read())
                if not any(map(webp,contents)):raise HTTPException(422,'Expected WEBP')
            try:
                return await run_in_threadpool(infer_batch,recipe,contents)
            except Exception as exc:
                raise HTTPException(502,'GBC batch inference failed') from exc
        finally:
            slot.release()
    return app


if __name__=='__main__':
    import uvicorn
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recipe',required=True,type=Path)
    parser.add_argument('--port',default=8791,type=int)
    args=parser.parse_args()
    if args.recipe.resolve() == LOCAL_RECIPE:
        local_environment()
    service=create_app(args.recipe.resolve(),os.getenv('JJRY_GBC_PROFILE','default'),os.getenv('JJRY_GBC_KEY'))
    uvicorn.run(service,host='127.0.0.1',port=args.port,access_log=False)
