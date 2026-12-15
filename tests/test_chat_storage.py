from conftest import foreign_key_violations
import pytest

from backend.db import connect
from conftest import make_pdf, upload


def test_unsaved_chat_and_followups_never_create_archive_records(client, app, fake_rag):
    doc = upload(client, make_pdf(['Fiktiver Beleg']), 'fixture.pdf').json()['document']
    response = client.post('/api/chat', json={'question':'Temporäre Frage', 'save_chat':False})
    assert response.status_code == 200
    assert response.json()['conversation_id'] is None
    history = [
        {'role':'user','content':'Temporäre Frage'},
        {'role':'assistant','content':response.json()['answer'],'source_document_ids':[doc['id']]},
    ]
    result=client.post('/api/chat',json={'question':'Und davor?', 'save_chat':False,'history':history})
    assert result.status_code==200
    assert fake_rag.calls['answer'][-1][-1]==[
        {'role':'user','content':'Temporäre Frage'}, {'role':'assistant','content':response.json()['answer']}]
    assert client.get('/api/conversations').json()==[]
    with connect(app.state.settings.database_url) as conn:
        assert conn.execute('SELECT COUNT(*) FROM conversations').fetchone()[0]==0
        assert conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]==0


def test_unsaved_reply_does_not_modify_an_existing_saved_chat(client, app):
    cid=client.post('/api/chat',json={'question':'Gespeicherte Frage'}).json()['conversation_id']
    before=client.get(f'/api/conversations/{cid}/messages').json()
    r=client.post('/api/chat',json={'question':'Nicht speichern','conversation_id':cid,'save_chat':False})
    assert r.status_code==200 and r.json()['conversation_id'] is None
    assert client.get(f'/api/conversations/{cid}/messages').json()==before
    assert len(client.get('/api/conversations').json())==1


@pytest.mark.parametrize('body',[
    {'save_chat':'false'},
    {'history':[{'role':'user','content':'Not allowed in saved mode'}]},
    {'save_chat':False,'history':[{'role':'system','content':'No system role'}]},
    {'save_chat':False,'history':[{'role':'user','content':'x'}]*7},
])
def test_storage_mode_and_temporary_context_are_strict(client,body):
    assert client.post('/api/chat',json={'question':'Test',**body}).status_code==422
    assert client.get('/api/conversations').json()==[]


def test_temporary_context_drops_deleted_and_cross_workspace_sources(client,second_client,fake_rag):
    own=upload(client,make_pdf(['Own fixture'])).json()['document']['id']
    foreign=upload(second_client,make_pdf(['Foreign fixture'])).json()['document']['id']
    assert client.post(f'/api/documents/{own}/trash').status_code==200
    for document_id in [own,foreign]:
        r=client.post('/api/chat',json={'question':'Follow-up','save_chat':False,
            'history':[{'role':'assistant','content':'Previous answer','source_document_ids':[document_id]}]})
        assert r.status_code==200 and r.json()['warnings']
        assert fake_rag.calls['answer'][-1][-1]==[]


def test_temporary_answer_rechecks_access_before_return(client,app,fake_rag):
    workspace=client.get('/api/workspaces').json()[0]['id']
    def remove(conn): conn.execute('DELETE FROM workspace_members WHERE workspace_id=?',(workspace,))
    fake_rag.hook=lambda conn,_:remove(conn)
    assert client.post('/api/chat',json={'question':'No access','save_chat':False}).status_code==404
    with connect(app.state.settings.database_url) as conn:
        assert conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]==0


