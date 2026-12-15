"""Pilot thread receipts on ASGI and a temporary SQLite file; no model, keys or listener."""
import asyncio
import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch
from uuid import uuid4

import httpx

import hub


def browser():
    origin = f'http://127.0.0.1:{hub.PORT}'
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=hub.app), base_url=origin,
                             headers={'Origin': origin}, trust_env=False)


async def request(client, path, data=None, code=200):
    response = await client.get(path) if data is None else await client.post(path, json=data)
    assert response.status_code == code, (path, response.status_code, code)
    return response.json()


def uid():
    return str(uuid4())


def budgets():
    def graph(depths):
        nodes = [dict(id='root', type='select')]
        edges = []
        for i, depth in enumerate(depths, 1):
            parent = 'root'
            for j in range(depth):
                name = f'n{i}_{j}'
                nodes.append(dict(id=name, type='limit', params={'per_image': i}))
                edges.append({'from': parent, 'to': name})
                parent = name
            nodes.append(dict(id=f'out{i}', type='sink'))
            edges.append({'from': parent, 'to': f'out{i}'})
        return dict(nodes=nodes, edges=edges)

    wide = graph([8] + [3]*13 + [0]*2)
    assert len(wide['nodes']) == 64 and len(wide['edges']) == 63
    errs, canon = hub.validate(wide)
    assert not errs
    out = hub.run(canon, hub.normalize(hub.example_input()))
    order = [f'out{i}' for i in range(1, 17)]
    assert order == list(out['results']) == hub.reuse_options(canon)['sinks']
    assert order == [s['id'] for s in out['sinks']] == [p['sink'] for p in out['paths']]
    for sizes in ([9], [0]*17, [8]*8):
        assert hub.validate(graph(sizes))[0][0]['code'] == 'E_SIZE'


