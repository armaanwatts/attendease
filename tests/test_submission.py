"""Submission release regression tests: public demo, isolation, import and export safety."""
import importlib
import os
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def site(tmp_path,monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB',str(tmp_path / 'site.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED','1')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO','1')
    sys.path.insert(0,str(ROOT))
    import server
    importlib.reload(server)
    with TestClient(server.app) as client:
        yield server,client


def post(c,url,payload=None,headers=None):
    return c.post(url,json=payload or {},headers=headers or {'X-AttendEase-Request':'1'})


def login(c,email):
    result=post(c,'/api/auth/login',{'email':email,'password':'Demo123!'})
    assert result.status_code==200,result.text


def test_public_demo_disables_registration_and_workspace_creation(site):
    _,client=site
    assert client.get('/api/health').json()['public_demo'] is True
    res=post(client,'/api/auth/register',{'name':'X','email':'x@example.org','password':'reallySafePass'})
    assert res.status_code==403
    login(client,'admin@attendease.local')
    assert post(client,'/api/workspaces',{'name':'A real institution','kind':'school'}).status_code==403


def test_private_api_has_security_headers(site):
    _,c=site
    r=c.get('/api/health')
    assert r.headers['Cache-Control']=='no-store'
    assert "script-src 'self'" in r.headers['Content-Security-Policy']
    assert r.headers['X-Frame-Options']=='DENY'
    assert 'geolocation=()' in r.headers['Permissions-Policy']


def test_students_cannot_read_role_information(site):
    _,c=site
    login(c,'student@attendease.local')
    assert c.get('/api/workspaces/york-demo/roles').status_code==403
    assert c.get('/api/workspaces/york-demo/appeals').status_code==200
    assert c.get('/api/workspaces/york-demo/learners').status_code==200


def test_csv_formula_injection_is_sanitized(site):
    _,c=site
    login(c,'admin@attendease.local')
    added=post(c,'/api/workspaces/york-demo/learners',{
      'name':'=CMD(42)','student_code':'=HYPERLINK("https://example.test")','class_id':'cs101'
    })
    assert added.status_code==200,added.text
    report=c.get('/api/workspaces/york-demo/reports.csv')
    assert report.status_code==200
    assert "'=CMD(42)" in report.text
    assert "'=HYPERLINK" in report.text
    assert report.headers['cache-control']=='no-store'


def test_batch_rejects_malformed_entries_but_accepts_real_claim(site):
    _,c=site
    login(c,'teacher@attendease.local')
    token=c.get('/api/sessions/lecture-live').json()['token']
    post(c,'/api/auth/logout')
    login(c,'student@attendease.local')
    cid=uuid.uuid4().hex
    result=post(c,'/api/checkins/batch',{'items':['garbage',
          {'token':token,'claim_id':cid},
          {'token':'invalid','claim_id':uuid.uuid4().hex}]})
    assert result.status_code==200,result.text
    statuses=[r['status'] for r in result.json()['results']]
    assert statuses==['rejected','accepted','rejected']
    duplicate=post(c,'/api/checkins/batch',{'items':[{'token':token,'claim_id':cid}]}).json()
    assert duplicate['results'][0]['duplicate'] is True


def test_cross_workspace_rosters_and_qr_are_protected(site):
    _,c=site
    login(c,'student@attendease.local')
    assert c.get('/api/sessions/lecture-live/qr.png').status_code==403
    assert c.get('/api/workspaces/coach-space/overview').status_code==403
    assert post(c,'/api/sessions/lecture-old/manual',{'learner_id':'learner-om','status':'present'}).status_code==403


def test_manual_finalisation_cannot_be_overwritten_by_qr(site):
    _,c=site
    login(c,'teacher@attendease.local')
    token=c.get('/api/sessions/lecture-old').json()['token']
    post(c,'/api/auth/logout')
    login(c,'student@attendease.local')
    claimed=post(c,'/api/checkins',{'token':token,'claim_id':uuid.uuid4().hex})
    assert claimed.status_code==200
    assert claimed.json()['status']=='review'
    assert 'finalised' in claimed.json()['reason'].lower()


def test_csrf_missing_header_rejected(site):
    _,c=site
    assert c.post('/api/auth/login',json={'email':'student@attendease.local','password':'Demo123!'}).status_code==403
    assert c.post('/api/auth/login',json={},headers={'X-AttendEase-Request':'1','Origin':'https://not-attendease.invalid'}).status_code==403
