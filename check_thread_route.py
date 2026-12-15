"""Pilot route consent on ephemeral ASGI + SQLite; no worker, profile or network."""
import asyncio
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from unittest.mock import patch

import hub
from check_thread_core import browser, request, uid


async def exercise(owner, member, worker):
    kt = hub.kt_settings
    settings = '/kt/settings'
    site = dict(source='site', enabled=True, share=True, api_key=secrets.token_urlsafe(24))
    await request(owner, '/auth/setup', dict(username='Owner', password=secrets.token_urlsafe(24)))
    invite = await request(owner, '/admin/invites', dict(credits=5))
    await request(member, '/auth/register', dict(username='Member', invite=invite['invite'], password=secrets.token_urlsafe(24)))
    upload = dict(name='sample', jsonl=hub.example_input())
    x, y = [(await request(c, '/asset', upload))['asset'] for c in (owner, member)]

    async def target(client, source):
        state = await request(client, '/state')
        assert site['api_key'] not in str(state) and kt.SITE_URL not in str(state)
        route = state['kt_route']
        assert state['kt_enabled'] == bool(route)
        if not source:
            assert route is None
        else:
            assert set(route) == {'source','id'} and route['source'] == source and re.fullmatch('[0-9a-f]{32}',route['id'])
        return route

    async def blocked(client, form, code=412):
        before = await request(client, '/wallet')
        count = worker.call_count
        with patch.object(hub.wallet, 'reserve', side_effect=AssertionError('unexpected admission')):
            reply = await request(client, '/draft', form, code)
        assert '未发送' in reply['detail'] or code == 422
        assert worker.call_count == count and await request(client, '/wallet') == before

    initial = await target(owner, 'installed')
    await target(member, None)
    sid = (await request(owner, '/state'))['space']
    with patch.object(hub, 'identity', return_value=({'id':sid},'agent')):
        assert 'kt_route' not in hub.state('')
    start = dict(asset=x, engine='kt', text='合成首问', consent=True, conversation=uid(), key=uid(),
                 dialogue=[], parent_key=None, history_consent=False)
    for bad in (None, {}, dict(initial, id='abc'), dict(initial, extra=True)):
        await blocked(owner, dict(start, kt_route=bad), 422)
    await blocked(owner, dict(start, kt_route=dict(initial, source='site')))
    worker.return_value = {'answer':'合成回答'}
    await request(owner, '/draft', start)
    assert 'installed' in worker.call_args.args[0] and worker.call_args.args[-1] == []
    old = dict(start, key=uid(), parent_key=start['key'], text='只用本轮', history_consent=True)
    # A pre-upgrade receipt has no provenance; never infer permission from a refresh.
    with hub.tx() as db:
        turns = json.loads(db.execute('SELECT turns FROM chat_thread').fetchone()[0])
        turns[0].pop('kt_route')
        turns[0].pop('route_bound')
        db.execute('UPDATE chat_thread SET turns=?', (json.dumps(turns),))
    hub.setup()
    await blocked(owner, old)
    assert await target(owner, 'installed') == initial
    bound = dict(old, kt_route=initial, history_consent=False)
    await request(owner, '/draft', bound)
    assert worker.call_args.args[-1] == []
    restored = await request(owner, '/threads/'+start['conversation'])
    assert 'route_bound' not in str(restored) and 'kt_route' not in str(restored)
    follow = dict(old, key=uid(), parent_key=old['key'])
    await blocked(owner, dict(follow, history_consent=False))
    await blocked(owner, {k:v for k,v in follow.items() if k not in ('history_consent','parent_key')})
    legacy = dict(start, key=uid(), conversation=uid())
    await request(owner, '/draft', legacy)
    await request(owner, settings, site)
    await blocked(owner, dict(legacy, key=uid(), parent_key=legacy['key'], history_consent=True))
    await blocked(owner, dict(follow, kt_route=initial))
    shared = await target(member, 'site')
    current = await target(owner, 'site')
    await request(owner, '/draft', dict(follow, kt_route=current, history_consent=False))
    assert worker.call_args.args[0][:2] == (kt.SITE_URL, kt.SITE_MODEL) and worker.call_args.args[-1] == []
    call = dict(start, asset=y, kt_route=shared)
    await request(member, '/draft', call)
    update = dict(call, key=uid(), parent_key=call['key'], history_consent=True)
    await request(owner, settings, dict(site, api_key=secrets.token_urlsafe(24)))
    rotated = await target(member, 'site')
    assert rotated != shared
    await blocked(member, update)
    # Even a stale direct dispatch must fail before decrypting or invoking the worker.
    with patch.object(kt, '_dpapi', side_effect=AssertionError('unexpected decryption')):
        try:
            await kt.plan(hub, sid, 'test', {}, [], route=current)
        except hub.HTTPException as exc:
            assert exc.status_code == 412
        else:
            raise AssertionError('stale route reached worker')

    entered, release = asyncio.Event(), asyncio.Event()
    dispatch = kt.plan
    async def pause(*args, **kwargs):
        entered.set()
        await release.wait()
        return await dispatch(*args, **kwargs)
    with patch.object(kt, 'plan', pause):
        task = asyncio.create_task(request(member, '/draft', dict(update, kt_route=rotated)))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            await request(owner, settings, dict(source='installed', enabled=True), 429)
            assert (await owner.delete(settings)).status_code == 429
            assert await target(member, 'site') == rotated
        finally:
            release.set()
            await task
    assert worker.call_args.args[-1] == [dict(user=start['text'],assistant='合成回答')]
    assert rotated['id'] not in str(worker.call_args)
    assert (await owner.delete(settings)).status_code == 200
    await target(member, None)
    await blocked(member, dict(update, kt_route=rotated, key=uid(), parent_key=update['key']))
    await request(owner, settings, dict(source='installed', enabled=True))
    assert await target(owner, 'installed') != initial
    await blocked(owner, dict(start, conversation=uid(), kt_route=initial, key=uid()))
    hub.RECENT.clear()
    final = await target(owner, 'installed')
    worker.return_value = {'outputs': [[{'op':'limit','per_image':3}]]}
    first = await request(owner, '/draft', dict(start, kt_route=final, key=uid(), conversation=uid()))
    worker.return_value = {'answer':'后续不随旧版发送'}
    await request(owner, '/draft', dict(start, kt_route=final, key=uid(), conversation=first['conversation'],
                                         flow=first['pipeline'], parent_key=first['key'], text='后续提问'))
    fork = dict(start, key=uid(), conversation=uid(), flow=first['pipeline'], history_consent=True,
                fork_from={'conversation':first['conversation'], 'key':first['key']})
    await blocked(owner, fork)
    await request(owner, '/draft', dict(fork, kt_route=final))
    assert worker.call_args.args[-1] == [dict(user=start['text'],assistant=first['message'])]
    print('OK: scoped routes, unknown/legacy/bound history, rotation, no admission on mismatch, slot exclusion, reselection')


async def main():
    os.environ.pop('JJRY_PILOT_ORIGIN', None)
    hub.use_pilot()
    with tempfile.TemporaryDirectory() as root, patch.object(hub.media, 'endpoint', return_value=None), \
            patch.object(hub.kt_settings, '_dpapi', return_value=b'synthetic-only'), \
            patch.object(hub.kt_settings, '_invoke') as worker:
        hub.DB, hub.DATA = Path(root)/'route.sqlite3', Path(root)/'data'
        hub.setup()
        async with browser() as owner, browser() as member:
            await exercise(owner, member, worker)


if __name__ == '__main__':
    asyncio.run(main())
