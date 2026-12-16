from fastapi.testclient import TestClient
from app.server import create_app


def test_settings_scope_and_activity(tmp_path):
    with TestClient(create_app(tmp_path,testing=True),headers={'X-JJRY':'1'}) as c:
        state=c.get('/api/state').json()
        params=dict(mode='custom',route=state['route'],name='demo',key='test-only-do-not-return',base='http://example.invalid')
        assert c.post('/api/settings',json=params).status_code==422
        r=c.post('/api/settings',json=params|{'base':'http://127.0.0.1:12345/v1'}).raise_for_status()
        assert params['key'] not in r.text and 'demo' in r.json()['model']
        assert c.post('/api/settings',json=params).status_code==409
        t=c.post('/api/stills').raise_for_status().json()
        assert t['results']['A']['ready']==7 and t['results']['B']['ready']==8
        url='/api/tasks/'+t['id']
        assert c.post(url+'/ask',json=dict(rev=1,model=True,route=state['route'],text='只改第二套')).status_code==412
        assert not c.get('/api/activity').json()
        t['config']['B'].update(group='post_id',per_group=1)
        t2=c.post(url+'/edit',json=dict(rev=1,config=t['config'])).raise_for_status().json()
        assert t2['results']['A']==t['results']['A'] and t2['results']['B']['ready']==5
        assert c.get(url).json()['previous']['results']==t['results']
        c.post(url+'/freeze',json=dict(rev=2,lane='B')).raise_for_status()
        assert c.get('/api/activity').json()[0]['action']=='冻结'
        assert c.get('/api/state').json()['calls']==dict(plans=0,vision=0)
