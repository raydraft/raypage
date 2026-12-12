import { BudgetNotice, useTokenBudget } from "./token-budget";
import { canEdit } from "./roles";
import { WorkspaceAuditPage } from "./administration";
import { AccountMenu } from "./account-menu";
import { systemText, t } from "./i18n";
import { randomId } from "./ids";
import React, { useContext, useEffect, useRef, useState } from "react";

import { ArrowUp, Check, ChevronRight, CircleHelp, File, Files, FolderOpen, Layers3, LoaderCircle, LockKeyhole, MessageSquare, Plus, ShieldCheck, Upload, X, AlertCircle, Trash2, ListTodo } from "lucide-react";

import { api, errorText, User, useWorkspaceApi, WorkspaceContext } from "./api";
import { InboxSettings, InboxSummary, useInboxStatus } from "./inbox-settings";

import { ScanReview } from "./scan-review";
import { JobPanel, UploadJob, useUploadJobs } from "./upload-jobs";

import { ChatUsage, Version, Doc, Citation, DocumentAction, unavailable, sourceStatusLabel, Message, Conversation, Selection, Health } from "./models";
import { Brand, Spinner, ReleaseLinks, Modal } from "./ui";
import { UploadDialog } from "./upload-dialog";
import { DocumentLibrary } from "./document-library";
import { ConversationLibrary, AnswerText, TokenUsage } from "./conversations";
import { Viewer } from "./document-viewer";

