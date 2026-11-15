"""Teacher-only attendance: public rotating QR / authenticated protected selfie review."""
import base64
import importlib
import io
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture
def teacher_site(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB',str(tmp_path/'selfie.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED','1')
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED', '1')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO','0')
    monkeypatch.delenv('DATABASE_URL',raising=False)
    monkeypatch.delenv('ATTENDEASE_PILOT_WORKSPACE_ID',raising=False)
    monkeypatch.setenv('ATTENDEASE_PRODUCTION','0')
    # Regression for the old, non-production synthetic demonstration path only.
    monkeypatch.setenv('ATTENDEASE_STUDENT_EMAIL_OTP_REQUIRED','0')
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        yield server,client


def post(c,url,payload=None):
    return c.post(url,json=payload or {},headers={'X-AttendEase-Request':'1'})


def login(c,email='teacher@attendease.local'):
    r=post(c,'/api/auth/login',{'email':email,'password':'Demo123!'})
    assert r.status_code==200,r.text


def selfie():
    buf=io.BytesIO()
    Image.new('RGB',(320,320),(128,150,180)).save(buf,'JPEG',quality=75)
    return 'data:image/jpeg;base64,'+base64.b64encode(buf.getvalue()).decode()


def get_ticket(s,c):
    token=s.rotating_qr_token('lecture-live')
    return c.get('/api/public/checkin/start',params={'t':token})


def test_no_student_accounts_camera_checkin_provisional(teacher_site):
    s,c=teacher_site
    assert post(c,'/api/auth/login',{'email':'student@attendease.local','password':'Demo123!'}).status_code==403
    assert c.get('/checkin').status_code==200
    assert c.get('/static/checkin.js').status_code==200
    assert c.get('/api/sessions/lecture-live/selfie-checkins').status_code==401
    ticket=get_ticket(s,c)
    assert ticket.status_code==200,ticket.text
    assert ticket.json()['session_title']=='Lecture 02 — Today'
    data={'ticket':ticket.json()['ticket'],'student_id':'STU002','image':selfie(),'consent':True}
    assert post(c,'/api/public/checkin',{**data,'consent':False}).status_code==400
    result=post(c,'/api/public/checkin',data)
    assert result.status_code==200,result.text
    assert result.json()['status']=='provisional'
    assert post(c,'/api/public/checkin',data).status_code==410
    assert c.get('/api/selfie-checkins/test/photo').status_code in (401,404)
    with s.db() as db:
        row=s.one(db,"SELECT * FROM selfie_checkins WHERE session_id=? AND learner_id=?",('lecture-live','learner-riya'))
        assert row['photo_cipher'] and 'data:image' not in row['photo_cipher']
        a=s.one(db,'SELECT * FROM attendance WHERE session_id=? AND learner_id=?',('lecture-live','learner-riya'))
        assert a['status']=='unconfirmed' and a['finalised']==0
    login(c)
    queue=c.get('/api/sessions/lecture-live/selfie-checkins')
    assert queue.status_code==200
    assert queue.json()['provisional']==1
    row=queue.json()['items'][0]
    assert row['student_code']=='STU002'
    url='/api/selfie-checkins/'+row['id']+'/photo'
    res=c.get(url)
    assert res.status_code==200 and res.headers['Content-Type']=='image/jpeg'
    assert res.headers['Cache-Control'].startswith('no-store')
    assert res.content.startswith(b'\xff\xd8')
    post(c,'/api/auth/logout')
    assert c.get(url).status_code==401
    login(c,'coach@attendease.local')
    assert c.get(url).status_code==403


def test_rotating_qr_invalid_and_unknown_ids(teacher_site):
    s,c=teacher_site
    assert c.get('/api/public/checkin/start',params={'t':'nonsense'}).status_code==400
    older=f'AE3:lecture-live:{s.qr_slot()-3}:bad'
    assert c.get('/api/public/checkin/start',params={'t':older}).status_code in (400,410)
    r=get_ticket(s,c)
    assert r.status_code==200
    payload={'ticket':r.json()['ticket'],'student_id':'UNKNOWN','image':selfie(),'consent':True}
    assert post(c,'/api/public/checkin',payload).status_code==403
    payload['student_id']='STU004'
    assert post(c,'/api/public/checkin',payload).status_code==200
    fresh=get_ticket(s,c).json()['ticket']
    assert post(c,'/api/public/checkin',{'ticket':fresh,'student_id':'STU004','image':selfie(),'consent':True}).status_code==409
    # The server does not expose any student roster through the unauthenticated API.
    assert 'roster' not in r.text.lower()


