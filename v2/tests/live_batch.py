"""Opt-in: python -m tests.live_batch with JJRY_ENGINE_HOME set (no user DB or sidecars)."""
import hashlib
import json
import os
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app import vision
from app.local import engines
from app.server import create_app
from app.store import PROFILE, ROOT


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_graph(raw, annotations):
    vertices = raw['graph']['vertices']
    ids = {v['vertex_id'] for v in vertices}
    assert len(ids) == len(vertices) and sum(v['label'] == 'image' for v in vertices) == 1
    regions, edges, expected = [], [], []
    for v in vertices:
        vid = v['vertex_id']
        links = []
        for e in v['out_edges']:
            assert e['source'] == vid and e['target'] in ids
            links.append(dict(target=e['target'], text=e['text']))
            edges.append((vid, e['target'], e['text']))
        box = v.get('bbox')
        if box is not None:
            box = [round(box[k], 4) for k in ('left', 'top', 'right', 'bottom')]
        if v['label'] == 'entity':
            left, top, right, bottom = box
            assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1
            regions.append(vid)
        assert v['descs']
        for d in v['descs']:
            assert d['text'].strip()
            expected.append(dict(vertex=vid, kind=v['label'], text=d['text'], bbox=box, links=links))
    assert annotations == expected
    assert regions and set(regions) <= {dst for src, dst, text in edges if src != dst and text.strip()}
    return len(regions), len(edges), sum(v['label'] == 'relation' for v in vertices)


def check_raw(c, path, task, previews, replies):
    with ZipFile(BytesIO(c.get(path + '/annotations.zip').raise_for_status().content)) as z:
        records = json.loads(z.read('manifest.json'))['items']
        for item, record, preview, reply in zip(task['items'], records, previews, replies, strict=True):
            assert (record['name'], record['sha256'], record['state']) == (item['name'], item['sha'], 'gbc')
            raw = json.loads(z.read(record['file']))
            assert raw == reply
            receipt = raw['receipt']
            assert receipt['profile'] == PROFILE and receipt['complete'] is True
            assert receipt['input_sha256'] == sha(preview)
            counts = check_graph(raw, item['annotations'])
            print(item['name'], 'preview SHA256', sha(preview), 'regions/edges/relation vertices', counts, flush=True)


def check_delivery(c, path, task, previews):
    # Name order: alias, flowers, sample. The original loses its post's slot to flowers.
    config = task['config']
    config['A'].update(group='post_id', per_group=1, sort='name', exclude='')
    manual = '咖啡，手工复核'
    config['edits'] = {task['items'][2]['id']: {'A': manual}}
    edited = c.post(path + '/edit', json=dict(rev=task['rev'], config=config)).raise_for_status().json()
    assert edited['items'] == task['items']
    assert edited['results']['B'] == task['results']['B'] and edited['results']['B']['ready'] == 3
    rows = edited['results']['A']['rows']
    assert [(r['status'], r['rank']) for r in rows] == [('excluded', None), ('ready', 2), ('ready', 1)]
    assert '帖子' in rows[0]['reason'] and rows[2]['text'] == manual
    flower_text = task['results']['A']['rows'][1]['text']
    assert flower_text and rows[1]['text'] == flower_text

    form = dict(rev=edited['rev'], lane='A', media=True)
    frozen = c.post(path + '/freeze', json=form).raise_for_status().json()
    assert (frozen['ready'], frozen['total']) == (2, 3)
    url = '/api/deliveries/' + frozen['id'] + '/zip'
    response = c.get(url).raise_for_status()
    assert sha(response.content) == response.headers['X-Zip-SHA256'] == frozen['sha256']
    with ZipFile(BytesIO(response.content)) as z:
        manifest = json.loads(z.read('manifest.json'))
        assert (manifest['rev'], manifest['lane'], manifest['label']) == (edited['rev'], 'A', 'tags')
        assert manifest['gaps'] == [dict(row=1, status='excluded', reason=rows[0]['reason'])]
        labels = [json.loads(line) for line in z.read('annotations.jsonl').splitlines()]
        assert [i['index'] for i in manifest['items']] == ['0003', '0002']
        for entry, label, pos, text in zip(manifest['items'], labels, [2, 1], [manual, flower_text], strict=True):
            assert entry['observation'] == 'gbc' and entry['edited'] is (pos == 2)
            assert label == dict(index=entry['index'], file=entry['file'], text=text)
            assert z.read(entry['file']) == text.encode() and entry['text_sha256'] == sha(text.encode())
            assert z.read(entry['media']) == previews[pos] and entry['media_sha256'] == sha(previews[pos])
        assert not any(name.startswith('items/0001.') for name in z.namelist())
    config['edits'] = {}
    restored = c.post(path + '/edit', json=dict(rev=edited['rev'], config=config)).raise_for_status().json()
    assert restored['results']['A']['rows'][2]['text'] != manual
    assert c.get(url).raise_for_status().content == response.content
    print('post limit + manual edit + frozen ZIP OK', frozen['sha256'], flush=True)
    return restored


