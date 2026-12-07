import json
import os
import sqlite3

import httpx
import pytest

from backend import inference, rag
from backend.config import Settings
from backend.db import SCHEMA, connect, init_db


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith(('AI_', 'HETZNER_')):
            monkeypatch.delenv(key)
    monkeypatch.setattr(inference, 'REPO_ROOT', tmp_path)


def local(monkeypatch):
    monkeypatch.setenv('AI_PROVIDER', 'ollama')
    monkeypatch.setenv('AI_CHAT_MODEL', 'chat-local')
    monkeypatch.setenv('AI_EMBEDDING_MODEL', 'embed-local')


def test_local_never_inherits_hetzner_credentials(monkeypatch, tmp_path):
    local(monkeypatch)
    monkeypatch.setenv('HETZNER_INFERENCE_TOKEN', 'private-legacy-key')
    (tmp_path / '.token').write_text('private-file-key')
    assert inference.get_config_status()['configured']
    assert not inference.get_config_status()['token_configured']
    seen = []
    def request(url, **kwargs):
        seen.append((url, kwargs))
        return httpx.Response(200, json={'choices': []}, request=httpx.Request('POST',url))
    monkeypatch.setattr(inference.httpx, 'post', request)
    inference.post('/chat/completions', {'reasoning_effort':'low','response_format':{'type':'json_object'}})
    assert seen[0][1]['headers'] == {}
    assert 'reasoning_effort' not in seen[0][1]['json']
    assert seen[0][1]['json']['model'] == 'chat-local'
    assert seen[0][1]['follow_redirects'] is False


def test_custom_endpoint_does_not_inherit_legacy_file(monkeypatch, tmp_path):
    (tmp_path / '.token').write_text('private-file-key')
    monkeypatch.setenv('AI_BASE_URL','http://localhost:9000/v1')
    monkeypatch.setenv('HETZNER_INFERENCE_TOKEN','private-legacy-key')
    assert inference.load_config().chat.key == ''


def test_split_services_have_separate_keys_and_identity(monkeypatch):
    local(monkeypatch)
    monkeypatch.setenv('AI_API_KEY','chat-key')
    first = inference.load_config()
    assert first.embedding.key == 'chat-key'
    monkeypatch.setenv('AI_EMBEDDING_BASE_URL','http://localhost:9001/v1')
    second = inference.load_config()
    assert second.embedding.key == '' and second.embedding_space != first.embedding_space
    monkeypatch.setenv('AI_EMBEDDING_API_KEY','embedding-key')
    assert inference.load_config().embedding.key == 'embedding-key'
    assert inference.load_config().embedding_space == second.embedding_space
    monkeypatch.setenv('AI_EMBEDDING_REVISION','new-weights')
    assert inference.load_config().embedding_space != second.embedding_space


def test_blank_embedding_key_keeps_same_endpoint_inheritance(monkeypatch):
    local(monkeypatch)
    monkeypatch.setenv('AI_API_KEY', 'fictional-key')
    monkeypatch.setenv('AI_EMBEDDING_API_KEY', '   ')
    monkeypatch.setenv('AI_EMBEDDING_API_KEY_FILE', '   ')
    assert inference.load_config().embedding.key == 'fictional-key'


def test_legacy_and_explicit_key_precedence(monkeypatch, tmp_path):
    (tmp_path / '.token').write_text('# comment\nhttps://inference.hetzner.com/v1\nfile-key')
    assert inference.load_config().chat.key == 'file-key'
    monkeypatch.setenv('HETZNER_INFERENCE_TOKEN','env-key')
    assert inference.load_config().chat.key == 'env-key'
    monkeypatch.setenv('AI_API_KEY','generic-key')
    assert inference.load_config().chat.key == 'generic-key'


@pytest.mark.parametrize('url',['file:///tmp/x','https://user:secret@example.org/v1','https://example.org/v1?secret=yes','https://example.org/#x','http://localhost:invalid/v1'])
def test_invalid_urls_do_not_echo_secrets(monkeypatch,url):
    monkeypatch.setenv('AI_BASE_URL',url)
    with pytest.raises(inference.InferenceError) as err:
        inference.load_config()
    assert url not in str(err.value) and 'secret' not in str(err.value)


@pytest.mark.parametrize('code',[301,401,403,429,500])
def test_provider_error_body_is_not_exposed(monkeypatch,code):
    local(monkeypatch)
    def request(url,**kwargs):
        return httpx.Response(code,text='private-provider-body',request=httpx.Request('POST',url))
    monkeypatch.setattr(inference.httpx,'post',request)
    with pytest.raises(inference.InferenceError) as err:
        inference.post('/embeddings',{})
    assert 'private-provider-body' not in str(err.value)


