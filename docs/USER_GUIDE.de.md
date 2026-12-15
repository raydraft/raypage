# Raypage

**Out of mind, within reach.**

Raypage 0.1.1 ist ein lokales Dokumentenarchiv mit Login, gemeinsamen Workspaces, Upload, Chat und überprüfbaren Quellen. Links Fragen stellen, rechts die zitierte Dokumentseite öffnen. Frühere Dokumentversionen und gespeicherte Gespräche bleiben erhalten.

## Starten

### Mit Docker (empfohlen)

Voraussetzung: Docker mit Compose, zum Beispiel Docker Desktop. Für Hetzner muss die `.token` im Projektordner liegen. Kopiere `.env.example` nach `.env`, erzeuge mit `python3 -c 'import secrets; print(secrets.token_hex(32))'` ein Passwort und trage es nach `POSTGRES_PASSWORD=` ein. PostgreSQL startet als zweiter Container.

**Bestehendes Archiv aus 0.1.0:** Vor dem Start ist der ausdrückliche [Import nach PostgreSQL](DATABASE.md#migrate-an-existing-sqlite-archive) nötig. Die neue Anwendung stellt deine Datenbank nicht automatisch um.

```bash
docker compose up --build -d --remove-orphans
```

Öffne **http://localhost:8000**, lege beim ersten Besuch dein Konto an und lade deine Dokumente hoch. Frontend und Backend laufen gemeinsam in einem Container; Python und Node.js brauchst du auf dem Rechner dafür nicht.

```bash
docker compose logs -f       # Logs anzeigen
docker compose down          # Stoppen; Dokumente und Konto bleiben erhalten
docker compose up -d          # Wieder starten
```

Dateien liegen im persistenten Compose-Volume `archive` unter `/app/data`; Datenbankinhalte liegen im separaten Volume `postgres`. **Docker startet mit einem eigenen Archiv**: ein vorhandener lokaler `data/`-Ordner wird nicht automatisch übernommen. `docker compose down -v` würde beide Volumes löschen; zum normalen Stoppen genügt `down` ohne `-v`.

**Update von Fundstelle auf Raypage:** Zuerst den oben verlinkten Datenbankimport durchführen. Im bisherigen Projektverzeichnis starten und denselben Compose-Projektnamen verwenden. Der Dienst heißt jetzt `raypage`; `--remove-orphans` entfernt den alten Dienstcontainer, das bestehende Volume bleibt erhalten. Projektverzeichnis und Compose-Projekt nicht nebenbei umbenennen, da Compose sonst ein neues Archiv-Volume verwendet. Dokumente, Workspaces, Chats und Anmeldungen werden weiterverwendet. Der interne Session-Cookie behält dafür seinen bisherigen Namen. Diagnosebefehle verwenden jetzt `docker compose exec -T raypage …`.

Der Token wird erst zur Laufzeit als schreibgeschützte Datei eingebunden. `.token`, `.env`, lokale Unterlagen und Testdaten sind vom Build ausgeschlossen. Nach Austausch der Token-Datei den Container mit `docker compose up -d --force-recreate` neu erstellen. Die Datei muss für den Containerbenutzer lesbar sein.

Standardmäßig ist der Dienst nur auf diesem Rechner erreichbar. Für einen anderen lokalen Port beispielsweise `PORT=8080 docker compose up -d` verwenden. Modellnamen, API-Basis-URL und optionale HTTPS-Einstellungen lassen sich über `.env` konfigurieren; siehe `.env.example`. `COOKIE_SECURE` bleibt für den lokalen HTTP-Betrieb `false`.

Der Build verwendet getrennte Node-/Python-Buildstufen und die bestehenden Lockdateien. Im laufenden Container werden keine Pakete nachinstalliert; OCR läuft ebenfalls dort. Das Muster für die Python-Buildstufe folgt der [uv-Dokumentation für Docker](https://docs.astral.sh/uv/guides/integration/docker/).

### Ohne Docker

Voraussetzungen: [uv](https://docs.astral.sh/uv/), Node.js mit npm und ein erreichbarer PostgreSQL-Server. Trage dessen Verbindungsadresse als `DATABASE_URL` in die private `.env` ein; siehe [Datenbankeinrichtung](DATABASE.md#use-an-existing-postgresql-server). `start.sh` lädt bei Bedarf Python 3.14.10, Node.js 26.14.0, npm 12.2.3 und uv 0.13.13 für das Projekt. Die systemweiten Installationen bleiben erhalten.

```bash
./start.sh
```

Öffne **http://127.0.0.1:8000** und lege beim ersten Besuch dein Konto an. Es gibt keine voreingestellten Zugangsdaten. Weitere Konten entstehen über Workspace-Einladungen; eine freie Registrierung ist danach gesperrt. Der Prozess läuft bis `Strg+C`.

Der vorhandene Hetzner-Token wird serverseitig aus `.token` gelesen. Unterstützt werden ein reiner Token oder die Basis-URL und der Token auf getrennten Zeilen. Alternativ `HETZNER_INFERENCE_TOKEN` setzen. Eine optionale `.env` wird vom Startskript eingelesen; siehe `.env.example`. Zugangsdaten werden weder an den Browser ausgeliefert noch eingecheckt.

## Ausprobieren

### Sprache und Benutzerkonto

Über das Benutzericon oben rechts öffnest du das Benutzermenü. Dort findest du die Sprachwahl **Deutsch / English** und **Abmelden**. Die Sprache kannst du auch schon auf der Anmeldeseite auswählen. Sie wird in diesem Browser gespeichert, sofern dessen Einstellungen das erlauben. Die Auswahl gilt für die Oberfläche; Dokumentinhalte, Zitate und Chatantworten werden nicht übersetzt. Ein Sprachwechsel lässt offene Dialoge und Eingaben erhalten.

**Abmelden** öffnet zuerst eine Bestätigung. **Abbrechen** lässt dich angemeldet. Beim bestätigten Abmelden gehen ungespeicherte Eingaben und temporäre Chats verloren; laufende Dateiübertragungen werden abgebrochen. Bereits übertragene Dateien werden im Hintergrund weiterverarbeitet. Falls die Abmeldung fehlschlägt, bleibt der Dialog mit einer Fehlermeldung geöffnet und du kannst es erneut versuchen.

### Erste Dokumente

1. Lade deine PDFs, JPGs oder PNGs über **Hochladen** hoch und schließe die Dokumenterfassung ab.
2. Stelle im Chat eine Frage zu deinen Unterlagen.
3. Klicke einen Quellenbeleg an. Rechts erscheint die Originalseite mit markierten Textstellen. Bei OCR wird gegebenenfalls ein größerer verwendeter Textblock markiert.
   Jeder Absatz der Antwort ist farbig markiert: **Grün** bedeutet, dass die Prüfung die Aussage in der Quelle bestätigt hat. **Gelb** bedeutet unbestätigt, mit dem Grund unter dem Absatz. **Rot** bedeutet, dass die Quelle etwas anderes sagt oder eine Berechnung einen anderen Wert ergibt. Raypage lässt keine Aussage weg. Lies gelbe und rote Absätze in der Quelle nach.
4. Für eine neue Fassung wähle beim Upload das vorhandene Dokument oder im Dokumentverlauf **Neue Version**. Ein gleicher Dateiname allein verbindet keine Dokumente.
5. Aktiviere **Frühere Versionen einbeziehen**, wenn du auch ältere Fassungen durchsuchen möchtest.

Die Oberfläche enthält keine Beispielfragen oder Demo-Importe. Für Entwicklung und Tests lassen sich weiterhin fiktive PDFs mit `scripts/generate_demo.py` erzeugen.

Der Chat durchsucht standardmäßig die zuletzt hochgeladene Version je Dokument. **Upload-Reihenfolge ist keine rechtliche Freigabe.** Zitate in alten Gesprächen bleiben an ihre damalige Fassung gebunden. Der Gesprächskontext funktioniert unabhängig davon, ob frühere Dokumentversionen einbezogen werden.

Unter **Gespräche** öffnet das Papierkorb-Symbol am jeweiligen Chat eine Bestätigung. **Chat endgültig löschen** entfernt die Unterhaltung einschließlich aller Nachrichten und gespeicherten Quellenbelege. Abbrechen verändert nichts. Wird der aktuell geöffnete Chat gelöscht, leert sich auch die Chatansicht. Dokumente im Archiv und andere Chats bleiben erhalten. Nur eigene Chats im gewählten Workspace lassen sich löschen; eine noch laufende Antwort kann einen inzwischen gelöschten Chat nicht wieder anlegen. Bereits erstellte Datenbanksicherungen werden dabei nicht verändert.

## Workspaces und Mitglieder

Oben neben dem Logo kannst du den **Workspace wechseln**. Über das Symbol **Workspaces verwalten** daneben siehst du die Mitglieder des aktuellen Workspaces. Betreiber können dort außerdem neue Workspaces anlegen.

- Ein Workspace hat ein gemeinsames Dokumentenarchiv: Mitglieder können Dokumente hochladen, neue Versionen anlegen, Quellen öffnen und Fragen stellen. Die Suche berücksichtigt nur Dokumente des gewählten Workspaces.
- Gespräche bleiben pro Benutzer und Workspace privat. Beim Wechsel werden die offene Unterhaltung und Dokumentansicht zurückgesetzt. Der zuletzt gewählte Workspace wird pro Benutzer in diesem Browser gemerkt; andere Tabs behalten ihren eigenen Kontext.
- Der Eigentümer erstellt Einladungslinks für eine bestimmte E-Mail-Adresse, widerruft offene Einladungen und entfernt Mitglieder. Den Eigentümer selbst kann man nicht entfernen.
- Einladungslinks sind einmalig verwendbar und sieben Tage gültig. Du gibst sie selbst weiter oder wählst bei eingerichtetem SMTP ausdrücklich den E-Mail-Versand. Neue Benutzer legen darüber ihr Passwort fest, bestehende Benutzer melden sich mit ihrem eigenen Konto an. Die E-Mail-Adresse dient als lokale Konto-ID; der Link ist der Zugangsnachweis, eine separate E-Mail-Verifizierung findet nicht statt.
- Bei parallelem LAN- und HTTPS-Zugang kannst du die Adresse für den Einladungslink auswählen. Die öffentliche Adresse ist vorausgewählt. Die Wahl gilt für Kopieren und E-Mail-Versand und beschränkt spätere Anmeldungen nicht. Passwortlinks verwenden weiterhin die öffentliche Adresse.
- Mit **Zwei-Faktor-Authentifizierung erforderlich** verpflichtest du das Mitglied für die Dauer seiner Mitgliedschaft zur Nutzung einer Authenticator-App. Neue Konten richten sie nach der Passwortvergabe ein. Bestehende Konten aktivieren sie vor dem Beitritt. Sichere die einmal angezeigten Wiederherstellungscodes.
- Nach dem Entfernen verliert ein Mitglied den Zugriff. Seine hochgeladenen Dokumente bleiben im gemeinsamen Archiv. Seine privaten Workspace-Chats bleiben gespeichert und sind bei einem späteren erneuten Beitritt wieder zugänglich.

Beim ausdrücklichen Import sehr alter SQLite-Archive werden Konten, Dokumente, Versionen und Chats ohne Workspace in einer temporären Kopie einem **Persönlichen Workspace** zugeordnet. Bereits vorhandene Zuordnungen bleiben erhalten. Der Import verändert weder die ursprüngliche SQLite-Datei noch die PDF-Dateien und wird nicht automatisch beim Start ausgeführt.

Der Docker-Dienst bleibt auf `localhost` beschränkt. Einladungen lassen sich auf demselben Rechner mit einem zweiten Browserprofil testen. Für Kollegen auf anderen Rechnern muss dieselbe Instanz über eine gemeinsame Adresse erreichbar gemacht werden; Netzwerkfreigabe und HTTPS sind durch die Workspace-Funktion nicht eingerichtet.

Für den parallelen Betrieb über eine öffentliche HTTPS-Adresse und eine lokale IP gibt es einen [optionalen LAN-Zugang](OPERATIONS.md#optional-direct-lan-access-alongside-https). Melde dich an beiden Adressen separat an. Auch bei einem Tunnelausfall kannst du die lokale Adresse direkt öffnen. Einladungslinks verwenden weiterhin die öffentliche Adresse. Verwende den unverschlüsselten HTTP-Zugang nur in einem vertrauenswürdigen Heimnetz.

Optional kannst du mit `./raypage tunnel setup cloudflare` einen eigenen Cloudflare-Tunnel einrichten. Cloudflare entschlüsselt dabei den HTTPS-Verkehr. Die [Betriebsanleitung](OPERATIONS.md#optional-cloudflare-tunnel) beschreibt die Einrichtung und das Entfernen. Der lokale Betrieb und andere Reverse Proxys funktionieren weiterhin ohne Cloudflare.

## Dokumente löschen und wiederherstellen

Unter **Dokumente → Archiv** verschiebt das Papierkorb-Symbol ein Dokument nach Bestätigung in den **Papierkorb**. Das betrifft immer alle Versionen und alle Mitglieder dieses Workspaces. Im Papierkorb kannst du nach Titeln suchen und Dokumente mit sämtlichen Versionen wiederherstellen. Es gibt keine automatische Leerung.

Dokumente im Papierkorb werden nicht mehr für neue Antworten verwendet; Dateien und Seiten lassen sich bis zur Wiederherstellung nicht öffnen. Alte Chatantworten bleiben lesbar und zeigen den Quellenstatus an. Wenn der verwendete Gesprächsverlauf gelöschte Quellen enthält, wird er nicht als Kontext für eine neue Antwort verwendet. Ändert sich der Löschstatus während einer laufenden Chatantwort, wird diese verworfen und die Frage muss erneut gestellt werden.

**Endgültig löschen** ist nur für den Workspace-Eigentümer und nur im Papierkorb möglich. Dazu muss der Dokumenttitel exakt eingegeben werden. Entfernt werden alle zugehörigen Dateien, Versionen, Suchtexte und Suchvektoren sowie die Zitattexte und Markierungen in gespeicherten Quellenbelegen. Die bisherigen Chatantworten selbst sowie Quellenangaben mit Titel und Seite bleiben erhalten. Vorhandene Sicherungen werden nicht verändert.

Falls sich einzelne Dateien nicht entfernen lassen, bleibt das Dokument als **Löschung unvollständig** im Papierkorb sichtbar. Über **Löschen fortsetzen** kann der Vorgang wiederholt werden. Eine Wiederherstellung ist nach Beginn des endgültigen Löschens nicht mehr möglich.

## Dokumente in einen anderen Workspace verschieben

Als Eigentümer eines Workspace kannst du Dokumente in einen anderen Workspace verschieben, in dem du Eigentümer oder Bearbeiter bist, zum Beispiel Lohnunterlagen aus dem gemeinsamen Archiv in einen eigenen Workspace. Unter **Dokumente → Archiv** startet **Verschieben** die Auswahl mehrerer Dokumente; das Ordner-Symbol an einem Dokument wählt genau dieses vor. Mit der Suche und **Alle Treffer auswählen** lassen sich viele Dokumente auf einmal markieren. Der Ziel-Workspace ist nie vorausgewählt; erst mit Ziel und mindestens einem Dokument wird **Verschieben** aktiv.

Ein Dokument wandert immer mit allen Versionen, seinen Angaben und seiner Texterkennung. Im bisherigen Workspace verschwindet es aus dem Archiv und aus der KI-Suche, auch für laufende Antworten. Ältere Chatantworten dort bleiben lesbar; Zitat und Markierung der verschobenen Quelle werden entfernt, und die Quelle lässt sich nicht mehr öffnen. Im Ziel-Workspace steht das Dokument sofort allen Mitgliedern zur Verfügung.

Nicht verschoben und in der Zusammenfassung genannt werden Dokumente, deren Datei im Ziel-Workspace schon Byte für Byte vorhanden ist, Dokumente im Papierkorb sowie Dokumente, die gerade verarbeitet oder erfasst werden. Stammt ein Dokument aus einem Eingangsordner, bleibt die Quelldatei unverändert und wird nicht erneut in den bisherigen Workspace übernommen. Zurückverschieben kann nur, wer Eigentümer des Ziel-Workspace ist. Beide Workspace-Audit-Logs verzeichnen den Vorgang mit Konto und Zeit, ohne den jeweils anderen Workspace zu nennen.

## Stapelscans aufteilen und Leerseiten prüfen

In der App unter **Hochladen → Trennblatt öffnen & drucken** öffnet sich die A4-Vorlage in einem neuen Tab. Dort über die PDF-Druckfunktion einseitig ausdrucken.

Vor jedes Dokument kommt eine Kopie desselben [QR-Trennblatts](../assets/raypage-trennblatt.pdf), dahinter alle zugehörigen Vorder- und Rückseiten. Den gesamten Stapel beidseitig als PDF scannen. Vorlage neu erzeugen: `uv run python scripts/generate_separator.py`.

**Bereits gedruckte Fundstelle-Zwischenleger bleiben gültig.** Neue Raypage-Blätter enthalten denselben QR-Code und können mit alten Blättern gemischt werden. Die Erkennung hängt nicht vom Logo oder Namen ab. Der feste Scanstandard wird zentral in `backend/scan_protocol.py` definiert; sein historischer Code `FUNDSTELLE:SEPARATOR:V1` darf bei Umbenennungen nicht geändert werden. Eine unveränderte alte Druckvorlage liegt ausschließlich als Kompatibilitäts-Testdatei unter `tests/fixtures/`. Auch künftige Änderungen des Namens oder Designs erfordern dadurch keinen Neudruck.

Beim Hochladen zeigt **Eingang und Aufträge** die tatsächlich übertragenen Bytes und Prozent. Danach zeigt jeder Auftrag Warteschlange, Texterkennung mit Seitenfortschritt, Speichern oder Aufbau des Suchindex. **Minimieren** gibt die App wieder frei; oben rechts öffnet **Eingang** die Liste erneut. Solange der Uploaddialog geöffnet ist, beginnt nach der Verarbeitung automatisch die Erfassung: Erkannte Trennblätter öffnen die vorgeschlagene Aufteilung; ohne Trennblätter erscheint direkt die KI-Klassifizierung. Mehrere einzeln hochgeladene Dateien werden nacheinander erfasst. Nach Minimieren oder Neuladen öffnest du fertige Uploads über **Eingang → Prüfen & erfassen**. Der Auftrag bleibt bis zum Abschluss der Erfassung verfügbar. Wird vor Beginn der Erfassung eine neue Dokumentversion hochgeladen, endet der Prüfauftrag der alten Fassung. Neue Versionen haben stattdessen **Dokument öffnen**. Die Einzelansicht bereits abgelegter Dokumente enthält keine nachträgliche Aufteilung mehr.

Während der Dateiübertragung müssen Tab und Workspace geöffnet bleiben. Sobald die Datei vom Server angenommen wurde, läuft die Verarbeitung unabhängig vom Browser weiter. Die Auftragsliste ist pro Benutzer und Workspace getrennt und übersteht Neuladen und erneutes Anmelden. Der Server verarbeitet Dateien nacheinander; ein Fehler stoppt die übrigen Aufträge nicht. Erfasste und fehlgeschlagene Einträge lassen sich ausblenden, ohne Dokumente zu löschen. Maximal 30 wartende/laufende Aufträge pro Benutzer.

Auftragsstatus und noch nicht verarbeitete Dateien liegen im persistenten Docker-Volume. Nach einem Containerneustart werden offene Aufträge fortgesetzt; eine unterbrochene OCR startet für die Datei erneut. Bereits gespeicherte Dokumente werden dabei nicht doppelt angelegt. Temporäre Upload-Dateien werden nach Erfolg oder Fehler entfernt. OCR-Seitenfortschritt ist keine Zeitprognose; der Suchindex hat eine eigene Statusanzeige ohne geschätzte Prozentzahl.

### Schritt 1: Dokumente trennen und Seiten prüfen

QR-Trennblätter schlagen Dokumentgrenzen vor und werden zum Ausschließen vorgewählt. Andere QR-Codes lösen keine Trennung aus. Ohne erkannte Marker wird dieser Schritt übersprungen und das Dokument direkt klassifiziert. Falls der Scan trotzdem mehrere Dokumente enthält, öffnet **Scan manuell aufteilen / Seiten prüfen** vor dem Speichern die manuelle Korrektur. Dort lassen sich Grenzen über **Neues Dokument ab Seite …** setzen. Vollständig als leer erkannte Dateien öffnen immer die Seitenprüfung.

**Leerseiten ausschließen** ist standardmäßig aktiviert. Die Erkennung prüft das gerenderte Seitenbild und vorhandenen Text; fehlender OCR-Text allein genügt nicht. Auch beim direkten Erfassen eines einzelnen Dokuments werden vorhandene Leerseiten-Kandidaten mit Seitenzahlen und abschaltbarer Vorauswahl angezeigt. Kandidaten lassen sich gemeinsam oder in der Seitenprüfung einzeln wieder einschließen. Prüfe schwache Schrift und Scanränder in der Vorschau. Die Originalseiten bleiben erhalten. Für erste Tests die automatische Leerseitenentfernung am Scanner ausschalten.

Dieser Schritt ruft keine externe KI zur Benennung auf. Mit **Weiter zur Erfassung** bestätigst du die Seitenaufteilung; sie wird dauerhaft gespeichert und ist für diesen Erfassungsvorgang festgelegt. Vorheriges Schließen verändert das Dokument nicht. Danach kannst du schließen und den gespeicherten Vorgang später fortsetzen.

### Schritt 2: Jedes Dokument einzeln erfassen

Die Ansicht zeigt ausschließlich die Seiten des aktuellen Dokuments sowie drei getrennte, dauerhaft gespeicherte Felder:

- **Datum / Zeitraum**: optionaler Text, beispielsweise `04.03.2026` oder `Januar bis März 2026`.
- **Bezeichnung**: erforderlich, beispielsweise `Stromabrechnung`.
- **Absender**: optional, beispielsweise `Stadtwerke Beispiel`.

**Speichern & weiter** speichert genau dieses Dokument und öffnet das nächste. Beim letzten lautet der Button **Dokument speichern**. Der Archivtitel wird aus Absender, Bezeichnung und Datum/Zeitraum gebildet; die drei Originalwerte bleiben separat gespeichert und in der Dokumentansicht sichtbar. Bei einem einzelnen Dokument ohne Seitenänderungen werden dessen Angaben aktualisiert, ohne eine Kopie oder neue Version anzulegen.

Bereits gespeicherte Vorgänge bleiben auch nach Schließen, Neuladen oder einem Fehler erhalten. Öffne **Eingang → Prüfen & erfassen** oder bei einer bereits begonnenen Erfassung **Dokumente → Erfassung fortsetzen**; die Ansicht beginnt beim ersten noch nicht gespeicherten Vorgang. Wiederholte Speicheranfragen erzeugen keine Duplikate und überschreiben keine bereits bestätigten Angaben. Eine neue Dateiversion des Originalscans lässt sich erst nach Abschluss der Erfassung hochladen.

Während der Erfassung wird der Originalstapel nicht zusätzlich für neue Antworten verwendet; gespeicherte Teildokumente sind bereits durchsuchbar. Frühere Belege zum Original zeigen **Dokument in Erfassung**. Erst nach dem letzten gespeicherten Teildokument wandert der vollständige Originalscan mit allen Versionen in den Papierkorb. Er bleibt wiederherstellbar; eine ausdrückliche Wiederherstellung macht ihn zusätzlich zu den Teilen wieder durchsuchbar. Bei einem ungeteilten, unveränderten Dokument bleibt das Original im Archiv.

Beim Aufteilen werden die vorhandenen OCR-Texte, Seitenmarkierungen und Suchvektoren den neuen Seiten zugeordnet. Es ist kein zweiter OCR- oder Embedding-Durchlauf nötig. Auch ein bewusst behaltenes Teilstück ohne erkannten Text kann als PDF mit Metadaten gespeichert werden; dafür ist keine Inhaltssuche verfügbar. Ein Fehler bei einem Vorgang lässt bereits gespeicherte Dokumente unangetastet.

### KI-Vorschläge für die einzelnen Felder

**KI-Angaben vorschlagen** ist in Schritt 2 standardmäßig aktiviert und lässt sich ausschalten. Das konfigurierte Chatmodell schlägt nur für das gerade angezeigte Dokument die einzelnen Felder vor. Fehlende oder unbelegte Angaben bleiben leer; bei Datum/Zeitraum wird ein ausdrücklich genannter Abrechnungs-/Berichtszeitraum vor dem Dokumentdatum bevorzugt.

Dafür werden vorhandene Texte der ersten drei zugeordneten Originalseiten, insgesamt maximal 8.000 Zeichen, an den eingerichteten Chatdienst gesendet. Keine fremden Dokumente oder Chatverläufe werden einbezogen. Die Anfrage prüft Workspace-Mitgliedschaft, aktuelle Version und Papierkorbstatus vor und nach dem Modellaufruf. Wörtliche Belege werden geprüft, ersetzen aber keine inhaltliche Kontrolle: Das Modell kann beispielsweise Absender und Empfänger verwechseln.

Eigene Eingaben sind **pro Feld** vor verspäteten Antworten geschützt. Während du den Absender korrigierst, können die anderen noch unbearbeiteten Felder einen Vorschlag erhalten. Bei einem KI-Fehler kannst du manuell speichern oder **KI-Angaben erneut versuchen** nutzen. Das erneute Öffnen eines noch nicht gespeicherten Vorgangs kann eine neue KI-Anfrage auslösen; ungespeicherte Formulareingaben werden nicht dauerhaft gespeichert.

Upload und Erstindexierung des Originalscans erfolgen weiterhin vor der Erfassung. Es gelten 25 MB und 100 Seiten pro Datei. Es gibt noch keine automatische inhaltliche Dokumenttrennung ohne Marker, keine Änderung eines bereits bestätigten Seitenplans und keine Zuordnung der Teile als neue Versionen anderer Dokumente.

## Speicherung und Datenfluss

- PostgreSQL: Benutzer, Workspaces, Mitgliedschaften, gehashte Passwörter/Sessions/Einladungs- und Reset-Tokens, Dokumentmetadaten, Texte, Suchvektoren und Gespräche. Docker Compose speichert diese Daten im separaten Volume `postgres`.
- `data/database.json`: Zuordnung des Dateiarchivs zur PostgreSQL-Datenbank, ohne Zugangsdaten.
- `data/uploads/`: unveränderte PDF-Originale; bei Bildern zusätzlich das Original und eine PDF-Kopie für die Ansicht.
- OCR läuft lokal auf der CPU über RapidOCR mit dem gebündelten Latin-Erkennungsmodell `latin_PP-OCRv5_rec_mobile.onnx`. Es unterstützt deutsche Sonderzeichen und ersetzt das zuvor verwendete Standard-Erkennungsmodell. Modellherkunft, SHA-256 und Lizenz stehen in `assets/ocr/NOTICE.txt`; beim Start erfolgt kein Download. Es ist kein zusätzliches Tesseract erforderlich.
- Zur semantischen Indexierung werden die extrahierten Dokumenttexte an die konfigurierte Embedding-API gesendet. Beim Fragen werden Frage und gegebenenfalls Gesprächskontext eingebettet; für die Antwort werden passende Auszüge und die letzten Gesprächsnachrichten an das konfigurierte Chatmodell gesendet.
- Im Browser erfolgt keine direkte Anfrage an Modelldienste. Die Oberfläche lädt keine externen Schriftarten oder Analysedienste.
- Sicherung und Wiederherstellung: siehe [Betriebsanleitung](OPERATIONS.md). Der Datenspeicher und Sicherungen enthalten private Daten und sind nicht für Git vorgesehen.

Die Modelle und die API-Verwendung sind anhand der [Hetzner-Dokumentation](https://docs.hetzner.com/ai/inference-api/api-usage/embeddings/) konfiguriert. Für einen Serverbetrieb müssten Infrastruktur, HTTPS und Betriebskonzept ergänzt werden.

## Texterkennung erneuern

Bei schlecht erkanntem Text: **Dokumente → Archiv → Texterkennung erneuern** direkt am Dokument. Der Auftrag erscheint unter **Eingang** mit Seitenfortschritt und erkennt die neueste Version erneut aus dem unveränderten PDF. Das Auftragsfenster lässt sich minimieren. Datum, Bezeichnung, Absender, Dokument-ID und Version bleiben erhalten; die Erfassung muss nicht wiederholt werden. Textabschnitte, Markierungspositionen und Embeddings werden neu aufgebaut und gemeinsam ersetzt. Bis dahin bleibt der bisherige Suchstand verfügbar. Bei einer fehlgeschlagenen OCR oder einer nun völlig textlosen, zuvor lesbaren Seite bleibt der alte Stand erhalten. Ist nur der Modelldienst nicht erreichbar, wird der neue Text per Stichwort verfügbar; die Embeddings können später erneut aufgebaut werden.

Gespeicherte Chatantworten und ihre damaligen Zitattexte bleiben als Verlauf erhalten. Neue Fragen verwenden nach Abschluss die erneuerte Erkennung. Eine noch offene Dokumenterfassung muss vor der OCR-Erneuerung abgeschlossen werden. OCR bleibt fehleranfällig; die Referenz ist immer die Originalseite.

## Architektur

**Frontend:** React, TypeScript, Vite, Lucide. **Backend:** FastAPI, PostgreSQL, PyMuPDF und RapidOCR. Das Backend kann den gebauten Client selbst ausliefern, zusätzlich läuft PostgreSQL als eigener Dienst.

Dokumente werden seitenweise in Textabschnitte mit Positionen zerlegt. Die Suche kombiniert BM25-artige Stichwortsuche mit Embedding-Ähnlichkeit über Reciprocal Rank Fusion. Workspace und Versionsumfang werden vor dem Ranking gefiltert. Jeder Archiv-Endpunkt prüft die Mitgliedschaft; der Browser sendet den Workspace explizit mit (bei PDF-/Bild-URLs als Query-Parameter). Die Vektoren liegen in PostgreSQL und werden im Prozess verglichen; eine große Firmenablage braucht einen dafür ausgelegten Index.

Das Modell liefert strukturierte Absätze mit Quellen-IDs und wörtlichen Zitaten. Der Server prüft, ob die IDs zu den Suchtreffern gehören und die zitierten Passagen tatsächlich vorkommen, und ob Zahlen und Daten im zugeordneten Quelltext stehen oder aus einer nachgerechneten Decimal-Berechnung stammen. Absätze, die diese Regeln bestehen, legt Raypage in einer zweiten Anfrage dem Chatmodell zusammen mit genau ihren Auszügen vor. Es urteilt je Absatz: belegt, nicht belegt oder widersprochen. Jeder Absatz wird angezeigt und erhält daraus seinen Status: bestätigt, unbestätigt oder nicht korrekt. Die Quellenmetadaten werden aus der Datenbank erzeugt.

Die zweite Anfrage zählt zum Tokenverbrauch der Antwort. Fällt sie aus oder ist das Budget erschöpft, bleibt die Antwort sichtbar und unbestätigt. Auch ein bestätigter Absatz ist ein Modellurteil und kein Beweis. Die Referenz ist immer die Originalseite. Antworten aus früheren Versionen haben keinen Status.

## Entwicklung und Tests

```bash
uv sync --frozen
uv run pytest -q

cd frontend
npm ci
npm run build
```

Für die Entwicklung in zwei Terminals:

```bash
# Projektwurzel
RAYPAGE_DEV=true uv run uvicorn backend.main:create_app --factory --reload --host 127.0.0.1 --port 8000 --no-proxy-headers

# Zweites Terminal
cd frontend
npm run dev
```

Der Vite-Client läuft unter `http://127.0.0.1:5173` und leitet `/api` an das Backend weiter.

`cd frontend && npm run test:e2e` prüft Workspaces mit getrennten Browserkonten: Anlegen, Wechseln, Einladen, gemeinsame Dokumente und Versionen, private Chats, Zugriffsentzug und mobile Darstellung. Ein weiterer Test prüft Papierkorb, Abbrechen, Wiederherstellen, Eigentümerrechte, Titelbestätigung beim endgültigen Löschen und Quellenstatus. Die Chatnachrichten dieses UI-Tests sind simuliert; Uploads, Löschvorgänge und Berechtigungen nutzen das echte Backend. Die Tests nutzen isolierte Daten und verhindern externe Inferenzaufrufe durch eine lokale Testkonfiguration.

Der zusätzliche Retrieval-Browsertest nutzt ausschließlich fiktive Daten in einem separaten `.work/`-Verzeichnis, aber **echte kostenpflichtige Hetzner-Aufrufe**. Er muss ausdrücklich eingeschaltet werden:

```bash
uv run python scripts/generate_demo.py .work/fixtures
cd frontend
npm exec playwright -- install chromium
npm run test:e2e:live
```

Die Browsertests starten und beenden einen eigenen Server auf Port 8001. Ohne `:live` wird der Retrieval-Livetest übersprungen; mit `:live` werden die offline ausgelegten Workspace-, Scan- und Papierkorbtests übersprungen. Der Scantest lädt einen fiktiven Duplex-Stapel hoch und prüft automatischen Beginn der Vorschau, Abbrechen und Wiederaufnahme über den Eingang, korrigierte Grenzen, Leerseitenwahl, mobile Ansicht und Wiederherstellung des unveränderten Originals. Weitere Uploadtests prüfen direkte KI-Klassifizierung einzelner Dateien, nacheinander erfolgende Erfassung, Speichern nach Fehlern und manuelle Aufteilung bei fehlenden Markern. Test-PDF separat erzeugen: `uv run python scripts/generate_scan_fixture.py .work/scan-fixture.pdf`.

Die Backendtests mocken Hetzner und prüfen unter anderem Authentifizierung, Workspace-Isolation, Einladungen, Migration, fremde Dokumentzugriffe, Uploadgrenzen, ungültige Dateien, Versionen, gespeicherte Quellen und die Quellenvalidierung. Papierkorbtests prüfen zusätzlich Dateilöschung, Wiederaufnahme nach Teilfehlern, Pfadschutz, Ausschluss gelöschter Suchtreffer sowie Löschvorgänge während Upload, Indexierung und Chatantworten. Scantests prüfen Marker in gerenderten/gedrehten Scans, visuelle Leerseiten, vollständige Seitenzuordnung, Transaktionen, wiederholte Bestätigung und Zugriffsentzug während der Verarbeitung.

Tests der KI-Angaben prüfen Belege einschließlich Datumsgrenzen, fehlende Angaben, Providerfehler, begrenzte Textauszüge und erneute Zugriffsprüfungen. Zusätzliche Browsertests simulieren die KI-Antworten und prüfen getrennte Feldvorschläge, den Schutz eigener Eingaben bei verspäteten Antworten und Wiederholung nach Fehlern; der übrige Import nutzt das echte Backend. Die Erfassungstests prüfen außerdem das einzelne Speichern, Fortsetzen nach Schließen, unveränderte Einzeldokumente, textlose Teile, konkurrierende Speicheranfragen und den Ausschluss noch nicht abgeschlossener Originalstapel aus der Suche.

Auftragstests prüfen Antwort vor OCR-Ende, Seitenfortschritt, Benutzer-/Workspace-Isolation, Zugriffsentzug, fehlerhafte Dateien, Wiederaufnahme nach Neustart und wiederholte Übertragungen ohne Duplikate. Der Browsertest nutzt echte Uploads und gespeicherte Aufträge; für eine reproduzierbar lange OCR-Anzeige hält er nur die zurückgelieferte Fortschrittsanzeige fest. Er prüft Übertragungsfortschritt, Minimieren, Weiterarbeiten, Neuladen, mobile Ansicht und Öffnen des fertigen Dokuments.

## Grenzen dieses POC

- Lokale Benutzerkonten mit Workspace-Rollen Eigentümer/Mitglied. Kein SSO und keine allgemeine E-Mail-Verifizierung; optionaler SMTP-Versand für Einladungen und Passwortwiederherstellung. Kein Rollenwechsel oder Eigentümertransfer und keine Workspace-Löschung.
- Maximal 25 MB und 100 Seiten pro Datei. OCR und Indexierung laufen als Hintergrundaufträge im lokalen Server; große Scans können dauern. Ein Worker verarbeitet die Warteschlange nacheinander. Keine verteilte Auftragsverarbeitung und kein Abbrechen bereits laufender Verarbeitung. Der ältere API-Endpunkt `POST /api/documents` bleibt synchron; die Oberfläche verwendet `POST /api/upload-jobs`. OCR kann falsch lesen, besonders Tabellen, Handschrift und schlechte Fotos.
- Die Antwort sieht ausgewählte Suchtreffer, nicht garantiert alle passenden Dokumente. Vollständige Summen über große Bestände, rechtliche Gültigkeit und exakte Rechnungsprüfung sind damit noch nicht zugesichert.
- Die Textansicht ist eine gerenderte Originalseite mit Positionsmarkierungen, kein vollständiger PDF-Editor. Bilder erhalten eine PDF-Kopie, das Original bleibt zusätzlich gespeichert.
- Neue Dokumentversionen werden bewusst zugeordnet. Vollautomatische Klassifikation ohne Prüfung, Duplikaterkennung über verschiedene Dokumente, E-Mail-Import, manuelle OCR-Textkorrektur und Freigabeprozesse sind noch nicht enthalten.
- Bei Problemen mit der Embedding-API bleibt das Dokument gespeichert und per Stichwort suchbar. Im Dokumentverlauf kann **Suche erneut aufbauen** die Indexierung wiederholen. Modellwechsel erfordern eine erneute Indexierung.
- Kein Betrieb als öffentlich erreichbarer Dienst ohne weitere Arbeit: HTTPS, dauerhafte Zugriffskontrolle, Rate-Limits, Datensicherung und Betriebskonzept gehören in einen separaten nächsten Schritt.

## Andere Modelle und Einladungsmails

[Anbieter einrichten](PROVIDERS.md) beschreibt Hetzner, Ollama, LM Studio, getrennte Chat-/Embedding-Dienste und den Verbindungstest. [Mailversand](MAIL.md) beschreibt die optionalen SMTP-Einstellungen. Die Konfiguration erfolgt serverseitig für die gesamte Instanz.

## Eingangsordner

Unter **Workspaces verwalten → Eingangsordner** kann der Eigentümer einen für sein Konto freigegebenen Ordner auswählen und die automatische Übernahme aktivieren oder pausieren. Die serverseitige Einrichtung beschreibt [Eingangsordner](INBOX.md). Neue PDF-, JPEG- und PNG-Dateien werden als eigene Kopie übernommen. Die Quelldateien bleiben unverändert. Unterordner werden nicht gelesen.

Fortschritt und fertige Übernahmen erscheinen unter **Eingang** beim zuordnenden Eigentümer. Öffne dort ein Dokument, um die Trennung und Erfassung wie beim Hochladen zu prüfen. Erfolgreich übernommene Dateien kannst du anschließend selbst aus dem Eingangsordner entfernen. Das Raypage-Archiv bleibt erhalten. Bereits bekannte Inhalte werden auch nach einem Neustart oder einer Löschung aus Raypage nicht erneut automatisch importiert.

## Chat speichern und Gespräche löschen

**Chat speichern** steht neben **Frühere Versionen einbeziehen** und ist beim Öffnen der App eingeschaltet. Ausgeschaltet speichert Raypage weder das Gespräch noch seine Nachrichten und Quellenbelege dauerhaft. Der Verlauf bleibt im Tab für Rückfragen verfügbar und geht beim Neuladen oder Schließen verloren. Fragen und benötigter Kontext werden weiterhin an den eingerichteten KI-Dienst übertragen.

Beim Umschalten beginnt ein neues Gespräch. Bereits gespeicherte Gespräche bleiben in der Liste. Beim Wechsel von einem temporären Verlauf zum Speichern bestätigst du, dass der ungespeicherte Verlauf verworfen wird; er wird nicht nachträglich gespeichert. Das Öffnen eines gespeicherten Gesprächs aktiviert das Speichern wieder.

Unter **Gespräche → Alle eigenen Gespräche löschen** kannst du nach Bestätigung sämtliche eigenen gespeicherten Gespräche im aktuellen Workspace einschließlich Nachrichten und Quellenbelegen endgültig entfernen. Andere Nutzer, andere Workspaces und Archivdokumente sind nicht betroffen.

## Tokenanzeige

Unter dem Eingabefeld erscheint nach einer Antwort der Verbrauch des Chat-Modells für diese Antwort, mit Eingabe, Ausgabe und Gesamtzahl, soweit der Anbieter diese Werte liefert. Die Eingabe umfasst auch Systemanweisungen, Gesprächskontext und Dokumentauszüge. Suchvektoren, Uploads und Dokumentverarbeitung sind nicht enthalten. Die Anzeige ist keine Kostenabrechnung oder Summe des gesamten Gesprächs.

Fehlende Anbieterangaben werden als nicht verfügbar angezeigt und nicht geschätzt. Wenn mangels passender Belege kein Chat-Modell aufgerufen wird, sind die Chat-Tokens null. Die Anzeige gilt auch für ungespeicherte Gespräche und wird beim Öffnen eines anderen Gesprächs zurückgesetzt. Unabhängig davon wird der monatliche Gesamtverbrauch pro Workspace gespeichert.

## Workspace-Verbrauch und Chat-Budget

Unter **Benutzermenü → Einstellungen → Verbrauch & Budgets** sehen Betreiber eine Liste aller Workspaces mit Eigentümern, Monatsverbrauch und Limit. Über **Bearbeiten** in der jeweiligen Zeile öffnen sie die Budgeteinstellung und bis zu zwölf Monate Verlauf. Diese Auswahl ist unabhängig vom Workspace im Header und gewährt keinen Zugriff auf Dokumente oder Chats. Neue und bestehende Workspaces sind zunächst **unbegrenzt**. Betreiber können **Monatliches Chat-Budget begrenzen** aktivieren und die Zahl der **Tokens pro Monat** speichern; `0` sperrt neue Chat-Anfragen sofort. Zum Aufheben das Häkchen entfernen und speichern. Änderungen erscheinen im Workspace-Audit-Log und im Verwaltungsprotokoll.

Alle Workspace-Mitglieder, einschließlich Eigentümern, Bearbeitern und Lesern, sehen unter **Workspaces verwalten → Chat-Nutzung und Budget** den aktuellen Gesamtverbrauch und das Limit schreibgeschützt. Die Summe gilt für alle Mitglieder gemeinsam; eine Aufschlüsselung nach Nutzern gibt es nicht. Workspace-Eigentum allein berechtigt nicht dazu, das Budget zu ändern.

Die Zählung beginnt mit Version 0.2.4 und verwendet die vom Chat-Anbieter gemeldeten Tokens, einschließlich Eingabe und Ausgabe. Titelvorschläge, Suchvektoren und sonstige Dokumentverarbeitung sind nicht enthalten. Temporäre oder später gelöschte Chats zählen mit. Auch eine bereits erzeugte Antwort, die wegen geänderter Dokumente oder entzogener Zugriffsrechte nicht ausgeliefert wird, zählt. Frühere Verbräuche werden nicht nachträglich geschätzt.

Alle Mitglieder sehen den Budgetstatus direkt am Eingabefeld: ab **80 %** eine Warnung, bei **100 %** eine Erklärung und eine gesperrte Senden-Schaltfläche. Bei gesetztem Limit werden auch Verbrauch und Limit am Chat angezeigt. Der Status aktualisiert sich regelmäßig, beim Zurückkehren in den Tab und nach eigenen Antworten; bei einer Sperre lässt er sich auch manuell aktualisieren. Dokumente und bisherige Chats bleiben zugänglich.

Der Budgetmonat beginnt am Ersten um 00:00 Uhr in **Europe/Berlin**. Das Limit bleibt bestehen, der neue Monatsverbrauch startet bei null. Eine gestartete Antwort läuft zu Ende und kann das Limit überschreiten, da der genaue Verbrauch erst danach vorliegt. Sie zählt zum Monat ihres Starts. Auch bei gesetztem Budget können mehrere Mitglieder gleichzeitig chatten. Sobald der erfasste Verbrauch das Limit erreicht, werden neue Anfragen gesperrt; bereits laufende Antworten werden abgeschlossen und vollständig gezählt. Mehrere parallele Antworten können das Restbudget zusammen überschreiten. Das Budget ist daher keine garantierte Obergrenze für Anbieterrechnungen.

Fehlende Verbrauchsangaben, unklare Übertragungsabbrüche oder beim Serverneustart unterbrochene Anfragen werden als unvollständig markiert. Bei gesetztem Limit sperrt unvollständiger Monatsverbrauch weitere Anfragen; das gilt auch für fehlende Daten aus der Zeit vor dem Setzen des Limits. Eine Erhöhung behebt diese Sperre nicht. Betreiber können das Limit entfernen; alternativ beginnt im nächsten Monat ein neuer Verbrauchszeitraum. Reine Verbindungsfehler vor der Übertragung zählen mit null Tokens.

## Eingang und erneute Texterkennung

Unter **Eingang** stehen Uploads, Scannerimporte und die erneute Texterkennung. Ungeprüfte Importe bleiben dort erreichbar und lassen sich erst nach der Erfassung oder dem Verschieben in den Papierkorb ausblenden. Unter **Dokumente** kannst du deine ausstehende Erfassung ebenfalls fortsetzen. Vollständig aufgeteilte Stapel werden als **Aufgeteilt und erfasst** angezeigt.

Beim Erneuern der Texterkennung bleibt digital erzeugter PDF-Text erhalten. Bildbasierte Scanseiten werden erneut erkannt, auch wenn sie bereits eine OCR-Textebene besitzen. Das Original bleibt unverändert. OCR kann Fehler enthalten; prüfe bei wichtigen Angaben die Originalseite.

Wird während einer Chatantwort ein Dokument oder eine Version hinzugefügt, verwirft Raypage die Antwort mit einem Hinweis auf den geänderten Bestand. Deine Frage bleibt im Eingabefeld und kann erneut gesendet werden. KI-Feldvorschläge prüfen dagegen nur ihr eigenes Quelldokument.

## PostgreSQL verwenden

Ab Version 0.1.1 verwendet Raypage ausschließlich PostgreSQL. Docker Compose startet den Datenbankdienst automatisch mit. Die [Datenbankanleitung](DATABASE.md) beschreibt Docker Compose, den ausdrücklichen Import bestehender Archive und die Sicherung. Dokumentdateien bleiben im Archivordner; Metadaten, Texte, Suchvektoren, Nutzer und Gespräche liegen in PostgreSQL. Vorhandene Dokumente müssen für den Wechsel weder erneut erfasst noch neu erkannt oder eingebettet werden. Die produktive Datenbank wird niemals automatisch umgestellt.

## Passwort und Sitzungen

Im Benutzermenü oben rechts findest du **Passwort ändern** und **Andere Sitzungen abmelden**. Beide Aktionen erfordern dein aktuelles Passwort. Ein neues Passwort muss 10 bis 256 Zeichen lang sein und zweimal eingegeben werden. Nach dem Wechsel bleibst du hier angemeldet; alle bisherigen Sitzungen und Reset-Links werden ungültig. Beim Abmelden anderer Sitzungen bleibt deine aktuelle Sitzung erhalten.

Bei vergessenem Passwort wählst du auf der Anmeldeseite **Passwort vergessen?**. Ist Mailversand eingerichtet, kannst du einen Link anfordern. Die Bestätigung verrät nicht, ob die Adresse registriert ist oder die Zustellung erfolgreich war. Prüfe deinen Spam-Ordner. Der Link gilt 30 Minuten und kann einmal verwendet werden; ein neu angeforderter Link ersetzt den vorherigen. Nach dem Zurücksetzen meldest du dich neu an.

Der Reset-Link verschwindet nach dem Öffnen aus der Adresszeile. Nach einem Neuladen öffnest du ihn erneut aus der E-Mail. Ohne eingerichteten Mailversand hilft der Betreiber über die [lokale Wiederherstellung](OPERATIONS.md#account-recovery-without-smtp). Dokumente und Workspaces bleiben erhalten.

### Konten sperren und Verwaltungsaktionen nachvollziehen

Mit ausdrücklich vergebenen Betreiberrechten erscheint im Benutzermenü **Einstellungen**. Die instanzweite Seite bietet **Konten verwalten**, **Rollen und Rechte**, **Verwaltungsprotokoll** und **Updates**, unabhängig vom ausgewählten Workspace. Der Header bleibt sichtbar; das **Raypage-Logo** oder **Zurück zum Archiv** führt zu Chat und Dokumentansicht zurück.

Unter **Konten verwalten**: Wähle das gewünschte Konto, lies die Folgen der Änderung und bestätige mit deinem aktuellen Passwort und dem Bestätigungsfeld. Dein eigenes Konto und der letzte aktive Betreiber sind vor einer Sperre geschützt. Workspace-Besitz allein berechtigt nicht zur Kontoverwaltung.

Eine Sperre meldet das Konto ab, entwertet Reset-Links und offene Einladungen, beendet zugehörige Aufträge und pausiert Eingangsordner. Dokumente und Mitgliedschaften bleiben erhalten. Nach dem Entsperren ist eine neue Anmeldung nötig; Aufträge und Eingangsordner starten nicht automatisch neu. Bereits übertragene Inhalte lassen sich nicht zurückholen.

Gesperrten Konten können Betreiberrechte unter **Einstellungen → Konten verwalten** oder über die Serververwaltung entzogen werden. Bleiben die Rechte bestehen, weist der Entsperr-Dialog ausdrücklich auf ihre Wiederherstellung hin. Neue Einladungen an gesperrte Konten sind nicht möglich.

Unter **Benutzermenü → Workspace-Audit-Log** sehen Besitzer das Protokoll für Dokumente, Einladungen und entfernte Mitglieder ihres Workspaces. Einladungsereignisse enthalten die eingeladene Adresse und eine gemeinsame Einladungs-ID; auch automatische Widerrufe durch Kontosperren werden angezeigt. Das Protokoll aktualisiert sich nach Änderungen in der Workspace-Verwaltung. Betreiber sehen zusätzlich das instanzweite Protokoll unter **Einstellungen → Verwaltungsprotokoll**. Betreiberrechte geben keinen zusätzlichen Zugriff auf Dokumente oder private Chats. Die [Betriebsanleitung](OPERATIONS.md#account-administration) beschreibt die erstmalige Rechtevergabe nach einem Upgrade.

## Workspace-Audit-Log

Als Workspace-Eigentümer öffnest du oben rechts das **Benutzermenü → Workspace-Audit-Log**. Die eigene Ansicht behält den Header; der dort gewählte Workspace bestimmt das Log. **Zurück zum Archiv** führt wieder zu Chat und Dokumentansicht. Es zeigt Einladungen und Mitgliederänderungen sowie neue Dokumente und Versionen, geänderte Dokumentangaben bei der Erfassung, Papierkorb, Wiederherstellungen und endgültiges Löschen. Auch Eingangsordner und aufgeteilte Scans werden erfasst.

Mit **Aktion**, **Von** und **Bis einschließlich** grenzt du die Liste ein. Die Aktionen sind in **Dokumente** und **Einladungen und Mitglieder** gruppiert; du kannst beispielsweise nur erstellte, angenommene oder widerrufene Einladungen anzeigen. Beide Tage zählen vollständig in der Zeitzone deines Browsers. **Filter zurücksetzen** zeigt wieder alle Aktionen, **Weitere laden** ältere Einträge und **Protokoll aktualisieren** neue Ereignisse.

Jeder Eintrag nennt Zeitpunkt, handelndes Konto und Dokument-ID; je nach Aktion auch Version, Herkunft oder geänderte Feldnamen. Titel zeigen den aktuellen Stand. Nach Beginn einer endgültigen Löschung bleibt nur die ID. Ein Eintrag „Endgültiges Löschen begonnen“ bestätigt noch keinen erfolgreichen Abschluss; dafür gibt es „Dokument endgültig gelöscht“.

Das Log enthält keine Dokumenttexte, früheren Metadatenwerte oder privaten Chats. Ansichten und Downloads werden nicht erfasst. Dokumentereignisse beginnen erst mit diesem Update. Mitglieder sehen das Log nicht; Betreiberrechte allein gewähren ebenfalls keinen Zugriff.

## Optionale Zwei-Faktor-Authentifizierung

Unter **Benutzermenü → Zwei-Faktor-Authentifizierung** schützt du dein eigenes Konto freiwillig mit einer Authenticator-App. Gib dein aktuelles Passwort ein, scanne den QR-Code oder übertrage den Einrichtungsschlüssel und bestätige mit dem sechsstelligen App-Code. Die Einrichtung gilt zehn Minuten. Erst nach der Bestätigung ist MFA aktiv; deine anderen Sitzungen werden abgemeldet.

Sichere die zehn angezeigten **Wiederherstellungscodes**, zum Beispiel über **Codes herunterladen**, und bewahre sie sicher getrennt von deinem Gerät auf. Sie werden nur einmal angezeigt. Jeder Code funktioniert genau einmal anstelle der App. Bei der Anmeldung folgen nach E-Mail und Passwort der App-Code oder **Wiederherstellungscode verwenden**. Ein bereits verwendeter App-Code funktioniert nicht erneut; warte auf den nächsten Code und achte auf eine korrekt eingestellte Gerätezeit.

Du kannst neue Wiederherstellungscodes erzeugen oder MFA deaktivieren, jeweils mit Passwort und einem App- oder unbenutzten Wiederherstellungscode. Neue Codes ersetzen alle alten. Das Deaktivieren meldet die anderen Sitzungen ab. Ein Passwort-Reset schaltet MFA nicht aus. Wenn du sowohl App als auch alle Codes verloren hast, wende dich an den Betreiber für die ausdrücklich bestätigte Wiederherstellung am Server.

## Rollen und Rechte

Workspaces haben drei feste Rollen:

| Rolle | Rechte |
| --- | --- |
| Leser | Dokumente und Versionen ansehen, Originale herunterladen und eigene Chats nutzen. |
| Bearbeiter | Zusätzlich Dokumente hochladen, erfassen, erneut erkennen, in den Papierkorb verschieben und wiederherstellen. |
| Eigentümer | Zusätzlich Mitglieder, Einladungen und Eingangsordner verwalten, das Workspace-Protokoll lesen, Dokumente endgültig löschen und Dokumente in einen anderen Workspace verschieben, in dem sie Eigentümer oder Bearbeiter sind. |

Bisherige Mitglieder bleiben Bearbeiter. Neue Einladungen bieten die Auswahl **Bearbeiter** oder **Leser**. Eigentümer ändern Mitgliedsrollen über **Workspaces verwalten → Rolle ändern** mit aktuellem Passwort und Bestätigung; die eigene Rolle lässt sich dort nicht ändern. Einladungen eines herabgestuften Eigentümers werden widerrufen und seine Eingangsordner pausiert. Bei einer Änderung zu Leser werden laufende und wartende Uploads beendet.

Betreiber öffnen **Benutzermenü → Einstellungen → Rollen und Rechte**. Die dortige Workspace-Auswahl ist unabhängig vom Header und zeigt alle Workspaces mit den E-Mail-Adressen ihrer Eigentümer. Betreiber können Mitglieder und Rollen auch ohne eigene Workspace-Mitgliedschaft verwalten. Rollenänderungen erfordern das aktuelle Passwort; die eigene Rolle und der letzte aktive Eigentümer bleiben geschützt. Dokumente und Chats bleiben an die Workspace-Mitgliedschaft gebunden. Unter **Konten verwalten** lassen sich Betreiberrechte anderer Konten mit Passwort und Bestätigung vergeben oder entziehen. Das betroffene Konto muss sich anschließend neu anmelden.

Rollenwechsel erscheinen mit alter und neuer Rolle im Workspace-Protokoll; Betreiberrechte im Verwaltungsprotokoll. Ein Klick auf das Raypage-Logo führt zurück zum Archiv.

### Neue Workspaces und persönliche Budgets

Nur Betreiber können neue Workspaces anlegen. Neue eingeladene Konten erhalten ausschließlich Zugriff auf den eingeladenen Workspace, ohne automatisch ein persönliches Archiv zu bekommen. Bestehende persönliche Workspaces bleiben erhalten; eine Leserrolle in einem gemeinsamen Workspace ändert dort keine Rechte.

Unter **Einstellungen → Verbrauch & Budgets → Workspace für ein Konto anlegen** wählt der Betreiber die E-Mail eines registrierten, aktiven Kontos aus den Vorschlägen und anschließend einen gemeinsamen oder persönlichen Workspace. Das Konto wird Eigentümer; der Betreiber erhält dadurch keinen Zugriff auf die Dokumente. Eigentümer können weiterhin Mitglieder einladen und Workspace-Rollen verwalten.

Beim Anlegen wird das Budget direkt im Feld **Monatliches Chat-Budget (Tokens)** gesetzt: leer bedeutet unlimitiert, 0 sperrt neue Chat-Anfragen. Das gilt für gemeinsame und persönliche Workspaces gleichermaßen. Bestehende Budgets bleiben unverändert und lassen sich anschließend einzeln anpassen.
