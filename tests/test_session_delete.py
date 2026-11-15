"""Teachers can remove accidental duplicate empty attendance sessions without erasing history."""
import importlib
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path / 'sessions.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED', '1')
    monkeypatch.setenv('ATTENDEASE_PRODUCTION', '0')
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED', '0')
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('ATTENDEASE_PILOT_WORKSPACE_ID', raising=False)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        yield server, client


def req(client, path, data=None, method='POST'):
    return client.request(method,path,json=data or {},headers={'X-AttendEase-Request':'1'})


def login(client, email):
    response=req(client,'/api/auth/login',{'email':email,'password':'Demo123!'})
    assert response.status_code==200,response.text


def create(client,offset=90):
    start=(datetime.now(timezone.utc)+timedelta(minutes=offset)).isoformat(timespec='seconds')
    response=req(client,'/api/workspaces/york-demo/sessions',{'class_id':'cs101','title':'Duplicate mistake','starts_at':start,'duration_min':60})
    assert response.status_code==200,response.text
    return response.json()['id'],start


def test_teacher_removes_empty_session_and_preserves_audit(site):
    s,c=site
    login(c,'teacher@attendease.local')
    sid,_=create(c)
    assert any(x['id']==sid for x in c.get('/api/workspaces/york-demo/sessions').json())
    response=req(c,f'/api/sessions/{sid}',method='DELETE')
    assert response.status_code==200,response.text
    assert all(x['id']!=sid for x in c.get('/api/workspaces/york-demo/sessions').json())
    assert c.get(f'/api/sessions/{sid}').status_code==410
    with s.db() as db:
        assert s.one(db,'SELECT state FROM class_sessions WHERE id=?',(sid,))['state']=='cancelled'
        assert s.one(db,'SELECT COUNT(*) n FROM audits WHERE event=? AND workspace_id=?',('session.deleted','york-demo'))['n']==1


def test_duplicate_window_rejected(site):
    s,c=site
    login(c,'teacher@attendease.local')
    sid,start=create(c,150)
    duplicate=req(c,'/api/workspaces/york-demo/sessions',{'class_id':'cs101','title':'Second copy','starts_at':start,'duration_min':60})
    assert duplicate.status_code==409,duplicate.text
    assert req(c,f'/api/sessions/{sid}',method='DELETE').status_code==200
    recreated=req(c,'/api/workspaces/york-demo/sessions',{'class_id':'cs101','title':'Replacement','starts_at':start,'duration_min':60})
    assert recreated.status_code==200,recreated.text


def test_existing_attendance_cannot_be_deleted(site):
    s,c=site
    login(c,'teacher@attendease.local')
    sid,_=create(c,180)
    marked=req(c,f'/api/sessions/{sid}/manual',{'learner_id':'learner-riya','status':'present','note':'Teacher observed attendance'})
    assert marked.status_code==200,marked.text
    denied=req(c,f'/api/sessions/{sid}',method='DELETE')
    assert denied.status_code==409,denied.text
    with s.db() as db:
        assert s.one(db,'SELECT state FROM class_sessions WHERE id=?',(sid,))['state']=='scheduled'
        assert s.one(db,'SELECT status FROM attendance WHERE session_id=? AND learner_id=?',(sid,'learner-riya'))['status']=='present'


def test_another_tenant_cannot_delete(site):
    s,c=site
    login(c,'teacher@attendease.local')
    sid,_=create(c,210)
    assert req(c,'/api/auth/logout').status_code==200
    login(c,'coach@attendease.local')
    assert req(c,f'/api/sessions/{sid}',method='DELETE').status_code==403