def test_json_mode_can_be_omitted(monkeypatch):
    local(monkeypatch); monkeypatch.setenv('AI_JSON_MODE','false')
    def request(url,**kwargs):
        assert 'response_format' not in kwargs['json']
        return httpx.Response(200,json={},request=httpx.Request('POST',url))
    monkeypatch.setattr(inference.httpx,'post',request)
    inference.post('/chat/completions',{'response_format':{'type':'json_object'}})


@pytest.mark.parametrize('data',[
    [{'index':0,'embedding':[1.,2.]},{'index':0,'embedding':[1.,2.]}],
    [{'index':0,'embedding':[1.,2.]},{'index':1,'embedding':[1.]}],
    [{'index':0,'embedding':[True,2.]},{'index':1,'embedding':[1.,2.]}],
    [{'index':0,'embedding':[float('nan'),2.]},{'index':1,'embedding':[1.,2.]}],
])
def test_malformed_embeddings_rejected(monkeypatch,data):
    local(monkeypatch)
    monkeypatch.setattr(rag,'_post',lambda *args:{'data':data})
    with pytest.raises(inference.InferenceError): rag._embed(['one','two'])


def archive():
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;db.executescript(SCHEMA)
    db.execute("INSERT INTO users VALUES('u','u@example.org','h','t')")
    for w in ['own','other']:
        db.execute("INSERT INTO workspaces(id,name,created_at) VALUES(?,?,?)",(w,w,'t'))
        db.execute("INSERT INTO documents(id,user_id,title,created_at,workspace_id) VALUES(?,?,?,?,?)",(w,'u','Stromrechnung','t',w))
        db.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at) VALUES(?,?,1,'a.pdf','/test','application/pdf','x',1,'t')",(w,w))
        db.execute("INSERT INTO chunks(id,version_id,page,text,boxes,embedding,embedding_space) VALUES(?,?,1,'Stromkosten 100 Euro','[]','[1,0]','old-space')",(w,w))
    db.commit();return db


def test_embedding_switch_keeps_keyword_search_and_workspace_scope(monkeypatch):
    local(monkeypatch);db=archive()
    monkeypatch.setattr(rag,'_embed',lambda texts:pytest.fail('Incompatible vectors must not trigger a query embedding'))
    rows,warnings=rag._retrieve(db,'own','Stromkosten',False,[])
    assert {r['document_id'] for r in rows} == {'own'}
    assert any('anderen oder unbekannten Modell' in w for w in warnings)
    monkeypatch.setattr(rag,'_embed',lambda texts:[[1.,0.] for t in texts])
    assert rag.index_version(db,'own') is None
    assert db.execute("SELECT embedding_space FROM chunks WHERE id='own'").fetchone()[0] == inference.load_config().embedding_space
    rows,_=rag._retrieve(db,'own','unrelatedword',False,[])
    assert {r['document_id'] for r in rows} == {'own'}
    assert db.execute("SELECT embedding_space FROM chunks WHERE id='other'").fetchone()[0] == 'old-space'
    db.close()


def test_legacy_migration_preserves_text_and_unknown_provenance(tmp_path):
    settings=Settings(data_dir=tmp_path);init_db(settings)
    db=connect(settings.db_path)
    db.executescript('ALTER TABLE chunks DROP COLUMN embedding_space; PRAGMA user_version=5;')
    db.execute("INSERT INTO users VALUES('u','u@example.org','h','t')")
    db.execute("INSERT INTO documents(id,user_id,title,created_at) VALUES('d','u','Fiktiv','t')")
    db.execute("INSERT INTO versions(id,document_id,number,filename,file_path,mime_type,sha256,page_count,created_at,index_status) VALUES('v','d',1,'x','/test','application/pdf','x',1,'t','ready')")
    db.execute("INSERT INTO chunks(id,version_id,page,text,boxes,embedding) VALUES('c','v',1,'Fiktiver Originaltext','[]','[1,0]')")
    db.close();init_db(settings);init_db(settings)
    db=connect(settings.db_path)
    assert db.execute('PRAGMA user_version').fetchone()[0] == 8
    assert 'embedding_space' in {r['name'] for r in db.execute('PRAGMA table_info(chunks)')}
    assert tuple(db.execute('SELECT text,embedding,embedding_space FROM chunks').fetchone()) == ('Fiktiver Originaltext','[1,0]',None)
    assert db.execute('SELECT index_status FROM versions').fetchone()[0] == 'keyword_only'
    db.close()


