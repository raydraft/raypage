import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { api, errorText } from "./api";
import { locale, systemText, t } from "./i18n";
import { Modal, Spinner } from "./ui";

type Account = { id: string; email: string; disabled_at: string | null; is_operator: boolean };
type Event = { id: string; created_at: string; action: string; actor_kind: string;
  actor_email: string | null; actor_id: string | null; target_email: string | null; target_id: string | null;
  invitation_email: string | null; invitation_id: string | null };
type Page<T> = { items: T[]; next_cursor: number | null };

export function AuditLog({ workspaceId, revision = 0 }: { workspaceId?: string; revision?: number }) {
  const [page, setPage] = useState<Page<Event>>({ items: [], next_cursor: null });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const base = workspaceId ? `/workspaces/${workspaceId}/events` : "/admin/events";
  const load = async (before = 0) => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller; setBusy(true); setError("");
    try {
      const result = await api<Page<Event>>(`${base}?before=${before}`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setPage(old => ({ ...result, items: before ? [...old.items, ...result.items] : result.items }));
    } catch (e) { if (!controller.signal.aborted) setError(errorText(e)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  };
  useEffect(() => { void load(); return () => pending.current?.abort(); }, [base, revision]);
  const labels: Record<string, string> = {
    "account.disabled": t("Konto gesperrt"), "account.enabled": t("Konto entsperrt"),
    "operator.granted": t("Betreiberrechte erteilt"), "operator.revoked": t("Betreiberrechte entzogen"),
    "member.removed": t("Mitglied entfernt"), "invitation.created": t("Einladung erstellt"),
    "invitation.revoked": t("Einladung widerrufen"), "invitation.accepted": t("Einladung angenommen"),
  };
  return <section className="workspace-section">
    <h3>{t("Verwaltungsprotokoll")}</h3>
    <button className="secondary" disabled={busy} onClick={() => void load()}>{t("Protokoll aktualisieren")}</button>
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    {busy && <Spinner />}
    {!busy && !error && !page.items.length && <p>{t("Noch keine Verwaltungsaktionen.")}</p>}
    <ol className="admin-events">{page.items.map(event => <li key={event.id}>
      <strong>{labels[event.action] || event.action}</strong>
      <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString(locale())}</time>
      <span>{t("Ausgeführt von")}: {event.actor_kind === "host" ? t("Serververwaltung")
        : event.actor_kind === "setup" ? t("Ersteinrichtung") : event.actor_email || event.actor_id}</span>
      {event.target_id && <span>{t("Ziel")}: {event.invitation_email || event.target_email || event.target_id}</span>}
      {event.invitation_id && <span>{t("Einladungs-ID")}: {event.invitation_id}</span>}
    </li>)}</ol>
    {page.next_cursor !== null && <button className="secondary" disabled={busy}
      onClick={() => void load(page.next_cursor!)}>{t("Weitere laden")}</button>}
  </section>;
}

export function Administration({ userId, onClose }: { userId: string; onClose: () => void }) {
  const [page, setPage] = useState<Page<Account>>({ items: [], next_cursor: null });
  const [selected, setSelected] = useState<Account | null>(null);
  const [password, setPassword] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const inFlight = useRef(false);
  const loadingRef = useRef(false);
  const passwordInput = useRef<HTMLInputElement>(null);
  const formTitle = useId();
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
    if (!selected || !confirmed || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const result = await api<{ account: Account }>(`/admin/accounts/${selected.id}/state`, { method: "POST",
        body: JSON.stringify({ disabled: !selected.disabled_at, confirmed, current_password: password }) });
      setPage(old => ({ ...old, items: old.items.map(account => account.id === result.account.id ? result.account : account) }));
      setNotice(selected.disabled_at ? "Konto entsperrt" : "Konto gesperrt");
      setSelected(null); setPassword(""); setConfirmed(false); setRevision(value => value + 1);
    } catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Modal title={t("Konten verwalten")} onClose={() => { if (!inFlight.current) onClose(); }}>
    <p>{t("Betreiber verwalten Konten. Zugriff auf Dokumente erhalten sie durch ihre Workspace-Mitgliedschaften.")}</p>
    {notice && <p role="status">{systemText(notice)}</p>}
    {error && !selected && <div className="error-box" role="alert">{systemText(error)}</div>}
    <button className="secondary" disabled={busy || loading} onClick={() => void load()}>{t("Konten aktualisieren")}</button>
    {loading && <Spinner />}
    <ul className="member-list">{page.items.map(account => <li key={account.id}>
      <div><strong>{account.email}</strong><small>{account.disabled_at ? t("Gesperrt") : t("Aktiv")}
        {account.is_operator && ` · ${t("Betreiber")}`}</small></div>
      <button className="secondary" disabled={busy || loading || account.id === userId}
        aria-label={account.disabled_at ? t("{0} entsperren", { 0: account.email }) : t("{0} sperren", { 0: account.email })}
        onClick={() => { setSelected(account); setPassword(""); setConfirmed(false); setError(""); setNotice(""); }}>
        {account.disabled_at ? t("Entsperren") : t("Sperren")}</button>
    </li>)}</ul>
    {page.next_cursor !== null && <button className="secondary" disabled={busy || loading}
      onClick={() => void load(page.next_cursor!)}>{t("Weitere laden")}</button>}
    {selected && <form className="account-security-form member-confirm" aria-labelledby={formTitle} onSubmit={submit}>
      <h3 id={formTitle}>{selected.disabled_at ? t("{0} entsperren", { 0: selected.email }) : t("{0} sperren", { 0: selected.email })}</h3>
      <p>{selected.disabled_at ? t("Das Konto kann sich wieder anmelden. Pausierte Eingangsordner und beendete Aufträge starten nicht automatisch neu.")
        : t("Alle Sitzungen, Reset-Links und offenen Einladungen dieses Kontos werden ungültig. Laufende Aufträge werden beendet und Eingangsordner pausiert. Dokumente bleiben erhalten.")}</p>
      {selected.disabled_at && selected.is_operator && <p>{t("Dieses Konto erhält beim Entsperren wieder seine Betreiberrechte.")}</p>}
      {error && <div className="error-box" role="alert">{systemText(error)}</div>}
      <label>{t("Aktuelles Passwort")}<input ref={passwordInput} type="password" autoComplete="current-password" required maxLength={256}
        value={password} disabled={busy} onChange={event => setPassword(event.target.value)} /></label>
      <label className="mail-choice"><input type="checkbox" required checked={confirmed} disabled={busy}
        onChange={event => setConfirmed(event.target.checked)} />{t("Ich bestätige diese Kontoänderung.")}</label>
      <div className="confirmation-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => { setSelected(null); setPassword(""); }}>{t("Abbrechen")}</button>
        <button className="primary" disabled={busy || !confirmed}>{busy && <Spinner />}{t("Änderung bestätigen")}</button>
      </div>
    </form>}
    <AuditLog revision={revision} />
  </Modal>;
}
