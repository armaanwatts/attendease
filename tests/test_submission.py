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
    monkeypatch.setenv('ATTENDEASE_SELFIE_CHECKIN_ENABLED', '1')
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


def test_student_accounts_are_not_usable(site):
    _,c=site
    r=post(c,'/api/auth/login',{'email':'student@attendease.local','password':'Demo123!'})
    assert r.status_code==403
    assert c.get('/api/workspaces/york-demo/roles').status_code==401
    assert c.get('/api/workspaces/york-demo/learners').status_code==401


def test_csv_formula_injection_is_sanitized(site):
    _,c=site
    login(c,'admin@attendease.local')
    added=post(c,'/api/workspaces/york-demo/learners',{
      'name':'=CMD(42)','student_code':'=HYPERLINK("https://example.test")','class_id':'cs101','registered_email':'formula-test@example.invalid'
    })
    assert added.status_code==200,added.text
    report=c.get('/api/workspaces/york-demo/reports.csv')
    assert report.status_code==200
    assert "'=CMD(42)" in report.text
    assert "'=HYPERLINK" in report.text
    assert report.headers['cache-control']=='no-store'


def test_unauthed_teacher_data_and_qr_are_protected(site):
    _,c=site
    assert c.get('/api/sessions/lecture-live/student-qr.png').status_code==401
    assert c.get('/api/workspaces/coach-space/overview').status_code==401
    assert post(c,'/api/sessions/lecture-old/manual',{'learner_id':'learner-om','status':'present'}).status_code==401


def test_csrf_missing_header_rejected(site):
    _,c=site
    assert c.post('/api/auth/login',json={'email':'student@attendease.local','password':'Demo123!'}).status_code==403
    assert c.post('/api/auth/login',json={},headers={'X-AttendEase-Request':'1','Origin':'https://not-attendease.invalid'}).status_code==403
