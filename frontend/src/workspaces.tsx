import { MFASettings } from "./mfa";
import { WorkspaceTokenBudget } from "./token-budget";
import { AccountMenu, LanguageSelect, LogoutConfirmation } from "./account-menu";
import { locale, systemText, t } from "./i18n";
import React, { useEffect, useRef, useState } from "react";
import { Check, Copy, Plus, Settings2, Users, X } from "lucide-react";
import { api, errorText, User, WorkspaceContext, WorkspaceInfo } from "./api";

import { SettingsPage } from "./settings";
import { InboxSettings } from "./inbox-settings";
import { Brand, ReleaseLinks } from "./ui";

import { roleLabel, RoleChange, RoleMember, WorkspaceRole } from "./roles";
type Member = RoleMember & { require_mfa?: boolean };
type Invite = { require_mfa: boolean; role: WorkspaceRole; id: string; email: string; expires_at: string };

function WorkspaceDialog({ userId, canCreate, workspace, onClose, onCreated, onChanged }: {
  userId: string; canCreate: boolean; workspace?: WorkspaceInfo; onClose: () => void;
  onCreated: (workspace: WorkspaceInfo) => void; onChanged: () => Promise<void>;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [link, setLink] = useState("");
  const [emailAvailable, setEmailAvailable] = useState(false);
  const [addresses, setAddresses] = useState<{ public: string; local: string }>();
  const [localLink, setLocalLink] = useState(false);
  const [requireMfa, setRequireMfa] = useState(false);
  const [sendEmail, setSendEmail] = useState(false);
  const [delivery, setDelivery] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(!!workspace);
  const [error, setError] = useState("");
  const [roleMember, setRoleMember] = useState<Member | null>(null);
  const [inviteRole, setInviteRole] = useState<"member" | "viewer">("member");
  const [remove, setRemove] = useState<Member | null>(null);
  const base = workspace ? `/workspaces/${workspace.id}` : "";
  const refresh = async () => {
    if (!workspace) return;
    const [people, pending, options] = await Promise.all([
      api<Member[]>(base + "/members"),
      workspace.role === "owner" ? api<Invite[]>(base + "/invites") : Promise.resolve([]),
      workspace.role === "owner" ? api<{ email_available: boolean; public?: string; local?: string }>(base + "/invitation-options") : Promise.resolve({ email_available: false, public: undefined, local: undefined }),
    ]);
    if (options.local && options.public) setAddresses({ public: options.public, local: options.local });
    setMembers(people); setInvites(pending); setEmailAvailable(options.email_available);
  };
  useEffect(() => {
    ref.current?.showModal();
    refresh().catch(e => setError(errorText(e))).finally(() => setLoading(false));
    return () => ref.current?.close();
  }, []);
  const run = async (action: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await action(); } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };
  return <dialog ref={ref} className="modal workspace-dialog"
    aria-labelledby="workspace-dialog-title"
    onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
    <div className="modal-header">
      <div><h2 id="workspace-dialog-title">{t("Workspaces verwalten")}</h2><p>{t("Getrennte Archive, gemeinsam genutzte Dokumente.")}</p></div>
      <button className="icon-button" aria-label={t("Schließen")} disabled={busy} onClick={onClose}><X size={20} /></button>
    </div>
    {workspace && <section className="workspace-section">
      <h3>{workspace.name}</h3>
      <p className="workspace-help">{t("Mitglieder teilen Dokumente und Versionen. Deine Chats bleiben privat.")}</p>
      {loading ? <p role="status">{t("Mitglieder werden geladen …")}</p> : <ul className="member-list">
        {members.map(m => <li key={m.id}>
          <div><strong>{m.email}</strong><small>{roleLabel(m.role)}{m.require_mfa && " · " + t("Zwei-Faktor-Authentifizierung erforderlich")}</small></div>
          {workspace.role === "owner" && m.id !== userId && <button className="text-button" disabled={busy || !!roleMember || !!remove}
            aria-label={t("Rolle für {0} ändern", { 0: m.email })} onClick={() => setRoleMember(m)}>{t("Rolle ändern")}</button>}
          {workspace.role === "owner" && m.role !== "owner" &&
            <button type="button" className="text-button" disabled={busy || !!roleMember} onClick={() => setRemove(m)} aria-label={t("{0} entfernen", { 0: m.email })}>{t("Entfernen")}</button>}
        </li>)}
      </ul>}
      {workspace.role === "owner" && roleMember && <RoleChange key={roleMember.id} workspaceId={workspace.id} member={roleMember} onClose={() => setRoleMember(null)}
        onChanged={async () => { await refresh(); await onChanged(); }} />}
      {remove && <div className="member-confirm">
        <p>{t("{0} verliert den Zugriff auf diesen Workspace. Die hochgeladenen Dokumente bleiben erhalten.", { 0: remove.email })}</p>
        <button className="secondary" disabled={busy} onClick={() => setRemove(null)}>{t("Abbrechen")}</button>
        <button className="primary" disabled={busy} onClick={() => run(async () => {
          await api(`${base}/members/${remove.id}`, { method: "DELETE" });
          setRemove(null); await refresh(); await onChanged();
        })}>{t("Mitglied entfernen")}</button>
      </div>}
      {workspace.role === "owner" && <>
        <details className="workspace-details workspace-invite">
        <summary>{t("Mitglied einladen")}</summary>
        <form className="workspace-form" onSubmit={e => { e.preventDefault(); run(async () => {
          setLink(""); setCopied(false); setDelivery("");
          const invite = await api<Invite & { token: string; url?: string; email_delivery: string; email_error?: string }>(base + "/invites", { method: "POST", body: JSON.stringify({ email, role: inviteRole, address: localLink ? "local" : "public", require_mfa: requireMfa, send_email: sendEmail && emailAvailable }) });
          setLink(invite.url || `${window.location.origin}/#invite=${encodeURIComponent(invite.token)}`);
          setDelivery(invite.email_delivery === "sent" ? "Der Mailserver hat die Einladung angenommen." : invite.email_error || "");
          setEmail(""); await refresh();
        }); }}>
          <label>{t("E-Mail des neuen Mitglieds")}<input type="email" autoComplete="off" required maxLength={254}
            value={email} onChange={e => setEmail(e.target.value)} disabled={busy} placeholder={t("name@firma.de")} /></label>
          <label>{t("Rolle für die Einladung")}<select disabled={busy} value={inviteRole} onChange={e => setInviteRole(e.target.value as "member" | "viewer")}><option value="member">{t("Bearbeiter")}</option><option value="viewer">{t("Leser")}</option></select></label>
          {addresses && <label>{t("Adresse für den Einladungslink")}
            <select disabled={busy} value={localLink ? "local" : "public"} onChange={e => setLocalLink(e.target.value === "local")}>
              <option value="public">{t("Öffentliche Adresse")} · {addresses.public}</option>
              <option value="local">{t("Lokale Adresse")} · {addresses.local}</option>
            </select>
          </label>}
          {localLink && <p className="workspace-help">{t("Dieser Link öffnet Raypage im Heimnetz über unverschlüsseltes HTTP. Das Konto funktioniert an beiden Adressen.")}</p>}
          <label className="mail-choice"><input type="checkbox" checked={requireMfa} disabled={busy}
            onChange={e => setRequireMfa(e.target.checked)} />{t("Zwei-Faktor-Authentifizierung erforderlich")}</label>
          {emailAvailable && <label className="mail-choice"><input type="checkbox" checked={sendEmail}
            onChange={e => setSendEmail(e.target.checked)} disabled={busy} />{t("Einladung per E-Mail senden")}</label>}
          <button className="secondary" disabled={busy}><Plus size={16} />{sendEmail && emailAvailable ? t("Einladung senden") : t("Einladungslink erstellen")}</button>
        </form>
        <p className="workspace-help">{t("Gültig für 7 Tage und nur für diese E-Mail-Adresse.")} {emailAvailable ? t("Du kannst die Einladung per E-Mail senden oder den Link selbst weitergeben.") : t("Mailversand ist nicht eingerichtet. Gib den Link selbst weiter.")}</p>
        {delivery && <p role="status">{systemText(delivery)}</p>}
        {link && <div className="invite-link">
          <label>{t("Einladungslink")}<input readOnly value={link} onFocus={e => e.currentTarget.select()} /></label>
          <button className="secondary" onClick={async () => {
            try { await navigator.clipboard.writeText(link); setCopied(true); }
            catch { setError("Bitte den Link im Feld markieren und kopieren."); }
          }}>{copied ? <Check size={16} /> : <Copy size={16} />}{copied ? t("Kopiert") : t("Link kopieren")}</button>
        </div>}
        </details>
        {invites.length > 0 && <div className="pending-invites"><h4>{t("Offene Einladungen")}</h4>
          <ul className="member-list">{invites.map(i => <li key={i.id}>
            <div><strong>{i.email}</strong><small>{roleLabel(i.role)}{i.require_mfa && " · " + t("Zwei-Faktor-Authentifizierung erforderlich")} · {t("Gültig bis")} {new Date(i.expires_at).toLocaleDateString(locale())}</small></div>
            <button className="text-button" disabled={busy} aria-label={t("Einladung für {0} widerrufen", { 0: i.email })} onClick={() => run(async () => {
              await api(`${base}/invites/${i.id}`, { method: "DELETE" }); setLink(""); await refresh();
            })}>{t("Widerrufen")}</button>
          </li>)}</ul>
        </div>}
      </>}
    </section>}
    {workspace && <WorkspaceTokenBudget key={`budget:${workspace.id}`} workspaceId={workspace.id} />}
    {workspace?.role === "owner" && <InboxSettings key={workspace.id} workspaceId={workspace.id} />}
    {canCreate && <details className="workspace-section workspace-details workspace-create" open={!workspace || undefined}>
      <summary>{t("Neuen Workspace anlegen")}</summary>
      <form className="workspace-form" onSubmit={e => { e.preventDefault(); run(async () => {
        const created = await api<WorkspaceInfo>("/workspaces", { method: "POST", body: JSON.stringify({ name }) });
        onCreated(created);
      }); }}>
        <label>{t("Workspace-Name")}<input required maxLength={80} value={name} onChange={e => setName(e.target.value)}
          disabled={busy} placeholder={t("Zum Beispiel: Familie oder Buchhaltung")} /></label>
        <button className="primary" disabled={busy || !name.trim()}><Plus size={16} />{t("Workspace anlegen")}</button>
      </form>
    </details>}
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
  </dialog>;
}

