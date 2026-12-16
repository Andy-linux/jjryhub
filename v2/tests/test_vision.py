import hashlib
import sqlite3
from contextlib import closing

import httpx
import pytest

from app import vision

URL = 'http://127.0.0.1:8793/gbc/batch'
PROFILE = 'local-test'
A = (hashlib.sha256(b'original').hexdigest(), b'preview-A')
B = ('b', b'preview-B')
C = ('c', b'preview-C')


def success(preview, profile=PROFILE):
    edge = dict(source='', target='cat', text='猫')
    root = dict(vertex_id='', label='image', descs=[dict(text='窗边的猫')], in_edges=[], out_edges=[edge])
    cat = dict(vertex_id='cat', label='entity', descs=[dict(text='猫')], in_edges=[edge], out_edges=[],
               bbox=dict(left=.1, top=0, right=1, bottom=.5))
    receipt = dict(input_sha256=hashlib.sha256(preview).hexdigest(), profile=profile, complete=True)
    return dict(graph=dict(img_path=None, vertices=[root, cat]), receipt=receipt)


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', lambda *args: pytest.fail('unexpected HTTP'))
    path = tmp_path / 'mock.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        vision.setup(db)
    return path


@pytest.fixture
def http_mock(monkeypatch):
    client = httpx.Client

    def install(handler):
        def mock_client(**opts):
            assert opts['trust_env'] is opts['follow_redirects'] is False
            return client(transport=httpx.MockTransport(handler), **opts)
        monkeypatch.setattr(httpx, 'Client', mock_client)
    return install


def test_batch_request_and_cache(path, http_mock):
    sent = []

    def respond(request):
        assert str(request.url) == URL and request.method == 'POST'
        assert request.headers['Authorization'] == 'Bearer mock-key'
        body = request.read()
        assert b'name="profile"\r\n\r\nlocal-test' in body
        assert body.count(b'name="image"') == body.count(b'image/webp') == 2
        assert body.index(B[1]) < body.index(A[1])
        assert b'original' not in body and A[0].encode() not in body
        sent.append(request)
        return httpx.Response(200, json={'items': [success(B[1]), success(A[1])]})

    http_mock(respond)
    out = vision.annotate(path, [B, A, B], URL, PROFILE, 'mock-key')
    assert list(out) == ['b', A[0]]
    first = out[A[0]]
    assert first['state'] == 'gbc' and not first['reused'] and first['raw'] == success(A[1])
    assert {a['kind'] for a in first['annotations']} == {'image', 'entity'}
    assert vision.annotate(path, [A], URL, PROFILE)[A[0]] == dict(first, reused=True)
    with pytest.raises(ValueError):
        vision.reset(path, A[0], URL, PROFILE)
    with closing(sqlite3.connect(path)) as db:
        assert vision.calls(db) == len(sent) == 1
        assert vision.pending(db, A[0], URL, PROFILE) is None
        assert 'mock-key' not in str(list(db.iterdump()))


def test_concurrent_call_and_profile_change(path, monkeypatch):
    sent = []

    def batch(url, profile, key, previews):
        sent.append(previews)
        if len(sent) == 1:
            with closing(sqlite3.connect(path, timeout=.1)) as db, db:
                db.execute('BEGIN IMMEDIATE')  # no write lock during I/O
                assert vision.pending(db, A[0], URL, 'next') == 'running'
            assert vision.annotate(path, [A], URL, 'next')[A[0]]['state'] == 'running'
            with pytest.raises(ValueError):
                vision.reset(path, A[0], URL, PROFILE)
        return {'items': [success(p, profile) for p in previews]}

    monkeypatch.setattr(vision, '_batch', batch)
    vision.annotate(path, [A], URL, PROFILE)
    result = vision.annotate(path, [B, A, C], URL, PROFILE)
    assert list(result) == ['b', A[0], 'c'] and result[A[0]]['reused']
    assert vision.annotate(path, [A], URL, 'next')[A[0]]['state'] == 'gbc'
    assert sent == [[A[1]], [B[1], C[1]], [A[1]]]
    assert vision.annotate(path, [(A[0], b'changed')], URL, PROFILE)[A[0]]['state'] == 'unknown'
    assert len(sent) == 3


def test_crash_and_reconcile(path, monkeypatch):
    def interrupted(*args):
        raise SystemExit

    monkeypatch.setattr(vision, '_batch', interrupted)
    with pytest.raises(SystemExit):
        vision.annotate(path, [A], URL, PROFILE)
    with closing(sqlite3.connect(path)) as db, db:
        key = vision.pending_key(db, A[0])
        assert key
        with pytest.raises(ValueError):
            vision.reconcile(db, A[0], key)  # still running
        vision.setup(db)
        assert vision.pending_key(db, A[0]) == key
        assert vision.pending(db, A[0], URL, 'next') == 'unknown'
    assert vision.annotate(path, [A], URL, 'next')[A[0]]['state'] == 'unknown'
    vision.reset(path, A[0], URL, 'next')
    monkeypatch.setattr(vision, '_batch', lambda *args: {'items': [success(A[1], 'next')]})
    assert vision.annotate(path, [A], URL, 'next')[A[0]]['state'] == 'gbc'
    with closing(sqlite3.connect(path)) as db:
        assert vision.calls(db) == 2


