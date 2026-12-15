"""Planner regression: synthetic annotations, in-process Hub, no provider or network."""
import json
import os
import secrets
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

import hub
import planner as p


ENTITY = dict(op='kinds', keep=['entity'])
LIMIT = dict(op='limit', per_image=1)
PRIVATE = dict(op='glossary', map={'old': 'private', 'private': 'locked'})
EXACT = dict(op='exact', terms=['M', 'XL'])


def reject(fn, *args):
    try:
        fn(*args)
    except ValueError as exc:
        return str(exc)
    raise AssertionError('accepted invalid proposal')


def prompts():
    initial = p.prompt_for({'count': 3}, chat=True)
    assert initial == p.CHAT_PROMPT and p.prompt_for(None, chat=False) == p.PROMPT
    assert 'change' not in initial and 'anchor.step' not in initial
    assert all(word not in initial for word in ('杯', 'XL', '"M"', '尺码', 'sizes'))
    assert 'change' in p.prompt_for({'branches': [[]]})
    assert 'anchor.viewed_output' in p.prompt_for({'branches': [[]], 'viewed_output': 1})
    assert '追加到选中出口' in p.prompt_for({'step': {'type': 'sink'}})
    assert '替换选中步骤' in p.prompt_for({'step': {'type': 'limit'}}, chat=False)
    print('PASS neutral first-draft prompt; scope-specific branch, focus and step instructions')


def replies():
    for outputs in ([[ENTITY, EXACT]], [ENTITY, EXACT], ENTITY):
        reply = p.decode_reply('```JSON\n' + json.dumps(dict(outputs=outputs)) + '\n```')
        _, plan = p.chat_response(reply)
        assert plan['outputs'] == ([[ENTITY]] if outputs == ENTITY else [[ENTITY, EXACT]])
    answer = '不算。XXL 不是整条相等。'
    message, plan = p.chat_response(p.decode_reply(answer))
    assert message['kind'] == 'answer' and message['message'] == answer and plan is None
    reject(p.decode_reply, answer, False)
    reject(p.chat_response, dict(outputs=[[LIMIT]]), (), '先别做，只回答')
    for raw in ('', '   ', '```json\n{}', '{}{}', '[{}]', 'outputs: 123', '"answer": 1',
                '{"outputs":[[]]', '回复：{"outputs":[[]]}', '{"outputs":[{}]}', '```\nnot json\n```',
                '{"outputs":[[]],"outputs":[[]]}', '{"answer":"\\ud800"}', '{"x":NaN}',
                '{"outputs":[[{"op":"limit","per_image":3,"per_image":2}]]}'):
        reject(p.decode_reply, raw)
    for spec in ({}, dict(answer='好', clarify='要几路'), dict(answer='好', outputs=[[]]),
                 dict(outputs=[[]], tools=[]), dict(outputs=[]), dict(outputs=[[], ENTITY])):
        reject(p.chat_response, spec)
    for op in ('approve', 'kinds.keep', 'vision.recheck', 'sink'):
        assert '第2路第1步' in reject(p.compile_graph, dict(outputs=[[], [dict(op=op)]]))
    print('PASS one chain / fenced / natural answers; mixed, malformed and unauthorized rejected')


def revisions():
    branches = [[ENTITY, PRIVATE], [ENTITY], [ENTITY, EXACT], [LIMIT]]
    saved = json.dumps(branches)
    def revise(mode, chain, **where):
        spec = dict(change=dict(mode=mode, **where))
        if chain is not None:
            spec['outputs'] = [chain]
        message, result = p.chat_response(spec, branches)
        return message['focus_output'], p.output_chains(p.compile_graph(result))
    assert revise('add', [LIMIT], output=1) == (5, branches + [[ENTITY, PRIVATE, LIMIT]])
    assert revise('add', []) == (5, branches + [[]])
    assert revise('remove', None, output=4) == (3, branches[:3])
    assert revise('append', [EXACT], output=4) == (4, branches[:3] + [[LIMIT, EXACT]])
    assert revise('replace', [EXACT], output=2) == (2, branches[:1] + [[EXACT]] + branches[2:])
    for chain in ([], [LIMIT]):
        assert revise('step', chain, output=3, step=1) == (3, branches[:2] + [chain + [EXACT], [LIMIT]])
    for bad in (dict(mode='append', output=True), dict(mode='step', output=1, step=0),
                dict(mode='replace', output=5), dict(mode='remove', output=2), dict(mode='add', extra=1)):
        reject(p.chat_response, dict(change=bad, outputs=[[LIMIT]]), branches)
    reject(p.chat_response, dict(change=dict(mode='remove', output=1)), branches[:1])
    for extra in ({}, dict(change=dict(mode='reset'))):
        full = dict(outputs=[[EXACT], []], **extra)
        for request in ('修改一下', '别全部重做，只改第4路', '全部重做？'):
            msg, result = p.chat_response(full, branches, request)
            assert result is None and msg['kind'] == 'clarify'
        assert p.chat_response(full, branches, '请全部重做')[1] == dict(outputs=full['outputs'])
    assert saved == json.dumps(branches)
    print('PASS append, replace, add, clone, remove, step splice, explicit reset and clarification')


