"""Exercise the live acceptance path offline: only the adapter boundary is replaced."""
import json
from io import BytesIO

from PIL import Image

from app import vision
from tests.live_batch import check, sha


def image(fmt, colour):
    buf = BytesIO()
    Image.new('RGB', (40, 30), colour).save(buf, format=fmt)
    return buf.getvalue()


def reply(preview, profile, name):
    edge = dict(source='', target=name, text=name)
    root = dict(vertex_id='', label='image', descs=[dict(text='picture of ' + name)],
                in_edges=[], out_edges=[edge])
    region = dict(vertex_id=name, label='entity', descs=[dict(text=name)],
                  bbox=dict(left=.12345, top=.2, right=.8, bottom=1), in_edges=[edge], out_edges=[])
    return dict(graph=dict(vertices=[root, region], img_path=None),
                receipt=dict(complete=True, profile=profile, input_sha256=sha(preview)))


def test_batch_round(tmp_path, monkeypatch):
    def batch(url, profile, key, previews):
        assert url == vision.URL and key == 'fixture'
        items = [reply(p, profile, name) for p, name in zip(previews, ['flowers', 'coffee'], strict=True)]
        return dict(items=items, stats=dict(builds=1, ok=2, failed=0, faults=0))

    monkeypatch.setattr(vision, '_batch', batch)
    check(tmp_path, 'fixture', image('WEBP', 'brown'), image('PNG', 'pink'))


def test_reject_regions_lost_in_normalization():
    preview = b'preview'
    for corrupt in ('missing_out', 'self_only', 'collapsed'):
        item = reply(preview, 'fixture', 'cup')
        root, region = item['graph']['vertices']
        if corrupt == 'collapsed':
            region['bbox'].update(left=.2, right=.200001)
        else:
            root['out_edges'] = []
            if corrupt == 'self_only':
                region['in_edges'] = region['out_edges'] = [dict(source='cup', target='cup', text='cup')]
        for cached in (False, True):
            data = json.dumps(item) if cached else item
            result, raw = vision._checked(data, preview, 'fixture', cached=cached)
            assert result['state'] == 'unknown' and not result['annotations'] and raw is None