def test_pending_key_migration():
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE vision (sha TEXT, url TEXT, profile TEXT, state TEXT, raw TEXT)')
        db.execute("INSERT INTO vision VALUES ('a', 'url', 'old', 'running', NULL)")
        vision.setup(db)
        key = vision.pending_key(db, 'a')
        assert key and vision.pending(db, 'a', URL, PROFILE) == 'unknown'
        vision.setup(db)
        assert vision.pending_key(db, 'a') == key


def test_reconcile_only_current_attempt_in_caller_transaction(path, monkeypatch):
    monkeypatch.setattr(vision, '_batch', lambda *args: {'items': []})
    vision.annotate(path, [B, C], URL, PROFILE)
    with closing(sqlite3.connect(path)) as db, db:
        old = vision.pending_key(db, 'b')
        assert old and old != vision.pending_key(db, 'c')
        db.execute('BEGIN IMMEDIATE')
        vision.reconcile(db, 'b', old)
        assert vision.pending_key(db, 'b') == ''
        db.rollback()
        assert vision.pending_key(db, 'b') == old
        vision.reconcile(db, 'b', old)
    vision.annotate(path, [B], URL, PROFILE)
    with closing(sqlite3.connect(path)) as db, db:
        key = vision.pending_key(db, 'b')
        assert key and key != old
        for wrong in (old, '', vision.pending_key(db, 'c')):
            with pytest.raises(ValueError):
                vision.reconcile(db, 'b', wrong)
        assert vision.pending_key(db, 'b') == key


def test_partial_never_realign(path, monkeypatch):
    monkeypatch.setattr(vision, '_batch', lambda *args: {'items': [success(A[1]), success(C[1])]})
    first = vision.annotate(path, [A, B, C], URL, PROFILE)
    assert [v['state'] for v in first.values()] == ['gbc', 'unknown', 'unknown']
    again = vision.annotate(path, [C, B, A], URL, PROFILE)
    assert [v['state'] for v in again.values()] == ['unknown', 'unknown', 'gbc']
    with closing(sqlite3.connect(path)) as db:
        assert vision.calls(db) == 1


@pytest.mark.parametrize('corrupt', [
    lambda r: r.update(error='secret'),
    lambda r: r['receipt'].update(input_sha256=A[0]),
    lambda r: r['receipt'].update(complete=1),
    lambda r: r['receipt'].update(profile='wrong'),
    lambda r: r.pop('receipt'),
    lambda r: r['graph'].update(faults=['secret']),
    lambda r: r['graph'].update(img_path='/secret'),
    lambda r: r['graph'].update(extra=float('nan')),
    lambda r: r['graph']['vertices'].pop(),
    lambda r: r['graph']['vertices'][1].update(vertex_id=''),
    lambda r: r['graph']['vertices'][1].update(in_edges=[]),
    lambda r: r['graph']['vertices'][1]['bbox'].update(right=0),
    lambda r: r['graph']['vertices'][0].update(descs=[]),
    lambda r: r['graph']['vertices'][0]['out_edges'][0].update(target='other'),
])
def test_bad_item_does_not_poison_others(path, monkeypatch, corrupt):
    bad = success(A[1])
    corrupt(bad)
    monkeypatch.setattr(vision, '_batch', lambda *args: {'items': [bad, success(B[1])]})
    result = vision.annotate(path, [A, B], URL, PROFILE)
    assert result['b']['state'] == 'gbc'
    a = result[A[0]]
    assert a['state'] == 'unknown' and not a['annotations'] and a['raw'] is None
    assert a['error'] and 'secret' not in a['error']


@pytest.mark.parametrize('failure,retry', [
    (httpx.ConnectError('mock'), True), (httpx.ConnectTimeout('mock'), True),
    (403, True), (409, True), (429, True), (502, False), (307, False),
    (httpx.ReadTimeout('mock'), False), (200, False),
])
def test_only_known_pre_inference_failure_can_retry(path, http_mock, failure, retry):
    sent = []

    def respond(request):
        sent.append(request)
        if len(sent) > 1:
            return httpx.Response(200, json={'items': [success(A[1])]})
        if isinstance(failure, Exception):
            raise failure
        return httpx.Response(failure, headers={'Location': 'http://other.invalid'}, content=b'not-json')

    http_mock(respond)
    first = vision.annotate(path, [A], URL, PROFILE)[A[0]]
    assert len(sent) == 1 and first['state'] == ('failed' if retry else 'unknown')
    again = vision.annotate(path, [A], URL, PROFILE)[A[0]]
    assert again['state'] == ('gbc' if retry else 'unknown')
    with closing(sqlite3.connect(path)) as db:
        assert vision.calls(db) == len(sent) == (2 if retry else 1)


def test_invalid_inputs_never_send(path):
    for targets, url, profile in [([A], URL + '/', PROFILE), ([A], URL, ''), ([], URL, PROFILE),
                                  ([A, (A[0], b'different')], URL, PROFILE)]:
        with pytest.raises(ValueError):
            vision.annotate(path, targets, url, profile)
    with closing(sqlite3.connect(path)) as db:
        assert vision.calls(db) == 0