def delivery_counts():
    one = dict(outputs=[[]])
    def pilot(text, spec=one, branches=()):
        return p.chat_response(spec, branches, text, validate_plan=hub.validate)
    for text, count in [('整理为两份', 2), ('输出 3 路，每路最多4条', 3), ('分为十路', 10),
                        ('按前文分类分别出六路', 6), ('分别做成十六份预览', 16), ('把这５份一起做成预览', 5)]:
        msg, plan = pilot(text, dict(one, summary='已完成'))
        assert plan is None and msg['kind'] == 'clarify' and '已完成' not in msg['message']
        assert f'{count} 份' in msg['message'] and '1 份' in msg['message']
        assert pilot(text, dict(outputs=[[]]*count))[1]['outputs'] == [[]]*count
    assert pilot('输出一份', dict(outputs=[[], []]))[1] is None
    assert pilot('分成17份')[0]['choices'] == []
    for text in ('原样交付', '输出第4路', '整理前四张', '输出4条', '三路中只改一路', '把四份合成一份',
                 '整理四份文件', '最多输出三路', '输出2至4份', '命中“4路”标签', '命中“输出4路”',
                 '分三份或四份', '先输出两路，再输出三路', '输出三路？'):
        assert pilot(text)[1] == one, text
    assert p.chat_response(one, request='输出三份')[1] == one
    assert pilot('输出三份', dict(answer='可以讨论。'))[0]['kind'] == 'answer'
    assert pilot('输出三份', dict(change=dict(mode='add'), **one), [[]])[1]['outputs'] == [[], []]
    for extra in ({}, dict(change=dict(mode='reset'))):
        msg, plan = pilot('全部重做，输出三份', dict(one, **extra), [[], []])
        assert plan is None and '3 份' in msg['message']
        assert pilot(msg['choices'][0], dict(outputs=[[]]*3), [[], []])[1]['outputs'] == [[]]*3
    for bad in (dict(one, answer='好'), dict(one, tools=[]), dict(outputs=[[dict(op='approve')]]),
                dict(outputs=[[dict(EXACT, outputs=[[]])]]), dict(outputs=[[]]*17)):
        reject(pilot, '分成三份', bad)
    print('PASS delivery totals, raw outputs, exclusions, full resets and reject invalid plans first')


def budgets():
    chains = [[dict(op='limit', per_image=i)] for i in range(1, 17)]
    graph = p.compile_graph(dict(outputs=chains))
    errors, canon = hub.validate(graph)
    assert not errors and p.output_chains(canon) == chains
    assert hub.reuse_options(canon)['sinks'] == [f'out{i}' for i in range(1, 17)]
    assert '第10路第1步' in p.graph_location(graph, next(e['from'] for e in graph['edges'] if e['to'] == 'out10'))
    edited = p.anchored_graph(dict(outputs=[[EXACT]]), base=canon, node='out10')
    assert p.output_chains(edited) == chains[:9] + [chains[9] + [EXACT]] + chains[10:]
    reject(p.compile_graph, dict(outputs=chains + [[]]))
    reject(p.compile_graph, dict(outputs=[[LIMIT] * 9]))
    full = [chain * 8 for chain in chains[:7]]
    graph = p.compile_graph(dict(outputs=full))
    assert len(graph['nodes']) == 64 and len(graph['edges']) == 63 and not hub.validate(graph)[0]
    reject(p.compile_graph, dict(outputs=full + [[]]))
    reject(p.anchored_graph, dict(outputs=[[EXACT]]), None, graph, 'out1')
    graph = p.compile_graph(dict(outputs=full[:1]))
    assert '第1路' in reject(p.anchored_graph, dict(outputs=[[EXACT]]), None, graph, 'out1')
    print('PASS 16 lanes, out10 order and patch, 8 steps, 64 nodes / 63 edges')


