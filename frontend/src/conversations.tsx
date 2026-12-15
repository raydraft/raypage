import { locale, systemText, t } from "./i18n";
import React, { useState } from "react";

import { ChevronRight, MessageSquare, Plus, Trash2 } from "lucide-react";

import { errorText, useWorkspaceApi } from "./api";

import { ChatUsage, Check, Citation, paragraphChecks, unavailable, sourceStatusLabel, Message, Conversation, dateLabel } from "./models";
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
  return <Modal title={t("Deine Gespräche")} subtitle={t("Deine privaten Gespräche in diesem Workspace.")}
    onClose={() => { if (!busy) onClose(); }}>
    {confirmation ? <section className="delete-confirmation" role="alertdialog"
      aria-labelledby="delete-chat-title" aria-describedby="delete-chat-description">
      <h3 id="delete-chat-title">{confirmation === "all" ? t("Alle eigenen Gespräche löschen?") : t("Chat endgültig löschen?")}</h3>
      {confirmation !== "all" && <p><strong>{confirmation.title || t("Neues Gespräch")}</strong></p>}
      <p id="delete-chat-description">{confirmation === "all"
        ? t("Alle deine gespeicherten Gespräche in diesem Workspace werden einschließlich Nachrichten und Quellenbelegen dauerhaft gelöscht. Gespräche anderer Nutzer und in anderen Workspaces bleiben erhalten.")
        : t("Alle Nachrichten und Quellenbelege dieses Chats werden dauerhaft gelöscht.")} {t("Die Dokumente im Archiv bleiben erhalten. Das Löschen lässt sich nicht rückgängig machen.")}</p>
      <div className="confirmation-actions">
        <button className="secondary" autoFocus disabled={busy} onClick={() => { setConfirmation(null); setError(""); }}>{t("Abbrechen")}</button>
        <button className="danger-button" disabled={busy} onClick={remove}>
          {busy ? <Spinner /> : <Trash2 size={16} />}{confirmation === "all" ? t("Alle endgültig löschen") : t("Chat endgültig löschen")}</button>
      </div>
    </section> : <>
      <button className="secondary full" disabled={busy} onClick={onNew}><Plus size={17} />{t("Neues Gespräch")}</button>
      <button className="text-button delete-all-chats" disabled={busy || !conversations.length}
        onClick={() => { setConfirmation("all"); setError(""); }}><Trash2 size={16} />{t("Alle eigenen Gespräche löschen")}</button>
      <div className="conversation-list">
        {conversations.map(c => <div key={c.id} className="conversation-entry">
          <button className="conversation-row" disabled={busy} onClick={async () => {
            setBusy(true);
            try { await onOpen(c); } finally { setBusy(false); }
          }}><MessageSquare size={18} /><span><strong>{c.title || t("Neues Gespräch")}</strong>
              <small>{dateLabel(c.created_at)}</small></span><ChevronRight size={16} /></button>
          <button className="icon-button trash-action" disabled={busy} title={t("Chat löschen")}
            aria-label={t("„{0}“: Chat löschen", { 0: c.title || t("Neues Gespräch") })}
            onClick={() => { setConfirmation(c); setError(""); }}><Trash2 size={17} /></button>
        </div>)}
        {!conversations.length && <p className="list-empty">{t("Hier erscheinen deine ersten Gespräche.")}</p>}
      </div>
    </>}
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
  </Modal>;
}

/** Why a paragraph has its colour. Unknown reasons from a newer server show the colour only. */
function checkNote({ reason }: Check) {
  switch (reason) {
    case "supported": return t("Die Quelle bestätigt diese Aussage.");
    case "unsupported": return t("Die Quelle belegt diese Aussage nicht.");
    case "contradicted": return t("Die Quelle sagt etwas anderes.");
    case "sources": return t("Der Quellenbeleg ließ sich nicht überprüfen.");
    case "numbers": return t("Zahlen oder Daten stehen so nicht in der Quelle.");
    case "calculation": return t("Die Berechnung ließ sich nicht überprüfen.");
    case "miscalculated": return t("Die Berechnung ergibt einen anderen Wert.");
    case "unchecked": return t("Diese Aussage wurde inhaltlich nicht geprüft.");
    default: return "";
  }
}

/** Summary beside the author. Stored answers without checks keep the earlier wording. */
export function answerLabel(message: Message) {
  if (message.citations.some(unavailable)) return t("Quellen nicht mehr vollständig verfügbar");
  const checks = paragraphChecks(message);
  if (checks.some(check => check.status === "incorrect")) return t("Widerspruch zur Quelle gefunden");
  if (checks.some(check => check.status === "unconfirmed")) return t("Nicht vollständig bestätigt");
  if (checks.length) return t("Von den Quellen bestätigt");
  return message.citations.length ? t("Mit Quellen belegt") : t("Keine ausreichenden Belege");
}

export function AnswerText({
  message,
  onCitation,
}: {
  message: Message;
  onCitation: (c: Citation) => void;
}) {
  const checks = paragraphChecks(message);
  return (
    <div className="answer-text">
      {message.content.split("\n\n").map((para, i) => {
        const check = checks[i], note = check ? checkNote(check) : "";
        return <p key={i} className={check ? "checked " + check.status : undefined}>
          {para.split(/(\[\d+\])/g).map((part, j) => {
            const match = part.match(/^\[(\d+)\]$/);
            const citation = match
              ? message.citations.find((c) => c.id === Number(match[1]))
              : null;
            return citation ? (
              <button
                key={j}
                className="inline-citation"
                title={unavailable(citation) ? sourceStatusLabel(citation) : t("{0}, Seite {1}", { 0: citation.title, 1: citation.page })}
                disabled={unavailable(citation)}
                aria-label={t("Quelle {0}{1}", { 0: citation.id, 1: unavailable(citation) ? ": " + sourceStatusLabel(citation) : "" })}
                onClick={() => onCitation(citation)}
              >
                {citation.id}
              </button>
            ) : (
              <React.Fragment key={j}>{part}</React.Fragment>
            );
          })}
          {note && <span className={check.status === "confirmed" ? "visually-hidden" : "check-note"}> {note}</span>}
        </p>;
      })}
    </div>
  );
}


export function TokenUsage({ usage }: { usage: ChatUsage | null | undefined }) {
  if (usage === undefined) return null;
  const number = (value: number) => value.toLocaleString(locale());
  const parts = usage ? [
    usage.total_tokens !== null ? t("{0} gesamt", { 0: number(usage.total_tokens) }) : null,
    usage.input_tokens !== null ? t("{0} Eingabe", { 0: number(usage.input_tokens) }) : null,
    usage.output_tokens !== null ? t("{0} Ausgabe", { 0: number(usage.output_tokens) }) : null,
  ].filter(Boolean) : [];
  return <p className="token-usage" aria-live="polite"
    title={t("Chat-Modell inklusive Frage, Systemanweisungen, Verlauf und Dokumentauszügen. Ohne Suchvektoren und Dokumentverarbeitung.")}>
    {parts.length ? t("Chat-Tokens, letzte Antwort: {0}", { 0: parts.join(" · ") }) : t("Chat-Tokens: keine Angaben verfügbar.")}
  </p>;
}
