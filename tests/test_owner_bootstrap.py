"""One-use initial owner setup tests for the non-demo release candidate."""
import hashlib
import importlib
import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

@pytest.fixture
def setup(tmp_path, monkeypatch):
    code='4739281056'
    monkeypatch.setenv('ATTENDEASE_DB', str(tmp_path / 'clean.sqlite3'))
    monkeypatch.setenv('ATTENDEASE_DEMO_SEED', '0')
    monkeypatch.setenv('ATTENDEASE_PUBLIC_DEMO', '0')
    monkeypatch.setenv('ATTENDEASE_SIGNUPS_ENABLED', '0')
    monkeypatch.setenv('ATTENDEASE_BOOTSTRAP_EMAIL', 'Armaan.watts2007@gmail.com')
    monkeypatch.setenv('ATTENDEASE_BOOTSTRAP_CODE_SHA256', hashlib.sha256(code.encode()).hexdigest())
    monkeypatch.setenv('ATTENDEASE_PRODUCTION', '0')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    importlib.reload(server)
    return server,TestClient(server.app),code

def post(c, path, data):
    return c.post(path,json=data,headers={'X-AttendEase-Request':'1'})

def test_owner_can_activate_once_and_login(setup):
    server,c,code=setup
    assert c.get('/api/setup/status').json()['required']
    assert post(c,'/api/auth/register',{'name':'Other','email':'other@example.com','password':'LongPassword1234'}).status_code==403
    assert post(c,'/api/setup/activate', {'email':'wrong@example.com','code':code,'password':'veryLongPassword12345'}).status_code==401
    good=post(c,'/api/setup/activate',{'email':'armaan.watts2007@gmail.com','code':code,'password':'veryLongPassword12345'})
    assert good.status_code==200,good.text
    assert not c.get('/api/setup/status').json()['required']
    assert post(c,'/api/setup/activate',{'email':'armaan.watts2007@gmail.com','code':code,'password':'otherLongPassword12345'}).status_code==409
    assert post(c,'/api/auth/login',{'email':'armaan.watts2007@gmail.com','password':'veryLongPassword12345'}).status_code==200
    me=c.get('/api/me').json()
    assert me['user']['email']=='armaan.watts2007@gmail.com'
    assert me['workspaces'][0]['base_role']=='owner'
    assert me['workspaces'][0]['status']=='personal'
    assert not server.DEMO_SEED


def test_five_failed_setup_codes_trigger_lockout(setup):
    _,c,code=setup
    for _ in range(5):
        assert post(c,'/api/setup/activate', {'email':'armaan.watts2007@gmail.com','code':'0000000000','password':'veryLongPassword12345'}).status_code==401
    assert post(c,'/api/setup/activate', {'email':'armaan.watts2007@gmail.com','code':code,'password':'veryLongPassword12345'}).status_code==429