class Replay:
    def __init__(self):
        self.calls = []

    async def jjry_plan(self, text, context, history):
        self.calls.append((text, context, history))
        return self.reply


def integrated(root):
    hub.DB, hub.DATA = root/'planner.sqlite3', root/'data'
    hub.setup()
    _, owner, agent = hub.issue()
    model = Replay()
    headers = {'Authorization': 'Bearer ' + owner}
    with patch.object(hub, 'KT_MODEL', model), TestClient(hub.app, base_url='http://127.0.0.1', headers=headers) as c:
        annotations = [dict(kind='entity', text=t) for t in ('old', 'XL', 'XXL', 'M', 'XL ', 'XL')]
        row = json.dumps(dict(annotations=annotations + [dict(kind='image', text='XL')]))
        asset = c.post('/asset', json=dict(name='测试', jsonl=row+'\n'+row)).raise_for_status().json()['asset']
        form = dict(asset=asset, engine='kt', consent=True, dialogue=[], anchor=dict(lines=[1]))
        def draft(request, reply, status=200):
            model.reply = json.dumps(reply) if isinstance(reply, dict) else reply
            before = len(model.calls)
            response = c.post('/draft', json=dict(form, text=request))
            assert response.status_code == status and len(model.calls) == before+1, response.text
            return response.json()
        def read(pid):
            return c.get('/pipeline/'+pid).raise_for_status().json()
        text = '请解释精确匹配'
        reply = draft(text, '只保留整条相同的标注。')
        assert reply['kind'] == 'answer' and 'pipeline' not in reply
        form['dialogue'] = [dict(user=text, assistant=reply['message'])]
        branches = [[ENTITY, PRIVATE], [ENTITY], [], [ENTITY, EXACT]] + [[LIMIT]] * 8
        first = read(draft('分开交付', dict(outputs=branches))['pipeline'])
        assert model.calls[-1][-1] == form['dialogue']
        assert list(first['results']) == [f'out{i}' for i in range(1, 13)] == [x['sink'] for x in first['paths']]
        assert [a['text'] for a in first['results']['out4'][0]['annotations']] == ['XL', 'M', 'XL']
        form['flow'] = first['pipeline']
        change = dict(mode='append', output=4)
        draft_reply = draft('只改第四路', dict(change=change, outputs=[LIMIT]))
        assert draft_reply['focus_output'] == 4 and 'private' not in str(model.calls)
        second = read(draft_reply['pipeline'])
        assert len(second['results']) == 12 and second['stats']['vision_calls'] == 0
        for sink, rows in first['results'].items():
            if sink != 'out4':
                assert rows == second['results'][sink]
        assert [a['text'] for a in second['results']['out4'][0]['annotations']] == ['XL']
        errors = draft('再改第四路', dict(change=change, outputs=[[dict(op='limit', per_image=True)]]), 422)['errors']
        assert errors[0]['code'] == 'E_PARAM'
        assert len(c.get('/state').json()['pipelines']) == 2 and read(first['pipeline']) == first
        # Legacy non-Pilot clients can still submit a full graph after a short answer.
        with patch.dict(hub.RATE_LIMITS, kt=5):
            category = dict(op='category', terms=['XL'], value='尺码')
            legacy = draft('给商品归类', dict(outputs=[[category]]))
        assert legacy['kind'] == 'plan' and '品类：尺码' in str(read(legacy['pipeline'])['results']['out1'])
        assert read(first['pipeline']) == first
        pid = second['pipeline']
        assert c.get(f'/download/{pid}/out4').status_code == 403
        c.post(f'/pipeline/{pid}/approve').raise_for_status()
        exported = c.get(f'/download/{pid}/out4').raise_for_status().text.splitlines()
        assert len(exported) == 1 and [a['text'] for a in json.loads(exported[0])['annotations']] == ['XL']
        result = c.post('/headless/runs', headers={'Authorization': 'Bearer '+agent},
                        json=dict(outputs=[[]]*16, lines=[1])).raise_for_status().json()
        assert list(result['results']) == [f'out{i}' for i in range(1,17)] and result['charged'] == 0
        print('PASS temporary Hub: ordinary answer, history replay, preview 12, change only #4, invalid parameter, version preservation, export and headless 16')