export function Workspace({ user, onLogout, workspaceControls, auditOpen, onAuditChange, auditRevision, settingsOpen }: {
  user: User; onLogout: () => void; workspaceControls: React.ReactNode;
  settingsOpen: boolean; auditOpen: boolean; onAuditChange: (open: boolean) => void; auditRevision: number;
}) {
  const { api } = useWorkspaceApi();
  const workspace = useContext(WorkspaceContext)!;
  const writable = canEdit(workspace.role);
  const tokenBudget = useTokenBudget(workspace.id, workspace.role);
  const inbox = useInboxStatus(workspace.role === "owner" ? workspace.id : undefined);
  const inboxError = inbox.error || inbox.state?.binding?.error;
  const [docs, setDocs] = useState<Doc[]>([]),
    [health, setHealth] = useState<Health | null>(null),
    [healthError, setHealthError] = useState(""),
    [messages, setMessages] = useState<Message[]>([]),
    [conversations, setConversations] = useState<Conversation[]>([]),
    [conversationId, setConversationId] = useState<string | undefined>(),
    [selection, setSelection] = useState<Selection | null>(null),
    [question, setQuestion] = useState(""),
    [includeHistory, setIncludeHistory] = useState(false),
    [saveChat, setSaveChat] = useState(true),
    [chatUsage, setChatUsage] = useState<ChatUsage | null | undefined>(),
    [confirmSaveMode, setConfirmSaveMode] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [warnings, setWarnings] = useState<string[]>([]),
    [modal, setModal] = useState<"upload" | "library" | "conversations" | "jobs" | "inbox" | null>(
      null,
    ),
    [uploadDoc, setUploadDoc] = useState<string | undefined>(),
    [scanQueue, setScanQueue] = useState<Doc[]>([]),
    [scanBusy, setScanBusy] = useState(false),
    [mobilePane, setMobilePane] = useState<"chat" | "document">("chat");
  const bottom = useRef<HTMLDivElement>(null),
    textarea = useRef<HTMLTextAreaElement>(null);
  const archiveMain = useRef<HTMLElement>(null);
  const secondaryPage = auditOpen || settingsOpen;
  const wasAuditOpen = useRef(secondaryPage);
  const pendingUploads = useRef(new Set<string>());
  useEffect(() => {
    if (!writable) { pendingUploads.current.clear(); setScanQueue([]); setScanBusy(false); setModal(value => value === "upload" ? null : value); }
  }, [writable]);
  const [viewerRevision, setViewerRevision] = useState(0);
  const openingJob = useRef(false);
  const refreshDocs = async () => setDocs(await api<Doc[]>("/documents"));
  const uploads = useUploadJobs(async jobs => {
    await refreshDocs();
    if (jobs.some(job => job.kind === "ocr" && job.result_version_id === selection?.versionId)) {
      setViewerRevision(value => value + 1);
    }
  });
  const awaitingReview = writable ? uploads.jobs.filter(job => job.status === "done" && job.needs_review).length : 0;
  const failedJobs = uploads.jobs.filter(job => job.status === "failed").length;
  const openJob = async (job: UploadJob) => {
    const current = await api<Doc[]>("/documents");
    setDocs(current);
    const document = current.find(d => d.id === job.result_document_id);
    if (!document) throw new Error("Das Dokument ist nicht mehr im Archiv verfügbar.");
    pendingUploads.current.delete(job.id);
    onAuditChange(false);
    setModal(null);
    if (writable && job.needs_review) setScanQueue([document]);
    else {
      await uploads.dismiss(job.id);
      setSelection({ documentId: document.id, versionId: job.result_version_id || document.latest_version.id, page: 1 });
      setMobilePane("document");
    }
  };
  useEffect(() => {
    uploads.jobs.filter(job => job.status === "failed" || (job.status === "done" && !job.needs_review))
      .forEach(job => pendingUploads.current.delete(job.id));
    // Continue only the current upload flow. Minimized jobs never interrupt chat;
    // after a reload they remain available through the persistent Jobs panel.
    if (!writable || modal !== "jobs" || scanQueue.length || openingJob.current) return;
    const next = uploads.jobs.find(j => pendingUploads.current.has(j.id) && j.status === "done" && j.available && j.needs_review);
    if (!next) return;
    openingJob.current = true;
    pendingUploads.current.delete(next.id);
    void openJob(next).catch(e => setError(errorText(e))).finally(() => { openingJob.current = false; });
  }, [modal, scanQueue.length, uploads.jobs]);
  const refreshConversations = async () =>
    setConversations(await api<Conversation[]>("/conversations"));
  useEffect(() => {
    Promise.all([
      refreshDocs(),
      refreshConversations(),
    ]).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const status = await api<Health>("/health");
        if (alive) { setHealth(status); setHealthError(""); }
      } catch (e) { if (alive) setHealthError(errorText(e)); }
      if (alive) timer = setTimeout(poll, 5000);
    };
    void poll();
    return () => { alive = false; clearTimeout(timer); };
  }, [api]);
  useEffect(() => {
    if (!secondaryPage) {
      bottom.current?.scrollIntoView({ behavior: wasAuditOpen.current ? "instant" : "smooth", block: "end" });
      if (wasAuditOpen.current && !document.querySelector("dialog[open]")) {
        if (mobilePane === "chat" && !textarea.current?.disabled) textarea.current?.focus();
        else archiveMain.current?.focus();
      }
    }
    wasAuditOpen.current = secondaryPage;
  }, [messages, busy, secondaryPage]);
  const openCitation = (c: Citation) => {
    if (unavailable(c)) return;
    setSelection({
      documentId: c.document_id,
      versionId: c.version_id,
      page: c.page,
      citation: c,
    });
    setMobilePane("document");
  };
  const upload = (documentId?: string) => {
    if (!writable) return;
    setUploadDoc(documentId);
    setModal("upload");
  };
  const ask = async (text = question) => {
    if (!text.trim() || busy || tokenBudget.status?.blocked) return;
    const value = text.trim();
    setQuestion("");
    setBusy(true);
    setChatUsage(undefined);
    setError("");
    setWarnings([]);
    let temporaryId: string | undefined;
    try {
      temporaryId = randomId();
      const temporary = { id: temporaryId, role: "user", content: value, citations: [] };
      setMessages((prev) => [...prev, temporary]);
      const result = await api<{
        conversation_id: string | null;
        answer: string;
        citations: Citation[];
        warnings: string[];
        message_id: string;
        chat_usage?: ChatUsage | null;
      }>("/chat", {
        method: "POST",
        body: JSON.stringify({
          conversation_id: conversationId,
          question: value,
          include_history: includeHistory,
          save_chat: saveChat,
          ...(!saveChat ? { history: messages.slice(-6).map(message => ({
            role: message.role,
            content: message.content.slice(0, 16000),
            source_document_ids: message.citations.map(citation => citation.document_id).slice(0, 20),
          })) } : {}),
        }),
      });
      setConversationId(result.conversation_id || undefined);
      setChatUsage(result.chat_usage ?? null);
      setMessages((prev) => [
        ...prev,
        {
          id: result.message_id,
          role: "assistant",
          content: result.answer,
          citations: result.citations,
        },
      ]);
      setWarnings(result.warnings || []);
      if (result.citations.length) {
        const c = result.citations[0];
        setSelection({
          documentId: c.document_id,
          versionId: c.version_id,
          page: c.page,
          citation: c,
        });
      }
      if (saveChat) try {
        await refreshConversations();
      } catch {
        setWarnings((prev) => [
          ...prev,
          "Die Antwort ist gespeichert, aber die Gesprächsliste konnte nicht aktualisiert werden.",
        ]);
      }
    } catch (e) {
      setError(errorText(e));
      setMessages((prev) => prev.filter((m) => m.id !== temporaryId));
      setQuestion(value);
    } finally {
      void tokenBudget.refresh();
      setBusy(false);
      textarea.current?.focus();
    }
  };
  const newChat = () => {
    onAuditChange(false);
    setMessages([]);
    setChatUsage(undefined);
    setConversationId(undefined);
    setError("");
    setWarnings([]);
    setQuestion("");
    setSelection(null);
    setModal(null);
  };
  const changeSaveMode = (enabled: boolean) => {
    const draft = question;
    newChat();
    setQuestion(draft);
    setSaveChat(enabled);
    setConfirmSaveMode(false);
  };
  const openConversation = async (c: Conversation) => {
    try {
      const loaded = await api<Message[]>(`/conversations/${c.id}/messages`);
      onAuditChange(false);
      setMessages(loaded);
      setChatUsage(undefined);
      setConversationId(c.id);
      setSaveChat(true);
      setModal(null);
      setError("");
      setWarnings([]);
      setSelection(null);
      const cite = [...loaded].reverse().flatMap(m => m.citations).find(c => !unavailable(c));
      if (cite)
        setSelection({
          documentId: cite.document_id,
          versionId: cite.version_id,
          page: cite.page,
          citation: cite,
        });
    } catch (e) {
      setError(errorText(e));
    }
  };
  const refreshCapture = async () => {
    await refreshDocs();
    if (conversationId && !busy) setMessages(await api<Message[]>(`/conversations/${conversationId}/messages`));
  };
  const documentChanged = async (document: Doc, action: DocumentAction) => {
    setDocs(old => action === "restore"
      ? [...old.filter(d => d.id !== document.id), { ...document, deleted_at: null, purge_pending: false }]
      : old.filter(d => d.id !== document.id));
    if (action !== "restore") setSelection(old => old?.documentId === document.id ? null : old);
    setMessages(old => old.map(message => ({ ...message, citations: message.citations.map(c =>
      c.document_id !== document.id ? c : { ...c,
        source_status: action === "trash" ? "trashed" : action === "restore" ? "active" : "deleted",
        ...(action === "permanent" ? { quote: "", boxes: [] } : {}),
      }),
    })));
    await refreshDocs();
    if (conversationId && !busy) setMessages(await api<Message[]>(`/conversations/${conversationId}/messages`));
  };
  const documentsMoved = async (ids: string[]) => {
    const moved = new Set(ids);
    setDocs(old => old.filter(d => !moved.has(d.id)));
    setSelection(old => old && moved.has(old.documentId) ? null : old);
    setMessages(old => old.map(message => ({ ...message, citations: message.citations.map(c =>
      !moved.has(c.document_id) ? c : { ...c, source_status: "deleted", quote: "", boxes: [] }),
    })));
    await refreshDocs();
    if (conversationId && !busy) setMessages(await api<Message[]>(`/conversations/${conversationId}/messages`));
  };
  return (
    <div className="app-shell">
      <header className="app-header">
        <Brand />
        {workspaceControls}
        <nav>
          <button className="nav-button" aria-label={t("Dokumente")} onClick={() => { onAuditChange(false); setModal("library"); }}>
            <FolderOpen size={18} />
            <span>{t("Dokumente")}</span>
            <span className="count-badge">{docs.length}</span>
          </button>
          <button
            className="nav-button"
            disabled={busy}
            onClick={() => { onAuditChange(false); setModal("conversations"); }}
            title={t("Gesprächsverlauf")}
            aria-label={t("Gespräche")}
          >
            <MessageSquare size={18} />
            <span>{t("Gespräche")}</span>
          </button>
          <div className="header-divider" />
          <button className={`nav-button jobs-button ${uploads.active ? "jobs-active" : ""}`}
            aria-label={t("Eingang und Aufträge{0}{1}{2}", { 0: awaitingReview ? t(", {0} zu prüfen", { 0: awaitingReview }) : "", 1: failedJobs ? t(", {0} fehlgeschlagen", { 0: failedJobs }) : "", 2: inboxError ? t(", Ordnerfehler") : "" })}
            onClick={() => { onAuditChange(false); setModal("jobs"); }}>
            {inboxError || failedJobs ? <AlertCircle size={18} /> : uploads.active ? <LoaderCircle size={18} className="spin" /> : <ListTodo size={18} />}
            <span>{t("Eingang")}</span>{!!awaitingReview && <span className="count-badge">{awaitingReview} {t("zu prüfen")}</span>}
            {!!uploads.active && <span className="count-badge">{uploads.active} {t("in Arbeit")}</span>}
            {!!failedJobs && <span className="count-badge">{failedJobs} {t("fehlgeschlagen")}</span>}
            {!!inboxError && <span className="count-badge">{t("Ordnerfehler")}</span>}
          </button>
          {writable && <button className="primary compact" aria-label={t("Hochladen")} onClick={() => { onAuditChange(false); upload(); }}>
            <Plus size={18} />
            <span>{t("Hochladen")}</span>
          </button>}
          <AccountMenu user={user} onLogout={onLogout} onAudit={workspace.role === "owner" ? () => {
            onAuditChange(true);
            requestAnimationFrame(() => document.getElementById("workspace-audit-title")?.focus());
          } : undefined} />
        </nav>
      </header>
      {settingsOpen ? null : auditOpen ? <WorkspaceAuditPage workspace={workspace} revision={auditRevision} onClose={() => onAuditChange(false)} /> : <>
      <div className="mobile-tabs">
        <button
          className={mobilePane === "chat" ? "active" : ""}
          onClick={() => setMobilePane("chat")}
        >
          <MessageSquare size={16} />
          Chat
        </button>
        <button
          className={mobilePane === "document" ? "active" : ""}
          onClick={() => setMobilePane("document")}
        >
          <File size={16} /> {t("Dokument")} </button>
      </div>
      <main ref={archiveMain} tabIndex={-1} className={"workspace show-" + mobilePane}>
        <section className="chat-panel" aria-label="Chat">
          <div className="chat-heading">
            <h1>Chat</h1>
            <button
              className="icon-button new-chat"
              title={t("Neues Gespräch")}
              aria-label={t("Neues Gespräch")}
              onClick={newChat}
              disabled={busy}
            >
              <Plus size={21} />
            </button>
          </div>
          <div className="scope-row">
            <div className="scope-pill">
              <Files size={14} />
              {docs.length} {docs.length === 1 ? t("Dokument") : t("Dokumente")}
            </div>
            <label className="history-switch">
              <input
                type="checkbox"
                checked={includeHistory}
                onChange={(e) => setIncludeHistory(e.target.checked)}
                disabled={busy}
              />
              <span className="switch-track" />
              <span>{t("Frühere Versionen einbeziehen")}</span>
            </label>
            <label className="history-switch" title={t("Beim Umschalten beginnt ein neues Gespräch.")}>
              <input type="checkbox" checked={saveChat} disabled={busy}
                onChange={event => {
                  if (event.target.checked && messages.length) setConfirmSaveMode(true);
                  else changeSaveMode(event.target.checked);
                }} />
              <span className="switch-track" />
              <span>{t("Chat speichern")}</span>
            </label>
          </div>
          <div className="chat-scroll" aria-live="polite">
            {!messages.length ? (
              !docs.length && <div className="chat-welcome">
                <p>{t("Lade dein erstes Dokument hoch, um Fragen dazu zu stellen.")}</p>
              </div>
            ) : (
              <div className="messages">
                {messages.map((m) => (
                  <article key={m.id} className={"message " + m.role}>
                    {m.role === "user" ? (
                      <>
                        <div className="message-author">{t("DU")}</div>
                        <div className="user-message">{m.content}</div>
                      </>
                    ) : (
                      <>
                        <div className="assistant-author">
                          <span className="assistant-mark">
                            <Layers3 size={15} />
                          </span>
                          Raypage
                          <span className="answer-label">
                            {m.citations.some(unavailable) ? t("Quellen nicht mehr vollständig verfügbar") : m.citations.length
                              ? t("Mit Quellen belegt")
                              : t("Keine ausreichenden Belege")}
                          </span>
                        </div>
                        <AnswerText message={m} onCitation={openCitation} />
                        {m.citations.length > 0 && (
                          <div className="source-cards">
                            <div className="small-label"> {t("VERWENDETE QUELLEN")} </div>
                            {m.citations.map((c) => (
                              <button
                                className={
                                  "source-card " +
                                  (selection?.citation?.version_id ===
                                    c.version_id &&
                                  selection?.citation?.id === c.id &&
                                  selection?.citation?.quote === c.quote
                                    ? "selected"
                                    : "")
                                }
                                key={c.id}
                                disabled={unavailable(c)}
                                onClick={() => openCitation(c)}
                              >
                                <span className="citation-badge">{c.id}</span>
                                <span>
                                  <strong>{c.title}</strong>
                                  <small> {t("Seite")} {c.page} {t("· Version")} {c.version}
                                    {!unavailable(c) && docs.find((d) => d.id === c.document_id)
                                      ?.latest_version.id !== c.version_id
                                      ? t(" · Frühere Fassung")
                                      : ""}
                                  </small>
                                  {unavailable(c) && <small className="source-unavailable"><Trash2 size={12} />{sourceStatusLabel(c)}</small>}
                                </span>
                                <ChevronRight size={16} />
                              </button>
                            ))}
                          </div>
                        )}
                      </>
                    )}
                  </article>
                ))}
                {busy && (
                  <div className="thinking">
                    <Spinner />
                    <span>{t("Passende Stellen suchen und Antwort prüfen …")}</span>
                  </div>
                )}
              </div>
            )}
            {error && (
              <div className="chat-alert error-box" role="alert">
                <AlertCircle size={18} />
                <span>{systemText(error)}</span>
                <button
                  className="icon-button"
                  onClick={() => setError("")}
                  aria-label={t("Fehler schließen")}
                >
                  <X size={15} />
                </button>
              </div>
            )}
            {warnings.map((w, i) => (
              <div key={i} className="chat-alert info-box">
                <CircleHelp size={17} />
                <span>{systemText(w)}</span>
              </div>
            ))}
            <div ref={bottom} />
          </div>
          <div className="composer-area">
            <form
              className="composer"
              onSubmit={(e) => {
                e.preventDefault();
                ask();
              }}
            >
              <textarea
                ref={textarea}
                aria-label={t("Frage an deine Dokumente")}
                placeholder={t("Frage stellen …")}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.shiftKey &&
                    !e.nativeEvent.isComposing
                  ) {
                    e.preventDefault();
                    ask();
                  }
                }}
                maxLength={4000}
                rows={2}
                disabled={busy}
              />
              <div className="composer-bottom">
                <span>
                  <ShieldCheck size={14} />
                  {includeHistory
                    ? t("Alle Dokumentversionen")
                    : t("Neueste hochgeladene Versionen")}
                </span>
                <button
                  className="send-button"
                  disabled={
                    !question.trim() || busy || !docs.length || tokenBudget.status?.blocked
                  }
                  aria-label={t("Frage senden")}
                >
                  {busy ? <Spinner /> : <ArrowUp size={19} />}
                </button>
              </div>
            </form>
            <BudgetNotice status={tokenBudget.status} error={tokenBudget.error} onRetry={() => void tokenBudget.refresh()} />
            <TokenUsage usage={chatUsage} />
            <p className="composer-hint">
              {!saveChat && <>{t("Raypage speichert diesen Chat nicht. Beim Neuladen geht der Verlauf verloren.")} </>} {t("KI kann sich irren. Prüfe wichtige Angaben in den Quellen.")} </p>
          </div>
        </section>
        <Viewer
          revision={viewerRevision}
          selection={selection}
          docs={docs}
          onSelect={setSelection}
          onUpload={upload}
          onLibrary={() => setModal("library")}
          onRefresh={refreshDocs}
        />
      </main>
      </>}
      {!settingsOpen && <footer className="app-footer">
        <span>
          <LockKeyhole size={12} /> {t("Lokale Ablage")}<span className="footer-separator">/</span> {t("KI über")} {health?.provider === "hetzner" ? "Hetzner" : health?.provider === "ollama" ? "Ollama" : health?.provider === "lmstudio" ? "LM Studio" : t("konfigurierte Dienste")}
        </span>
        <span>
          {healthError ? <span title={systemText(healthError)}><AlertCircle size={12} />{t("Verarbeitung nicht bereit")}</span> : health ? (
            health.configured ? (
              <>
                <Check size={12} /> {t("KI konfiguriert")} </>
            ) : (
              <>
                <AlertCircle size={12} /> {t("KI-Einrichtung unvollständig")} </>
            )
          ) : (
            t("Konfiguration wird geladen …")
          )}
          <span className="footer-separator">/</span><ReleaseLinks />
        </span>
      </footer>}
      {writable && modal === "upload" && (
        <UploadDialog
          docs={docs}
          initialDocument={uploadDoc}
          onClose={() => setModal(null)}
          onStart={(files, options) => {
            uploads.start(files, options).forEach(id => pendingUploads.current.add(id));
            setModal("jobs");
          }}
        />
      )}{" "}
      {modal === "jobs" && <Modal title={t("Eingang und Aufträge")} subtitle={t("Deine Uploads, Scannerimporte und Texterkennung in diesem Workspace.")}
        onClose={() => setModal(null)}>
        {workspace.role === "owner" && <InboxSummary state={inbox.state} error={inbox.error} onSettings={() => setModal("inbox")} />}
        <JobPanel readOnly={!writable} jobs={uploads.jobs} error={uploads.error || healthError} transferring={uploads.transferring}
          onMinimize={() => setModal(null)} onOpen={openJob} onDismiss={async id => {
            await uploads.dismiss(id); pendingUploads.current.delete(id);
          }} />
      </Modal>}
      {modal === "inbox" && workspace.role === "owner" && <Modal title={t("Ordnereinstellungen")} onClose={() => setModal("jobs")}>
        <InboxSettings workspaceId={workspace.id} />
        <button className="secondary" onClick={() => setModal("jobs")}>{t("Zurück zum Eingang")}</button>
      </Modal>}
      {writable && !!scanQueue.length && <Modal title={t("Dokumente erfassen")} subtitle={scanQueue[0].title}
        onClose={() => {
          if (!scanBusy) { setScanQueue(old => old.slice(1)); void refreshCapture().catch(e => setError(errorText(e))); }
        }} wide>
        <ScanReview key={scanQueue[0].latest_version.id} versionId={scanQueue[0].latest_version.id}
          onBusy={setScanBusy} onProgress={refreshCapture} onDone={async result => {
            onAuditChange(false);
            if (result.source_trashed) await documentChanged(scanQueue[0], "trash");
            else {
              await refreshCapture();
              setSelection({ documentId: scanQueue[0].id, versionId: scanQueue[0].latest_version.id, page: 1 });
            }
            setWarnings([result.source_trashed
              ? "Die Erfassung ist abgeschlossen. Den vollständigen Originalscan findest du im Papierkorb."
              : "Die Angaben zum Dokument sind gespeichert.", ...result.warnings]);
            setScanQueue(old => old.slice(1));
            const job = uploads.jobs.find(j => j.is_new_document && j.result_version_id === scanQueue[0].latest_version.id);
            if (job) {
              try { await uploads.dismiss(job.id); }
              catch { setError("Dokument gespeichert. Der erledigte Auftrag konnte nicht ausgeblendet werden."); }
            }
            if (pendingUploads.current.size) setModal("jobs");
          }} />
      </Modal>}
      {modal === "library" && (
        <DocumentLibrary
          docs={docs}
          onMoved={documentsMoved}
          onClose={() => setModal(null)}
          onOpen={(d) => {
            onAuditChange(false);
            setSelection({
              documentId: d.id,
              versionId: d.latest_version.id,
              page: 1,
            });
            setModal(null);
            setMobilePane("document");
          }}
          onUpload={() => upload()}
          onResume={d => { onAuditChange(false); setModal(null); setScanQueue([d]); }}
          onChanged={documentChanged}
          onOCR={async versionId => {
            await api(`/versions/${versionId}/ocr`, { method: "POST", body: JSON.stringify({ request_id: randomId() }) });
            await uploads.refresh();
            setModal("jobs");
          }}
        />
      )}{" "}
      {confirmSaveMode && <Modal title={t("Neues gespeichertes Gespräch starten?")} onClose={() => setConfirmSaveMode(false)}>
        <p>{t("Der aktuelle ungespeicherte Verlauf wird verworfen. Er wird nicht nachträglich gespeichert.")}</p>
        <div className="confirmation-actions">
          <button className="secondary" autoFocus onClick={() => setConfirmSaveMode(false)}>{t("Abbrechen")}</button>
          <button className="primary" onClick={() => changeSaveMode(true)}>{t("Neues Gespräch starten")}</button>
        </div>
      </Modal>}
      {modal === "conversations" && (
        <ConversationLibrary conversations={conversations} onClose={() => setModal(null)}
          onNew={newChat} onOpen={openConversation} onDeletedAll={() => {
            setConversations([]);
            if (conversationId) newChat();
            else setModal(null);
          }} onDeleted={id => {
            setConversations(old => old.filter(c => c.id !== id));
            if (conversationId === id) newChat();
          }} />
      )}
    </div>
  );
}

