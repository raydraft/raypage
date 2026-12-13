import { FormEvent, useEffect, useRef, useState } from "react";
import { api, errorText } from "./api";
import { systemText, t } from "./i18n";
import { Brand, Modal, ReleaseLinks, Spinner } from "./ui";

function NewPassword({ password, confirmation, setPassword, setConfirmation }: {
  password: string; confirmation: string; setPassword: (value: string) => void; setConfirmation: (value: string) => void;
}) {
  return <>
    <label>{t("Neues Passwort")}<input type="password" autoComplete="new-password" minLength={10} maxLength={256}
      required value={password} onChange={event => setPassword(event.target.value)} /></label>
    <label>{t("Neues Passwort wiederholen")}<input type="password" autoComplete="new-password" minLength={10} maxLength={256}
      required value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label>
  </>;
}

export function AccountSecurity({ mode, onClose }: { mode: "password" | "sessions"; onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const changing = mode === "password";
  const title = changing ? t("Passwort ändern") : t("Andere Sitzungen abmelden");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current) return;
    setError(""); setDone(false);
    if (changing && password !== confirmation) { setError("Die Passwörter stimmen nicht überein."); return; }
    inFlight.current = true; setBusy(true);
    try {
      await api(changing ? "/auth/password" : "/auth/sessions/revoke-others", {
        method: "POST", body: JSON.stringify({ current_password: current, ...(changing ? { new_password: password } : {}) }),
      });
      setCurrent(""); setPassword(""); setConfirmation(""); setDone(true);
    } catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Modal title={title} onClose={() => { if (!inFlight.current) onClose(); }}>
    <p>{changing ? t("Alle bisherigen Sitzungen und Reset-Links werden ungültig. Du bleibst hier angemeldet.")
      : t("Alle anderen Sitzungen deines Kontos werden abgemeldet. Diese Sitzung bleibt geöffnet.")}</p>
    {done ? <><p role="status">{changing ? t("Dein Passwort wurde geändert.") : t("Andere Sitzungen wurden abgemeldet.")}</p>
      <button className="primary" onClick={onClose}>{t("Schließen")}</button></> :
      <form className="account-security-form" onSubmit={submit}>
        <label>{t("Aktuelles Passwort")}<input type="password" autoComplete="current-password" required maxLength={256}
          value={current} onChange={event => setCurrent(event.target.value)} autoFocus /></label>
        {changing && <NewPassword password={password} confirmation={confirmation} setPassword={setPassword} setConfirmation={setConfirmation} />}
        {error && <div className="error-box" role="alert">{systemText(error)}</div>}
        <div className="confirmation-actions">
          <button type="button" className="secondary" disabled={busy} onClick={onClose}>{t("Abbrechen")}</button>
          <button className="primary" disabled={busy}>{busy && <Spinner />}{title}</button>
        </div>
      </form>}
  </Modal>;
}

export function ForgotPassword({ onClose }: { onClose: () => void }) {
  const [available, setAvailable] = useState<boolean | null>(null);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  useEffect(() => {
    let active = true;
    api<{ email_available: boolean }>("/auth/recovery-options").then(result => { if (active) setAvailable(result.email_available); })
      .catch(e => { if (active) setError(errorText(e)); });
    return () => { active = false; };
  }, []);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError("");
    try {
      await api("/auth/password-reset/request", { method: "POST", body: JSON.stringify({ email }) });
      setDone(true);
    } catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <Modal title={t("Passwort vergessen?")} onClose={() => { if (!inFlight.current) onClose(); }}>
    {error && <div className="error-box" role="alert">{systemText(error)}</div>}
    {available === null && !error && <Spinner />}
    {available === false && <p>{t("Die Wiederherstellung per E-Mail ist nicht eingerichtet. Wende dich an den Betreiber dieser Raypage-Instanz.")}</p>}
    {done ? <p role="status">{t("Falls ein Konto mit dieser Adresse existiert und eine E-Mail gesendet werden kann, erhältst du einen Link. Er gilt 30 Minuten. Prüfe auch deinen Spam-Ordner.")}</p>
      : available && <form className="account-security-form" onSubmit={submit}>
        <label>{t("E-Mail-Adresse")}<input type="email" autoComplete="username" maxLength={254} required autoFocus
          value={email} onChange={event => setEmail(event.target.value)} /></label>
        <button className="primary" disabled={busy}>{busy && <Spinner />}{t("Reset-Link anfordern")}</button>
      </form>}
  </Modal>;
}

export function ResetPassword({ token, onDone }: { token: string; onDone: () => void }) {
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (inFlight.current) return;
    setError("");
    if (password !== confirmation) { setError("Die Passwörter stimmen nicht überein."); return; }
    inFlight.current = true; setBusy(true);
    try {
      await api("/auth/password-reset/complete", { method: "POST", body: JSON.stringify({ token, new_password: password }) });
      setPassword(""); setConfirmation(""); setDone(true);
    } catch (e) { setError(errorText(e)); }
    finally { inFlight.current = false; setBusy(false); }
  };
  return <div className="auth-page"><header><Brand /></header><main className="auth-main">
    <section className="auth-card"><h2>{t("Passwort zurücksetzen")}</h2>
      {done ? <p role="status">{t("Dein Passwort wurde zurückgesetzt. Melde dich mit dem neuen Passwort an.")}</p> : <>
        <p>{t("Alle bisherigen Sitzungen und Reset-Links werden ungültig.")}</p>
        <form className="account-security-form" onSubmit={submit}>
          <NewPassword password={password} confirmation={confirmation} setPassword={setPassword} setConfirmation={setConfirmation} />
          {error && <div className="error-box" role="alert">{systemText(error)}</div>}
          <button className="primary" disabled={busy}>{busy && <Spinner />}{t("Passwort zurücksetzen")}</button>
        </form></>}
      <button className="secondary full" disabled={busy} onClick={onDone}>{t("Zur Anmeldung")}</button>
    </section></main><footer><ReleaseLinks showVersion={false} /></footer></div>;
}