def pilot_replay(root):
    os.environ.pop('JJRY_PILOT_ORIGIN', None)
    hub.use_pilot()
    hub.DB, hub.DATA = root/'pilot.sqlite3', root/'data'
    origin = f'http://127.0.0.1:{hub.PORT}'
    with patch.object(hub.media, 'endpoint', return_value=None), patch.object(hub.kt_settings, 'plan') as model, \
            TestClient(hub.app, base_url=origin, headers={'Origin': origin}) as web:
        hub.setup()
        web.post('/auth/setup', json=dict(username='Owner', password=secrets.token_urlsafe(24))).raise_for_status()
        row = json.dumps(dict(annotations=[dict(kind='entity', text=t) for t in ('a', 'b', 'a')]))
        asset = web.post('/asset', json=dict(name='sample', jsonl=row)).raise_for_status().json()['asset']
        form = dict(asset=asset, engine='kt', consent=True, conversation=str(uuid4()), dialogue=[],
                    parent_key=None, history_consent=True)
        history = []
        def turn(text, proposal):
            model.return_value = p.decode_reply(json.dumps(proposal))
            reply = web.post('/draft', json=dict(form, key=str(uuid4()), text=text)).raise_for_status().json()
            assert model.await_count == len(history)+1 and model.await_args.args[4] == history
            form['parent_key'] = reply['key']
            answer = reply['message'] + ('\n选项：1. ' + reply['choices'][0] if reply['choices'] else '')
            history.append(dict(user=text, assistant=answer))
            return reply
        turn('想分四份：原样、第一条、只留 a、只留 b。先别做，只解释前两份。', dict(answer='全部与首条。'))
        turn('筛词要整条相等，保留重复，先不做。', dict(answer='保留所有相等项。'))
        with patch.object(hub, 'run', side_effect=AssertionError):
            reply = turn('按前面的要求，把这四份一起做成私有预览吧。', dict(outputs=[[]]))
        assert reply['kind'] == 'clarify' and 'pipeline' not in reply and '已' not in reply['message']
        assert '4 份' in reply['message'] and '1 份' in reply['message']
        url = '/threads/' + form['conversation']
        thread = web.get(url).raise_for_status().json()
        assert [t['kind'] for t in thread['turns']] == ['answer', 'answer', 'clarify'] and thread['pipeline'] is None
        state = web.get('/state').raise_for_status().json()
        assert not state['pipelines'] and state['wallet']['used'] == state['wallet']['held'] == 0
        outputs = [[], [LIMIT], [dict(op='exact', terms=['a'])], [dict(op='exact', terms=['b'])]]
        assert len(reply['choices']) == 1 and p._delivery_count(reply['choices'][0]) == 4
        fixed = turn(reply['choices'][0], dict(outputs=outputs))
        assert web.get(url).json()['pipeline'] == fixed['pipeline']
        results = web.get('/pipeline/'+fixed['pipeline']).raise_for_status().json()['results']
        assert [''.join(a['text'] for a in rows[0]['annotations']) for rows in results.values()] == ['aba','a','aa','b']
        wallet = web.get('/wallet').json()
        assert wallet['used'] == 1 and wallet['held'] == 0
        print('PASS Pilot replay: 2 answers, 4 vs 1 clarified without run or charge, corrected preview charged once')


if __name__ == '__main__':
    prompts()
    replies()
    revisions()
    delivery_counts()
    budgets()
    # Restore the unstarted ASGI stack so Pilot can install its own middleware.
    with TemporaryDirectory() as tmp, patch.object(hub.app, 'middleware_stack', None):
        integrated(Path(tmp))
    with TemporaryDirectory() as tmp:
        pilot_replay(Path(tmp))
