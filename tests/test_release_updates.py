import json
import urllib.error

import pytest

from backend import updates
from scripts import release_info


def manifest(version='0.2.0'):
    return {'format': 1, 'version': version, 'minimum_version': '0.1.1', 'schema_version': 4,
            'image': release_info.REGISTRY + '@sha256:' + 'a' * 64, 'revision': 'b' * 40}


@pytest.mark.parametrize('bad', ['latest', 'v0.2.0', '0.2', '01.2.3', '0.2.0-rc.1', '0.2.0;echo bad', '../0.2.0'])
def test_version_is_an_explicit_stable_release(bad):
    with pytest.raises(release_info.ReleaseError):
        release_info.version_tuple(bad)


@pytest.mark.parametrize('field,value', [('image','evil.example/app@sha256:'+'a'*64),
                                        ('image',release_info.REGISTRY+':latest'), ('revision','main'),
                                        ('minimum_version','0.3.0'), ('schema_version',True)])
def test_manifest_rejects_untrusted_or_incompatible_fields(field,value):
    value_map = {**manifest(), field:value}
    with pytest.raises(release_info.ReleaseError):
        release_info.validate_manifest(value_map,'0.2.0')


def test_release_is_only_ready_after_metadata_publication(monkeypatch):
    calls=[]
    def request(url, **kwargs):
        calls.append(url)
        return {'tag_name':'v0.2.0','draft':False,'prerelease':False,'assets':[]}
    monkeypatch.setattr(release_info,'read_json',request)
    assert release_info.fetch_release() is None
    assert len(calls)==1


def test_release_links_are_constructed_from_validated_version(monkeypatch):
    responses=iter([{'tag_name':'v0.2.0','assets':[{'name':release_info.ASSET,'browser_download_url':'https://evil.example'}]},manifest()])
    calls=[]
    def request(url,**kwargs):
        calls.append(url);return next(responses)
    monkeypatch.setattr(release_info,'read_json',request)
    value=release_info.fetch_release('0.2.0')
    assert value['image']==manifest()['image']
    assert calls[-1]==release_info.SOURCE+'/releases/download/v0.2.0/raypage-release.json'
    assert value['url']==release_info.SOURCE+'/releases/tag/v0.2.0'


def test_update_check_is_operator_only(client,second_client,app,monkeypatch):
    calls=[]
    def check():
        calls.append(True)
        return {'status':'disabled'}
    monkeypatch.setattr(app.state.update_checker,'status',check)
    assert second_client.get('/api/admin/updates').status_code==403
    assert calls==[]
    assert client.get('/api/admin/updates').status_code==200
    assert calls==[True]


def test_failure_is_cached_and_never_reported_as_up_to_date(monkeypatch):
    calls=[]
    def failed():
        calls.append(True)
        raise release_info.ReleaseError('fictional network failure')
    monkeypatch.setattr(updates,'fetch_release',failed)
    checker=updates.UpdateChecker()
    assert checker.status()['status']=='unavailable'
    assert checker.status()['status']=='unavailable'
    assert len(calls)==1
    assert updates.UpdateChecker(False).status()['status']=='disabled'
    assert len(calls)==1


def test_available_release_is_cached_and_compared_numerically(monkeypatch):
    monkeypatch.setattr(updates,'__version__','0.2.9')
    monkeypatch.setattr(updates,'fetch_release',lambda:manifest('0.2.10'))
    checker=updates.UpdateChecker()
    assert checker.status()['status']=='available'
    monkeypatch.setattr(updates,'fetch_release',lambda:None)
    assert checker.status()['status']=='available'
    checker.expires=0
    assert checker.status()['status']=='unpublished'


def test_incomplete_publication_is_retried_after_fifteen_minutes(monkeypatch):
    monkeypatch.setattr(updates,'__version__','0.1.1')
    clock=[100.0]
    monkeypatch.setattr(updates.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(updates,'fetch_release',lambda:None)
    checker=updates.UpdateChecker()
    assert checker.status()['status']=='unpublished'
    monkeypatch.setattr(updates,'fetch_release',lambda:manifest())
    clock[0]+=899
    assert checker.status()['status']=='unpublished'
    clock[0]+=2
    assert checker.status()['status']=='available'


def test_missing_explicit_release_has_a_distinct_error(monkeypatch):
    def missing(url,**kwargs): raise urllib.error.HTTPError(url,404,'missing',{},None)
    monkeypatch.setattr(release_info,'read_json',missing)
    with pytest.raises(release_info.ReleaseError,match='No such stable release'):
        release_info.fetch_release('9.9.9')
    assert release_info.fetch_release() is None


def test_manual_check_bypasses_cache_but_limits_repeated_requests(monkeypatch):
    clock=[100.0];calls=[]
    monkeypatch.setattr(updates.time,'monotonic',lambda:clock[0])
    def fetch(): calls.append(True);return manifest()
    monkeypatch.setattr(updates,'fetch_release',fetch)
    checker=updates.UpdateChecker()
    checker.status()
    assert checker.status(force=True)['retry_after']==60
    assert len(calls)==2
    clock[0]+=59
    assert checker.status(force=True)['retry_after']==1 and len(calls)==2
    clock[0]+=1
    checker.status(force=True)
    assert len(calls)==3
    checker.status()
    assert len(calls)==3
    assert updates.UpdateChecker(False).status(force=True)['status']=='disabled'
    assert len(calls)==3


def test_manual_check_is_operator_only(client,second_client,app,monkeypatch):
    calls=[]
    monkeypatch.setattr(app.state.update_checker,'status',lambda **kw:calls.append(kw) or {'status':'disabled'})
    assert second_client.post('/api/admin/updates/check').status_code==403
    assert calls==[]
    assert client.post('/api/admin/updates/check').status_code==200
    assert calls==[{'force':True}]


def test_no_operator_status_is_visible_only_to_authenticated_users(app,client,second_client):
    from backend.db import connect
    from fastapi.testclient import TestClient
    conn=connect(app.state.settings.database_url)
    conn.execute('UPDATE account_controls SET is_operator=FALSE');conn.close()
    for session in (client,second_client):
        assert session.get('/api/admin/status').json()=={'is_operator':False,'operator_setup_required':True}
        assert session.post('/api/admin/updates/check').status_code==403
    anonymous=TestClient(app,base_url='http://localhost')
    assert anonymous.get('/api/admin/status').status_code==401
