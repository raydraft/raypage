import { useEffect, useId, useRef, useState } from "react";
import { LogOut, UserRound } from "lucide-react";
import { api, errorText, User } from "./api";
import { Language, systemText, t, useLanguage } from "./i18n";
import { AccountSecurity } from "./account-security";
import { Administration } from "./administration";
import { Updates, UpdateStatus } from "./updates";
import { Modal, Spinner } from "./ui";

export function LanguageSelect() {
  const [language, setLanguage] = useLanguage();
  return <label className="language-select">
    <span>{t("Sprache")}</span>
    <select aria-label={t("Sprache")} value={language} onChange={event => setLanguage(event.target.value as Language)}>
      <option value="de" lang="de">Deutsch</option>
      <option value="en" lang="en">English</option>
    </select>
  </label>;
}

export function LogoutConfirmation({ onLogout, onClose }: {
  onLogout: () => Promise<void>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inFlight = useRef(false);
  const cancelButton = useRef<HTMLButtonElement>(null);
  useEffect(() => { cancelButton.current?.focus(); }, []);
  const confirm = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError("");
    try { await onLogout(); onClose(); }
    catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Modal title={t("Abmelden?")} onClose={() => { if (!inFlight.current) onClose(); }}>
    <p>{t("Nicht gespeicherte Eingaben und temporäre Chats gehen beim Abmelden verloren.")}</p>
    <p className="workspace-help">{t("Laufende Übertragungen werden abgebrochen. Bereits übertragene Dateien werden im Hintergrund weiterverarbeitet.")}</p>
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    <div className="confirmation-actions">
      <button ref={cancelButton} className="secondary" disabled={busy} onClick={onClose}>{t("Abbrechen")}</button>
      <button className="primary" disabled={busy} onClick={() => void confirm()}>
        {busy ? <Spinner /> : <LogOut size={16} />}{t("Abmelden")}
      </button>
    </div>
  </Modal>;
}

export function AccountMenu({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [open, setOpen] = useState(false);
  const [operator, setOperator] = useState(false);
  const [administration, setAdministration] = useState(false);
  const [updates, setUpdates] = useState(false);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus | null>(null);
  const [updateError, setUpdateError] = useState(false);
  useEffect(() => {
    setUpdateStatus(null); setUpdateError(false);
    if (!operator) return;
    const controller = new AbortController();
    api<UpdateStatus>("/admin/updates", { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setUpdateStatus(result); })
      .catch(() => { if (!controller.signal.aborted) setUpdateError(true); });
    return () => controller.abort();
  }, [operator, user.id]);
  useEffect(() => {
    let active = true;
    api<{ is_operator: boolean }>("/admin/status").then(result => { if (active) setOperator(result.is_operator); })
      .catch(() => { if (active) setOperator(false); });
    return () => { active = false; };
  }, [user.id]);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [security, setSecurity] = useState<"password" | "sessions" | null>(null);
  const wrapper = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector("select")?.focus();
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault(); setOpen(false); trigger.current?.focus();
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);
  const closeConfirmation = () => {
    setConfirmLogout(false);
    requestAnimationFrame(() => trigger.current?.focus());
  };
  return <div className="account-menu" ref={wrapper} onBlur={event => {
    if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }}>
    <button ref={trigger} className="avatar" title={user.email}
      aria-label={t("Benutzermenü")} aria-haspopup="dialog" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => setOpen(value => !value)}>
      <span>{user.email[0].toUpperCase()}</span><UserRound size={17} />
    </button>
    {open && <div ref={menu} id={id} role="dialog" aria-label={t("Benutzerkonto")} className="account-popover">
      <strong className="account-email">{user.email}</strong>
      <LanguageSelect />
      {operator && <button className="account-logout" onClick={() => { setOpen(false); setAdministration(true); }}>{t("Konten verwalten")}</button>}
      {operator && <button className="account-logout" onClick={() => { setOpen(false); setUpdates(true); }}>
        {updateStatus?.status === "available" ? t("Update verfügbar") : t("Updates")}</button>}
      <button className="account-logout" onClick={() => { setOpen(false); setSecurity("password"); }}>{t("Passwort ändern")}</button>
      <button className="account-logout" onClick={() => { setOpen(false); setSecurity("sessions"); }}>{t("Andere Sitzungen abmelden")}</button>
      <button className="account-logout" onClick={() => { setOpen(false); setConfirmLogout(true); }}>
        <LogOut size={16} />{t("Abmelden")}
      </button>
    </div>}
    {security && <AccountSecurity mode={security} onClose={() => {
      setSecurity(null); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {administration && <Administration userId={user.id} onClose={() => {
      setAdministration(false); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {updates && <Updates status={updateStatus} error={updateError} onClose={() => {
      setUpdates(false); requestAnimationFrame(() => trigger.current?.focus());
    }} />}
    {confirmLogout && <LogoutConfirmation onClose={closeConfirmation} onLogout={async () => {
      await api("/auth/logout", { method: "POST" });
      onLogout();
    }} />}
  </div>;
}
