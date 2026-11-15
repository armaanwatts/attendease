"""Integration tests for the runnable AttendEase prototype."""
import importlib
import os
import sys
import uuid

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path / 'integration.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED', '1')
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED', '1')
    monkeypatch.setenv('ATTENDEASE_SIGNUPS_ENABLED', '1')
    sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    yield server, TestClient(server.app)


def post(client, path, data=None):
    return client.post(path, json=data or {}, headers={'X-AttendEase-Request':'1'})


def login(client, email, password='Demo123!'):
    res=post(client,'/api/auth/login',{'email':email,'password':password})
    assert res.status_code==200, res.text


def test_health_auth_csrf(env):
    s,c=env
    assert c.get('/api/health').json()['ok']
    assert c.get('/api/me').status_code==401
    assert c.post('/api/auth/login',json={}).status_code==403
    login(c,'teacher@attendease.local')
    assert c.get('/api/me').json()['user']['name']=='Aisha Khan'
    assert post(c,'/api/auth/logout').status_code==200
    assert c.get('/api/me').status_code==401


def test_student_accounts_are_retired_and_teachers_are_isolated(env):
    s,c=env
    login(c,'teacher@attendease.local')
    teacher_session=c.get('/api/sessions/lecture-live')
    assert teacher_session.status_code==200
    assert c.get('/api/sessions/lecture-live/student-qr.png').status_code==200
    assert c.get('/api/workspaces/coach-space/classes').status_code==403
    post(c,'/api/auth/logout')
    student_login=post(c,'/api/auth/login',{'email':'student@attendease.local','password':'Demo123!'})
    assert student_login.status_code==403
    assert c.get('/api/workspaces/york-demo/my-attendance').status_code==410
    assert c.get('/api/workspaces/york-demo/reports.csv').status_code==401


def test_teacher_manual_and_reconciliation(env):
    s,c=env
    login(c,'teacher@attendease.local')
    response=post(c,'/api/sessions/lecture-live/manual',{'learner_id':'learner-riya','status':'late','note':'Arrived late'})
    assert response.status_code==200,response.text
    assert post(c,'/api/sessions/lecture-live/reconcile',{'items':[{'learner_id':'learner-om','status':'absent'}], 'note':'Checked'}).status_code==409
    old=post(c,'/api/sessions/lecture-old/reconcile',{'items':[{'learner_id':'learner-om','status':'absent'}], 'note':'Reviewed teacher roll call'})
    assert old.status_code==200,old.text
    assert post(c,'/api/sessions/lecture-old/manual',{'learner_id':'learner-om','status':'present'}).status_code==409
    # Student cannot alter anyone's attendance.
    post(c,'/api/auth/logout')
    assert post(c,'/api/auth/login',{'email':'student@attendease.local','password':'Demo123!'}).status_code==403
    assert post(c,'/api/sessions/lecture-old/manual',{'learner_id':'learner-riya','status':'present'}).status_code==401


def test_legacy_appeals_retained_but_students_cannot_sign_in(env):
    s,c=env
    assert post(c,'/api/auth/login',{'email':'student@attendease.local','password':'Demo123!'}).status_code==403
    login(c,'governor@attendease.local')
    # Existing appeal records remain available to authorised staff for historical review.
    assert c.get('/api/workspaces/york-demo/appeals').status_code==200
    assert c.get('/api/workspaces/york-demo/audit').status_code==200


def test_custom_roles_need_other_approver(env):
    s,c=env
    login(c,'admin@attendease.local')
    d=post(c,'/api/workspaces/york-demo/roles/drafts',{'name':'Attendance Assistant','permissions':['attendance.report','roster.view']})
    assert d.status_code==200,d.text
    did=d.json()['id']
    assert post(c,f'/api/role-drafts/{did}/publish').status_code==403
    assert post(c,'/api/workspaces/york-demo/roles/drafts',{'name':'Danger','permissions':['workspace.transfer']}).status_code==400
    post(c,'/api/auth/logout')
    login(c,'governor@attendease.local')
    published=post(c,f'/api/role-drafts/{did}/publish')
    assert published.status_code==200,published.text
    assign=post(c,'/api/workspaces/york-demo/roles/assign',{'role_id':published.json()['role_id'],'user_id':'teacher'})
    assert assign.status_code==200,assign.text
    assert post(c,'/api/workspaces/york-demo/roles/assign',{'role_id':published.json()['role_id'],'user_id':'governor'}).status_code==403


def test_educator_signup_and_provisional_institution(env):
    s,c=env
    registered=post(c,'/api/auth/register',{'name':'Solo Tutor','email':'solo@example.test','password':'safePassword123!'})
    assert registered.status_code==200,registered.text
    login(c,'solo@example.test','safePassword123!')
    spaces=c.get('/api/me').json()['workspaces']
    assert len(spaces)==1 and spaces[0]['status']=='personal'
    personal=spaces[0]['id']
    assert post(c,f'/api/workspaces/{personal}/classes',{'title':'Math','code':'M101'}).status_code==200
    new_ws=post(c,'/api/workspaces',{'name':'Test University','kind':'university'})
    assert new_ws.status_code==200
    assert new_ws.json()['status']=='demo'
    demo=new_ws.json()['id']
    assert post(c,f'/api/workspaces/{demo}/classes',{'title':'Real class','code':'REAL'}).status_code==403
    assert post(c,f'/api/workspaces/{personal}/settings',{'timezone':'Asia/Kolkata','grace_hours':25,'reconciliation_hours':70}).status_code==200