def check(root, key, coffee, flowers):
    def client():
        return TestClient(create_app(root, testing=True, gbc_key=key), headers={'X-JJRY': '1'})

    files = [('sample.webp', coffee), ('03-flowers.png', flowers), ('00-alias.webp', coffee)]
    manifest = '\n'.join(json.dumps(dict(file=name, post_id=post))
                         for (name, _), post in zip(files, ['one', 'one', 'two'], strict=True))
    uploads = [('files', f) for f in files + [('manifest.jsonl', manifest.encode())]]
    send = vision._batch
    batches = []

    def observe(url, profile, token, images):
        # Pass through the actual HTTP request and unmodified replies. Never send a second batch.
        assert not batches and images == [previews[1], previews[0]]
        start = time.monotonic()
        data = send(url, profile, token, images)
        batches.append(data)
        print('GBC seconds', round(time.monotonic() - start, 2), data['stats'], flush=True)
        for name, reply in zip(['flowers', 'coffee'], data['items'], strict=True):
            print(name, reply.get('error') or reply.get('receipt'), flush=True)
            for v in reply.get('graph', {}).get('vertices', []):
                print(v['label'], v['vertex_id'], v.get('bbox'), v['descs'][0]['text'][:100],
                      [(e['target'], e['text']) for e in v['out_edges']], flush=True)
        return data

    def annotate(c, task, order, reused):
        ids = [task['items'][i]['id'] for i in order]
        result = c.post(path + '/annotate', json=dict(rev=task['rev'], ids=ids)).raise_for_status().json()
        states = [(i['name'], i['state'], i.get('reused'), i['error']) for i in result['items']]
        print('annotate', states, flush=True)
        assert all(state == 'gbc' and not error for _, state, _, error in states)
        assert [hit for _, _, hit, _ in states] == [True, reused, reused]
        assert result['batch'] == dict(rev=result['rev'], total=3, generated=0 if reused else 2,
                                       reused=3 if reused else 1, waiting=0, failed=0)
        assert c.get('/api/state').raise_for_status().json()['calls']['vision'] == len(batches) == 1
        return result

    with patch.object(vision, '_batch', observe):
        with client() as c:
            task = c.post('/api/import', files=uploads).raise_for_status().json()
            path = '/api/tasks/' + task['id']
            items = task['items']
            assert len({i['id'] for i in items}) == 3 and all(i['state'] == 'missing' for i in items)
            assert [(i['name'], i['sha']) for i in items] == [(name, sha(b)) for name, b in files]
            assert [i['post_id'] for i in items] == ['one', 'one', 'two']
            previews = [c.get('/api/images/' + i['id']).raise_for_status().content for i in items]
            assert previews[0] == previews[2] != previews[1]
            first = annotate(c, task, [1, 2, 0], False)
            stats = batches[0]['stats']
            assert (stats['builds'], stats['ok'], stats['failed'], stats['faults']) == (1, 2, 0, 0)
            flower_reply, coffee_reply = batches[0]['items']
            replies = [coffee_reply, flower_reply, coffee_reply]
            check_raw(c, path, first, previews, replies)
            replay = annotate(c, first, [0, 2, 1], True)
            assert replay['items'] == [dict(i, reused=True) for i in first['items']]
        with client() as c:
            reopened = c.get(path).raise_for_status().json()
            assert reopened == replay
            cached = annotate(c, reopened, [2, 1, 0], True)
            assert cached['items'] == replay['items']
            restored = check_delivery(c, path, cached, previews)
            check_raw(c, path, restored, previews, replies)
            assert c.get('/api/state').raise_for_status().json()['calls']['vision'] == 1


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run without -O to enable acceptance checks')
    home = Path(os.environ['JJRY_ENGINE_HOME'])
    coffee = (home / 'gbc/evidence/sample.webp').read_bytes()
    flowers = Path(os.getenv('JJRY_FLOWER_SAMPLE',ROOT / 'sample/03-flowers.png')).read_bytes()
    with TemporaryDirectory() as tmp, engines() as key:
        check(Path(tmp), key, coffee, flowers)
    print('GBC live batch OK; private session closed')
