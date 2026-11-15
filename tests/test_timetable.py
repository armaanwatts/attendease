"""Weekly teaching timetable is separate from attendance sessions and tenant-safe."""
import importlib
from datetime import date
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path / 'timetable.sqlite3'))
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


def post(client, url, data=None):
    return client.post(url, json=data or {}, headers={'X-AttendEase-Request': '1'})


def login(client, email, password='Demo123!'):
    res = post(client, '/api/auth/login', {'email': email, 'password': password})
    assert res.status_code == 200, res.text


def logout(client):
    assert post(client, '/api/auth/logout').status_code == 200


def test_weekly_lessons_and_empty_calendar(site):
    s,c=site
    login(c,'teacher@attendease.local')
    base='/api/workspaces/york-demo/timetable'
    initial=c.get(base)
    assert initial.status_code==200
    assert initial.json()['slots']==[]
    assert len(initial.json()['today'])==10
    assert initial.json()['timezone']=='Asia/Kolkata'
    slot=post(c,base,{'class_id':'cs101','weekday':0,'start_local':'09:00','end_local':'10:00','room':'Room 401'})
    assert slot.status_code==200,slot.text
    data=c.get(base).json()['slots']
    assert len(data)==1 and data[0]['class_title']=='Introduction to Computer Science'
    assert data[0]['weekday']==0 and data[0]['teacher_id']=='teacher'
    assert data[0]['start_local']=='09:00'
    # A recurring timetable is not the same thing as making an attendance session.
    with s.db() as db:
        assert s.one(db,"SELECT COUNT(*) n FROM class_sessions WHERE class_id='cs101'")['n']==2
        assert s.one(db,"SELECT COUNT(*) n FROM audits WHERE event='timetable.slot_created'")['n']==1
    removed=c.delete(base+'/'+slot.json()['id'],headers={'X-AttendEase-Request':'1'})
    assert removed.status_code==200
    assert c.get(base).json()['slots']==[]


def test_overlap_and_bad_input_rejected(site):
    s,c=site
    login(c,'teacher@attendease.local')
    base='/api/workspaces/york-demo/timetable'
    first={'class_id':'cs101','weekday':4,'start_local':'13:00','end_local':'14:00','room':'Lab'}
    assert post(c,base,first).status_code==200
    assert post(c,base,{**first,'start_local':'13:30','end_local':'14:30'}).status_code==409
    assert post(c,base,{**first,'start_local':'13:00','end_local':'14:00'}).status_code==409
    assert post(c,base,{**first,'weekday':8}).status_code==400
    assert post(c,base,{**first,'start_local':'13:00','end_local':'12:00'}).status_code==400
    assert post(c,base,{**first,'start_local':'3pm'}).status_code==400
    assert post(c,base,{**first,'weekday':5}).status_code==200


def test_only_assigned_teacher_or_admin_can_manage_and_cross_tenant_denied(site):
    s,c=site
    login(c,'coach@attendease.local')
    assert c.get('/api/workspaces/york-demo/timetable').status_code==403
    assert post(c,'/api/workspaces/york-demo/timetable',{'class_id':'cs101','weekday':1,'start_local':'09:00','end_local':'10:00'}).status_code==403
    logout(c)
    login(c,'teacher@attendease.local')
    assert c.get('/api/workspaces/york-demo/timetable?include_all=true').status_code==403
    assert post(c,'/api/workspaces/coach-space/timetable',{'class_id':'coaching101','weekday':2,'start_local':'12:00','end_local':'13:00'}).status_code==403
    logout(c)
    login(c,'admin@attendease.local')
    assert c.get('/api/workspaces/york-demo/timetable?include_all=true').status_code==200
    created=post(c,'/api/workspaces/york-demo/timetable',{'class_id':'cs101','weekday':2,'start_local':'10:00','end_local':'11:00'})
    assert created.status_code==200,created.text
    assert c.get('/api/workspaces/york-demo/timetable').json()['slots']==[]  # admin has no assigned class
    assert len(c.get('/api/workspaces/york-demo/timetable?include_all=true').json()['slots'])==1
    assert c.delete('/api/workspaces/york-demo/timetable/'+created.json()['id'],headers={'X-AttendEase-Request':'1'}).status_code==200