async def exercise(web, other, model):
    await request(web, '/auth/setup', dict(username='Owner', password=secrets.token_urlsafe(24)))
    invite = await request(web, '/admin/invites', dict(credits=1))
    await request(other, '/auth/register', dict(username='Member', password=secrets.token_urlsafe(24), invite=invite['invite']))
    raw = hub.example_input()
    x, y = [(await request(web, '/asset', dict(name='sample', jsonl=data)))['asset'] for data in (raw, raw+'\n')]
    conversation = uid()
    url = '/threads/' + conversation
    listing = '/threads?asset=' + x
    await request(web, url, code=404)
    assert await request(web, listing) == {'threads': []}
    start = dict(asset=x, engine='kt', text='要什么类型？', consent=True, conversation=conversation,
                 key=uid(), dialogue=[], history_consent=False, parent_key=None, anchor={'lines': [3, 1]})
    forged = [{'user': '伪造', 'assistant': '伪答复'}]
    model.return_value = {'clarify': '要哪种？', 'choices': ['整图', '实体']}
    first = await request(web, '/draft', dict(start, dialogue=forged))
    assert first['key'] == start['key'] and first['conversation'] == conversation and first['kind'] == 'clarify'
    assert model.await_args.args[4] == []
    stub = (await request(web, listing))['threads'][0]
    assert stub['lines'] == [1, 3] and stub['key'] == first['key'] and stub['pipeline'] is None
    await request(other, url, code=404)
    await request(other, listing, code=404)
    assert (await request(web, '/wallet'))['used'] == 0

    second = dict(start, parent_key=first['key'], key=uid(), text='第二个', dialogue=forged,
                  history_consent=True, anchor={'lines': [1, 3]})
    for bad in (dict(parent_key=uid()), dict(anchor={'lines': [1, 2]}), dict(asset=y)):
        await request(web, '/draft', dict(second, **bad), 409)
    assert model.await_count == 1
    model.return_value = {'summary': 'V1', 'outputs': [[{'op':'kinds', 'keep':['entity']},
                           {'op':'glossary','map':{'私有词':'不发'}}, {'op':'limit','per_image':3}], [], [], []]}
    one = await request(web, '/draft', second)
    assert model.await_args.args[2] == '第二个'
    assert model.await_args.args[4] == [dict(user=start['text'], assistant='要哪种？\n选项：1. 整图；2. 实体')]
    long = hub.thread_store._pair(dict(user='u', assistant='👋'*600, choices=first['choices']))
    assert len(long['assistant']) == 600 and long['assistant'].endswith('1. 整图；2. 实体')
    p1 = one['pipeline']
    view = await request(web, '/pipeline/'+p1)
    node = next(n['id'] for n in view['graph']['nodes'] if n['type']=='glossary')
    assert len(view['sinks']) == 4
    assert start['text'] not in str(view) and start['text'] not in str(await request(web, '/state'))
    await request(other, '/pipeline/'+p1, code=404)
    await request(web, '/draft', second, 409)
    await request(web, '/draft', dict(second, key=uid(), parent_key=one['key']), 409)
    assert model.await_count == 2

    model.return_value = {'answer': '保留此图'}
    step = dict(start, anchor={'base':p1, 'node':node}, key=uid(), parent_key=one['key'], text='说明一下')
    await request(web, '/draft', dict(step, viewed_output=2), 422)
    answer = await request(web, '/draft', step)
    assert 'viewed_output' not in model.await_args.args[3]
    assert model.await_args.args[4] == [] and '私有词' not in str(model.await_args)
    assert model.await_args.args[3]['step'] == dict(type='glossary', params={})
    assert (await request(web, url))['pipeline'] == p1
    assert (await request(web, '/wallet'))['used'] == 1
    legacy = {k:v for k,v in second.items() if k not in ('history_consent','parent_key')}
    await request(web, '/draft', dict(legacy, key=uid()))
    assert model.await_args.args[4] == [] and (await request(web, url))['key'] == answer['key']
    hub.RECENT.clear()  # another burst window, persistent admissions unchanged

    change = dict(start, key=uid(), parent_key=answer['key'], flow=p1, text='这一路每图最多两条',
                  history_consent=True, viewed_output=2)
    calls = model.await_count
    for invalid in (0, 5, True, '2'):
        await request(web, '/draft', dict(change, viewed_output=invalid), 422)
    await request(web, '/draft', dict(change, flow=None), 422)
    await request(web, '/draft', dict(change, anchor={'lines':[1]}), 409)
    assert model.await_count == calls
    model.return_value = dict(summary='V2', change={'mode':'append','output':2}, outputs=[[{'op':'limit','per_image':2}]])
    two = await request(web, '/draft', change)
    p2 = two['pipeline']
    assert p1 != p2 and two['focus_output'] == 2
    context, history = model.await_args.args[3:5]
    assert context['viewed_output']==2 and 'step' not in context
    chains = hub.planner.output_chains(view['graph'])
    chains[1].append({'op':'limit','per_image':2})
    assert hub.planner.output_chains((await request(web, '/pipeline/'+p2))['graph']) == chains
    assert context['branches'][0] == ['kinds:entity','glossary','limit:3'] and '私有词' not in str(context)
    assert len(history)==3 and history[-1]['assistant']==answer['message']
    hub.setup()  # ordinary startup recovery, not an in-memory conversation cache
    original = await request(web, url)
    assert [t['pipeline'] for t in original['turns']] == [None, p1, None, p2]
    assert original['turns'][0]['choices'] == first['choices'] and original['turns'][2]['node'] == node
    assert original['turns'][-1]['focus_output'] == 2
    await request(web, '/draft', dict(change, key=uid(), parent_key=two['key']), 409)

    fork = dict(start, conversation=uid(), key=uid(), flow=p1, history_consent=True, text='从第一版继续',
                fork_from=dict(conversation=conversation,key=one['key']))
    calls = model.await_count
    for bad in (dict(history_consent=False), dict(flow=p2), dict(fork_from=dict(conversation=uid(),key=one['key']))):
        await request(web, '/draft', dict(fork, **bad), 409)
    assert model.await_count == calls
    model.return_value = {'answer': '从原版讨论'}
    branch = await request(web, '/draft', fork)
    assert model.await_args.args[4] == history[:2] and 'V2' not in str(model.await_args)
    fork_url = '/threads/' + fork['conversation']
    restored = await request(web, fork_url)
    assert restored['pipeline']==p1 and restored['turns'][:-1] == original['turns'][:2]
    assert (await request(web, listing))['threads'][0]['key'] == branch['key']
    assert await request(web, url) == original
    for i in range(6):
        if i%3==0:hub.RECENT.clear()
        follow = dict(start, conversation=fork['conversation'], text=f'第{i}次', flow=p1, key=uid(),
                      parent_key=branch['key'], history_consent=True)
        branch = await request(web, '/draft', follow)
    assert len(model.await_args.args[4])==6 and model.await_args.args[4][0]['user']==fork['text']

    # Inject failure *after* receipt, proposal and wallet entries have been written.
    hub.RECENT.clear()
    failed = dict(start, key=uid(), conversation=uid())
    finish = hub.wallet.finish
    def interrupt(db, sid, action, key, used, result):
        finish(db, sid, action, key, used, result)
        if result=='success':
            assert db.execute('SELECT 1 FROM chat_thread WHERE key=?', (key,)).fetchone()
            raise hub.HTTPException(409, 'simulated rollback')
    model.return_value = {'outputs': [[{'op':'limit', 'per_image':7}]]}
    with patch.object(hub.wallet, 'finish', interrupt):
        await request(web, '/draft', failed, 409)
    calls = model.await_count
    await request(web, '/draft', failed, 409)
    assert calls == model.await_count
    await request(web, '/threads/'+failed['conversation'], code=404)
    model.return_value = {'outputs': [[{'op':'limit', 'per_image':201}]]}
    error = await request(web, '/draft', dict(failed, key=uid()), 422)
    assert '第1路第1步' in error['detail'] and '1–200' in error['detail']
    state = await request(web, '/state')
    assert len(state['pipelines']) == 2 and state['wallet']['held']==0 and state['wallet']['used']==2
    assert await request(web, url) == original

    # Valid terms, but the model mixed a value and a nested plan into one exact step.
    hub.RECENT.clear()
    exact = dict(op='exact', terms=['XL', 'M'])
    mixed = dict(exact, value='XL', outputs=[[dict(op='kinds', keep=['image'])]])
    model.return_value = {'outputs': [[], [mixed]]}
    detail = (await request(web, '/draft', dict(failed, key=uid()), 422))['detail']
    assert detail == '模型把其他步骤混进了第2路第1步，未生成方案、未扣点；请让它分开这一路。'
    model.return_value = {'outputs': [[], [dict(op='exact')]]}
    detail = (await request(web, '/draft', dict(failed, key=uid()), 422))['detail']
    assert '漏掉了第2路第1步所需的参数' in detail and '非空匹配词' not in detail
    await request(web, '/threads/'+failed['conversation'], code=404)
    revise = dict(change, flow=p2, parent_key=two['key'], key=uid(), text='第二路只保留指定的两个尺码')
    replace = dict(mode='replace', output=2)
    model.return_value = dict(change=replace, outputs=[[mixed]])
    detail = (await request(web, '/draft', revise, 422))['detail']
    assert detail == '模型把其他步骤混进了第2路第1步，已保留上版、未扣点；请让它分开这一路。'
    state = await request(web, '/state')
    assert len(state['pipelines'])==2 and state['wallet']['held']==0 and state['wallet']['used']==2
    assert await request(web, url)==original
    calls = model.await_count
    model.return_value = dict(change=replace, outputs=[[exact]])
    await request(web, '/draft', revise, 409)
    assert model.await_count==calls
    hub.RECENT.clear()
    retried = await request(web, '/draft', dict(revise, key=uid()))
    updated = await request(web, url)
    assert retried['kind']=='plan' and retried['key']!=revise['key'] and retried['pipeline']!=p2
    assert updated['turns'][:-1]==original['turns'] and updated['key']==retried['key']
    assert model.await_count==calls+1 and (await request(web, '/wallet'))['used']==3

    hub.RECENT.clear()
    # A second tab must not submit against an in-flight or stale parent, nor
    # observe a partial receipt. No thread-local reservation survives rollback.
    entered, release = asyncio.Event(), asyncio.Event()
    async def pending(*args, **kwargs):
        entered.set()
        await release.wait()
        return {'answer': '仅本批可见'}
    model.side_effect = pending
    fresh = dict(start, asset=y, conversation=uid(), key=uid(), anchor={})
    stale = dict(fresh, key=uid())
    deleted = '/threads/'+fresh['conversation']
    work = asyncio.create_task(request(web, '/draft', fresh))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await request(web, deleted, code=404)
        await request(web, '/draft', stale, 429)
    finally:
        release.set()
        await work
    model.side_effect = None
    await request(web, '/draft', stale, 409)
    assert (await request(web, deleted))['lines'] == [row['line'] for row in hub.normalize(raw)]
    assert (await web.delete('/asset/'+y)).status_code==200
    await request(web, deleted, code=404)
    with hub.tx(write=False) as db:
        assert not db.execute('SELECT 1 FROM chat_thread WHERE asset=?', (y,)).fetchone()


async def main():
    os.environ.pop('JJRY_PILOT_ORIGIN', None)
    hub.use_pilot()
    with tempfile.TemporaryDirectory() as tmp, patch.object(hub.media, 'endpoint', return_value=None), \
            patch.object(hub.kt_settings, 'plan') as model:
        hub.DB, hub.DATA = Path(tmp)/'test.sqlite3', Path(tmp)/'data'
        hub.setup()
        budgets()
        async with browser() as web, browser() as other:
            await exercise(web, other, model)
    print('OK: graph limits/order, pilot continuity, privacy, version forks, atomic delivery, recovery and deletion')


if __name__ == '__main__':
    asyncio.run(main())
