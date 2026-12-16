"""Opt-in investigation with bundled examples, temporary DB and local LFM only."""
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.assistant import Planner
from app.local import engines
from app.server import create_app


class Observe(Planner):
    def step(self,messages,**options):
        op = super().step(messages,**options)
        print('LFM',op,flush=True)
        return op


def check(c):
    t = c.post('/api/sample').raise_for_status().json()
    path = '/api/tasks/'+t['id']
    original = t['results']
    questions = ('先查当前结果，第二套哪些图没入选，为什么？','先看标注样本，第一套不动，第二套只取一张')
    plans = 0
    for samples,text in zip((False,True),questions):
        r = c.post(path+'/ask',json=dict(rev=t['rev'],text=text,model=True,samples=samples))
        assert r.is_success, r.json().get('detail')
        t = r.json()
        answer = t['messages'][-1]['text']
        print(text,t['trace'],answer,flush=True)
        calls = c.get('/api/state').json()['calls']
        assert 2 <= calls['plans']-plans <= 3 and calls['vision']==0
        plans = calls['plans']
        assert t['results']==original
        if not samples:
            assert not t.get('proposal') and '检查结果' in t['trace'][0]
            assert 'B 第2张：缺少整图描述标注' in answer and '本地证据' in answer
    assert any('样本' in step for step in t['trace'])
    proposal = t['proposal']
    assert proposal['config']['B']['take']==1 and proposal['results']['A']==original['A']
    after = c.post(path+'/decide',json=dict(rev=t['rev'],accept=True)).raise_for_status().json()
    assert after['results']==proposal['results'] and after['results']['B']['ready']==1
    print('investigation OK',calls,flush=True)


if __name__=='__main__':
    with TemporaryDirectory() as tmp, engines():
        p = Observe('http://127.0.0.1:8792/v1/chat/completions','LiquidAI/LFM3-VL-2B','')
        with TestClient(create_app(Path(tmp),testing=True,planner=p),headers={'X-JJRY':'1'}) as c:
            check(c)
