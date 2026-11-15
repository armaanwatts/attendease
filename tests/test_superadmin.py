"""Super Admin can approve internal workflows but cannot cross workspace access or privacy policy."""
import importlib
import sys
import uuid
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

@pytest.fixture
def approval_site(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path/'superadmin.sqlite'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED','1')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO','0')
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED','0')
    monkeypatch.setenv('ATTENDEASE_PRODUCTION','0')
    monkeypatch.delenv('DATABASE_URL',raising=False)
    monkeypatch.delenv('ATTENDEASE_PILOT_WORKSPACE_ID',raising=False)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    with TestClient(server.app) as c:
        yield server,c

def post(client,path,data=None):
    return client.post(path,json=data or {},headers={'X-AttendEase-Request':'1'})

def login(client,email):
    r=post(client,'/api/auth/login',{'email':email,'password':'Demo123!'})
    assert r.status_code==200, r.text

def grant_superadmin(server,user='admin'):
    with server.db() as c:
        c.execute('INSERT INTO platform_admins VALUES (?,?,?)',(user,'superadmin',server.now()))


def test_superadmin_self_publishes_roles_and_assigns_to_self(approval_site):
    s,c=approval_site
    login(c,'admin@attendease.local')
    a=post(c,'/api/workspaces/york-demo/roles/drafts',{'name':'Approval Manager','permissions':['attendance.report','roster.view']})
    assert a.status_code==200,a.text
    did=a.json()['id']
    assert post(c,f'/api/role-drafts/{did}/publish').status_code==403
    grant_superadmin(s)
    queue=c.get('/api/workspaces/york-demo/admin/approvals')
    assert queue.status_code==200,queue.text
    assert [x['id'] for x in queue.json()['role_drafts']]==[did]
    done=post(c,f'/api/role-drafts/{did}/publish')
    assert done.status_code==200,done.text
    rid=done.json()['role_id']
    assigned=post(c,'/api/workspaces/york-demo/roles/assign',{'role_id':rid,'user_id':'admin'})
    assert assigned.status_code==200,assigned.text
    with s.db() as db:
        published=s.one(db,'SELECT * FROM role_drafts WHERE id=?',(did,))
        assert published['status']=='published' and published['reviewed_by']=='admin'
        role_events=s.rows(db,"SELECT payload FROM audits WHERE event='role.published' AND workspace_id='york-demo'")
        assert role_events and '"superadmin_override":true' in role_events[-1]['payload']
        assignment=s.rows(db,"SELECT payload FROM audits WHERE event='role.assigned' AND workspace_id='york-demo'")
        assert assignment and '"superadmin_override":true' in assignment[-1]['payload']
    # No silent access to the separate tutoring business or its pictures/records.
    assert c.get('/api/workspaces/coach-space/admin/approvals').status_code==403
    assert c.get('/api/workspaces/coach-space/learners').status_code==403


def test_superadmin_can_review_own_previous_attendance_decision(approval_site):
    s,c=approval_site
    grant_superadmin(s)
    with s.db() as db:
        db.execute("UPDATE attendance SET decided_by='admin' WHERE session_id='lecture-old' AND learner_id='learner-riya'")
        db.execute("INSERT INTO appeals VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ('superappeal','york-demo','lecture-old','learner-riya','student',
                    'Please review the attendance mark','open',None,None,s.now()))
    login(c,'admin@attendease.local')
    q=c.get('/api/workspaces/york-demo/admin/approvals')
    assert q.status_code==200
    assert [x['id'] for x in q.json()['appeals']]==['superappeal']
    r=post(c,'/api/appeals/superappeal/review',{'decision':'approved','new_status':'late','reason':'Super Admin examined the teacher evidence'})
    assert r.status_code==200,r.text
    with s.db() as db:
        record=s.one(db,"SELECT status,finalised FROM attendance WHERE session_id='lecture-old' AND learner_id='learner-riya'")
        assert record['status']=='late' and record['finalised']==1
        audit=s.one(db,"SELECT payload FROM audits WHERE event='appeal.reviewed' ORDER BY rowid DESC LIMIT 1")
        assert '"superadmin_override":true' in audit['payload']


def test_other_admin_cannot_self_publish_or_self_review(approval_site):
    s,c=approval_site
    login(c,'governor@attendease.local')
    a=post(c,'/api/workspaces/york-demo/roles/drafts',{'name':'Review Manager','permissions':['attendance.report']})
    assert a.status_code==200,a.text
    assert post(c,f"/api/role-drafts/{a.json()['id']}/publish").status_code==403
    assert c.get('/api/workspaces/york-demo/admin/approvals').status_code==403
    with s.db() as db:
        db.execute("UPDATE attendance SET decided_by='governor' WHERE session_id='lecture-old' AND learner_id='learner-riya'")
        db.execute("INSERT INTO appeals VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ('ordinaryappeal','york-demo','lecture-old','learner-riya','student',
                    'Please review the attendance mark','open',None,None,s.now()))
    assert post(c,'/api/appeals/ordinaryappeal/review',{'decision':'approved','new_status':'late','reason':'I reviewed the case'}).status_code==403


def test_superadmin_cannot_bypass_demo_workspace_or_student_photo_policy(approval_site):
    s,c=approval_site
    grant_superadmin(s)
    login(c,'admin@attendease.local')
    assert post(c,'/api/workspaces/york-demo/roles/assign',{'role_id':'missing','user_id':'admin'}).status_code==400
    with s.db() as db:
        db.execute("UPDATE workspaces SET status='demo' WHERE id='york-demo'")
    assert post(c,'/api/workspaces/york-demo/classes',{'title':'Non-authorized real classroom','code':'BANNED'}).status_code==403
    assert c.get('/api/selfie-checkins/missing/photo').status_code==404
