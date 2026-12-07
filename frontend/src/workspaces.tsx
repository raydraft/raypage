import React, { useEffect, useRef, useState } from "react";
import { Check, Copy, Plus, Settings2, Users, X } from "lucide-react";
import { api, errorText, User, WorkspaceContext, WorkspaceInfo } from "./api";

import { InboxSettings } from "./inbox-settings";

type Member = { id: string; email: string; role: string };
type Invite = { id: string; email: string; expires_at: string };

function WorkspaceDialog({ workspace, onClose, onCreated, onChanged }: {
  workspace?: WorkspaceInfo; onClose: () => void;
  onCreated: (workspace: WorkspaceInfo) => void; onChanged: () => Promise<void>;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [link, setLink] = useState("");
  const [emailAvailable, setEmailAvailable] = useState(false);
  const [sendEmail, setSendEmail] = useState(false);
  const [delivery, setDelivery] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(!!workspace);
  const [error, setError] = useState("");
  const [remove, setRemove] = useState<Member | null>(null);
  const base = workspace ? `/workspaces/${workspace.id}` : "";
  const refresh = async () => {
    if (!workspace) return;
    const [people, pending, options] = await Promise.all([
      api<Member[]>(base + "/members"),
      workspace.role === "owner" ? api<Invite[]>(base + "/invites") : Promise.resolve([]),
      workspace.role === "owner" ? api<{ email_available: boolean }>(base + "/invitation-options") : Promise.resolve({ email_available: false }),
    ]);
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
    onCancel={e => { e.preventDefault(); if (!busy) onClose(); }}>
    <div className="modal-header">
      <div><h2>Workspaces verwalten</h2><p>Getrennte Archive, gemeinsam genutzte Dokumente.</p></div>
      <button className="icon-button" aria-label="Schließen" disabled={busy} onClick={onClose}><X size={20} /></button>
    </div>
    {workspace && <section className="workspace-section">
      <h3>{workspace.name}</h3>
      <p className="workspace-help">Mitglieder teilen Dokumente und Versionen. Deine Chats bleiben privat.</p>
      {loading ? <p role="status">Mitglieder werden geladen …</p> : <ul className="member-list">
        {members.map(m => <li key={m.id}>
          <div><strong>{m.email}</strong><small>{m.role === "owner" ? "Eigentümer" : "Mitglied"}</small></div>
          {workspace.role === "owner" && m.role !== "owner" &&
            <button type="button" className="text-button" disabled={busy} onClick={() => setRemove(m)} aria-label={`${m.email} entfernen`}>Entfernen</button>}
        </li>)}
      </ul>}
      {remove && <div className="member-confirm">
        <p>{remove.email} verliert den Zugriff auf diesen Workspace. Die hochgeladenen Dokumente bleiben erhalten.</p>
        <button className="secondary" disabled={busy} onClick={() => setRemove(null)}>Abbrechen</button>
        <button className="primary" disabled={busy} onClick={() => run(async () => {
          await api(`${base}/members/${remove.id}`, { method: "DELETE" });
          setRemove(null); await refresh(); await onChanged();
        })}>Mitglied entfernen</button>
      </div>}
      {workspace.role === "owner" && <>
        <form className="workspace-form" onSubmit={e => { e.preventDefault(); run(async () => {
          setLink(""); setCopied(false); setDelivery("");
          const invite = await api<Invite & { token: string; url?: string; email_delivery: string; email_error?: string }>(base + "/invites", { method: "POST", body: JSON.stringify({ email, send_email: sendEmail && emailAvailable }) });
          setLink(invite.url || `${window.location.origin}/#invite=${encodeURIComponent(invite.token)}`);
          setDelivery(invite.email_delivery === "sent" ? "Der Mailserver hat die Einladung angenommen." : invite.email_error || "");
          setEmail(""); await refresh();
        }); }}>
          <label>E-Mail des neuen Mitglieds<input type="email" autoComplete="off" required maxLength={254}
            value={email} onChange={e => setEmail(e.target.value)} disabled={busy} placeholder="name@firma.de" /></label>
          {emailAvailable && <label className="mail-choice"><input type="checkbox" checked={sendEmail}
            onChange={e => setSendEmail(e.target.checked)} disabled={busy} />Einladung per E-Mail senden</label>}
          <button className="secondary" disabled={busy}><Plus size={16} />{sendEmail && emailAvailable ? "Einladung senden" : "Einladungslink erstellen"}</button>
        </form>
        <p className="workspace-help">Gültig für 7 Tage und nur für diese E-Mail-Adresse. {emailAvailable ? "Du kannst die Einladung per E-Mail senden oder den Link selbst weitergeben." : "Mailversand ist nicht eingerichtet. Gib den Link selbst weiter."}</p>
        {delivery && <p role="status">{delivery}</p>}
        {link && <div className="invite-link">
          <label>Einladungslink<input readOnly value={link} onFocus={e => e.currentTarget.select()} /></label>
          <button className="secondary" onClick={async () => {
            try { await navigator.clipboard.writeText(link); setCopied(true); }
            catch { setError("Bitte den Link im Feld markieren und kopieren."); }
          }}>{copied ? <Check size={16} /> : <Copy size={16} />}{copied ? "Kopiert" : "Link kopieren"}</button>
        </div>}
        {invites.length > 0 && <div className="pending-invites"><h4>Offene Einladungen</h4>
          <ul className="member-list">{invites.map(i => <li key={i.id}>
            <div><strong>{i.email}</strong><small>Gültig bis {new Date(i.expires_at).toLocaleDateString("de-DE")}</small></div>
            <button className="text-button" disabled={busy} aria-label={`Einladung für ${i.email} widerrufen`} onClick={() => run(async () => {
              await api(`${base}/invites/${i.id}`, { method: "DELETE" }); setLink(""); await refresh();
            })}>Widerrufen</button>
          </li>)}</ul>
        </div>}
      </>}
    </section>}
    {workspace?.role === "owner" && <InboxSettings key={workspace.id} workspaceId={workspace.id} />}
    <section className="workspace-section">
      <h3>Neuen Workspace anlegen</h3>
      <form className="workspace-form" onSubmit={e => { e.preventDefault(); run(async () => {
        const created = await api<WorkspaceInfo>("/workspaces", { method: "POST", body: JSON.stringify({ name }) });
        onCreated(created);
      }); }}>
        <label>Workspace-Name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)}
          disabled={busy} placeholder="Zum Beispiel: Familie oder Buchhaltung" /></label>
        <button className="primary" disabled={busy || !name.trim()}><Plus size={16} />Workspace anlegen</button>
      </form>
    </section>
    {error && <div className="error-box" role="alert">{error}</div>}
  </dialog>;
}

