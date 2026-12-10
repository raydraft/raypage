import { useEffect, useId, useRef, useState } from "react";
import { api, ApiError, errorText } from "./api";
import { locale, systemText, t } from "./i18n";
import { Spinner } from "./ui";

type MonthUsage = { period: string; total_tokens: number; unreported_requests: number };
export type BudgetStatus = {
  period: string; resets_at: string; limited: boolean; blocked: boolean;
  status: "available" | "warning" | "exhausted" | "unmetered";
  monthly_limit?: number | null; total_tokens?: number; unreported_requests?: number; history?: MonthUsage[];
};
const number = (value: number) => value.toLocaleString(locale());
const monthLabel = (period: string) => new Date(`${period}-01T12:00:00Z`).toLocaleDateString(locale(), { month: "long", year: "numeric" });

export function useTokenBudget(workspaceId: string, role: string, manage = false) {
  const [status, setStatus] = useState<BudgetStatus | null>(null);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const load = async () => {
    pending.current?.abort();
    const controller = new AbortController(); pending.current = controller;
    try {
      const value = await api<BudgetStatus>(`/${manage ? "admin/" : ""}workspaces/${workspaceId}/token-budget`, { signal: controller.signal });
      if (!controller.signal.aborted) { setStatus(value); setError(""); }
    } catch (e) {
      if (!controller.signal.aborted) {
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) setStatus(null);
        setError(errorText(e));
      }
    }
  };
  useEffect(() => {
    setStatus(null); setError(""); void load();
    const refresh = () => { if (!document.hidden) void load(); };
    const changed = (event: Event) => { if ((event as CustomEvent).detail === workspaceId) refresh(); };
    const timer = window.setInterval(refresh, 15000);
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("workspace-budget-changed", changed);
    return () => {
      pending.current?.abort(); window.clearInterval(timer);
      window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("workspace-budget-changed", changed);
    };
  }, [workspaceId, role, manage]);
  return { status, error, refresh: load };
}

