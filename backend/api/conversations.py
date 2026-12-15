"""Private conversations and grounded answers."""
from __future__ import annotations
import importlib
import json
from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from .. import document_lifecycle as lifecycle, token_budget
from ..security import new_id, now_iso
from ..access import AccessRevoked
from ..db import DATABASE_ERRORS
from ..storage.lease import LeaseLost
from .dependencies import DEFAULT_CONV_TITLE, NO_STORE, get_conn, get_ctx, log, member_role, nf, valid_id
from .schemas import ChatIn, DeleteConversationIn


STATUSES = ("confirmed", "unconfirmed", "incorrect")


def paragraph_checks(value):
    """One status and reason code per answer paragraph, or nothing at all."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, list) or not all(
            isinstance(c, dict) and c.get("status") in STATUSES and isinstance(c.get("reason"), str)
            and c["reason"].isascii() and c["reason"].isalpha() and len(c["reason"]) <= 32 for c in value):
        return []
    return [{"status": c["status"], "reason": c["reason"]} for c in value]


def register_routes(app):
    # ---------- Unterhaltungen ----------
    @app.get("/api/conversations")
    def list_conversations(ctx=Depends(get_ctx), conn=Depends(get_conn)):
        return [dict(id=r["id"], title=r["title"], created_at=r["created_at"]) for r in conn.execute(
            "SELECT id,title,created_at FROM conversations WHERE user_id=? AND workspace_id=? "
            "ORDER BY created_at DESC, rowid DESC", (ctx["id"], ctx["workspace_id"]))]

    @app.post("/api/conversations")
    def create_conversation(ctx=Depends(get_ctx), conn=Depends(get_conn)):
        cid, created = new_id(), now_iso()
        conn.execute("INSERT INTO conversations(id,user_id,title,created_at,workspace_id) VALUES(?,?,?,?,?)",
                     (cid, ctx["id"], DEFAULT_CONV_TITLE, created, ctx["workspace_id"]))
        return {"id": cid, "title": DEFAULT_CONV_TITLE, "created_at": created}

    def owned_conversation(conn, ctx, cid):
        row = conn.execute("SELECT * FROM conversations WHERE id=? AND user_id=? AND workspace_id=?",
                           (valid_id(cid), ctx["id"], ctx["workspace_id"])).fetchone()
        if row is None:
            raise nf("Unterhaltung nicht gefunden.")
        return row

    @app.delete("/api/conversations")
    def delete_all_conversations(body: DeleteConversationIn, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        if not body.confirmed:
            raise HTTPException(422, "Bitte bestätige das endgültige Löschen deiner Gespräche in diesem Workspace.")
        conn.begin_write()
        try:
            if member_role(conn, ctx["workspace_id"], ctx["id"]) is None:
                raise nf()
            deleted = conn.execute("DELETE FROM conversations WHERE user_id=? AND workspace_id=?",
                                   (ctx["id"], ctx["workspace_id"])).rowcount
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return JSONResponse({"ok": True, "deleted_count": deleted}, headers=NO_STORE)

    @app.delete("/api/conversations/{conversation_id}")
    def delete_conversation(conversation_id: str, body: DeleteConversationIn,
                            ctx=Depends(get_ctx), conn=Depends(get_conn)):
        if not body.confirmed:
            raise HTTPException(422, "Bitte bestätige das endgültige Löschen des Chats.")
        conn.begin_write()
        try:
            if member_role(conn, ctx["workspace_id"], ctx["id"]) is None:
                raise nf()
            owned_conversation(conn, ctx, conversation_id)
            # Foreign-key cascade removes all messages, including their stored citations.
            conn.execute("DELETE FROM conversations WHERE id=? AND user_id=? AND workspace_id=?",
                         (conversation_id, ctx["id"], ctx["workspace_id"]))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @app.get("/api/conversations/{conversation_id}/messages")
    def list_messages(conversation_id: str, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        owned_conversation(conn, ctx, conversation_id)
        out = []
        for r in conn.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at, rowid",
                              (conversation_id,)):
            try:
                cites = json.loads(r["citations"] or "[]")
            except ValueError:
                cites = []
            for citation in cites:
                if not isinstance(citation, dict):
                    continue
                status = lifecycle.source_status(conn, ctx["workspace_id"], citation.get("document_id"))
                citation["source_status"] = status  # active | trashed | deleted (dynamisch, nie gespeichert)
                if status == "deleted":
                    citation["quote"], citation["boxes"] = "", []
                    continue
                # The cited version is immutable; its latest-status is not.
                latest = conn.execute(
                    "SELECT MAX(v.number) AS number FROM versions v JOIN documents d ON d.id=v.document_id "
                    "WHERE d.id=? AND d.workspace_id=?", (citation.get("document_id"), ctx["workspace_id"])).fetchone()
                if latest and latest["number"] is not None:
                    citation["is_latest"] = citation.get("version") == latest["number"]
            out.append({"id": r["id"], "role": r["role"], "content": r["content"], "citations": cites,
                        "checks": paragraph_checks(r["checks"]), "created_at": r["created_at"]})
        return out

    @app.post("/api/chat")
    def chat(body: ChatIn, ctx=Depends(get_ctx), conn=Depends(get_conn)):
        user, workspace_id = ctx, ctx["workspace_id"]
        question = body.question.strip()
        if not question:
            raise HTTPException(422, "Bitte eine Frage eingeben.")
        if body.history and (body.save_chat or body.conversation_id):
            raise HTTPException(422, "Temporärer Verlauf ist nur für ungespeicherte Gespräche ohne Gesprächskennung erlaubt.")
        conv = None
        history: list[dict] = []
        context_warning = None
        # Revision VOR Verlauf und Retrieval festhalten; Änderung bis zum Speichern => 409.
        revision = lifecycle.archive_revision(conn, workspace_id)
        if body.conversation_id:
            conv = owned_conversation(conn, ctx, body.conversation_id)
            rows = conn.execute("SELECT role,content,citations FROM messages WHERE conversation_id=? "
                                "ORDER BY created_at DESC, rowid DESC LIMIT 6", (conv["id"],)).fetchall()
            cite_lists = []
            for r in rows:
                try:
                    parsed = json.loads(r["citations"] or "[]")
                except ValueError:
                    parsed = []
                cite_lists.append(parsed if isinstance(parsed, list) else [])
            if lifecycle.history_sources_valid(conn, workspace_id, cite_lists):
                history = [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
            elif rows:
                context_warning = ("Frühere Antworten stützen sich auf Dokumente im Papierkorb, gelöschte Dokumente "
                                   "oder Dokumente in Erfassung und wurden nicht als Kontext verwendet.")
        if body.history:
            cite_lists = [[{"document_id": document_id} for document_id in message.source_document_ids]
                          for message in body.history]
            if lifecycle.history_sources_valid(conn, workspace_id, cite_lists):
                history = [{"role": message.role, "content": message.content} for message in body.history]
            else:
                context_warning = "Frühere Antworten mit nicht mehr verfügbaren Quellen wurden nicht als Kontext verwendet."
        rag = None
        try:
            rag = importlib.import_module("backend.rag")
            token_budget.flush_pending(app.state.settings, app.state.database_lease.check, workspace_id)
            token_budget.check(conn, workspace_id)
            with token_budget.chat_scope(app.state.settings, workspace_id, app.state.database_lease.check, conn.check_access):
                result = rag.answer_question(conn, workspace_id, question, body.include_history, history)
            answer = str(result["answer"])
            citations = list(result.get("citations") or [])
            checks = paragraph_checks(result.get("checks"))
            warnings = [str(w) for w in (result.get("warnings") or [])]
            if context_warning:
                warnings.append(context_warning)
            json.dumps(citations)
        except (AccessRevoked, token_budget.BudgetError, LeaseLost, *DATABASE_ERRORS):
            raise
        except Exception as e:
            log.error("Chat fehlgeschlagen: %s", type(e).__name__)
            inference_error = getattr(rag, "InferenceError", None)
            if isinstance(inference_error, type) and isinstance(e, inference_error) and str(e).strip():
                raise HTTPException(502, str(e)[:500])
            raise HTTPException(502, "Die Antwort konnte nicht erstellt werden. Bitte später erneut versuchen.")

        created = now_iso()
        mid = new_id()
        conn.begin_write()
        try:
            # Die Antwort kann lange gedauert haben: Mitgliedschaft (und Unterhaltung) erneut prüfen,
            # sonst wird nach einem Entzug weder gespeichert noch geantwortet.
            if member_role(conn, workspace_id, user["id"]) is None:
                raise nf()
            if lifecycle.archive_revision(conn, workspace_id) != revision:
                raise HTTPException(409, "Der Dokumentbestand hat sich während der Antwort geändert. "
                                         "Bitte stelle die Frage erneut.")
            if conv is not None and conn.execute("SELECT 1 FROM conversations WHERE id=? AND user_id=? AND workspace_id=?",
                                                 (conv["id"], user["id"], workspace_id)).fetchone() is None:
                raise nf("Unterhaltung nicht gefunden.")
            cid = None
            if body.save_chat:
                if conv is None:
                    cid = new_id()
                    conn.execute("INSERT INTO conversations(id,user_id,title,created_at,workspace_id) VALUES(?,?,?,?,?)",
                                 (cid, user["id"], " ".join(question.split())[:70], created, workspace_id))
                else:
                    cid = conv["id"]
                    if conv["title"] == DEFAULT_CONV_TITLE and conn.execute(
                            "SELECT 1 FROM messages WHERE conversation_id=? LIMIT 1", (cid,)).fetchone() is None:
                        conn.execute("UPDATE conversations SET title=? WHERE id=?",
                                     (" ".join(question.split())[:70], cid))
                conn.execute("INSERT INTO messages(id,conversation_id,role,content,citations,created_at) "
                             "VALUES(?,?,?,?,?,?)", (new_id(), cid, "user", question, "[]", created))
                conn.execute("INSERT INTO messages(id,conversation_id,role,content,citations,checks,created_at) "
                             "VALUES(?,?,?,?,?,?,?)", (mid, cid, "assistant", answer, json.dumps(citations),
                                                       json.dumps(checks), now_iso()))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return JSONResponse({"conversation_id": cid, "answer": answer, "citations": citations,
                             "checks": checks, "warnings": warnings, "message_id": mid, "chat_usage": result.get("chat_usage")}, headers=NO_STORE)