export function WorkspaceShell({ user, initialWorkspace, onLogout, children }: {
  user: User; initialWorkspace?: string; onLogout: () => void;
  children: (controls: React.ReactNode, workspace: WorkspaceInfo) => React.ReactNode;
}) {
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [selected, setSelected] = useState(() => {
    if (initialWorkspace) return initialWorkspace;
    try { return localStorage.getItem(`workspace:${user.id}`) || ""; } catch { return ""; }
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [manage, setManage] = useState(false);
  const refresh = async () => {
    const list = await api<WorkspaceInfo[]>("/workspaces");
    setWorkspaces(list);
    setSelected(id => list.some(w => w.id === id) ? id : list[0]?.id || "");
  };
  useEffect(() => { refresh().catch(e => setError(errorText(e))).finally(() => setLoading(false)); }, []);
  useEffect(() => { try { localStorage.setItem(`workspace:${user.id}`, selected); } catch { /* optional preference */ } }, [selected, user.id]);
  const workspace = workspaces.find(w => w.id === selected);
  const controls = <div className="workspace-controls">
    <label className="workspace-picker"><Users size={17} />
      <select aria-label="Workspace wechseln" value={selected} onChange={e => setSelected(e.target.value)}>
        {workspaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
      </select>
    </label>
    <button className="icon-button" title="Workspaces verwalten" aria-label="Workspaces verwalten" onClick={() => setManage(true)}><Settings2 size={18} /></button>
  </div>;
  return <>
    {workspace ? <WorkspaceContext.Provider value={workspace} key={workspace.id}>
      {children(controls, workspace)}
    </WorkspaceContext.Provider> : <div className="boot">
      <h1>Raypage</h1>
      {loading ? <p role="status">Workspaces werden geladen …</p> : <>
        <p>{error || "Du bist noch in keinem Workspace."}</p>
        {error && <button className="secondary" onClick={() => { setError(""); refresh().catch(e => setError(errorText(e))); }}>Erneut versuchen</button>}
        <button className="primary" onClick={() => setManage(true)}>Workspace anlegen</button>
        <button className="text-button" onClick={async () => {
          try { await api("/auth/logout", { method: "POST" }); onLogout(); } catch (e) { setError(errorText(e)); }
        }}>Abmelden</button>
      </>}
    </div>}
    {manage && <WorkspaceDialog key={`manage:${workspace?.id || "new"}`} workspace={workspace}
      onClose={() => setManage(false)} onChanged={refresh} onCreated={created => {
        setWorkspaces(old => [...old, created]); setSelected(created.id); setManage(false);
      }} />}
  </>;
}

export function Invitation({ token, user, onAccepted, onCancel, onLogout, login }: {
  token: string; user: User | null; onAccepted: (user: User, workspaceId: string) => void;
  onCancel: () => void; onLogout: () => Promise<void>; login: React.ReactNode;
}) {
  const [invite, setInvite] = useState<{ workspace_name: string; email: string; expires_at: string } | null>(null);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [showLogin, setShowLogin] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<typeof invite>("/invites/inspect", { method: "POST", body: JSON.stringify({ token }), signal: controller.signal })
      .then(setInvite).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => controller.abort();
  }, [token]);
  if (showLogin && !user) return <><div className="invite-login-banner">Melde dich für die Einladung an {invite?.email} an.
    <button className="text-button" onClick={() => setShowLogin(false)}>Zur Einladung</button></div>{login}</>;
  const wrongAccount = user && invite && user.email.toLowerCase() !== invite.email.toLowerCase();
  return <main className="invite-page"><section className="auth-card">
    <Users size={28} /><h1>Einladung zum Workspace</h1>
    {invite ? <>
      <h2>{invite.workspace_name}</h2><p>Für {invite.email}</p>
      <p className="workspace-help">Du erhältst Zugriff auf die Dokumente und kannst neue Versionen hinzufügen. Deine persönlichen Workspaces bleiben getrennt.</p>
      {wrongAccount ? <>
        <p role="alert">Du bist als {user.email} angemeldet. Melde dich mit der eingeladenen Adresse an.</p>
        <button className="secondary" disabled={busy} onClick={async () => {
          setBusy(true); try { await onLogout(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
        }}>Konto wechseln</button>
      </> : <form onSubmit={async e => {
        e.preventDefault(); setBusy(true); setError("");
        try {
          const accepted = await api<{ user: User; workspace_id: string }>("/invites/accept", {
            method: "POST", body: JSON.stringify({ token, ...(!user ? { password } : {}) }),
          });
          onAccepted(accepted.user, accepted.workspace_id);
        } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
      }}>
        {!user && <label>Passwort für dein neues Konto<input type="password" autoComplete="new-password" required minLength={10} maxLength={256}
          value={password} onChange={e => setPassword(e.target.value)} placeholder="Mindestens 10 Zeichen" /></label>}
        <button className="primary full" disabled={busy}>{user ? "Workspace beitreten" : "Konto erstellen & beitreten"}</button>
      </form>}
      {!user && <button className="secondary full" onClick={() => { setError(""); setShowLogin(true); }}>Ich habe bereits ein Konto</button>}
    </> : !error && <p role="status">Einladung wird geprüft …</p>}
    {error && <div className="error-box" role="alert">{error}</div>}
    <button className="text-button" disabled={busy} onClick={onCancel}>Zurück zur App</button>
  </section></main>;
}
