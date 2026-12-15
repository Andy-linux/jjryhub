"""Offline pilot integration. Run in its own process: python -B check_pilot.py."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import secrets
import sys
from multiprocessing import get_context
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image

import hub
import media

ORIGIN = 'http://127.0.0.1:8783'
ANNOTATE = '/media/annotate-batch'
DENIED = (401, 403)


def request(client, method, path, codes=(200,), **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code in codes, (method, path, response.status_code, codes)
    return response


def get(client, path):
    return request(client, 'GET', path).json()


def post(client, path, body=None):
    return request(client, 'POST', path, json=body).json()


def credentials(name):
    return dict(username=name, password=secrets.token_urlsafe(24))


def enroll(admin, web, login, credits):
    code = post(admin, '/admin/invites', dict(credits=credits))['invite']
    post(web, '/auth/register', dict(login, invite=code))
    state = get(web, '/state')
    assert state['pilot'] and not state['user']['admin'] and not state['kt_enabled']
    assert state['user']['username'] == login['username']
    assert state['remaining'] == state['wallet']['available'] == credits
    return state['space'], code


def balance(web, available, used, held=0, active=0):
    wallet = get(web, '/wallet')
    state = get(web, '/state')
    assert 'history' in wallet and state['remaining'] == available
    for key, value in dict(available=available, used=used, held=held, active=active).items():
        assert wallet[key] == state['wallet'][key] == value, (key, wallet[key], value)


def upload(web, prefix, colors):
    files = []
    for i, color in enumerate(colors):
        image = BytesIO()
        Image.new('RGB', (128, 96), color).save(image, format='PNG')
        files.append(('images', (f'{prefix}-{i}.png', image.getvalue(), 'image/png')))
    return request(web, 'POST', '/media/batch', files=files).json()['asset']


def receipt(data, profile):
    vertex = dict(label='image', vertex_id='', descs=[dict(text='synthetic tile')])
    return dict(graph=dict(vertices=[vertex]), receipt=dict(
        profile=profile, input_sha256=sha256(data).hexdigest(), complete=True))


def images(a, b):
    source = upload(a, 'tile-a', ['red', 'red', 'green', 'blue'])
    other = upload(b, 'tile-b', ['red'])
    assert source != other
    entered, release = Event(), Event()
    calls = []

    def synthetic(previews, profile):
        calls.append(len(previews))
        if len(calls) == 1:
            entered.set()
            assert release.wait(10)
            return [receipt(previews[0], profile), {'error': 'synthetic failure'}]
        return [receipt(data, profile) for data in previews]

    selection = dict(asset=source, lines=[1, 2, 3])
    with patch.object(media, 'provider_many', synthetic):
        request(b, 'POST', ANNOTATE, (404,), json=selection)
        request(b, 'POST', ANNOTATE, (402, 409), json=dict(asset=other, lines=[1]))
        request(a, 'POST', '/media/annotate', (404,), json=dict(asset=source, line=1))
        assert not calls
        with ThreadPoolExecutor(1) as pool:
            work = pool.submit(post, a, ANNOTATE, selection)
            try:
                assert entered.wait(5), 'No dispatch to synthetic GBC'
                balance(a, 1, 0, held=2, active=1)
                balance(b, 0, 0)
                request(a, 'POST', ANNOTATE, (429,), json=dict(asset=source, lines=[4]))
                assert calls == [2]
            finally:
                release.set()
            result = work.result()
        stats = result['stats']
        assert [stats[k] for k in ('generated', 'reused', 'failed', 'charged')] == [1, 1, 1, 1]
        balance(a, 2, 1)
        again = post(a, ANNOTATE, selection)
        assert again['stats']['charged'] == again['stats']['sent'] == 0 and calls == [2]
        balance(a, 2, 1)
        # Use a successful row for the MCP handoff; retain two distinct names in the ZIP.
        saved = result['asset']
        path = f'/media/{saved}/annotations.zip'
        with ZipFile(BytesIO(request(a, 'GET', path).content)) as archive:
            assert archive.namelist() and archive.testzip() is None
            assert b'synthetic tile' in b''.join(archive.read(name) for name in archive.namelist())
        for route in (path, f'/media/{saved}/preview', f'/media/{saved}/graph/1', f'/asset/{saved}/items'):
            request(b, 'GET', route, (404,))
        request(b, 'DELETE', f'/asset/{source}', (404,))
        request(b, 'POST', f'/headless/grants/{saved}', (404,))
        assert 'tile-a' not in request(b, 'GET', '/state').text
    print('PASS GBC no-send, hold, concurrent refusal, partial settlement, cache replay and private ZIP')
    return saved, source, other


def assistant(stack, web):
    server = post(web, '/site/mcp')['config']['mcpServers']['jjryhub']
    assert server['command'] == 'python' and server['args'] == ['-B', 'bridge.py']
    config = server['env']
    assert set(config) == {'JJRY_SITE_URL', 'JJRY_AGENT_TOKEN', 'PYTHONUTF8'}
    assert config['JJRY_SITE_URL'] == ORIGIN
    headers = {'Authorization': 'Bearer ' + config['JJRY_AGENT_TOKEN']}
    return stack.enter_context(TestClient(hub.app, base_url=ORIGIN, headers=headers))


def handoff(a, b, agent, second, asset):
    for path in ('/state', '/wallet', '/admin/users', '/kt/settings'):
        request(agent, 'GET', path, DENIED)
    request(agent, 'POST', ANNOTATE, DENIED, json=dict(asset=asset, lines=[1]))
    grant = f'/headless/grants/{asset}'
    body = dict(batch=asset, lines=[1], outputs=[[]])
    request(agent, 'POST', '/headless/runs', (403,), json=body)
    post(a, grant)
    assert asset in request(agent, 'GET', '/headless/batches').text
    assert asset not in request(second, 'GET', '/headless/batches').text
    request(second, 'POST', '/headless/runs', (403,), json=body)
    pid = post(agent, '/headless/runs', body)['pipeline']
    run = f'/headless/runs/{pid}'
    get(agent, run)
    request(second, 'GET', run, (404,))
    pipe = f'/pipeline/{pid}'
    request(b, 'GET', pipe, (404,))
    assert get(a, pipe)['charge'] == 0
    for _ in range(2):
        assert post(a, pipe + '/approve')['charged'] == 0
    package = post(a, f'/packages/{pid}/out1', {})['package']
    share, download = (f'/packages/{package}/{part}' for part in ('share', 'zip'))
    request(agent, 'GET', download, (403, 404))
    post(a, share)
    assert package in request(agent, 'GET', '/packages').text
    assert package not in request(second, 'GET', '/packages').text
    assert request(agent, 'GET', download).content == request(a, 'GET', download).content
    for client in (b, second):
        request(client, 'GET', download, (404,))
    request(a, 'DELETE', grant)
    request(agent, 'GET', run, (404,))
    request(agent, 'GET', download)
    request(a, 'DELETE', share)
    request(agent, 'GET', download, (403, 404))
    balance(a, 2, 1)
    print('PASS scoped MCP run, free preview/approval/export, independent grant and ZIP withdrawal')


def free_approval(web, asset):
    before = get(web, '/wallet')
    pid = post(web, '/draft', dict(asset=asset, engine='local', text='原样输出'))['pipeline']
    path = '/pipeline/' + pid
    assert get(web, path)['charge'] == 0
    for _ in range(2):
        result = post(web, path + '/approve')
        assert result['charged'] == 0 and result['remaining'] == before['available']
    assert get(web, '/wallet') == before


def mixed_batch(web):
    # Cached success and an unresolved failure from the original batch, new names and a new image.
    source = upload(web, 'renamed', ['green', 'red', 'yellow'])
    body = dict(asset=source, lines=[1, 2, 3])
    with patch.object(media, 'provider_many', side_effect=lambda data, profile: [receipt(x, profile) for x in data]) as calls:
        stats = post(web, ANNOTATE, body)['stats']
        assert [stats[k] for k in ('failed', 'reused', 'generated', 'sent', 'charged')] == [1]*5
        assert calls.call_count == 1 and len(calls.call_args.args[0]) == 1
        replay = post(web, ANNOTATE, body)['stats']
        assert replay['charged'] == replay['sent'] == 0 and replay['failed'] == calls.call_count == 1
    balance(web, 0, 3)
    print('PASS renamed mixed batch: prior failure + cache + one new image, one charge across two submissions')


def hosted(admin, a, b, saved, source, other):
    path = '/kt/settings'
    private = dict(enabled=True, source='installed', share=False)
    secret = secrets.token_urlsafe(36)
    team = dict(enabled=True, source='site', share=True, api_key=secret)
    plan = dict(asset=saved, engine='kt', consent=True, key=str(uuid4()), text='只保留一个标签')
    post(admin, path, private)
    request(admin, 'POST', path, (422,), json=dict(private, share=True))
    assert get(admin, '/state')['kt_enabled'] and not get(a, '/state')['kt_enabled']
    request(a, 'POST', '/draft', (403,), json=plan)
    for method in ('GET', 'DELETE'):
        request(a, method, path, (403,))
    request(a, 'POST', path, (403,), json=team)
    request(a, 'POST', path + '/test', (403,), json=dict(consent=True, key=str(uuid4())))
    assert get(admin, path)['source'] == 'installed'
    entered, release = Event(), Event()

    def invoke(config, text, context, history):
        assert isinstance(config, tuple) and config[-1] == secret
        assert text == plan['text'] and 'tile-a' not in str(context)
        entered.set()
        assert release.wait(10)
        return dict(outputs=[[dict(op='limit', per_image=1)]])

    # The crypto and worker stand-ins only see random, in-memory test values.
    with patch.object(hub.kt_settings, '_dpapi', side_effect=lambda sid, url, value, *args: value), \
            patch.object(hub.kt_settings, '_invoke', side_effect=invoke) as worker:
        assert secret not in str(post(admin, path, team))
        assert secret not in str(get(admin, path))
        assert get(a, '/state')['kt_enabled'] and secret not in str(get(a, '/state'))
        request(a, 'POST', '/draft', (403,), json=dict(plan, consent=False))
        request(b, 'POST', '/draft', (409,), json=dict(plan, asset=other))
        worker.assert_not_called()
        with ThreadPoolExecutor(1) as pool:
            work = pool.submit(post, a, '/draft', plan)
            try:
                assert entered.wait(5), 'No dispatch to synthetic team worker'
                balance(a, 1, 1, held=1, active=1)
                # Distinct backends and spare points: the account concurrency cap must bind.
                request(a, 'POST', ANNOTATE, (429,), json=dict(asset=source, lines=[4]))
            finally:
                release.set()
            assert work.result()['pipeline']
        request(a, 'POST', '/draft', (409,), json=plan)
        assert worker.call_count == 1
        balance(a, 1, 2)
        worker.side_effect = ValueError('synthetic failure')
        request(a, 'POST', '/draft', (502,), json=dict(plan, key=str(uuid4())))
        assert worker.call_count == 2
        balance(a, 1, 2)
        # Isolate the durable hourly cap from the shorter in-memory burst limiter.
        # Two attempts above plus two free dialogue replies must exhaust four admissions.
        with patch.object(hub.kt_settings, 'PLANS_PER_HOUR', 4), patch.dict(hub.RATE_LIMITS, kt=10):
            for kind in ('clarify', 'answer'):
                worker.side_effect = None
                worker.return_value = {kind: 'synthetic reply'}
                reply = post(a, '/draft', dict(plan, dialogue=[], key=str(uuid4())))
                assert reply['kind'] == kind and not reply.get('pipeline')
                balance(a, 1, 2)
            refusal = request(a, 'POST', '/draft', (429,), json=dict(plan, dialogue=[], key=str(uuid4())))
            assert '每小时' in refusal.json()['detail']
            balance(a, 1, 2)
            assert worker.call_count == 4
        print('PASS clarification and answer without pipeline: zero charge, both count toward hourly cap')
        post(admin, path, private)
        assert not get(a, '/state')['kt_enabled']
        request(a, 'POST', '/draft', (403,), json=dict(plan, key=str(uuid4())))
        assert worker.call_count == 4
    print('PASS owner-only connection/key, explicit team access, no-send, cross-model cap, replay and refund')


def exercise(stack):
    def browser():
        return stack.enter_context(TestClient(hub.app, base_url=ORIGIN, headers={'Origin': ORIGIN}))

    admin, a, b, guest = (browser() for _ in range(4))
    assert get(guest, '/auth/status')['pilot']
    post(admin, '/auth/setup', credentials('demo-admin'))
    assert get(admin, '/state')['user']['admin']
    login = credentials('sample-a')
    sid, code = enroll(admin, a, login, 3)
    request(guest, 'POST', '/auth/register', (400, 403, 409), json=dict(credentials('replay'), invite=code))
    other, _ = enroll(admin, b, credentials('sample-b'), 0)
    assert sid != other and 'sample-a' not in request(b, 'GET', '/state').text
    user = f'/admin/users/{sid}'
    adjust = f'/admin/users/{other}/adjust'
    delta = dict(delta=1, key=str(uuid4()))
    for path, body in [('/admin/invites', dict(credits=1)), (adjust, delta),
                       (user + '/status', dict(disabled=True)), (user + '/concurrency', dict(limit=4))]:
        request(a, 'POST', path, (403,), json=body)
    request(a, 'GET', '/admin/users', (403,))
    print('PASS single-use invitations, separate accounts and restricted administration')
    saved, original, source = images(a, b)
    post(admin, adjust, delta)
    request(admin, 'POST', adjust, (200, 409), json=delta)
    request(admin, 'POST', adjust, (409,), json=dict(delta, delta=2))
    balance(b, 1, 0)
    with patch.object(media, 'provider_many', side_effect=lambda data, profile: [receipt(x, profile) for x in data]) as calls:
        selection = dict(asset=source, lines=[1])
        assert post(b, ANNOTATE, selection)['stats']['charged'] == 1
        balance(b, 0, 1)
        hit = post(b, ANNOTATE, selection)
        assert hit['stats']['charged'] == hit['stats']['sent'] == 0 and hit['stats']['reused'] == 1
        with ZipFile(BytesIO(request(b, 'GET', f"/media/{hit['asset']}/annotations.zip").content)) as archive:
            assert b'synthetic tile' in b''.join(archive.read(name) for name in archive.namelist())
        assert calls.call_count == 1
    balance(b, 0, 1)
    print('PASS adjustment replay/conflict and same-image cache isolation at zero balance')
    agent, second = assistant(stack, a), assistant(stack, b)
    handoff(a, b, agent, second, saved)
    free_approval(admin, upload(admin, 'owner', ['orange']))
    free_approval(a, saved)
    free_approval(b, hit['asset'])
    print('PASS owner, member and zero-credit member local approvals twice with unchanged wallets')
    hosted(admin, a, b, saved, original, source)
    mixed_batch(a)
    replacement = assistant(stack, a)
    request(agent, 'GET', '/headless/batches', DENIED)
    get(replacement, '/headless/batches')
    post(admin, user + '/status', dict(disabled=True))
    request(a, 'GET', '/state', DENIED)
    request(replacement, 'GET', '/headless/batches', DENIED)
    get(second, '/headless/batches')
    balance(b, 0, 1)
    post(admin, user + '/status', dict(disabled=False))
    request(a, 'GET', '/state', DENIED)
    request(replacement, 'GET', '/headless/batches', DENIED)
    post(a, '/auth/login', login)
    assert get(a, '/state')['space'] == sid
    print('PASS MCP rotation and durable session/token revocation on disable; peer unaffected')


def temporary_site(root):
    hub.use_pilot()
    hub.DB, hub.DATA = Path(root) / 'review.sqlite3', Path(root) / 'data'
    assert hub.PILOT and hub.PORT == 8783
    hub.setup()


def interrupted(root, owner, member, probe):
    """Child process only: exit after both real HTTP handlers commit their reservations."""
    temporary_site(root)
    with ExitStack() as stack:
        admin, user = [stack.enter_context(TestClient(hub.app, base_url=ORIGIN, headers={'Origin': ORIGIN}))
                       for _ in range(2)]
        post(admin, '/auth/setup', owner)
        state = get(admin, '/state')
        post(admin, '/admin/users/' + state['space'] + '/adjust',
             dict(delta=-state['remaining'], key=str(uuid4())))
        post(admin, '/kt/settings', dict(source='installed', enabled=True, share=False))
        enroll(admin, user, member, 20)
        # Keep the hourly limit unmodified. Permit six consecutive batches without sleeping.
        stack.enter_context(patch.dict(hub.RATE_LIMITS, batch=12, gbc=12))
        stack.enter_context(patch.object(media, 'provider_post', side_effect=AssertionError('unexpected HTTP')))
        with patch.object(media, 'provider_many', side_effect=lambda xs, _: [{'error': 'synthetic'} for x in xs]):
            for i, count in enumerate([20]*5 + [19]):
                aid = upload(user, 'failed', [(j, i, 255) for j in range(count)])
                stats = post(user, ANNOTATE, dict(asset=aid, lines=list(range(1, count+1))))['stats']
                assert stats['failed'] == stats['sent'] == count and stats['charged'] == 0
        balance(user, 20, 0)
        asset = upload(user, 'interrupted', ['red', 'green'])
        entered, release = Event(), Event()

        def stalled(*args):
            entered.set()
            release.wait(12)
            raise AssertionError('child should have exited')

        with patch.object(hub.kt_settings, '_invoke', side_effect=stalled), ThreadPoolExecutor(1) as pool:
            pool.submit(post, admin, '/kt/settings/test', probe)
            try:
                assert entered.wait(5)
                balance(admin, 0, 0, held=0, active=1)
                row = get(admin, '/wallet')['history'][0]
                assert (row['action'], row['result'], row['delta']) == ('deepseek_test', 'held', 0)

                def crash(xs, profile):
                    assert len(xs) == 1
                    balance(user, 19, 0, held=1, active=1)
                    os._exit(73)  # Only the temporary test child, never a server process.

                with patch.object(media, 'provider_many', crash):
                    post(user, ANNOTATE, dict(asset=asset, lines=[1]))
            finally:
                release.set()


def recovery(root, stack):
    owner, member = credentials('admin-test'), credentials('member-test')
    probe = dict(consent=True, key=str(uuid4()))
    child = get_context('spawn').Process(target=interrupted, args=(root, owner, member, probe))
    child.start()
    child.join(40)
    if child.is_alive():
        child.terminate()
        child.join()
        raise AssertionError('temporary child stalled')
    assert child.exitcode == 73, child.exitcode
    temporary_site(root)
    admin, user = [stack.enter_context(TestClient(hub.app, base_url=ORIGIN, headers={'Origin': ORIGIN}))
                   for _ in range(2)]
    for web, auth, action, points in ((admin, owner, 'deepseek_test', 0), (user, member, 'gbc', 20)):
        post(web, '/auth/login', auth)
        balance(web, points, 0)
        history = get(web, '/wallet')['history']
        assert not any(r['result'] == 'held' for r in history)
        assert (history[0]['action'], history[0]['result'], history[0]['delta']) == (action, 'unknown', 0)
    print('PASS process interruption: zero-point probe and paid GBC slots recovered in separate accounts')
    with patch.object(hub.kt_settings, '_invoke', return_value=dict(outputs=[[]])) as worker:
        path = '/kt/settings/test'
        request(admin, 'POST', path, (409,), json=probe)
        for _ in range(2):
            assert post(admin, path, dict(probe, key=str(uuid4())))['ok']
        request(admin, 'POST', path, (429,), json=dict(probe, key=str(uuid4())))
        assert worker.call_count == 2
        balance(admin, 0, 0)
    print('PASS free admin probe: retained request identity and daily 3-attempt limit')
    asset = next(r['id'] for r in get(user, '/state')['assets'] if 'interrupted' in r['name'])
    with patch.object(media, 'provider_many', side_effect=AssertionError('must not resend')) as sender:
        stats = post(user, ANNOTATE, dict(asset=asset, lines=[1]))['stats']
        assert stats['failed'] == 1 and stats['charged'] == stats['sent'] == 0
        refused = request(user, 'POST', ANNOTATE, (429,), json=dict(asset=asset, lines=[2]))
        assert '120' in refused.json()['detail'] and 0 < int(refused.headers['retry-after']) <= 3600
        sender.assert_not_called()
        balance(user, 20, 0)
    print('PASS 119 failures + 1 interrupted: no resend on retry, 121st new image refused after restart')


def main():
    if not __debug__ or hub.SITE:
        raise RuntimeError('Run unoptimized in a fresh process')
    env = {k: v for k, v in os.environ.items() if k in ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATH')}
    env['JJRY_GBC_KEY'] = secrets.token_urlsafe(32)
    with TemporaryDirectory() as root, patch.dict(os.environ, env, clear=True), ExitStack() as stack:
        if sys.argv[1:] == ['--restart']:
            return recovery(root, stack)
        temporary_site(root)
        # TestClient stays inside ASGI. No model process, external HTTP or network credentials.
        guard = stack.enter_context(patch.object(media, 'provider_post', side_effect=AssertionError('unexpected GBC')))
        worker = stack.enter_context(patch.object(hub.kt_settings, '_invoke', side_effect=AssertionError('unexpected model')))
        exercise(stack)
        guard.assert_not_called()
        worker.assert_not_called()
    print('PASS pilot offline integration')


if __name__ == '__main__':
    main()
