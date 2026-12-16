"""Opt-in integration, only new local workers and sample input, no personal DB."""
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from zipfile import ZipFile
import json
import time
import sys
from fastapi.testclient import TestClient
from app.local import engines
from app.server import create_app
from app.assistant import Planner


def check(image):
    with TemporaryDirectory() as tmp, engines() as key:
        planner = Planner('http://127.0.0.1:8792/v1/chat/completions','LiquidAI/LFM3-VL-2B','')
        with TestClient(create_app(Path(tmp),testing=True,gbc_key=key,planner=planner),headers={'X-JJRY':'1'}) as c:
            t = c.post('/api/import',files={'files':(image.name,image.read_bytes())}).raise_for_status().json()
            path = '/api/tasks/'+t['id']
            start = time.monotonic()
            for replay in [False,True]:
                t = c.post(path+'/annotate', json=dict(ids=[t['items'][0]['id']],rev=t['rev'])).raise_for_status().json()
                i = t['items'][0]
                print('GBC', round(time.monotonic()-start,2), i['state'], 'annotations', len(i['annotations']), 'reused', i.get('reused'),i['error'],flush=True)
                assert i['state']=='gbc' and i['reused']==replay
            assert c.get('/api/state').json()['calls']['vision']==1
            z = ZipFile(BytesIO(c.get(path+'/annotations.zip').raise_for_status().content))
            assert json.loads(z.read('0001.json'))['receipt']['complete'] is True
            f = c.post(path+'/freeze',json=dict(rev=t['rev'],lane='A',media=True)).raise_for_status().json()
            assert f['ready']==1
            z = ZipFile(BytesIO(c.get('/api/deliveries/'+f['id']+'/zip').raise_for_status().content))
            assert json.loads(z.read('manifest.json'))['items'][0]['observation']=='gbc'
            print('GBC real package + raw receipt OK', flush=True)
            t = c.post('/api/sample').raise_for_status().json()
            check_planner(c, t)


def check_planner(c, t):
            count = c.get('/api/state').json()['calls']['vision']
            path = '/api/tasks/'+t['id']
            for text in ('第一套实体标签，第二套整图描述','第二套只取一张'):
                r = c.post(path+'/ask',json=dict(rev=t['rev'],text=text,model=True))
                if not r.is_success or not r.json().get('proposal'):
                    print('planner FAILED', r.status_code, r.json().get('detail') or r.json()['messages'][-1]['text'])
                    raise AssertionError('Local planner produced no valid preview')
                print('planner',r.json()['proposal']['summary'], flush=True)
                after = c.post(path+'/decide',json=dict(rev=r.json()['rev'],accept=True)).raise_for_status().json()
                assert after['results']['A']==t['results']['A']
                t = after
            assert t['results']['B']['ready']==1 and c.get('/api/state').json()['calls']['vision']==count
            print('real planner OK', c.get('/api/state').json()['calls'])


if __name__=='__main__':
    if sys.argv[1] == '--planner':
        with TemporaryDirectory() as tmp, engines():
            p = Planner('http://127.0.0.1:8792/v1/chat/completions','LiquidAI/LFM3-VL-2B','')
            with TestClient(create_app(Path(tmp),testing=True,planner=p),headers={'X-JJRY':'1'}) as client:
                check_planner(client,client.post('/api/sample').raise_for_status().json())
    else:
        check(Path(sys.argv[1]))