def test_teacher_reviews_flags_and_batch_finalises(teacher_site):
    s,c=teacher_site
    login(c)
    manual=post(c,'/api/sessions/lecture-live/manual',{'learner_id':'learner-om','status':'absent'})
    assert manual.status_code==200,manual.text
    post(c,'/api/auth/logout')
    for student in ('STU003','STU004'):
        t=get_ticket(s,c)
        assert t.status_code==200
        r=post(c,'/api/public/checkin',{'ticket':t.json()['ticket'],'student_id':student,'image':selfie(),'consent':True})
        assert r.status_code==200,r.text
        assert r.json()['status']==('flagged' if student=='STU003' else 'provisional')
    login(c)
    queue=c.get('/api/sessions/lecture-live/selfie-checkins').json()
    assert queue['flagged']==1 and queue['provisional']==1
    flag=next(x for x in queue['items'] if x['student_code']=='STU003')
    no_reason=post(c,f"/api/selfie-checkins/{flag['id']}/review",{'decision':'confirm','reason':''})
    assert no_reason.status_code==400
    approved=post(c,f"/api/selfie-checkins/{flag['id']}/review",{'decision':'confirm','reason':'Teacher verified identity in person'})
    assert approved.status_code==200,approved.text
    assert post(c,f"/api/selfie-checkins/{flag['id']}/review",{'decision':'confirm','reason':'again'}).status_code==409
    assert post(c,'/api/sessions/lecture-live/selfie-finalize').status_code==409
    # Move end to past for deterministic teacher-controlled finalisation.
    with s.db() as db:
        db.execute('UPDATE class_sessions SET ends_at=? WHERE id=?',((datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(timespec='seconds'),'lecture-live'))
    result=post(c,'/api/sessions/lecture-live/selfie-finalize')
    assert result.status_code==200,result.text
    assert result.json()['confirmed']==1
    with s.db() as db:
        unflagged=s.one(db,"SELECT status,finalised FROM attendance WHERE session_id='lecture-live' AND learner_id='learner-sana'")
        assert unflagged=={'status':'present','finalised':1}
    assert post(c,'/api/sessions/lecture-live/selfie-finalize').json()['confirmed']==0


def test_selfie_retention_and_security(teacher_site):
    s,c=teacher_site
    token=get_ticket(s,c).json()['ticket']
    assert post(c,'/api/public/checkin',{'ticket':token,'student_id':'STU002','image':selfie(),'consent':True}).status_code==200
    login(c)
    item=c.get('/api/sessions/lecture-live/selfie-checkins').json()['items'][0]
    with s.db() as db:
        db.execute('UPDATE selfie_checkins SET expires_at=? WHERE id=?',('2020-01-01T00:00:00+00:00',item['id']))
    photo=c.get('/api/selfie-checkins/'+item['id']+'/photo')
    assert photo.status_code==410
    with s.db() as db:
        assert s.one(db,'SELECT photo_cipher FROM selfie_checkins WHERE id=?',(item['id'],))['photo_cipher']==''
    # Reject cross-site POSTs and missing request headers.
    assert c.post('/api/public/checkin',json={}).status_code==403
    assert c.post('/api/public/checkin',json={},headers={'X-AttendEase-Request':'1','Origin':'https://evil.invalid'}).status_code==403


def test_finalized_corrections_require_admin_and_audit(teacher_site):
    s,c=teacher_site
    login(c)
    assert post(c,'/api/sessions/lecture-old/manual',{'learner_id':'learner-riya','status':'absent'}).status_code==409
    assert post(c,'/api/attendance/lecture-old/learner-riya/amend',
                {'status':'absent','reason':'A teacher corrected the roster after review'}).status_code==403
    post(c,'/api/auth/logout')
    login(c,'admin@attendease.local')
    result=post(c,'/api/attendance/lecture-old/learner-riya/amend',
                {'status':'late','reason':'Formal correction with documented evidence'})
    assert result.status_code==200,result.text
    with s.db() as db:
        record=s.one(db,"SELECT status,source,finalised FROM attendance WHERE session_id='lecture-old' AND learner_id='learner-riya'")
        assert record=={'status':'late','source':'admin_amendment','finalised':1}
        aud=s.one(db,"SELECT event FROM audits WHERE workspace_id='york-demo' ORDER BY rowid DESC LIMIT 1")
        assert aud['event']=='attendance.amended'
