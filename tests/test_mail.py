import os
import smtplib

import pytest

from backend import mailer
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def mail_env(monkeypatch):
    for k in list(os.environ):
        if k.startswith('SMTP_') or k == 'APP_ORIGIN': monkeypatch.delenv(k)


def configured(monkeypatch):
    for k,v in {'SMTP_HOST':'smtp.example.org','SMTP_FROM':'raypage@example.org',
                'SMTP_USERNAME':'smtp-user','SMTP_PASSWORD':'secret-pass','APP_ORIGIN':'https://archive.example.org'}.items():
        monkeypatch.setenv(k,v)


@pytest.mark.parametrize("security", ["starttls", "ssl"])
@pytest.mark.parametrize("kind", ["invite", "reset"])
def test_smtp_requires_tls_before_login_and_uses_canonical_link(monkeypatch,security,kind):
    configured(monkeypatch);monkeypatch.setenv("SMTP_SECURITY",security);events=[];messages=[]
    class SMTP:
        def __init__(self,*args,**kwargs): assert kwargs['timeout']==15
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def ehlo(self): events.append('ehlo')
        def starttls(self,context): assert context.check_hostname;events.append('tls')
        def login(self,*args): events.append('login')
        def send_message(self,msg,**kwargs): messages.append(msg); assert kwargs['to_addrs']==['person@example.org'];return {}
    monkeypatch.setattr(mailer.smtplib,'SMTP_SSL' if security=='ssl' else 'SMTP',SMTP)
    if kind == 'invite':
        mailer.send_invitation('person@example.org','Fiktiver Verein','fictional-token')
    else:
        mailer.send_password_reset('person@example.org','fictional-token')
    assert events==(['ehlo','tls','ehlo','login'] if security=='starttls' else ['ehlo','login'])
    assert f'https://archive.example.org/#{kind}=fictional-token' in messages[0].get_content()
    if kind == 'reset':
        assert '30 Minuten' in messages[0].get_content()
    assert 'secret-pass' not in messages[0].as_string()
    assert messages[0]['Date'] and messages[0]['Message-ID']


def test_smtp_failure_redacts_response(monkeypatch):
    configured(monkeypatch)
    def fail(*args,**kwargs): raise smtplib.SMTPAuthenticationError(535,b'secret-pass private-response')
    monkeypatch.setattr(mailer.smtplib,'SMTP',fail)
    with pytest.raises(mailer.MailError) as err: mailer.send_invitation('a@example.org','Test','token')
    assert 'secret-pass' not in str(err.value) and 'private-response' not in str(err.value)


@pytest.mark.parametrize('name,value', [('SMTP_SECURITY','none'),('APP_ORIGIN','https://user:secret@evil.example'),('APP_ORIGIN',''),('SMTP_FROM','a@example.org\r\nBcc: b@example.org'),('SMTP_FROM','a@example.org,b@example.org')])
def test_unsafe_mail_config_is_disabled(monkeypatch,name,value):
    configured(monkeypatch);monkeypatch.setenv(name,value)
    assert mailer.status()=={'email_available':False}


@pytest.mark.parametrize('origin', [
    'https://archive.example.org:invalid',
    'https://archive.example.org:99999',
    'https://archive.example.org:0',
    'https://[invalid',
])
def test_invalid_origin_has_no_mail_or_canonical_invitation_link(monkeypatch, origin):
    configured(monkeypatch)
    monkeypatch.setenv('APP_ORIGIN', origin)
    assert mailer.status() == {'email_available': False}
    assert mailer.invitation_url('fictional-token') is None


def test_link_creation_never_sends_mail_and_explicit_failure_preserves_link(client,monkeypatch):
    ws=client.get('/api/workspaces').json()[0]['id'];base=f'/api/workspaces/{ws}'
    calls=[]
    def fail(*args): calls.append(args);raise mailer.MailError('private smtp failure')
    monkeypatch.setattr(mailer,'send_invitation',fail)
    assert not client.get(base+'/invitation-options').json()['email_available']
    assert client.post(base+'/invites',json={'email':'new@example.org','send_email':True}).status_code==422
    configured(monkeypatch)
    link=client.post(base+'/invites',json={'email':'new@example.org'}).json()
    assert link['email_delivery']=='not_requested' and calls==[]
    result=client.post(base+'/invites',json={'email':'new@example.org','send_email':True}).json()
    assert result['email_delivery']=='failed' and len(calls)==1
    assert 'private' not in result['email_error']
    assert result['url'].startswith('https://archive.example.org/#invite=')
    assert client.post('/api/invites/inspect',json={'token':result['token']}).status_code==200
    assert client.post('/api/invites/inspect',json={'token':link['token']}).status_code==404


def test_mail_success_quota_and_owner_boundary(client,second_client,monkeypatch):
    configured(monkeypatch);calls=[]
    monkeypatch.setattr(mailer,'send_invitation',lambda *args:calls.append(args))
    ws=client.get('/api/workspaces').json()[0]['id'];base=f'/api/workspaces/{ws}'
    assert second_client.get(base+'/invitation-options').status_code==404
    assert second_client.post(base+'/invites',json={'email':'x@example.org','send_email':True}).status_code==404
    for n in range(10):
        r=client.post(base+'/invites',json={'email':f'person{n}@example.org','send_email':True})
        assert r.status_code==200 and r.json()['email_delivery']=='sent'
    assert client.post(base+'/invites',json={'email':'last@example.org','send_email':True}).status_code==429
    assert len(calls)==10
    assert client.post(base+'/invites',json={'email':'manual@example.org'}).status_code==200


@pytest.mark.parametrize("kind", ["invite", "reset"])
def test_failed_starttls_never_authenticates_or_sends(monkeypatch, kind):
    configured(monkeypatch)
    class SMTP:
        def __init__(self,*args,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def ehlo(self): pass
        def starttls(self,context): raise smtplib.SMTPNotSupportedError('private-server-detail')
        def login(self,*args): pytest.fail('No plaintext authentication')
        def send_message(self,*args,**kwargs): pytest.fail('No plaintext delivery')
    monkeypatch.setattr(mailer.smtplib,'SMTP',SMTP)
    with pytest.raises(mailer.MailError) as err:
        if kind == 'invite':
            mailer.send_invitation('a@example.org','Test','token')
        else:
            mailer.send_password_reset('a@example.org','token')
    assert 'private-server-detail' not in str(err.value)


def test_outbound_quota_is_atomic():
    from concurrent.futures import ThreadPoolExecutor
    from backend.security import LoginLimiter
    limiter=LoginLimiter(limit=10,window=3600)
    with ThreadPoolExecutor(max_workers=20) as pool:
        assert sum(pool.map(lambda _:limiter.consume('owner'),range(100))) == 10
