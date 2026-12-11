import random
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
from app.learning import generate, adapt, placement, OPS

def test_learning():
    rng=random.Random(12)
    for op in OPS:
        for level in range(1,6):
            for _ in range(30):
                a,b,c=generate(op,level,rng)
                assert c=={'add':a+b,'sub':a-b,'mul':a*b,'div':a//b}[op]
                assert c>=0
                if op=='div': assert b>0 and a%b==0
    assert adapt(2,'1110',True)==(3,'')
    assert adapt(3,'1000',False)==(2,'')
    assert adapt(5,'1111',True)==(5,'')
    assert placement([(1,True),(3,True),(5,False)])==4
    assert placement([(1,False),(3,True),(5,True)])==1

def solve(expression):
    a,op,b=expression.split();a=int(a);b=int(b)
    return {'+':a+b,'−':a-b,'×':a*b,'÷':a//b}[op]

def test_full_flow(tmp_path):
    settings=Settings(database_url=f'sqlite:///{tmp_path}/test.db',production=False,resend_api_key='',email_from='')
    app=create_app(settings)
    with TestClient(app) as c:
        assert c.get('/health').json()=={'status':'ok'}
        assert c.get('/api/me').status_code==401
        assert c.post('/api/register',json={'name':'Саша','email':'sasha@example.com','password':'correct horse'}).status_code==200
        assert c.post('/api/next',json={'mode':'train'}).status_code==409
        for i in range(12):
            q=c.post('/api/next',json={'mode':'diagnostic'}).json()
            assert 'expected' not in q
            assert q==c.post('/api/next',json={'mode':'diagnostic'}).json()
            r=c.post('/api/answer',json={'id':q['id'],'answer':solve(q['expression'])}).json()
            assert r['correct'] is None
            assert r['finished']==(i==11)
            if i<11: assert r['profile']['correct'] is None
            assert c.post('/api/answer',json={'id':q['id'],'answer':0}).status_code==409
        assert r['profile']['level']==5
        for i in range(5):
            q=c.post('/api/next',json={'mode':'train','op':'add'}).json()
            r=c.post('/api/answer',json={'id':q['id'],'answer':-1}).json()
            assert r['correct'] is False
        assert r['level_after']==4
        for i in range(5):
            q=c.post('/api/next',json={'mode':'train','op':'add'}).json()
            r=c.post('/api/answer',json={'id':q['id'],'answer':solve(q['expression'])}).json()
        assert r['level_after']==5
        q=c.post('/api/next',json={'mode':'train','op':'mul'}).json()
        assert c.post('/api/logout',json={}).status_code==200
        assert c.post('/api/login',json={'email':'sasha@example.com','password':'wrong'}).status_code==401
        assert c.post('/api/register',json={'name':'Боб','email':'bob@example.com','password':'correct horse'}).status_code==200
        assert c.post('/api/answer',json={'id':q['id'],'answer':0}).status_code==404
        assert c.post('/api/logout',json={}).status_code==200
        assert c.post('/api/login',json={'email':'SASHA@example.com','password':'correct horse'}).status_code==200
        assert c.get('/api/me').json()['attempts']==22
        assert len(c.get('/api/history').json())==22
        assert c.post('/api/next',json={'mode':'train','op':'mul'}).json()==q
        assert c.post('/api/logout',json={},headers={'origin':'https://evil.example'}).status_code==403
    with TestClient(create_app(settings)) as c:
        assert c.post('/api/login',json={'email':'sasha@example.com','password':'correct horse'}).status_code==200
        assert c.get('/api/me').json()['attempts']==22

def test_verification(tmp_path,monkeypatch):
    from itsdangerous import URLSafeTimedSerializer
    import app.main as module
    sent=[]
    monkeypatch.setattr(module,'send_verification',lambda settings,user:sent.append(user.id))
    settings=Settings(database_url=f'sqlite:///{tmp_path}/email.db',production=False,secret_key='x'*40,resend_api_key='test',email_from='test@example.com')
    with TestClient(create_app(settings)) as c:
        p=c.post('/api/register',json={'name':'Тест','email':'test@example.com','password':'12345678'}).json()['profile']
        assert p['verification_required'] and len(sent)==1
        assert c.post('/api/next',json={'mode':'diagnostic'}).status_code==403
        token=URLSafeTimedSerializer(settings.secret_key,salt='email-v1').dumps({'id':sent[0],'email':'test@example.com'})
        assert c.get('/verify',params={'token':token},follow_redirects=False).headers['location']=='/?verify=ok'
        assert not c.get('/api/me').json()['verification_required']
        assert c.post('/api/next',json={'mode':'diagnostic'}).status_code==200
