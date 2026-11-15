"""Roster-bound OTP must succeed before camera upload. No secrets are sent over real networks."""
import base64
import importlib
import io
import re
import sys
from pathlib import Path
from datetime import datetime,timezone,timedelta
import pytest
from fastapi.testclient import TestClient
from PIL import Image

@pytest.fixture
def site(tmp_path,monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB',str(tmp_path/'simple.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED','1')
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED','1')
    monkeypatch.setenv('ATTENDEASE_STUDENT_EMAIL_OTP_REQUIRED','1')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO','0')
    monkeypatch.setenv('ATTENDEASE_PRODUCTION','0')
    monkeypatch.delenv('DATABASE_URL',raising=False)
    monkeypatch.delenv('ATTENDEASE_PILOT_WORKSPACE_ID',raising=False)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    emails=[]
    monkeypatch.setattr(server,'EMAIL_ENABLED',True)
    monkeypatch.setattr(server,'deliver_email_sync',lambda to,subject,body:emails.append((to,body)))
    with server.db() as c:
        c.execute('INSERT INTO learner_emails VALUES (?,?,?)',('learner-riya','york-demo','riya@college.example'))
        c.execute('INSERT INTO learner_emails VALUES (?,?,?)',('learner-sana','york-demo','sana@college.example'))
    with TestClient(server.app) as client:
        yield server,client,emails

def post(c,url,data=None):
    return c.post(url,json=data or {},headers={'X-AttendEase-Request':'1'})

def image():
    out=io.BytesIO();Image.new('RGB',(256,256),(134,144,174)).save(out,'JPEG')
    return 'data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode()

def ticket(s,c):
    r=c.get('/api/public/checkin/start',params={'t':s.rotating_qr_token('lecture-live')})
    assert r.status_code==200,r.text
    return r.json()['ticket']

def test_student_id_only_sends_to_roster_email_and_verification_before_selfie(site):
    s,c,mail=site;t=ticket(s,c)
    payload={'ticket':t,'student_id':'STU002','image':image(),'consent':True}
    assert post(c,'/api/public/checkin',payload).status_code==403
    # Caller-supplied recipient must be ignored.
    r=post(c,'/api/public/checkin/request-code',{'ticket':t,'student_id':'STU002','email':'attacker@other.example'})
    assert r.status_code==200,r.text
    assert len(mail)==1 and mail[0][0]=='riya@college.example'
    code=re.search(r'\b\d{6}\b',mail[0][1]).group(0)
    assert post(c,'/api/public/checkin',payload).status_code==403
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':'000000' if code!='000000' else '111111'}).status_code==401
    ok=post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':code})
    assert ok.status_code==200,ok.text
    wrong=post(c,'/api/public/checkin',{**payload,'student_id':'STU004'})
    assert wrong.status_code==403
    completed=post(c,'/api/public/checkin',payload)
    assert completed.status_code==200,completed.text
    assert completed.json()['status']=='provisional'
    assert post(c,'/api/public/checkin',payload).status_code in (403,409,410)
    # Projector aggregates only; cannot expose individual names or email.
    assert c.get('/api/sessions/lecture-live/projector-status').status_code==401
    login=post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'})
    assert login.status_code==200,login.text
    projected=c.get('/api/sessions/lecture-live/projector-status')
    assert projected.status_code==200
    assert projected.json()['total']==4 and projected.json()['checked_in']==1
    assert 'riya@college.example' not in projected.text
    assert c.get('/projector/lecture-live').status_code==200


def test_unknown_unassigned_ids_never_get_codes_and_ticket_cannot_skip_otp(site):
    s,c,mail=site;t=ticket(s,c)
    for name in ('UNKNOWN','STU003'):
        r=post(c,'/api/public/checkin/request-code',{'ticket':t,'student_id':name})
        assert r.status_code==200 and len(mail)==0
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':'123456'}).status_code==401
    assert post(c,'/api/public/checkin',{'ticket':t,'student_id':'STU003','image':image(),'consent':True}).status_code==403


def test_teacher_can_create_class_and_assign_unique_emails(site):
    s,c,mail=site
    assert post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'}).status_code==200
    new_class=post(c,'/api/workspaces/york-demo/classes',{'title':'Data Structures','code':'DSA001'})
    assert new_class.status_code==200,new_class.text
    cid=new_class.json()['id']
    created=post(c,'/api/workspaces/york-demo/learners',{'name':'Student One','student_code':'X001','class_id':cid,'registered_email':'person.one@college.example'})
    assert created.status_code==200,created.text
    duplicate=post(c,'/api/workspaces/york-demo/learners',{'name':'Student Two','student_code':'X002','class_id':cid,'registered_email':'person.one@college.example'})
    assert duplicate.status_code==409
    r=c.get('/api/workspaces/york-demo/learners',params={'class_id':cid})
    assert r.status_code==200 and len(r.json())==1
    assert r.json()[0]['registered_email']=='person.one@college.example'
    upd=post(c,f'/api/workspaces/york-demo/learners/{created.json()["id"]}/registered-email',{'class_id':cid,'email':'new@college.example'})
    assert upd.status_code==200,upd.text
    assert c.get('/api/workspaces/york-demo/learners',params={'class_id':cid}).json()[0]['registered_email']=='new@college.example'
    assert c.get('/api/workspaces/coach-space/learners',params={'class_id':cid}).status_code==403


def test_expired_classroom_window_disables_qr_and_projector_stats(site):
    s,c,_=site
    with s.db() as db:
        db.execute('UPDATE class_sessions SET ends_at=? WHERE id=?',((datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(),'lecture-live'))
    assert c.get('/api/public/checkin/start',params={'t':s.rotating_qr_token('lecture-live')}).status_code==410
    assert post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'}).status_code==200
    assert c.get('/api/sessions/lecture-live/student-qr.png').status_code==409
    assert c.get('/api/sessions/lecture-live/projector-status').json()['closed'] is True
