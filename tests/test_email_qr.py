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

def test_registered_email_only_sends_to_roster_address_and_verification_before_selfie(site):
    s,c,mail=site;t=ticket(s,c)
    payload={'ticket':t,'image':image(),'consent':True}
    assert post(c,'/api/public/checkin',payload).status_code==403
    # Unregistered emails receive no OTP; response must not reveal roster membership.
    unknown=post(c,'/api/public/checkin/request-code',{'ticket':t,'email':'attacker@other.example'})
    assert unknown.status_code==200 and len(mail)==0
    r=post(c,'/api/public/checkin/request-code',{'ticket':t,'email':'  RIYA@COLLEGE.EXAMPLE '})
    assert r.status_code==200,r.text
    assert len(mail)==1 and mail[0][0]=='riya@college.example'
    code=re.search(r'\b\d{6}\b',mail[0][1]).group(0)
    assert post(c,'/api/public/checkin',payload).status_code==403
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':'000000' if code!='000000' else '111111'}).status_code==401
    ok=post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':code})
    assert ok.status_code==200,ok.text
    # Submission identity comes from the ticket and verified email, not caller input.
    completed=post(c,'/api/public/checkin',{**payload,'student_id':'STU004'})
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


def test_unknown_unassigned_emails_never_get_codes_and_ticket_cannot_skip_otp(site):
    s,c,mail=site;t=ticket(s,c)
    for name in ('unknown@college.example','not-on-roster@college.example'):
        r=post(c,'/api/public/checkin/request-code',{'ticket':t,'email':name})
        assert r.status_code==200 and len(mail)==0
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':'123456'}).status_code==401
    assert post(c,'/api/public/checkin',{'ticket':t,'image':image(),'consent':True}).status_code==403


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


def test_teacher_bulk_assigns_only_roster_students_and_emails(site):
    s,c,mail=site
    assert post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'}).status_code==200
    url='/api/workspaces/york-demo/classes/cs101/allowed-emails'
    first=post(c,url,{'csv':'Student ID,Email\nSTU002,riya.updated@college.example\nSTU003,om@college.example\n'})
    assert first.status_code==200,first.text
    assert first.json()=={'ok':True,'submitted':2,'changed':2,'unchanged':0}
    roster=c.get('/api/workspaces/york-demo/learners',params={'class_id':'cs101'}).json()
    values={r['student_code']:r.get('registered_email') for r in roster}
    assert values['STU002']=='riya.updated@college.example'
    assert values['STU003']=='om@college.example'
    again=post(c,url,{'csv':'STU002,riya.updated@college.example\nSTU003,om@college.example'})
    assert again.status_code==200 and again.json()['unchanged']==2
    # The whole batch fails if any ID is not in the teacher's class.
    failed=post(c,url,{'csv':'STU002,another@college.example\nUNKNOWN,new@college.example'})
    assert failed.status_code==400,failed.text
    with s.db() as db:
        row=s.one(db,"SELECT email FROM learner_emails WHERE learner_id='learner-riya'")
        assert row['email']=='riya.updated@college.example'
    # A recipient cannot belong to two distinct students in the workspace.
    collision=post(c,url,{'csv':'STU003,riya.updated@college.example'})
    assert collision.status_code==409
    assert post(c,url,{'csv':'STU002,foo@college.example\nSTU003,foo@college.example'}).status_code==400
    assert post(c,'/api/workspaces/coach-space/classes/cs101/allowed-emails',{'csv':'STU002,bad@example.com'}).status_code in (403,404)
    with s.db() as db:
        event=s.one(db,"SELECT payload FROM audits WHERE event='roster.allowed_emails_imported' ORDER BY rowid DESC LIMIT 1")
        assert event and 'riya.updated@college.example' not in event['payload']


def test_otp_to_previous_recipient_revoked_when_teacher_changes_email(site):
    s,c,mail=site
    t=ticket(s,c)
    r=post(c,'/api/public/checkin/request-code',{'ticket':t,'email':'riya@college.example'})
    assert r.status_code==200 and mail[0][0]=='riya@college.example'
    old_code=re.search(r'\b\d{6}\b',mail[0][1]).group(0)
    assert post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'}).status_code==200
    x=post(c,'/api/workspaces/york-demo/classes/cs101/allowed-emails',{'csv':'STU002,new.riya@college.example'})
    assert x.status_code==200,x.text
    assert post(c,'/api/auth/logout').status_code==200
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':old_code}).status_code==401
    # Requesting a new code still sends exclusively to the newly assigned address.
    fresh=post(c,'/api/public/checkin/request-code',{'ticket':t,'email':'new.riya@college.example'})
    assert fresh.status_code==200 and mail[-1][0]=='new.riya@college.example'
    valid_code=re.search(r'\b\d{6}\b',mail[-1][1]).group(0)
    assert post(c,'/api/public/checkin/verify-code',{'ticket':t,'code':valid_code}).status_code==200


def test_projector_shows_preview_qr_without_enabling_student_checkin(site, monkeypatch):
    s,c,_=site
    monkeypatch.setattr(s, 'SELFIE_CHECKIN_ENABLED', False)
    monkeypatch.setattr(s, 'EMAIL_ENABLED', False)
    assert post(c,'/api/auth/login',{'email':'teacher@attendease.local','password':'Demo123!'}).status_code==200
    status=c.get('/api/sessions/lecture-live/projector-status')
    assert status.status_code==200,status.text
    data=status.json()
    assert data['qr_available'] is True and data['enabled'] is False
    assert data['preview_only'] is True and data['closed'] is False
    qr=c.get('/api/sessions/lecture-live/student-qr.png')
    assert qr.status_code==200 and qr.headers['content-type']=='image/png'
    assert qr.content[:8]==b'\x89PNG\r\n\x1a\n'
    assert c.get('/projector/lecture-live').status_code==200
    post(c,'/api/auth/logout')
    assert c.get('/api/sessions/lecture-live/student-qr.png').status_code==401
    preview=c.get('/api/public/checkin/start',params={'t':s.rotating_qr_token('lecture-live')})
    assert preview.status_code==200,preview.text
    assert preview.json()['preview_only'] is True
    assert 'ticket' not in preview.json()
    assert post(c,'/api/public/checkin/request-code',{'ticket':'fake','email':'riya@example.edu'}).status_code==503
    with s.db() as db:
        assert s.one(db,"SELECT COUNT(*) n FROM checkin_tickets")['n']==0


def test_registered_email_is_mandatory_for_otp(site):
    s,c,mail=site
    t=ticket(s,c)
    assert post(c,'/api/public/checkin/request-code',{'ticket':t,'student_id':'STU002'}).status_code==400
    assert post(c,'/api/public/checkin/request-code',{'ticket':t,'email':'not-an-email'}).status_code==400
    assert mail == []
