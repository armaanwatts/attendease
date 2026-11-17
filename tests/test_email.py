"""Offline tests of transactional email verification; no real email is sent."""
import hashlib
import importlib
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

@pytest.fixture
def email_app(tmp_path, monkeypatch):
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path / 'email.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED', '0')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO', '0')
    monkeypatch.setenv('ATTENDEASE_SIGNUPS_ENABLED', '0')
    monkeypatch.setenv('ATTENDEASE_BOOTSTRAP_EMAIL', 'owner@example.org')
    monkeypatch.setenv('ATTENDEASE_BOOTSTRAP_CODE_SHA256', hashlib.sha256(b'1234567890').hexdigest())
    monkeypatch.setenv('RESEND_API_KEY','test-only-not-a-real-key')
    monkeypatch.setenv('ATTENDEASE_FROM_EMAIL','AttendEase <security@example.org>')
    monkeypatch.setenv('ATTENDEASE_PRODUCTION', '0')
    sys.path.insert(0,str(ROOT))
    import server
    importlib.reload(server)
    sent=[]
    monkeypatch.setattr(server, 'deliver_email_sync', lambda to,sub,msg: sent.append((to,sub,msg)))
    with TestClient(server.app) as client:
        yield server, client, sent


def post(client,route,data):
    return client.post(route,json=data,headers={'X-AttendEase-Request':'1'})


def extract_code(msg):
    found=re.search(r'\b\d{6}\b', msg)
    assert found,msg
    return found.group()


def test_email_owner_verification_and_recovery(email_app):
    s,c,sent=email_app
    assert c.get('/api/setup/status').json()=={'required': True, 'email_enabled': True}
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'0000000000'}).status_code==401
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'1234567890'}).status_code==200
    assert len(sent)==1 and sent[0][0]=='owner@example.org'
    email_code=extract_code(sent[0][2]); assert len(email_code)==6
    bad=post(c,'/api/setup/activate',{'email':'owner@example.org','code':'1234567890','email_code':'000000','password':'OwnerSecretPassword!2026'})
    assert bad.status_code==401,bad.text
    ok=post(c,'/api/setup/activate',{'email':'owner@example.org','code':'1234567890','email_code':email_code,'password':'OwnerSecretPassword!2026'})
    assert ok.status_code==200,ok.text
    assert c.get('/api/setup/status').json()['required'] is False
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'1234567890'}).status_code==409
    r=post(c,'/api/auth/login',{'email':'owner@example.org','password':'OwnerSecretPassword!2026'})
    assert r.status_code==200,r.text
    r=post(c,'/api/auth/password-reset/request',{'email':'nobody@example.org'})
    assert r.status_code==200 and len(sent)==1
    r=post(c,'/api/auth/password-reset/request',{'email':'owner@example.org'})
    assert r.status_code==200 and len(sent)==2
    code=extract_code(sent[1][2])
    wrong=post(c,'/api/auth/password-reset/confirm',{'email':'owner@example.org','code':'000000','password':'TotallyNewPassword2026!'})
    assert wrong.status_code==401
    done=post(c,'/api/auth/password-reset/confirm',{'email':'owner@example.org','code':code,'password':'TotallyNewPassword2026!'})
    assert done.status_code==200,done.text
    assert c.get('/api/me').status_code==401
    assert post(c,'/api/auth/login',{'email':'owner@example.org','password':'OwnerSecretPassword!2026'}).status_code==401
    assert post(c,'/api/auth/login',{'email':'owner@example.org','password':'TotallyNewPassword2026!'}).status_code==200
    assert post(c,'/api/auth/password-reset/confirm',{'email':'owner@example.org','code':code,'password':'ThirdPassword2026!'}).status_code==401


def test_no_mail_without_provider(email_app,monkeypatch):
    s,c,sent=email_app
    monkeypatch.setattr(s,'EMAIL_ENABLED',False)
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'1234567890'}).status_code==503
    assert post(c,'/api/auth/password-reset/request',{'email':'owner@example.org'}).status_code==503
    assert len(sent)==0


