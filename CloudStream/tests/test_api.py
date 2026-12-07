import os, tempfile, subprocess, uuid
os.environ['DATA_DIR']=tempfile.mkdtemp()
from fastapi.testclient import TestClient
from app import app
c=TestClient(app)
def test_flow():
    assert c.get('/').status_code==200
    assert c.get('/api/health').json()['status']=='ok'
    user={'username':'demo_'+uuid.uuid4().hex[:8],'password':'testpassword123'}
    r=c.post('/api/register',json=user); assert r.status_code==201,r.text
    assert c.post('/api/register',json=user).status_code==409
    assert c.post('/api/login',json={**user,'password':'wrongpass'}).status_code==401
    h={'Authorization':'Bearer '+c.post('/api/login',json=user).json()['token']}
    with tempfile.TemporaryDirectory() as d:
        p=d+'/test.mp4'; subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=blue:s=160x120:d=1','-c:v','libx264',p],check=True)
        with open(p,'rb') as f: r=c.post('/api/videos',headers=h,data={'title':'Demo'},files={'file':('test.mp4',f,'video/mp4')})
    assert r.status_code==201,r.text
    v=r.json(); assert c.get(v['video']).status_code==200; assert c.get(v['thumbnail']).status_code==200
    assert c.get('/api/videos').json()[0]['id']==v['id']
    path='/api/videos/'+v['id']; assert c.post(path+'/like').status_code==401; assert c.post(path+'/like',headers=h).status_code==201; assert c.post(path+'/like',headers=h).status_code==409
    assert c.post(path+'/comments',headers=h,json={'text':'Nice'}).status_code==201
    assert c.get(path+'/comments').json()[0]['text']=='Nice'
