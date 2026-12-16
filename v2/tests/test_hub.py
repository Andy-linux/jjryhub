import json
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from app import assistant, store, vision
from app.server import create_app


def client(path, **kwargs):
    return TestClient(create_app(path,testing=True,**kwargs), headers={'X-JJRY':'1'})


def sample(c):
    t = c.post('/api/sample').raise_for_status().json()
    return t, '/api/tasks/'+t['id']


def test_owner_web_session(tmp_path,monkeypatch):
    # Test the actual cookie gate, not the relaxed temporary test-server gate.
    monkeypatch.setattr(store,'HOME',tmp_path)
    app = create_app(tmp_path,gbc_key='')
    with TestClient(app,base_url='http://127.0.0.1:8798') as c:
        assert c.get('/api/state').status_code == 401
        assert c.get('/open/wrong').status_code == 403
        assert c.get('/open/'+app.state.ticket,follow_redirects=False).status_code==307
        assert c.get('/api/state').status_code == 200
        assert c.post('/api/sample',headers={'X-JJRY':'1','Origin':'https://example.com'}).status_code==403
        assert c.get('/api/state',headers={'Authorization':'Bearer fake'}).status_code==401
        assert c.post('/api/sample',headers={'X-JJRY':'1'}).status_code==200


def test_hard_stop_before_setup(monkeypatch):
    def fail(*a,**kw):
        pytest.fail('attempted access before isolation guard')
    monkeypatch.setattr(store.sqlite3,'connect',fail)
    monkeypatch.setattr(Path,'mkdir',fail)
    with pytest.raises(ValueError):
        create_app(store.HOME,testing=True)


def test_unknown_after_interrupted_io(monkeypatch,tmp_path):
    calls = []
    def crash(*args):
        calls.append(1)
        raise RuntimeError('simulated process interruption')
    monkeypatch.setattr(vision,'_batch',crash)
    with client(tmp_path,gbc_key='fixture') as c:
        t,path = sample(c)
        ids = [i['id'] for i in t['items'][:2]]
        with pytest.raises(RuntimeError):
            c.post(path+'/annotate',json=dict(ids=ids,rev=1))
    with client(tmp_path,gbc_key='fixture') as c:
        for rev in [1,2]:
            t = c.post(path+'/annotate',json=dict(ids=ids,rev=rev)).raise_for_status().json()
            assert t['items'][0]['state']=='unknown'
            assert t['results']['A']['rows'][0]['status']=='review'
            assert c.post(path+'/freeze',json=dict(rev=t['rev'],lane='A')).status_code==409
        assert len(calls)==1
        duplicate,path2 = sample(c)
        assert duplicate['items'][0]['state']=='unknown'
        for i in duplicate['items'][:2]:
            form = dict(rev=duplicate['rev'],item_id=i['id'],pending_key=i['pending_key'])
            assert c.post(path2+'/reset',json=form | {'pending_key':'stale'}).status_code==422
            duplicate = c.post(path2+'/reset',json=form).raise_for_status().json()
        current = c.get(path).json()
        assert [i['state'] for i in current['items'][:2]]==['imported','missing']
        assert c.post(path+'/freeze',json=dict(rev=current['rev'],lane='A')).is_success
        assert len(calls)==1