export function WorkspaceShell({ user, initialWorkspace, onLogout, children }: {
  user: User; initialWorkspace?: string; onLogout: () => void;
  children: (controls: React.ReactNode, workspace: WorkspaceInfo, auditOpen: boolean, onAuditChange: (open: boolean) => void, auditRevision: number, settingsOpen: boolean) => React.ReactNode;
}) {
  const [auditRevision, setAuditRevision] = useState(0);
  const picker = useRef<HTMLSelectElement>(null);
  const restorePickerFocus = useRef(false);
  const [auditOpen, setAuditOpen] = useState(() => window.location.hash === "#audit");
  const [settingsOpen, setSettingsOpen] = useState(() => window.location.hash.startsWith("#settings"));
  useEffect(() => {
    const changed = () => { setAuditOpen(window.location.hash === "#audit"); setSettingsOpen(window.location.hash.startsWith("#settings")); };
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);
  const navigateAudit = (open: boolean) => {
    setAuditOpen(open); setSettingsOpen(false);
    if (window.location.hash !== (open ? "#audit" : "")) window.location.hash = open ? "audit" : "";
  };
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [selected, setSelected] = useState(() => {
    if (initialWorkspace) return initialWorkspace;
    try { return localStorage.getItem(`workspace:${user.id}`) || ""; } catch { return ""; }
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [manage, setManage] = useState(false);
  const [canCreate, setCanCreate] = useState(false);
  const refreshGeneration = useRef(0);
  const refresh = async () => {
    const generation = ++refreshGeneration.current;
    const [list, authority] = await Promise.all([
      api<WorkspaceInfo[]>("/workspaces"), api<{ is_operator: boolean }>("/admin/status"),
    ]);
    if (generation !== refreshGeneration.current) return;
    setWorkspaces(list); setCanCreate(authority.is_operator);
    setSelected(id => list.some(w => w.id === id) ? id : list[0]?.id || "");
  };
  useEffect(() => { refresh().catch(e => setError(errorText(e))).finally(() => setLoading(false)); }, []);
  useEffect(() => {
    const focused = () => { if (!document.hidden) void refresh().catch(() => { /* Keep the last known list during temporary network failures. */ }); };
    window.addEventListener("focus", focused);
    document.addEventListener("visibilitychange", focused);
    const timer = window.setInterval(focused, 15000);
    return () => { window.removeEventListener("focus", focused); document.removeEventListener("visibilitychange", focused); window.clearInterval(timer); };
  }, []);
  useEffect(() => { try { localStorage.setItem(`workspace:${user.id}`, selected); } catch { /* optional preference */ } }, [selected, user.id]);
  useEffect(() => {
    if (restorePickerFocus.current) { picker.current?.focus(); restorePickerFocus.current = false; }
  }, [selected]);
  const workspace = workspaces.find(w => w.id === selected);
  const controls = <div className="workspace-controls">
    <label className="workspace-picker"><Users size={17} />
      <select ref={picker} aria-label={t("Workspace wechseln")} value={selected} onChange={e => {
        restorePickerFocus.current = true; setSelected(e.target.value);
      }}>
        {workspaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
      </select>
    </label>
    <button className="icon-button" title={t("Workspaces verwalten")} aria-label={t("Workspaces verwalten")} onClick={() => setManage(true)}><Settings2 size={18} /></button>
  </div>;
  return <div className={settingsOpen ? "settings-shell" : undefined}>
    {workspace ? <WorkspaceContext.Provider value={workspace} key={workspace.id}>
      {children(controls, workspace, auditOpen, navigateAudit, auditRevision, settingsOpen)}
    </WorkspaceContext.Provider> : settingsOpen && !loading && !error ? <div className="app-shell">
      <header className="app-header"><Brand /><nav><AccountMenu user={user} onLogout={onLogout} /></nav></header>
    </div> : <div className="boot">
      <h1>Raypage</h1>
      {loading ? <p role="status">{t("Workspaces werden geladen …")}</p> : <>
        <p>{systemText(error) || t("Du bist noch in keinem Workspace.")}</p>
        {error && <button className="secondary" onClick={() => { setError(""); refresh().catch(e => setError(errorText(e))); }}>{t("Erneut versuchen")}</button>}
        {canCreate ? <button className="primary" onClick={() => setManage(true)}>{t("Workspace anlegen")}</button>
          : !error && <p>{t("Bitte wende dich für einen Workspace an einen Betreiber oder nimm eine Einladung an.")}</p>}
        <AccountMenu user={user} onLogout={onLogout} />
      </>}
      <footer><ReleaseLinks /></footer>
    </div>}
    {settingsOpen && !loading && !error && <SettingsPage userId={user.id} onChanged={refresh} onClose={() => navigateAudit(false)} />}
    {settingsOpen && !loading && !error && <footer className="app-footer"><span>Raypage</span><ReleaseLinks /></footer>}
    {manage && <WorkspaceDialog userId={user.id} canCreate={canCreate} key={`manage:${workspace?.id || "new"}`} workspace={workspace}
      onClose={() => { setManage(false); setAuditRevision(value => value + 1); }} onChanged={refresh} onCreated={created => {
        setWorkspaces(old => [...old, created]); setSelected(created.id); setManage(false);
      }} />}
  </div>;
}

export function Invitation({ token, user, onAccepted, onCancel, onLogout, login }: {
  token: string; user: User | null; onAccepted: (user: User, workspaceId: string) => void;
  onCancel: () => void; onLogout: () => Promise<void>; login: React.ReactNode;
}) {
  const [invite, setInvite] = useState<{ require_mfa: boolean; workspace_name: string; email: string; expires_at: string; role: WorkspaceRole } | null>(null);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [setupOpen, setSetupOpen] = useState(false);
  const [showLogin, setShowLogin] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<typeof invite>("/invites/inspect", { method: "POST", body: JSON.stringify({ token }), signal: controller.signal })
      .then(setInvite).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => controller.abort();
  }, [token]);
  if (showLogin && !user) return <><div className="invite-login-banner">{t("Melde dich für die Einladung an {0} an.", { 0: invite?.email || "" })} <button className="text-button" onClick={() => setShowLogin(false)}>{t("Zur Einladung")}</button></div>{login}</>;
  const wrongAccount = user && invite && user.email.toLowerCase() !== invite.email.toLowerCase();
  return <main className="invite-page"><section className="auth-card">
    <LanguageSelect />
    <Users size={28} /><h1>{t("Einladung zum Workspace")}</h1>
    {invite ? <>
      <h2>{invite.workspace_name}</h2><p>{t("Für")} {invite.email}</p>
      <p className="workspace-help">{roleLabel(invite.role)} · {invite.role === "viewer" ? t("Du kannst Dokumente ansehen und chatten. Andere Workspaces bleiben getrennt.") : t("Du erhältst Zugriff auf die Dokumente und kannst neue Versionen hinzufügen. Andere Workspaces bleiben getrennt.")}</p>
      {invite.require_mfa && <p className="workspace-help">{t("Für diesen Workspace ist ein zweiter Faktor erforderlich. Solange du Mitglied bist, bleibt er für dein Konto aktiviert.")}</p>}
      {invite.require_mfa && user && !wrongAccount && <button className="secondary full" onClick={() => setSetupOpen(true)}>{t("Zwei-Faktor-Authentifizierung")}</button>}
      {setupOpen && <MFASettings onClose={() => setSetupOpen(false)} />}
      {wrongAccount ? <>
        <p role="alert">{t("Du bist als {0} angemeldet. Melde dich mit der eingeladenen Adresse an.", { 0: user.email })}</p>
        <button className="secondary" disabled={busy} onClick={() => setConfirmLogout(true)}>{t("Konto wechseln")}</button>
        {confirmLogout && <LogoutConfirmation onLogout={onLogout} onClose={() => setConfirmLogout(false)} />}
      </> : <form onSubmit={async e => {
        e.preventDefault(); setBusy(true); setError("");
        try {
          const accepted = await api<{ user: User; workspace_id: string }>("/invites/accept", {
            method: "POST", body: JSON.stringify({ token, ...(!user ? { password } : {}) }),
          });
          onAccepted(accepted.user, accepted.workspace_id);
        } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
      }}>
        {!user && <label>{t("Passwort für dein neues Konto")}<input type="password" autoComplete="new-password" required minLength={10} maxLength={256}
          value={password} onChange={e => setPassword(e.target.value)} placeholder={t("Mindestens 10 Zeichen")} /></label>}
        <button className="primary full" disabled={busy}>{user ? t("Workspace beitreten") : t("Konto erstellen & beitreten")}</button>
      </form>}
      {!user && <button className="secondary full" onClick={() => { setError(""); setShowLogin(true); }}>{t("Ich habe bereits ein Konto")}</button>}
    </> : !error && <p role="status">{t("Einladung wird geprüft …")}</p>}
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    <button className="text-button" disabled={busy} onClick={onCancel}>{t("Zurück zur App")}</button>
    <footer><ReleaseLinks showVersion={false} /></footer>
  </section></main>;
}