export function BudgetNotice({ status, error, onRetry }: {
  status: BudgetStatus | null; error: string; onRetry: () => void;
}) {
  if (!status?.limited && !error) return null;
  const resetDate = status ? new Date(status.resets_at).toLocaleString(locale(), { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Europe/Berlin" }) : "";
  const text = status?.status === "exhausted" ? t("Chat-Budget aufgebraucht. Ab {0} kann es weitergehen, oder Betreiber kontaktieren.", { 0: resetDate })
    : status?.status === "unmetered" ? t("Der Tokenverbrauch ist unvollständig. Weitere Chat-Anfragen sind bei gesetztem Budget gesperrt.")
    : status?.status === "warning" ? t("Das Chat-Budget dieses Workspaces ist fast aufgebraucht.") : t("Für diesen Workspace ist ein monatliches Chat-Budget aktiv.");
  return <div className={`budget-notice ${status?.blocked ? "budget-blocked" : status?.status === "warning" ? "budget-warning" : ""}`} role="status" aria-live="polite">
    {status?.limited && <>
    <span>{text}</span>
    {status.total_tokens !== undefined && status.monthly_limit != null && <span>{t("{0} / {1} Chat-Tokens diesen Monat", { 0: number(status.total_tokens), 1: number(status.monthly_limit) })}</span>}
    {status.status === "unmetered" && <span>{t("Bitte wende dich an einen Betreiber.")}</span>}
    {(status.status === "unmetered" || status.status === "warning") && <span>{t("Neuer Budgetmonat ab {0}.", { 0: new Date(status.resets_at).toLocaleString(locale()) })}</span>}
    </>}
    {error && <span>{t("Der Budgetstatus konnte nicht aktualisiert werden.")}</span>}
    {(error || status?.blocked) && <button className="text-button" onClick={onRetry}>{t("Budgetstatus aktualisieren")}</button>}
  </div>;
}

export function WorkspaceTokenBudget({ workspaceId, manage = false }: { workspaceId: string; manage?: boolean }) {
  const titleId = useId();
  const { status, error, refresh } = useTokenBudget(workspaceId, manage ? "operator" : "member", manage);
  const [limited, setLimited] = useState(false);
  const [limit, setLimit] = useState("");
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [notice, setNotice] = useState("");
  const dirty = useRef(false);
  const saving = useRef(false);
  useEffect(() => {
    if (status && !dirty.current) { setLimited(status.monthly_limit != null); setLimit(status.monthly_limit == null ? "" : String(status.monthly_limit)); }
  }, [status]);
  const canManage = manage && status;
  const disabled = busy || !!error;
  return <section className="workspace-section token-budget-settings" aria-labelledby={titleId}>
    <h3 id={titleId}>{t("Chat-Nutzung und Budget")}</h3>
    {manage && <p className="workspace-help">{t("Gemeinsamer Verbrauch aller Mitglieder. Chat-Tokens umfassen Eingabe und Ausgabe; Titelvorschläge und Suchvektoren sind nicht enthalten.")}</p>}
    {error && <div className="error-box" role="alert">{systemText(error)} <button className="secondary" onClick={() => void refresh()}>{t("Erneut versuchen")}</button></div>}
    {!status && !error && <p role="status"><Spinner /> {t("Wird geladen …")}</p>}
    {status && <>
      <div className="budget-summary"><div><small>{monthLabel(status.period)}</small><strong>{t("{0} Tokens erfasst", { 0: number(status.total_tokens || 0) })}</strong></div>
        <div><small>{t("Monatliches Budget")}</small><strong>{status.monthly_limit === null ? t("Unbegrenzt") : number(status.monthly_limit!)}</strong></div></div>
      {!!status.unreported_requests && <p className="budget-notice budget-warning">{t("Für {0} Anfragen fehlen vollständige Verbrauchsdaten. Die erfassten Tokens sind daher nur ein Teil des tatsächlichen Verbrauchs.", { 0: status.unreported_requests })}</p>}
      {manage && !!status.unreported_requests && <p className="workspace-help">{t("Ein gesetztes Budget sperrt bei unvollständigem Monatsverbrauch weitere Anfragen, auch wenn die Daten vor dem Setzen des Limits fehlen. Eine Erhöhung hebt diese Sperre nicht auf; entferne das Limit oder warte auf den nächsten Monat.")}</p>}
      {manage ? <p className="workspace-help">{t("Gelöschte und ungespeicherte Chats zählen mit. Monatswechsel: Europe/Berlin.")}</p>
        : <details className="workspace-details budget-explanation"><summary>{t("Was wird gezählt?")}</summary>
          <p className="workspace-help">{t("Gemeinsamer Verbrauch aller Mitglieder. Chat-Tokens umfassen Eingabe und Ausgabe; Titelvorschläge und Suchvektoren sind nicht enthalten.")}</p>
          <p className="workspace-help">{t("Gelöschte und ungespeicherte Chats zählen mit. Monatswechsel: Europe/Berlin.")}</p>
          <p className="workspace-help">{t("Das Budget wird vom Betreiber festgelegt.")}</p>
        </details>}
      {canManage && <form className="budget-form" aria-label={t("Chat-Budget einstellen")} onSubmit={async event => {
        event.preventDefault(); if (saving.current || error) return;
        const value = limited ? Number(limit) : null;
        if (limited && (!limit.trim() || !Number.isSafeInteger(value) || value! < 0 || value! > 1000000000000)) return;
        saving.current = true; setBusy(true); setSaveError(""); setNotice("");
        try {
          await api(`/admin/workspaces/${workspaceId}/token-budget`, { method: "PUT", body: JSON.stringify({ monthly_limit: value }) });
          dirty.current = false; setNotice("Chat-Budget gespeichert.");
          window.dispatchEvent(new CustomEvent("workspace-budget-changed", { detail: workspaceId }));
          await refresh();
        } catch (e) { setSaveError(errorText(e)); }
        finally { saving.current = false; setBusy(false); }
      }}>
        <label className="mail-choice"><input type="checkbox" checked={limited} disabled={disabled}
          onChange={event => { dirty.current = true; setLimited(event.target.checked); setNotice(""); }} /><span>{t("Monatliches Chat-Budget begrenzen")}</span></label>
        {limited && <label>{t("Tokens pro Monat")}<input type="number" min="0" max="1000000000000" step="1" required value={limit} disabled={disabled}
          onChange={event => { dirty.current = true; setLimit(event.target.value); setNotice(""); }} /></label>}
        <p className="workspace-help">{t("Chat-Anfragen können parallel laufen. Sobald der erfasste Verbrauch das Limit erreicht, werden neue Anfragen gesperrt. Bereits gestartete Antworten laufen zu Ende und zählen mit; dadurch kann das Limit überschritten werden.")}</p>
        <button className="secondary" disabled={disabled || (limited && !limit.trim())}>{busy && <Spinner />}{t("Budget speichern")}</button>
      </form>}
      {saveError && <p className="error-box" role="alert">{systemText(saveError)}</p>}
      {notice && <p role="status">{systemText(notice)}</p>}
      {!!status.history?.length && <details className="budget-history"><summary>{t("Verbrauch der letzten Monate")}</summary>
        <ul>{status.history.map(row => <li key={row.period}><span>{monthLabel(row.period)}</span><strong>{number(row.total_tokens)} {t("Tokens")}{row.unreported_requests > 0 && ` · ${t("unvollständig")}`}</strong></li>)}</ul>
      </details>}
    </>}
  </section>;
}

function WorkspaceProvisioning({ onCreated }: { onCreated: () => void }) {
  const [creationLimit, setCreationLimit] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const accountListId = useId();
  const [accounts, setAccounts] = useState<{ id: string; email: string }[]>([]);
  const [accountsOpen, setAccountsOpen] = useState(false);
  const [accountsLoading, setAccountsLoading] = useState(true);
  const [accountsError, setAccountsError] = useState("");
  const [accountsRetry, setAccountsRetry] = useState(0);
  const selectedAccount = accounts.find(account => account.email.toLowerCase() === email.trim().toLowerCase());
  const canCreate = !!selectedAccount && !accountsLoading && !accountsError;
  useEffect(() => {
    if (!accountsOpen) return;
    const controller = new AbortController();
    setAccountsLoading(true); setAccountsError(""); setAccounts([]);
    const load = async () => {
      type AccountPage = { items: { id: string; email: string; disabled_at: string | null }[]; next_cursor: number | null };
      const available: { id: string; email: string }[] = [];
      let after: number | null = 0;
      try {
        do {
          const page: AccountPage = await api<AccountPage>(`/admin/accounts?after=${after}`, { signal: controller.signal });
          available.push(...page.items.filter(account => !account.disabled_at));
          after = page.next_cursor;
        } while (after !== null && !controller.signal.aborted);
        if (!controller.signal.aborted) setAccounts(available.sort((a, b) => a.email.localeCompare(b.email)));
      } catch (e) { if (!controller.signal.aborted) setAccountsError(errorText(e)); }
      finally { if (!controller.signal.aborted) setAccountsLoading(false); }
    };
    void load();
    return () => controller.abort();
  }, [accountsOpen, accountsRetry]);
  const [personal, setPersonal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const saving = useRef(false);
  const run = async (action: () => Promise<void>) => {
    if (saving.current) return;
    saving.current = true; setBusy(true); setError(""); setNotice("");
    try { await action(); } catch (e) { setError(errorText(e)); }
    finally { saving.current = false; setBusy(false); }
  };
  return <div className="workspace-provisioning">
    <details onToggle={event => setAccountsOpen(event.currentTarget.open)}><summary>{t("Workspace für ein Konto anlegen")}</summary>
      <form className="budget-form" aria-label={t("Workspace für ein Konto anlegen")} onSubmit={event => {
        event.preventDefault();
        if (!canCreate || !selectedAccount) return;
        const monthlyLimit = creationLimit.trim() ? Number(creationLimit) : null;
        if (monthlyLimit !== null && (!Number.isSafeInteger(monthlyLimit) || monthlyLimit < 0 || monthlyLimit > 1000000000000)) return;
        void run(async () => {
          await api("/admin/workspaces", { method: "POST", body: JSON.stringify({ name: personal ? t("Persönlicher Workspace") : name, owner_email: selectedAccount.email, personal, monthly_limit: monthlyLimit }) });
          setNotice("Workspace angelegt."); setName(""); setEmail("");
          setCreationLimit(""); onCreated();
        });
      }}>
        <label>{t("E-Mail des Eigentümers")}<input type="email" list={accountListId} autoComplete="off" required maxLength={254}
          value={email} disabled={busy || accountsLoading || !!accountsError} placeholder={t("Registriertes Konto auswählen")}
          onChange={event => setEmail(event.target.value)} /></label>
        <datalist id={accountListId}>{accounts.map(account => <option key={account.id} value={account.email} />)}</datalist>
        {accountsLoading && <p role="status"><Spinner /> {t("Konten werden geladen …")}</p>}
        {accountsError && <p className="error-box" role="alert">{systemText(accountsError)} <button type="button" className="secondary" disabled={busy} onClick={() => setAccountsRetry(value => value + 1)}>{t("Erneut versuchen")}</button></p>}
        {!accountsLoading && !accountsError && !accounts.length && <p className="workspace-help">{t("Keine aktiven Konten verfügbar.")}</p>}
        <label>{t("Workspace-Typ")}<select value={personal ? "personal" : "shared"} disabled={busy} onChange={event => setPersonal(event.target.value === "personal")}>
          <option value="shared">{t("Gemeinsamer Workspace")}</option><option value="personal">{t("Persönlicher Workspace")}</option>
        </select></label>
        {!personal && <label>{t("Workspace-Name")}<input required maxLength={80} value={name} disabled={busy} onChange={event => setName(event.target.value)} /></label>}
        <label>{t("Monatliches Chat-Budget (Tokens)")}<input type="number" min="0" max="1000000000000" step="1"
          placeholder={t("Unlimitiert")} value={creationLimit} disabled={busy}
          onChange={event => setCreationLimit(event.target.value)} /></label>
        <button className="secondary" disabled={busy || !canCreate || (!personal && !name.trim())}>{t("Workspace anlegen")}</button>
      </form>
    </details>
    {error && <p className="error-box" role="alert">{systemText(error)}</p>}
    {notice && <p role="status">{systemText(notice)}</p>}
  </div>;
}

export function TokenBudgetSettings({ onChanged }: { onChanged: () => Promise<void> }) {
  type BudgetWorkspace = { id: string; name: string; owner_emails: string[]; period: string;
    monthly_limit: number | null; total_tokens: number; unreported_requests: number };
  const [workspaces, setWorkspaces] = useState<BudgetWorkspace[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const load = async () => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    try {
      const items = await api<BudgetWorkspace[]>("/admin/workspaces", { signal: controller.signal });
      if (!controller.signal.aborted) {
        setWorkspaces(items); setError("");
        setSelected(current => items.some(item => item.id === current) ? current : "");
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        setError(errorText(e));
        if (e instanceof ApiError && [401, 403].includes(e.status)) { setWorkspaces([]); setSelected(""); }
      }
    } finally { if (!controller.signal.aborted) setLoading(false); }
  };
  useEffect(() => {
    void load();
    const refresh = () => { if (!document.hidden) void load(); };
    const timer = window.setInterval(refresh, 15000);
    window.addEventListener("focus", refresh);
    window.addEventListener("workspace-budget-changed", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      pending.current?.abort(); window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("workspace-budget-changed", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, []);
  return <section className="settings-panel" aria-labelledby="budget-settings-title">
    <div className="budget-list-heading"><h2 id="budget-settings-title">{t("Verbrauch & Budgets")}</h2>
      <button className="secondary" onClick={() => void load()}>{t("Aktualisieren")}</button></div>
    <WorkspaceProvisioning onCreated={() => { void load(); void onChanged().catch(e => setError(errorText(e))); }} />
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    {loading ? <p role="status"><Spinner /> {t("Wird geladen …")}</p>
      : workspaces.length ? <>
        <div className="budget-list-columns" aria-hidden="true"><span>{t("Workspace")}</span><span>{t("Monatsverbrauch")}</span><span>{t("Monatliches Budget")}</span><span /></div>
        <ul className="budget-workspace-list" aria-label={t("Workspace-Budgets")}>{workspaces.map(workspace => {
          const expanded = selected === workspace.id;
          const exhausted = workspace.monthly_limit !== null && workspace.total_tokens >= workspace.monthly_limit;
          const incomplete = workspace.unreported_requests > 0;
          const blocked = exhausted || (workspace.monthly_limit !== null && incomplete);
          const warning = workspace.monthly_limit !== null && workspace.total_tokens * 5 >= workspace.monthly_limit * 4;
          const editorId = `budget-edit-${workspace.id}`;
          return <li key={workspace.id} data-budget-workspace={workspace.id} className="budget-workspace-entry">
            <div className="budget-workspace-row">
              <div className="budget-workspace-name"><strong>{workspace.name}</strong><small>{workspace.owner_emails.join(", ")}</small><small className="audit-event-id">{workspace.id}</small></div>
              <div className={`budget-workspace-usage ${blocked ? "budget-exhausted-text" : warning ? "budget-warning-text" : ""}`}>
                <strong>{number(workspace.total_tokens)} {t("Tokens")}</strong><small>{monthLabel(workspace.period)}</small>
                {incomplete && <small>{t(blocked ? "Verbrauch unvollständig – Chat gesperrt" : "unvollständig")}</small>}
              </div>
              <div className="budget-workspace-limit"><small className="budget-mobile-label">{t("Monatliches Budget")}</small><strong>{workspace.monthly_limit === null ? t("Unbegrenzt") : `${number(workspace.monthly_limit)} ${t("Tokens")}`}</strong></div>
              <button className="secondary" aria-expanded={expanded} aria-controls={editorId}
                aria-label={t(expanded ? "Budget für {0} schließen" : "Budget für {0} bearbeiten", { 0: workspace.name })}
                onClick={() => setSelected(expanded ? "" : workspace.id)}>{t(expanded ? "Schließen" : "Bearbeiten")}</button>
            </div>
            {expanded && <div id={editorId} className="budget-workspace-editor"><WorkspaceTokenBudget workspaceId={workspace.id} manage /></div>}
          </li>;
        })}</ul>
      </> : !error && <p>{t("Keine Workspaces vorhanden.")}</p>}
  </section>;
}
