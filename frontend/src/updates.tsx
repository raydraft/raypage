import { t } from "./i18n";
import { Modal, Spinner } from "./ui";

export type UpdateStatus = {
  installed: string;
  status: "disabled" | "available" | "current" | "unpublished" | "unavailable";
  latest: { version: string; url: string; instructions_url: string } | null;
  checked_at: string | null;
};

export function Updates({ status, error, onClose }: {
  status: UpdateStatus | null; error: boolean; onClose: () => void;
}) {
  const available = status?.status === "available" && status.latest;
  return <Modal title={t("Updates")} onClose={onClose}>
    {!status && !error && <Spinner />}
    {status && <p>{t("Installierte Version")}: <strong>{status.installed}</strong></p>}
    {(error || status?.status === "unavailable") && <p role="alert">{t("Der Update-Status konnte nicht geprüft werden. Deine Installation läuft unverändert weiter.")}</p>}
    {status?.status === "disabled" && <p>{t("Die Suche nach Updates ist auf diesem Server deaktiviert.")}</p>}
    {status?.status === "unpublished" && <p>{t("Es ist noch keine fertige Release-Version zum Herunterladen verfügbar.")}</p>}
    {status?.status === "current" && <p>{t("Du verwendest die aktuelle oder eine neuere Version.")}</p>}
    {available && <>
      <p role="status">{t("Version {0} ist verfügbar.", { 0: available.version })}</p>
      <p><a href={available.url} target="_blank" rel="noopener noreferrer">{t("Änderungen ansehen")}</a>
        {" · "}<a href={available.instructions_url} target="_blank" rel="noopener noreferrer">{t("Update-Anleitung")}</a></p>
      <p>{t("Führe diesen Befehl im Installationsverzeichnis auf dem Server aus:")}</p>
      <pre className="update-command"><code>python3 scripts/update.py --version {available.version}</code></pre>
    </>}
    <p>{t("Der Update-Befehl erstellt vor jeder Aktualisierung automatisch ein geprüftes Backup. Ohne erfolgreiches Backup wird das Update nicht installiert.")}</p>
    <p>{t("Die Sicherung liegt standardmäßig unter .work/update-backups. Der Befehl nennt den genauen Pfad und legt einen Wiederherstellungsvermerk dazu ab. Update-Backups werden nicht automatisch gelöscht.")}</p>
    <p>{t("Während Backup und Update ist die App kurz nicht erreichbar. Bei einer fehlgeschlagenen Datenbankmigration kann die Rückkehr zur vorherigen Version eine Wiederherstellung benötigen.")}</p>
    {status?.checked_at && <small>{t("Zuletzt geprüft")}: {new Date(status.checked_at).toLocaleString()}</small>}
  </Modal>;
}
