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
      </header>
      <main className="auth-main">
        <section className="auth-story">
          <p className="auth-intro">
            Scanne deine Unterlagen ein und frag danach, wenn du sie brauchst.
          </p>
          <p>Antworten führen dich direkt zur passenden Stelle im Original.</p>
        </section>
        <section className="auth-card">
          <div className="lock-icon">
            <LockKeyhole size={24} />
          </div>
          <h2>{setup ? "Dein Archiv beginnt hier." : "Willkommen zurück."}</h2>
          <p>
            {setup
              ? "Lege dein lokales Benutzerkonto an."
              : "Melde dich an, um deine Unterlagen zu öffnen."}
          </p>
          <form onSubmit={submit}>
            <label>
              E-Mail-Adresse
              <input
                type="email"
                autoComplete="username"
                required
                placeholder="du@beispiel.de"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <label>
              Passwort
              <input
                type="password"
                autoComplete={setup ? "new-password" : "current-password"}
                minLength={setup ? 10 : 1}
                required
                placeholder={setup ? "Mindestens 10 Zeichen" : "Dein Passwort"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            {error && (
              <div className="error-box" role="alert">
                {error}
              </div>
            )}
            <button className="primary full" disabled={busy}>
              {busy ? <Spinner /> : null}
              {setup ? "Konto erstellen" : "Anmelden"}
            </button>
          </form>
          <div className="auth-note">
            <ShieldCheck size={18} />
            <span>
              Dokumente bleiben auf diesem Server. Für KI-Funktionen werden
              Texte an die eingerichteten Modelldienste übertragen. Diese können auch lokal laufen.
            </span>
          </div>
        </section>
      </main>
      <footer>
        Ein ruhiger Ort für alles, was du wiederfinden möchtest.
        <ReleaseLinks />
      </footer>
    </div>
  );
}

