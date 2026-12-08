import { ForgotPassword } from "./account-security";
import { LanguageSelect } from "./account-menu";
import { systemText, t } from "./i18n";
import React, { useState } from "react";

import { LockKeyhole, ShieldCheck } from "lucide-react";

import { api, errorText, User } from "./api";

import { Brand, Spinner, ReleaseLinks } from "./ui";

export function Auth({
  setup,
  onSuccess,
}: {
  setup: boolean;
  onSuccess: (u: User) => void;
}) {
  const [forgot, setForgot] = useState(false);
  const [email, setEmail] = useState(""),
    [password, setPassword] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onSuccess(
        await api<User>("/auth/" + (setup ? "setup" : "login"), {
          method: "POST",
          body: JSON.stringify({ email, password }),
        }),
      );
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="auth-page">
      <header>
        <Brand />
        <LanguageSelect />
      </header>
      <main className="auth-main">
        <section className="auth-story">
          <p className="auth-intro"> {t("Scanne deine Unterlagen ein und frag danach, wenn du sie brauchst.")} </p>
          <p>{t("Antworten führen dich direkt zur passenden Stelle im Original.")}</p>
        </section>
        <section className="auth-card">
          <div className="lock-icon">
            <LockKeyhole size={24} />
          </div>
          <h2>{setup ? t("Dein Archiv beginnt hier.") : t("Willkommen zurück.")}</h2>
          <p>
            {setup
              ? t("Lege dein lokales Benutzerkonto an.")
              : t("Melde dich an, um deine Unterlagen zu öffnen.")}
          </p>
          <form onSubmit={submit}>
            <label> {t("E-Mail-Adresse")} <input
                type="email"
                autoComplete="username"
                required
                placeholder={t("du@beispiel.de")}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <label> {t("Passwort")} <input
                type="password"
                autoComplete={setup ? "new-password" : "current-password"}
                minLength={setup ? 10 : 1}
                required
                placeholder={setup ? t("Mindestens 10 Zeichen") : t("Dein Passwort")}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            {error && (
              <div className="error-box" role="alert">
                {systemText(error)}
              </div>
            )}
            <button className="primary full" disabled={busy}>
              {busy ? <Spinner /> : null}
              {setup ? t("Konto erstellen") : t("Anmelden")}
            </button>
          </form>
          {!setup && <button className="secondary full" disabled={busy} onClick={() => setForgot(true)}>{t("Passwort vergessen?")}</button>}
          {forgot && <ForgotPassword onClose={() => setForgot(false)} />}
          <div className="auth-note">
            <ShieldCheck size={18} />
            <span> {t("Dokumente bleiben auf diesem Server. Für KI-Funktionen werden Texte an die eingerichteten Modelldienste übertragen. Diese können auch lokal laufen.")} </span>
          </div>
        </section>
      </main>
      <footer> {t("Ein ruhiger Ort für alles, was du wiederfinden möchtest.")} <ReleaseLinks />
      </footer>
    </div>
  );
}

