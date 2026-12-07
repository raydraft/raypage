import React, { useState } from "react";

import { ChevronRight, MessageSquare, Plus, Trash2 } from "lucide-react";

import { errorText, useWorkspaceApi } from "./api";

import { ChatUsage, Citation, unavailable, sourceStatusLabel, Message, Conversation, dateLabel } from "./models";
import { Spinner, Modal } from "./ui";

export function ConversationLibrary({ conversations, onClose, onNew, onOpen, onDeleted, onDeletedAll }: {
  conversations: Conversation[]; onClose: () => void; onNew: () => void;
  onOpen: (conversation: Conversation) => Promise<void>; onDeleted: (id: string) => void; onDeletedAll: () => void;
}) {
  const { api } = useWorkspaceApi();
  const [confirmation, setConfirmation] = useState<Conversation | "all" | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const remove = async () => {
    if (!confirmation || busy) return;
    setBusy(true); setError("");
    try {
      await api(confirmation === "all" ? "/conversations" : `/conversations/${confirmation.id}`,
        { method: "DELETE", body: JSON.stringify({ confirmed: true }) });
      if (confirmation === "all") onDeletedAll();
      else onDeleted(confirmation.id);
      setConfirmation(null);
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };
  return <Modal title="Deine Gespräche" subtitle="Deine privaten Gespräche in diesem Workspace."
    onClose={() => { if (!busy) onClose(); }}>
    {confirmation ? <section className="delete-confirmation" role="alertdialog"
      aria-labelledby="delete-chat-title" aria-describedby="delete-chat-description">
      <h3 id="delete-chat-title">{confirmation === "all" ? "Alle eigenen Gespräche löschen?" : "Chat endgültig löschen?"}</h3>
      {confirmation !== "all" && <p><strong>{confirmation.title || "Neues Gespräch"}</strong></p>}
      <p id="delete-chat-description">{confirmation === "all"
        ? "Alle deine gespeicherten Gespräche in diesem Workspace werden einschließlich Nachrichten und Quellenbelegen dauerhaft gelöscht. Gespräche anderer Nutzer und in anderen Workspaces bleiben erhalten."
        : "Alle Nachrichten und Quellenbelege dieses Chats werden dauerhaft gelöscht."}
        Die Dokumente im Archiv bleiben erhalten. Das Löschen lässt sich nicht rückgängig machen.</p>
      <div className="confirmation-actions">
        <button className="secondary" autoFocus disabled={busy} onClick={() => { setConfirmation(null); setError(""); }}>Abbrechen</button>
        <button className="danger-button" disabled={busy} onClick={remove}>
          {busy ? <Spinner /> : <Trash2 size={16} />}{confirmation === "all" ? "Alle endgültig löschen" : "Chat endgültig löschen"}</button>
      </div>
    </section> : <>
      <button className="secondary full" disabled={busy} onClick={onNew}><Plus size={17} />Neues Gespräch</button>
      <button className="text-button delete-all-chats" disabled={busy || !conversations.length}
        onClick={() => { setConfirmation("all"); setError(""); }}><Trash2 size={16} />Alle eigenen Gespräche löschen</button>
      <div className="conversation-list">
        {conversations.map(c => <div key={c.id} className="conversation-entry">
          <button className="conversation-row" disabled={busy} onClick={async () => {
            setBusy(true);
            try { await onOpen(c); } finally { setBusy(false); }
          }}><MessageSquare size={18} /><span><strong>{c.title || "Neues Gespräch"}</strong>
              <small>{dateLabel(c.created_at)}</small></span><ChevronRight size={16} /></button>
          <button className="icon-button trash-action" disabled={busy} title="Chat löschen"
            aria-label={`„${c.title || "Neues Gespräch"}“: Chat löschen`}
            onClick={() => { setConfirmation(c); setError(""); }}><Trash2 size={17} /></button>
        </div>)}
        {!conversations.length && <p className="list-empty">Hier erscheinen deine ersten Gespräche.</p>}
      </div>
    </>}
    {error && <div className="error-box" role="alert">{error}</div>}
  </Modal>;
}

export function AnswerText({
  message,
  onCitation,
}: {
  message: Message;
  onCitation: (c: Citation) => void;
}) {
  return (
    <div className="answer-text">
      {message.content.split("\n\n").map((para, i) => (
        <p key={i}>
          {para.split(/(\[\d+\])/g).map((part, j) => {
            const match = part.match(/^\[(\d+)\]$/);
            const citation = match
              ? message.citations.find((c) => c.id === Number(match[1]))
              : null;
            return citation ? (
              <button
                key={j}
                className="inline-citation"
                title={unavailable(citation) ? sourceStatusLabel(citation) : `${citation.title}, Seite ${citation.page}`}
                disabled={unavailable(citation)}
                aria-label={`Quelle ${citation.id}${unavailable(citation) ? ": " + sourceStatusLabel(citation) : ""}`}
                onClick={() => onCitation(citation)}
              >
                {citation.id}
              </button>
            ) : (
              <React.Fragment key={j}>{part}</React.Fragment>
            );
          })}
        </p>
      ))}
    </div>
  );
}


export function TokenUsage({ usage }: { usage: ChatUsage | null | undefined }) {
  if (usage === undefined) return null;
  const number = (value: number) => value.toLocaleString("de-DE");
  const parts = usage ? [
    usage.total_tokens !== null ? `${number(usage.total_tokens)} gesamt` : null,
    usage.input_tokens !== null ? `${number(usage.input_tokens)} Eingabe` : null,
    usage.output_tokens !== null ? `${number(usage.output_tokens)} Ausgabe` : null,
  ].filter(Boolean) : [];
  return <p className="token-usage" aria-live="polite"
    title="Chat-Modell inklusive Frage, Systemanweisungen, Verlauf und Dokumentauszügen. Ohne Suchvektoren und Dokumentverarbeitung.">
    {parts.length ? `Chat-Tokens, letzte Antwort: ${parts.join(" · ")}` : "Chat-Tokens: keine Angaben verfügbar."}
  </p>;
}