def test_hetzner_key_is_not_inherited_by_other_embedding_service(monkeypatch,tmp_path):
    (tmp_path/'.token').write_text('legacy-private-key')
    monkeypatch.setenv('AI_EMBEDDING_BASE_URL','http://localhost:9001/v1')
    c=inference.load_config()
    assert c.chat.key=='legacy-private-key' and c.embedding.key==''
    assert 'legacy-private-key' not in repr(c)


def test_unknown_vectors_and_dynamic_status_show_reindex_need(monkeypatch):
    local(monkeypatch);db=archive()
    db.execute("UPDATE chunks SET embedding_space=NULL WHERE id='own'")
    monkeypatch.setattr(rag,'_embed',lambda t:pytest.fail('Unknown vectors must not be used'))
    rows,warnings=rag._retrieve(db,'own','Stromkosten',False,[])
    assert len(rows)==1 and len(warnings)==1
    from backend.api.documents import version_shape
    db.execute("UPDATE versions SET index_status='ready' WHERE id='own'")
    version=db.execute("SELECT * FROM versions WHERE id='own'").fetchone()
    assert version_shape(version,db)['index_status']=='keyword_only'
    db.close()


def test_failed_reindex_retains_working_vectors(monkeypatch):
    local(monkeypatch);db=archive();space=inference.load_config().embedding_space
    db.execute("UPDATE chunks SET embedding_space=? WHERE id='own'",(space,));db.commit()
    def fail(text): raise inference.InferenceError('Fiktiver Ausfall')
    monkeypatch.setattr(rag,'_embed',fail)
    assert 'bisherige Suchindex bleibt erhalten' in rag.index_version(db,'own')
    assert tuple(db.execute("SELECT embedding,embedding_space FROM chunks WHERE id='own'").fetchone())==('[1,0]',space)
    assert db.execute("SELECT index_status FROM versions WHERE id='own'").fetchone()[0]=='ready'
    db.close()


def test_key_to_remote_http_requires_opt_in(monkeypatch):
    local(monkeypatch);monkeypatch.setenv('AI_BASE_URL','http://model.example.org/v1');monkeypatch.setenv('AI_API_KEY','private-key')
    calls=[]
    def request(url,**kwargs):
        calls.append(url);return httpx.Response(200,json={},request=httpx.Request('POST',url))
    monkeypatch.setattr(inference.httpx,'post',request)
    assert not inference.get_config_status()['configured']
    with pytest.raises(inference.InferenceError,match='HTTPS'): inference.post('/embeddings',{})
    assert not calls
    monkeypatch.setenv('AI_ALLOW_INSECURE_HTTP','true');inference.post('/embeddings',{})
    assert inference.get_config_status()['configured']
    assert len(calls)==1


def test_unreadable_key_encoding_is_safe(monkeypatch,tmp_path):
    path=tmp_path/'key';path.write_bytes(b'\xff\xfe')
    monkeypatch.setenv('AI_API_KEY_FILE',str(path))
    with pytest.raises(inference.InferenceError) as err: inference.load_config()
    assert str(path) not in str(err.value)


@pytest.mark.parametrize('usage,expected', [
    ({'prompt_tokens':1200,'completion_tokens':80,'total_tokens':1280}, {'input_tokens':1200,'output_tokens':80,'total_tokens':1280}),
    ({'prompt_tokens':1200,'completion_tokens':80}, {'input_tokens':1200,'output_tokens':80,'total_tokens':1280}),
    ({'total_tokens':1280}, {'input_tokens':None,'output_tokens':None,'total_tokens':1280}),
    ({'prompt_tokens':0,'completion_tokens':0}, {'input_tokens':0,'output_tokens':0,'total_tokens':0}),
    ({'prompt_tokens':30}, {'input_tokens':30,'output_tokens':None,'total_tokens':None}),
    ({'prompt_tokens':True,'completion_tokens':-1,'total_tokens':'1280'}, None),
    ({'prompt_tokens':float('nan'),'completion_tokens':float('inf')}, None),
    ({'total_tokens':2**54}, None),
    ({'prompt_tokens':100,'total_tokens':10}, None),
    ({'prompt_tokens':100,'completion_tokens':50,'total_tokens':120}, None),
    (None,None),
    ('unexpected',None),
])
def test_provider_token_usage_is_optional_and_validated(usage,expected):
    assert inference.chat_token_usage({'usage':usage})==expected
