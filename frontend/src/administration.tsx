import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { api, errorText, WorkspaceInfo } from "./api";
import { locale, systemText, t } from "./i18n";
import { Spinner } from "./ui";

import { roleLabel } from "./roles";

type Account = { id: string; email: string; disabled_at: string | null; is_operator: boolean };
type Event = { id: string; created_at: string; action: string; actor_kind: string;
  actor_email: string | null; actor_id: string | null; target_email: string | null; target_id: string | null;
  invitation_email: string | null; invitation_id: string | null;
  workspace_id: string | null; document_id: string | null; document_title: string | null; version_number: number | null;
  previous_role: string | null; new_role: string | null; changed_fields: string[]; origin: string | null };
type Page<T, Cursor = number> = { items: T[]; next_cursor: Cursor | null };

export function AuditLog({ workspaceId, revision = 0, showTitle = true }: { workspaceId?: string; revision?: number; showTitle?: boolean }) {
  const [page, setPage] = useState<Page<Event, string>>({ items: [], next_cursor: null });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const pending = useRef<AbortController | null>(null);
  const base = workspaceId ? `/workspaces/${workspaceId}/events` : "/admin/events";
  const load = async (before = "0") => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller; setBusy(true); setError("");
    if (before === "0") setPage({ items: [], next_cursor: null });
    try {
      const query = new URLSearchParams({ before });
      if (workspaceId) {
        if (action) query.set("action", action);
        const boundary = (value: string, inclusiveEnd = false) => {
          if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) throw new Error("Ungültiger Protokollzeitraum.");
          const date = new Date(`${value}T00:00:00`);
          if (inclusiveEnd) date.setDate(date.getDate() + 1);
          if (!Number.isFinite(date.getTime()) || date.getUTCFullYear() < 1 || date.getUTCFullYear() > 9999)
            throw new Error("Ungültiger Protokollzeitraum.");
          return date.toISOString();
        };
        if (from) query.set("since", boundary(from));
        if (to) query.set("until", boundary(to, true));
        if (from && to && from > to) throw new Error("Das Ende muss nach dem Beginn liegen.");
      }
      const result = await api<Page<Event, string>>(`${base}?${query}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setPage(old => ({ ...result, items: before !== "0" ? [...old.items, ...result.items] : result.items }));
    } catch (e) { if (!controller.signal.aborted) setError(errorText(e)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  };
  useEffect(() => { void load(); return () => pending.current?.abort(); }, [base, revision, action, from, to]);
  const labels: Record<string, string> = {
    "workspace.budget_changed": t("Chat-Budget geändert"),
    "workspace.created": t("Workspace angelegt"),
    "budget.default_changed": t("Standardbudget geändert"),
    "member.role_changed": t("Workspace-Rolle geändert"),
    "account.disabled": t("Konto gesperrt"), "account.enabled": t("Konto entsperrt"),
    "operator.granted": t("Betreiberrechte erteilt"), "operator.revoked": t("Betreiberrechte entzogen"),
    "mfa.enabled": t("MFA aktiviert"), "mfa.disabled": t("MFA deaktiviert"),
    "mfa.recovery_codes_replaced": t("MFA-Wiederherstellungscodes erneuert"), "mfa.reset": t("MFA durch Serververwaltung zurückgesetzt"),
    "document.created": t("Dokument hinzugefügt"), "document.version_added": t("Dokumentversion hinzugefügt"),
    "document.metadata_changed": t("Dokumentangaben geändert"), "document.trashed": t("Dokument in den Papierkorb verschoben"),
    "document.restored": t("Dokument wiederhergestellt"), "document.purge_started": t("Endgültiges Löschen begonnen"),
    "document.purged": t("Dokument endgültig gelöscht"),
    "document.moved_out": t("Dokument in anderen Workspace verschoben"), "document.moved_in": t("Dokument aus anderem Workspace übernommen"),
    "member.removed": t("Mitglied entfernt"), "invitation.created": t("Einladung erstellt"),
    "invitation.revoked": t("Einladung widerrufen"), "invitation.accepted": t("Einladung angenommen"),
  };
  const fieldLabels: Record<string, string> = { personal_monthly_limit: t("Standardbudget für persönliche Workspaces"), monthly_token_limit: t("Monatliches Budget"), title: t("Titel"), sender: t("Absender"),
    designation: t("Bezeichnung"), document_date: t("Dokumentdatum") };
  const origins: Record<string, string> = { upload: t("Upload"), inbox: t("Eingangsordner"),
    demo: t("Demo"), scan: t("Scan-Erfassung") };
  return <section className="workspace-section audit-log">
    {showTitle && <h3>{workspaceId ? t("Workspace-Audit-Log") : t("Verwaltungsprotokoll")}</h3>}
    {workspaceId && <>
      <div className="audit-filters">
        <label>{t("Aktion")}<select aria-label={t("Aktion")} value={action} onChange={event => setAction(event.target.value)}>
          <option value="">{t("Alle Aktionen")}</option>
          <optgroup label={t("Dokumente")}>
            {Object.entries(labels).filter(([key]) => key.startsWith("document."))
              .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </optgroup>
          <optgroup label={t("Workspace-Einstellungen")}><option value="workspace.budget_changed">{t("Chat-Budget geändert")}</option><option value="workspace.created">{t("Workspace angelegt")}</option></optgroup>
          <optgroup label={t("Einladungen und Mitglieder")}>
            {Object.entries(labels).filter(([key]) => key.startsWith("invitation.") || key.startsWith("member."))
              .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </optgroup>
        </select></label>
        <label>{t("Von")}<input type="date" value={from} max={to || undefined} onChange={event => setFrom(event.target.value)} /></label>
        <label>{t("Bis einschließlich")}<input type="date" value={to} min={from || undefined} onChange={event => setTo(event.target.value)} /></label>
        <button className="secondary" onClick={() => { setAction(""); setFrom(""); setTo(""); }}>{t("Filter zurücksetzen")}</button>
        <button className="secondary" disabled={busy} onClick={() => void load()}>{t("Protokoll aktualisieren")}</button>
      </div>
    </>}
    {!workspaceId && <button className="secondary" disabled={busy} onClick={() => void load()}>{t("Protokoll aktualisieren")}</button>}
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    <p role="status" aria-live="polite" className="audit-status">
      {busy ? <><Spinner /> {t("Protokoll wird geladen …")}</> : !error && (page.items.length
        ? t("{0} Ereignisse geladen", { 0: page.items.length })
        : workspaceId ? t("Keine Ereignisse für diese Auswahl.") : t("Noch keine Verwaltungsaktionen."))}
    </p>
    <ol className="admin-events">{page.items.map(event => <li key={event.id}>
      <div className="audit-event-action">
        <strong>{labels[event.action] || event.action}</strong>
        {event.new_role && <span>{event.previous_role ? `${roleLabel(event.previous_role)} → ` : ""}{roleLabel(event.new_role)}</span>}
        <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString(locale())}</time>
      </div>
      <div className="audit-event-target">
        {event.document_id ? <>
          <strong>{event.document_title || (event.action === "document.moved_out" ? t("Verschobenes Dokument") : t("Gelöschtes Dokument"))}</strong>
          <span className="audit-event-id">{t("Dokument-ID")}: {event.document_id}</span>
          <div className="audit-event-details">
            {event.version_number !== null && <span>{t("Version")}: {event.version_number}</span>}
            {event.origin && <span>{t("Herkunft")}: {origins[event.origin] || event.origin}</span>}
          </div>
          {!!event.changed_fields?.length && <span>{t("Geänderte Felder")}: {event.changed_fields.map(field => fieldLabels[field] || field).join(", ")}</span>}
        </> : event.action === "workspace.budget_changed" ? <>
          <strong>{t("Monatliches Budget")}</strong>
          <span className="audit-event-id">{t("Workspace-ID")}: {event.target_id}</span>
        </> : event.action === "budget.default_changed" ? <strong>{t("Standardbudget für persönliche Workspaces")}</strong>
        : event.action === "workspace.created" ? <>
          <strong>{event.target_email || event.target_id}</strong>
          <span className="audit-event-id">{t("Workspace-ID")}: {event.workspace_id}</span>
        </> : <>
          {event.target_id && <strong>{event.invitation_email || event.target_email || event.target_id}</strong>}
          {event.invitation_id ? <span className="audit-event-id">{t("Einladungs-ID")}: {event.invitation_id}</span>
            : event.target_id && <span className="audit-event-id">{t("Ziel-ID")}: {event.target_id}</span>}
        </>}
      </div>
      <div className="audit-event-actor">
        <span className="audit-event-label">{t("Ausgeführt von")}</span>
        <span>{event.actor_kind === "host" ? t("Serververwaltung")
          : event.actor_kind === "setup" ? t("Ersteinrichtung") : event.actor_email || event.actor_id}</span>
      </div>
    </li>)}</ol>
    {page.next_cursor !== null && <button className="secondary" disabled={busy}
      onClick={() => void load(page.next_cursor!)}>{t("Weitere laden")}</button>}
  </section>;
}

export function WorkspaceAuditPage({ workspace, onClose, revision }: { workspace: WorkspaceInfo; onClose: () => void; revision: number }) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (!document.querySelector("dialog[open]")) title.current?.focus(); }, [workspace.id]);
  return <main className="audit-page" aria-labelledby="workspace-audit-title">
    <div className="audit-page-content">
      <div className="audit-page-heading">
        <div><h1 ref={title} tabIndex={-1} id="workspace-audit-title">{t("Workspace-Audit-Log")}</h1>
          <p className="audit-workspace-name">{workspace.name}</p></div>
        <button className="secondary" onClick={onClose}>{t("Zurück zum Archiv")}</button>
      </div>
      {workspace.role === "owner" ? <AuditLog key={workspace.id} workspaceId={workspace.id} revision={revision} showTitle={false} />
        : <p role="status">{t("Das Audit-Log ist nur für Eigentümer dieses Workspaces sichtbar. Wähle oben einen anderen Workspace oder kehre zum Archiv zurück.")}</p>}
    </div>
  </main>;
}

export function Administration({ userId }: { userId: string }) {
  const [page, setPage] = useState<Page<Account>>({ items: [], next_cursor: null });
  const [selected, setSelected] = useState<Account | null>(null);
  const [operation, setOperation] = useState<"state" | "operator">("state");
  const [password, setPassword] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const inFlight = useRef(false);
  const loadingRef = useRef(false);
  const passwordInput = useRef<HTMLInputElement>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const formTitle = useId();
  useEffect(() => { if (notice) noticeRef.current?.focus(); }, [notice]);
  useEffect(() => { if (selected) passwordInput.current?.focus(); }, [selected?.id]);
  const load = async (after = 0) => {
    if (loadingRef.current) return;
    loadingRef.current = true; setLoading(true); setError("");
    try {
      const result = await api<Page<Account>>(`/admin/accounts?after=${after}`);
      setPage(old => ({ ...result, items: after ? [...old.items, ...result.items] : result.items }));
    } catch (e) { setError(errorText(e)); }
    finally { loadingRef.current = false; setLoading(false); }
  };
  useEffect(() => { void load(); }, []);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!selected || !password || (operation === "state" && !confirmed) || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{ account: Account; changed: boolean }>(`/admin/accounts/${selected.id}/${operation}`, { method: "POST",
        body: JSON.stringify({ ...(operation === "operator" ? { is_operator: !selected.is_operator } : { disabled: !selected.disabled_at }), confirmed: operation === "operator" || confirmed, current_password: password }) });
      setPage(old => ({ ...old, items: old.items.map(account => account.id === result.account.id ? result.account : account) }));
      setNotice(!result.changed ? "Kontostatus aktualisiert." : operation === "operator" ? (selected.is_operator ? "Betreiberrechte entzogen" : "Betreiberrechte erteilt") : (selected.disabled_at ? "Konto entsperrt" : "Konto gesperrt"));
      setSelected(null); setPassword(""); setConfirmed(false);
    } catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <section className="settings-panel" aria-label={t("Konten verwalten")}><h2>{t("Konten verwalten")}</h2>
    <p>{t("Betreiber verwalten Konten. Zugriff auf Dokumente erhalten sie durch ihre Workspace-Mitgliedschaften.")}</p>
    {notice && <p role="status" ref={noticeRef} tabIndex={-1}>{systemText(notice)}</p>}
    {error && !selected && <div className="error-box" role="alert">{systemText(error)}</div>}
    <button className="secondary" disabled={busy || loading} onClick={() => void load()}>{t("Konten aktualisieren")}</button>
    {loading && <Spinner />}
    <ul className="member-list">{page.items.map(account => <li key={account.id}>
      <div><strong>{account.email}</strong><small>{account.disabled_at ? t("Gesperrt") : t("Aktiv")}
        {account.is_operator && ` · ${t("Betreiber")}`}</small></div>
      <div className="account-actions"><button className="secondary" disabled={busy || loading || !!selected || account.id === userId || (!!account.disabled_at && !account.is_operator)}
        aria-label={account.is_operator ? t("Betreiberrechte für {0} entziehen", { 0: account.email }) : t("{0} zum Betreiber machen", { 0: account.email })}
        onClick={() => { setOperation("operator"); setSelected(account); setPassword(""); setConfirmed(false); setError(""); setNotice(""); }}>
        {account.is_operator ? t("Betreiberrechte entziehen") : t("Zum Betreiber machen")}</button>
      <button className="secondary" disabled={busy || loading || !!selected || account.id === userId}
        aria-label={account.disabled_at ? t("{0} entsperren", { 0: account.email }) : t("{0} sperren", { 0: account.email })}
        onClick={() => { setOperation("state"); setSelected(account); setPassword(""); setConfirmed(false); setError(""); setNotice(""); }}>
        {account.disabled_at ? t("Entsperren") : t("Sperren")}</button></div>
    </li>)}</ul>
    {page.next_cursor !== null && <button className="secondary" disabled={busy || loading}
      onClick={() => void load(page.next_cursor!)}>{t("Weitere laden")}</button>}
    {selected && <form className="account-security-form member-confirm" aria-labelledby={formTitle} onSubmit={submit}>
      <h3 id={formTitle}>{operation === "operator" ? (selected.is_operator ? t("Betreiberrechte für {0} entziehen", { 0: selected.email }) : t("{0} zum Betreiber machen", { 0: selected.email })) : selected.disabled_at ? t("{0} entsperren", { 0: selected.email }) : t("{0} sperren", { 0: selected.email })}</h3>
      <p>{operation === "operator" ? t("Betreiber können Konten verwalten und Betreiberrechte vergeben. Workspace-Zugriffe bleiben unverändert. Alle Sitzungen und Reset-Links dieses Kontos werden ungültig; eine erneute Anmeldung ist erforderlich.") : selected.disabled_at ? t("Das Konto kann sich wieder anmelden. Pausierte Eingangsordner und beendete Aufträge starten nicht automatisch neu.")
        : t("Alle Sitzungen, Reset-Links und offenen Einladungen dieses Kontos werden ungültig. Laufende Aufträge werden beendet und Eingangsordner pausiert. Dokumente bleiben erhalten.")}</p>
      {operation === "state" && selected.disabled_at && selected.is_operator && <p>{t("Dieses Konto erhält beim Entsperren wieder seine Betreiberrechte.")}</p>}
      {error && <div className="error-box" role="alert">{systemText(error)}</div>}
      <label>{t("Aktuelles Passwort")}<input ref={passwordInput} type="password" autoComplete="current-password" required maxLength={256}
        value={password} disabled={busy} onChange={event => setPassword(event.target.value)} /></label>
      {operation === "state" && <label className="mail-choice"><input type="checkbox" required checked={confirmed} disabled={busy}
        onChange={event => setConfirmed(event.target.checked)} />{t("Ich bestätige diese Kontoänderung.")}</label>}
      <div className="confirmation-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => { setSelected(null); setPassword(""); }}>{t("Abbrechen")}</button>
        <button className="primary" disabled={busy || !password || (operation === "state" && !confirmed)}>{busy && <Spinner />}{t("Änderung bestätigen")}</button>
      </div>
    </form>}
  </section>;
}
