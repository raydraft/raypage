from conftest import foreign_key_violations
import pytest

from backend.db import connect
from conftest import make_pdf, upload


def create_chat(client):
    response = client.post('/api/chat', json={'question': 'Eine fiktive Frage zum Dokument'})
    assert response.status_code == 200
    return response.json()['conversation_id']


@pytest.mark.parametrize('body', [None, {}, {'confirmed': False}, {'confirmed': 'true'}, {'confirmed': 1}])
def test_chat_deletion_requires_explicit_boolean_confirmation(client, body):
    cid = create_chat(client)
    response = client.request('DELETE', f'/api/conversations/{cid}', **({'json': body} if body is not None else {}))
    assert response.status_code == 422
    assert len(client.get(f'/api/conversations/{cid}/messages').json()) == 2


def test_deletion_removes_entire_chat_and_preserves_other_chats_and_documents(client, app):
    doc = upload(client, make_pdf(['Ein fiktives Dokument mit ausreichendem Text fuer den Quellenbeleg.'])).json()
    cid = create_chat(client)
    other = client.post('/api/conversations').json()['id']
    client.post('/api/chat', json={'conversation_id': cid, 'question': 'Eine weitere Frage'})
    response = client.request('DELETE', f'/api/conversations/{cid}', json={'confirmed': True})
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert client.get(f'/api/conversations/{cid}/messages').status_code == 404
    assert {c['id'] for c in client.get('/api/conversations').json()} == {other}
    assert client.get(f"/api/versions/{doc['version']['id']}/file").status_code == 200
    c = connect(app.state.settings.database_url)
    assert c.execute('SELECT COUNT(*) FROM messages WHERE conversation_id=?', (cid,)).fetchone()[0] == 0
    assert c.execute('SELECT COUNT(*) FROM conversations WHERE id=?', (cid,)).fetchone()[0] == 0
    assert foreign_key_violations(c) == []
    c.close()


def test_other_users_and_workspaces_cannot_delete_private_chat(client, second_client, app):
    cid = create_chat(client)
    c = connect(app.state.settings.database_url)
    ws = c.execute('SELECT workspace_id FROM conversations WHERE id=?', (cid,)).fetchone()[0]
    other_user = c.execute("SELECT id FROM users WHERE email='b@example.org'").fetchone()[0]
    c.execute("INSERT INTO workspace_members(workspace_id,user_id,role,created_at) VALUES(?,?,'member','now')", (ws, other_user))
    c.close()
    assert second_client.request('DELETE', f'/api/conversations/{cid}', headers={'X-Workspace-ID': ws},
                                 json={'confirmed': True}).status_code == 404
    different_ws = client.post('/api/workspaces', json={'name': 'Anderer Workspace'}).json()['id']
    assert client.request('DELETE', f'/api/conversations/{cid}', headers={'X-Workspace-ID': different_ws},
                          json={'confirmed': True}).status_code == 404
    assert len(client.get(f'/api/conversations/{cid}/messages', headers={'X-Workspace-ID': ws}).json()) == 2


def test_revoked_member_cannot_delete_chat(client, app):
    cid = create_chat(client)
    c = connect(app.state.settings.database_url)
    c.execute('DELETE FROM workspace_members')
    assert client.request('DELETE', f'/api/conversations/{cid}', json={'confirmed': True}).status_code == 404
    assert c.execute('SELECT COUNT(*) FROM conversations WHERE id=?', (cid,)).fetchone()[0] == 1
    c.close()


def test_in_flight_answer_cannot_recreate_deleted_chat(client, app, fake_rag):
    cid = create_chat(client)
    def remove_during_answer(conn, workspace):
        conn.execute('DELETE FROM conversations WHERE id=? AND workspace_id=?', (cid, workspace))
    fake_rag.hook = remove_during_answer
    response = client.post('/api/chat', json={'conversation_id': cid, 'question': 'Eine noch laufende Frage'})
    assert response.status_code == 404
    c = connect(app.state.settings.database_url)
    assert c.execute('SELECT COUNT(*) FROM conversations').fetchone()[0] == 0
    assert c.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0
    c.close()
