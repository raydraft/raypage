import { useEffect, useRef, useState } from "react";
import { api, errorText, WorkspaceInfo } from "./api";
import { systemText, t } from "./i18n";
import { Spinner } from "./ui";

export type WorkspaceRole = "owner" | "member" | "viewer";
export const roleLabel = (role: string) => role === "owner" ? t("Eigentümer") : role === "member" ? t("Bearbeiter") : t("Leser");
export const canEdit = (role: string) => role === "owner" || role === "member";
export type RoleMember = { id: string; email: string; role: WorkspaceRole };

export function RoleChange({ workspaceId, member, onClose, onChanged }: {
  workspaceId: string; member: RoleMember; onClose: () => void; onChanged: () => Promise<void>;
}) {
  const [role, setRole] = useState<WorkspaceRole>(member.role);
  const [password, setPassword] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const select = useRef<HTMLSelectElement>(null);
  useEffect(() => { select.current?.focus(); }, []);
  return <form className="account-security-form member-confirm" aria-label={t("Workspace-Rolle ändern")} onSubmit={async event => {
    event.preventDefault();
    if (pending.current || !confirmed || role === member.role) return;
    pending.current = true; setBusy(true); setError("");
    try {
      await api(`/workspaces/${workspaceId}/members/${member.id}/role`, { method: "PUT",
        body: JSON.stringify({ role, confirmed, current_password: password }) });
      setPassword(""); await onChanged(); onClose();
    } catch (e) { setError(errorText(e)); }
    finally { pending.current = false; setBusy(false); }
  }}>
    <h3>{t("Rolle für {0}", { 0: member.email })}</h3>
    <label>{t("Workspace-Rolle")}<select ref={select} aria-label={t("Workspace-Rolle")} value={role} disabled={busy} onChange={event => { setRole(event.target.value as WorkspaceRole); setConfirmed(false); }}>
      {(["owner", "member", "viewer"] as const).map(value => <option key={value} value={value}>{roleLabel(value)}</option>)}
    </select></label>
    <p>{t("Eigentümer verwalten Mitglieder und Einladungen. Bearbeiter ändern Dokumente. Leser können Dokumente ansehen und chatten.")}</p>
    {member.role === "owner" && role !== "owner" && <p>{t("Offene Einladungen dieses Eigentümers werden widerrufen und seine Eingangsordner pausiert.")}</p>}
    {role === "viewer" && <p>{t("Laufende und wartende Uploads dieses Mitglieds werden beendet.")}</p>}
    {error && <div role="alert" className="error-box">{systemText(error)}</div>}
    <label>{t("Aktuelles Passwort")}<input type="password" autoComplete="current-password" required maxLength={256}
      value={password} disabled={busy} onChange={event => setPassword(event.target.value)} /></label>
    <label className="mail-choice"><input type="checkbox" required checked={confirmed} disabled={busy}
      onChange={event => setConfirmed(event.target.checked)} />{t("Ich bestätige diese Rollenänderung.")}</label>
    <div className="confirmation-actions"><button className="secondary" type="button" disabled={busy} onClick={onClose}>{t("Abbrechen")}</button>
      <button className="primary" disabled={busy || !confirmed || role === member.role}>{busy && <Spinner />}{t("Rolle speichern")}</button></div>
  </form>;
}

function WorkspaceRoles({ workspace, userId, onChanged }: { workspace: WorkspaceInfo; userId: string; onChanged: () => Promise<void> }) {
  const [members, setMembers] = useState<RoleMember[]>([]);
  const [selected, setSelected] = useState<RoleMember | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = async () => setMembers(await api<RoleMember[]>(`/workspaces/${workspace.id}/members`));
  useEffect(() => {
    const controller = new AbortController();
    api<RoleMember[]>(`/workspaces/${workspace.id}/members`, { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setMembers(value);
    }).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [workspace.id]);
  return <>
    {loading && <Spinner />}{error && <p role="alert">{systemText(error)}</p>}
    <ul className="member-list">{members.map(member => <li key={member.id}>
      <div><strong>{member.email}</strong><small>{roleLabel(member.role)}</small></div>
      <button className="secondary" disabled={member.id === userId || !!selected}
        aria-label={t("Rolle für {0} ändern", { 0: member.email })} onClick={() => setSelected(member)}>{t("Rolle ändern")}</button>
    </li>)}</ul>
    {selected && <RoleChange key={selected.id} workspaceId={workspace.id} member={selected} onClose={() => setSelected(null)}
      onChanged={async () => { await refresh(); await onChanged(); }} />}
  </>;
}

export function RolesSettings({ userId, workspaces, onChanged }: { userId: string; workspaces: WorkspaceInfo[]; onChanged: () => Promise<void> }) {
  const owned = workspaces.filter(workspace => workspace.role === "owner");
  const [selected, setSelected] = useState("");
  const workspace = owned.find(value => value.id === selected) || owned[0];
  return <section className="settings-panel" aria-label={t("Rollen und Rechte")}>
    <h2>{t("Rollen und Rechte")}</h2>
    <p>{t("Betreiberrechte gelten für die Instanz. Workspace-Rollen gelten nur im jeweiligen Workspace.")}</p>
    <div className="role-table-wrap"><table className="role-table"><thead><tr><th>{t("Berechtigung")}</th>
      <th>{t("Leser")}</th><th>{t("Bearbeiter")}</th><th>{t("Eigentümer")}</th></tr></thead><tbody>
      {([["Dokumente ansehen und chatten", true, true, true], ["Dokumente hinzufügen und bearbeiten", false, true, true],
        ["Mitglieder, Einladungen und Eingangsordner verwalten", false, false, true],
        ["Workspace-Protokoll und endgültiges Löschen", false, false, true]] as const).map(([label, ...values]) => <tr key={String(label)}>
        <th scope="row">{t(label)}</th>{values.map((value, index) => <td key={index}>{value ? t("Ja") : "—"}</td>)}</tr>)}
    </tbody></table></div>
    <h3>{t("Workspace-Rollen verwalten")}</h3>
    <p>{t("Hier erscheinen nur Workspaces, in denen du Eigentümer bist.")}</p>
    {workspace ? <><label className="role-workspace-picker">{t("Workspace für Rollenverwaltung")}
      <select value={workspace.id} onChange={event => setSelected(event.target.value)}>{owned.map(value => <option value={value.id} key={value.id}>{value.name}</option>)}</select></label>
      <WorkspaceRoles key={workspace.id} workspace={workspace} userId={userId} onChanged={onChanged} /></>
      : <p>{t("Du bist in keinem Workspace Eigentümer.")}</p>}
  </section>;
}
