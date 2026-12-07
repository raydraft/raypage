"""Workspace owners select only inboxes explicitly granted by the operator."""
from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool

from .. import inbox
from ..ingest import IngestError
from .dependencies import get_conn, get_user, require_owner


class RetryIn(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class InboxIn(BaseModel):
    source_id: str = Field(min_length=1, max_length=80)
    enabled: StrictBool = True


def register_routes(app):
    @app.get('/api/workspaces/{workspace_id}/inbox')
    def get_inbox(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        try:
            return inbox.status(conn, workspace_id, user)
        except inbox.InboxError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.put('/api/workspaces/{workspace_id}/inbox')
    def set_inbox(workspace_id: str, body: InboxIn, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        try:
            inbox.assign(conn, workspace_id, user, body.source_id, body.enabled)
            app.state.upload_worker.wake.set()
            return inbox.status(conn, workspace_id, user)
        except inbox.InboxError as exc:
            raise HTTPException(422, str(exc)) from None
        except IngestError as exc:
            raise HTTPException(exc.status, exc.message) from None

    @app.post('/api/workspaces/{workspace_id}/inbox/retry')
    def retry_inbox(workspace_id: str, body: RetryIn, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        try:
            inbox.retry(conn, workspace_id, user, body.sha256)
            app.state.upload_worker.wake.set()
            return inbox.status(conn, workspace_id, user)
        except inbox.InboxError as exc:
            raise HTTPException(422, str(exc)) from None
        except IngestError as exc:
            raise HTTPException(exc.status, exc.message) from None

    @app.delete('/api/workspaces/{workspace_id}/inbox', status_code=204)
    def remove_inbox(workspace_id: str, user=Depends(get_user), conn=Depends(get_conn)):
        require_owner(conn, user, workspace_id)
        conn.execute("DELETE FROM inbox_bindings WHERE workspace_id=? AND EXISTS "
                     "(SELECT 1 FROM workspace_members WHERE workspace_id=? AND user_id=? AND role='owner')",
                     (workspace_id, workspace_id, user['id']))
        return Response(status_code=204)