def test_delete_all_requires_confirmation_and_preserves_other_users_and_workspaces(client,second_client,app):
    workspace=client.get('/api/workspaces').json()[0]['id']
    invitation=client.post(f'/api/workspaces/{workspace}/invites',json={'email':'b@example.org'}).json()
    assert second_client.post('/api/invites/accept',json={'token':invitation['token']}).status_code==200
    shared_headers={'X-Workspace-ID':workspace}
    foreign=second_client.post('/api/chat',headers=shared_headers,json={'question':'Other member private chat'}).json()['conversation_id']
    for number in range(3):
        assert client.post('/api/chat',json={'question':f'My chat {number}'}).status_code==200
    own_chat=client.get('/api/conversations').json()[0]['id']
    # The workspace owner has no special access to another member's private chat.
    assert client.get(f'/api/conversations/{foreign}/messages').status_code==404
    assert client.request('DELETE',f'/api/conversations/{foreign}',json={'confirmed':True}).status_code==404
    assert client.post('/api/chat',json={'question':'No access','conversation_id':foreign}).status_code==404
    assert second_client.get(f'/api/conversations/{own_chat}/messages',headers=shared_headers).status_code==404
    assert second_client.request('DELETE',f'/api/conversations/{own_chat}',headers=shared_headers,json={'confirmed':True}).status_code==404
    other=client.post('/api/workspaces',json={'name':'Other workspace'}).json()['id']
    other_headers={'X-Workspace-ID':other}
    own_other=client.post('/api/chat',headers=other_headers,json={'question':'Own other workspace'}).json()['conversation_id']
    for body in [{},{'confirmed':False},{'confirmed':'true'}]:
        assert client.request('DELETE','/api/conversations',json=body).status_code==422
    assert len(client.get('/api/conversations').json())==3
    r=client.request('DELETE','/api/conversations',json={'confirmed':True})
    assert r.status_code==200 and r.json()['deleted_count']==3
    assert client.get('/api/conversations').json()==[]
    assert client.get('/api/conversations',headers=other_headers).json()[0]['id']==own_other
    assert second_client.get('/api/conversations',headers=shared_headers).json()[0]['id']==foreign
    with connect(app.state.settings.database_url) as conn:
        assert conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0]==4
        assert foreign_key_violations(conn)==[]
    assert client.request('DELETE','/api/conversations',json={'confirmed':True}).json()['deleted_count']==0
    owner_new=client.post('/api/chat',json={'question':'New owner conversation'}).json()['conversation_id']
    assert second_client.request('DELETE','/api/conversations',headers=shared_headers,json={'confirmed':True}).json()['deleted_count']==1
    assert client.get('/api/conversations').json()[0]['id']==owner_new
    assert second_client.get('/api/conversations',headers=shared_headers).json()==[]


def test_bulk_delete_during_reply_cannot_recreate_deleted_conversation(client,fake_rag):
    cid=client.post('/api/chat',json={'question':'Saved'}).json()['conversation_id']
    def erase(conn,workspace):
        assert client.request('DELETE','/api/conversations',json={'confirmed':True}).status_code==200
    fake_rag.hook=erase
    assert client.post('/api/chat',json={'question':'In flight','conversation_id':cid}).status_code==404
    assert client.get('/api/conversations').json()==[]


@pytest.mark.parametrize('save_chat',[True,False])
def test_chat_returns_usage_for_saved_and_temporary_answers(client,fake_rag,save_chat):
    original=fake_rag.answer_question
    usage={'input_tokens':100,'output_tokens':20,'total_tokens':120}
    def answer(*args): return {**original(*args),'chat_usage':usage}
    fake_rag.answer_question=answer
    result=client.post('/api/chat',json={'question':'Fiktive Frage','save_chat':save_chat})
    assert result.status_code==200
    assert result.json()['chat_usage']==usage


def test_paragraph_checks_are_returned_and_stored_with_the_answer(client, fake_rag):
    original = fake_rag.answer_question
    checks = [{'status': 'confirmed', 'reason': 'supported'}, {'status': 'incorrect', 'reason': 'contradicted'}]
    fake_rag.answer_question = lambda *args: {**original(*args), 'answer': 'Erste Aussage [1]\n\nZweite Aussage [1]',
                                              'checks': [dict(c, detail='not stored') for c in checks]}
    result = client.post('/api/chat', json={'question': 'Fiktive Frage'}).json()
    assert result['checks'] == checks
    stored = client.get(f"/api/conversations/{result['conversation_id']}/messages").json()
    assert [m.get('checks') for m in stored] == [[], checks]


@pytest.mark.parametrize('checks', [None, 'confirmed', [{'status': 'green', 'reason': 'supported'}],
                                    [{'status': 'confirmed', 'reason': '<b>'}], [{'status': 'confirmed'}]])
def test_unknown_check_values_are_never_stored_or_returned(client, fake_rag, checks):
    original = fake_rag.answer_question
    fake_rag.answer_question = lambda *args: {**original(*args), 'checks': checks}
    result = client.post('/api/chat', json={'question': 'Fiktive Frage'}).json()
    assert result['checks'] == []
    assert client.get(f"/api/conversations/{result['conversation_id']}/messages").json()[1]['checks'] == []