def test_assistant(tmp_path):
    sent=[]
    class Fake:
        label='fixture'
        def step(self,messages):
            sent.append(json.dumps(messages,ensure_ascii=False))
            if len(sent)==1:
                return dict(tool='inspect_result')
            return dict(tool='preview',changes={'A' if len(sent)==2 else 'B':{'take':1}})
    with client(tmp_path,planner=Fake()) as c:
        t,path=sample(c)
        ask = c.post(path+'/ask',json=dict(rev=1,text='第一套不动，第二套只取一张',model=True)).raise_for_status().json()
        assert all('纸船' not in p and 'boat.png' not in p for p in sent)
        assert len(sent)==3 and ask['results']==t['results']
        assert ask['proposal']['results']['B']['ready']==1
        assert c.post(path+'/freeze',json=dict(rev=2,lane='A')).status_code==409
        assert c.post(path+'/decide',json=dict(rev=1,accept=True)).status_code==409
        changed = c.post(path+'/decide',json=dict(rev=2,accept=True)).raise_for_status().json()
        assert changed['results']==ask['proposal']['results'] and changed['results']['A']==t['results']['A']
        assert c.get('/api/state').json()['calls']==dict(plans=3,vision=0)
        assert c.post(path+'/ask',json=dict(rev=3,text='第一套不动，第一套只取1张')).status_code==422
        assert c.post(path+'/ask',json=dict(rev=3,text='只改第二套取1张，第一套取1张')).status_code==422
        for text in ('第二套每帖最多一张','第二套只取 2 张','第一套只要实体标签','第二套只选包含“花束”的图片','第一套去掉水印','第一套实体标签，第二套整图描述'):
            assert assistant._rules(text)
        assert assistant._rules('第二套精确匹配「 XL」')['B']['query']==' XL'


def test_late_planner_cannot_overwrite_edit(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    started, release = Event(), Event()
    class Slow:
        label='fixture'
        def step(self,messages):
            started.set()
            assert release.wait(5)
            return dict(tool='preview',changes={'B':{'take':1}})
    with client(tmp_path,planner=Slow()) as c, ThreadPoolExecutor(1) as worker:
        t,path = sample(c)
        call = worker.submit(c.post,path+'/ask',json=dict(rev=1,text='第二套只取一张',model=True))
        assert started.wait(5)
        t['config']['A']['per_image']=1
        edited = c.post(path+'/edit',json=dict(rev=1,config=t['config'])).raise_for_status().json()
        release.set()
        assert call.result().status_code == 409
        assert c.get(path).json() == edited and edited['rev']==2


def test_new_observation_preserves_original(monkeypatch,tmp_path):
    import hashlib
    def batch(url,profile,key,previews):
        edge = dict(source='',target='c',text='c')
        graph = dict(vertices=[dict(vertex_id='',label='image',descs=[dict(text='图片')],out_edges=[edge],in_edges=[]),
                     dict(vertex_id='c',label='entity',descs=[dict(text='花')],bbox=dict(left=0,right=1,top=0,bottom=1),out_edges=[],in_edges=[edge])])
        return dict(items=[dict(graph=graph,receipt=dict(input_sha256=hashlib.sha256(p).hexdigest(),profile=profile,complete=True)) for p in previews])
    monkeypatch.setattr(vision,'_batch',batch)
    class Plan:
        label='fixture'
        def step(self,messages):
            return dict(tool='preview',changes={'B':{'take':1}})
    with client(tmp_path,gbc_key='fixture',planner=Plan()) as c:
        t,path = sample(c)
        original = t['items'][0]
        t = c.post(path+'/ask',json=dict(rev=1,text='第二套只取一张',model=True)).raise_for_status().json()
        assert t['proposal']['results']['B']['ready']==1
        t = c.post(path+'/annotate',json=dict(rev=t['rev'],ids=[original['id']])).raise_for_status().json()
        assert not t.get('proposal')
        assert c.post(path+'/decide',json=dict(rev=t['rev'],accept=True)).status_code==409
        d = c.post(path+'/freeze',json=dict(rev=t['rev'],lane='A')).raise_for_status().json()
        with ZipFile(BytesIO(c.get('/api/deliveries/'+d['id']+'/zip').content)) as z:
            assert z.read('items/0001.txt').decode()=='花'
            assert json.loads(z.read('manifest.json'))['items'][0]['observation']=='gbc'
        assert t['items'][0]['state']=='gbc'
        with ZipFile(BytesIO(c.get(path+'/annotations.zip').content)) as z:
            assert '纸船' in z.read('sources/0001.json').decode()
            assert '花' in z.read('0001.json').decode()
        assert c.get(path).json()['items'][0]['annotations']!=original['annotations']