def test_superadmin_resend_diagnostics(email_app, monkeypatch):
    """Only the signed-in platform Super Admin can test to their own account."""
    s, c, sent = email_app
    result = post(c, '/api/setup/email-code', {'email': 'owner@example.org', 'code': '1234567890'})
    assert result.status_code == 200, result.text
    code = extract_code(sent[-1][2])
    result = post(c, '/api/setup/activate', {
        'email': 'owner@example.org', 'code': '1234567890',
        'email_code': code, 'password': 'OwnerSecretPassword!2026'})
    assert result.status_code == 200, result.text
    result = post(c, '/api/auth/login', {'email': 'owner@example.org',
                                          'password': 'OwnerSecretPassword!2026'})
    assert result.status_code == 200, result.text
    wid = c.get('/api/me').json()['workspaces'][0]['id']

    test = post(c, f'/api/workspaces/{wid}/admin/test-email', {})
    assert test.status_code == 200, test.text
    assert test.json()['status'] == 'accepted_by_resend'
    assert sent[-1][0] == 'owner@example.org'
    assert 'test' in sent[-1][1].lower()
    assert 'one-time code' not in sent[-1][2].lower()

    def provider_rejects(recipient, subject, message):
        raise s.ResendDeliveryError('provider_rejected', 403, 'validation_error')

    monkeypatch.setattr(s, 'deliver_email_sync', provider_rejects)
    failed = post(c, f'/api/workspaces/{wid}/admin/test-email', {})
    assert failed.status_code == 502, failed.text
    assert failed.json()['http_status'] == 403
    assert failed.json()['provider_type'] == 'validation_error'
    assert 'RESEND_API_KEY=' not in failed.text
    assert 'owner@example.org' not in failed.text

    anonymous = TestClient(s.app)
    assert post(anonymous, f'/api/workspaces/{wid}/admin/test-email', {}).status_code == 401


def test_superadmin_teacher_invitation_activation_and_class_assignment(email_app):
    """Teacher account is activated only by the emailed token and scoped to one workspace."""
    s,c,sent=email_app
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'1234567890'}).status_code==200
    code=extract_code(sent[-1][2])
    assert post(c,'/api/setup/activate',{'email':'owner@example.org','code':'1234567890',
             'email_code':code,'password':'OwnerSecretPassword!2026'}).status_code==200
    assert post(c,'/api/auth/login',{'email':'owner@example.org',
             'password':'OwnerSecretPassword!2026'}).status_code==200
    wid=c.get('/api/me').json()['workspaces'][0]['id']

    klass=post(c,f'/api/workspaces/{wid}/classes',
               {'title':'Programming','code':'CS100'})
    assert klass.status_code==200, klass.text
    class_id=klass.json()['id']

    invite=post(c,f'/api/workspaces/{wid}/teacher-invitations',
                {'name':'Test Instructor','email':'instructor@example.org'})
    assert invite.status_code==200, invite.text
    assert len(sent)>=2
    assert sent[-1][0]=='instructor@example.org'
    match=re.search(r'/join#token=([A-Za-z0-9_-]+)',sent[-1][2])
    assert match, sent[-1][2]
    token=match.group(1)
    assert c.get('/join').status_code==200

    preview=post(c,'/api/public/teacher-invitations/preview',{'token':token})
    assert preview.status_code==200,preview.text
    assert preview.json()['existing_account'] is False

    accepted=post(c,'/api/public/teacher-invitations/accept',
                  {'token':token,'password':'VerySecureTeacherPassword2026!'})
    assert accepted.status_code==200,accepted.text
    assert post(c,'/api/public/teacher-invitations/accept',
                {'token':token,'password':'VerySecureTeacherPassword2026!'}).status_code==410

    teachers=c.get(f'/api/workspaces/{wid}/members').json()
    teacher=next(m for m in teachers if m['email']=='instructor@example.org')
    assert teacher['base_role']=='teacher' and teacher['active']

    assigned=post(c,f'/api/workspaces/{wid}/classes/{class_id}/assign-teacher',
                  {'teacher_id':teacher['id']})
    assert assigned.status_code==200,assigned.text

    assert post(c,'/api/auth/logout',{}).status_code==200
    assert post(c,'/api/auth/login',{'email':'instructor@example.org',
              'password':'VerySecureTeacherPassword2026!'}).status_code==200
    my_classes=c.get(f'/api/workspaces/{wid}/classes')
    assert my_classes.status_code==200 and [item['id'] for item in my_classes.json()]==[class_id]

    denied=post(c,f'/api/workspaces/{wid}/teacher-invitations',
                {'name':'Unauthorized Invite','email':'other@example.org'})
    assert denied.status_code==403


def test_teacher_invitation_fails_closed_when_email_not_sent(email_app,monkeypatch):
    s,c,sent=email_app
    assert post(c,'/api/setup/email-code',{'email':'owner@example.org','code':'1234567890'}).status_code==200
    code=extract_code(sent[-1][2])
    assert post(c,'/api/setup/activate',{'email':'owner@example.org','code':'1234567890',
             'email_code':code,'password':'OwnerSecretPassword!2026'}).status_code==200
    assert post(c,'/api/auth/login',{'email':'owner@example.org',
             'password':'OwnerSecretPassword!2026'}).status_code==200
    wid=c.get('/api/me').json()['workspaces'][0]['id']

    def failed_delivery(*args):
        raise s.ResendDeliveryError('provider_rejected',403,'validation_error')
    monkeypatch.setattr(s,'deliver_email_sync',failed_delivery)
    failed=post(c,f'/api/workspaces/{wid}/teacher-invitations',
                {'name':'Test Instructor','email':'instructor@example.org'})
    assert failed.status_code==503
    assert c.get(f'/api/workspaces/{wid}/teacher-invitations').json()==[]
