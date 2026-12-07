# OCR-Vergleich mit echten Dokumenten vom 7. Dezember 2026

## Ergebnis

Verglichen wurden 10 bereits hochgeladene Dokumente mit insgesamt 37 Seiten. Der Test verwendet echte Dokumente aus dem lokalen Archiv. Dieser Bericht enthält ausschließlich anonyme Kennungen und numerische Messergebnisse. Er enthält keine Dokumentinhalte, Zitate, Titel, Dateinamen, Personen, Absender, Archiv-IDs oder Dateiprüfsummen.

| Messgröße | Bisheriger Stand | Aktueller Stand |
|---|---:|---:|
| OCR-Zeit je Seite, Mittel der Seitenmediane | 1,45 s | 1,44 s |
| OCR-Zeit für alle Seiten, Summe der Seitenmediane | 53,54 s | 53,40 s |
| Ausgegebene Zeichen einschließlich Leerzeichen | 64.556 | 66.340 |
| Ausgegebene Wörter | 8.322 | 8.505 |
| Ausgegebene Textregionen | 1.894 | 1.889 |
| Seiten ohne OCR-Text | 0 | 0 |
| Erster OCR-Aufruf einschließlich Modellinitialisierung | 1,56 s | 1,75 s |

Die gemessene Zeitänderung beträgt -0,26 %. Positive Werte bedeuten mehr Zeitbedarf, negative Werte weniger. Die längennormierte Textabweichung zwischen den Versionen beträgt 13,54 %. Auf 21 Seiten gibt die aktuelle Version mehr Zeichen aus, auf 13 weniger und auf 3 gleich viele. Auf einer Seite sind die Texte vollständig identisch.

**Die Textabweichung ist keine Zeichenfehlerrate.** Es gibt keinen manuell geprüften Solltext. Weder die alte OCR noch die bereits gespeicherten Archivtexte werden als Wahrheit behandelt. Mehr Text belegt keine höhere Genauigkeit oder Vollständigkeit; weniger Text belegt ebenfalls keine Verbesserung. Dieser Vergleich erlaubt eine Aussage zur Laufzeit und zur Veränderung der Ausgabe, aber keinen verlässlichen Qualitätsgewinner.

## Ergebnisse pro Dokument

D01 bis D10 sind nur temporär vergebene Kennungen. Eine Zuordnung zu Archiv-IDs oder Dokumenttiteln wurde nicht veröffentlicht und nicht im Projekt gespeichert. Die Zeiten sind die Summen der Seitenmediane und enthalten keine Upload- oder PDF-Renderingzeit.

| Kennung | Seiten | Zeit alt | Zeit aktuell | Zeichen alt | Zeichen aktuell | Textabweichung |
|---|---:|---:|---:|---:|---:|---:|
| D01 | 2 | 2,64 s | 2,64 s | 3.680 | 3.909 | 6,06 % |
| D02 | 1 | 1,07 s | 1,17 s | 1.521 | 1.558 | 4,62 % |
| D03 | 6 | 9,52 s | 9,58 s | 11.780 | 13.247 | 21,29 % |
| D04 | 3 | 3,96 s | 3,99 s | 4.992 | 5.108 | 10,58 % |
| D05 | 6 | 8,35 s | 8,11 s | 9.102 | 9.541 | 19,53 % |
| D06 | 4 | 5,19 s | 5,17 s | 6.726 | 6.187 | 12,21 % |
| D07 | 7 | 13,04 s | 12,84 s | 14.875 | 14.665 | 9,56 % |
| D08 | 4 | 4,34 s | 4,57 s | 4.696 | 4.614 | 11,43 % |
| D09 | 2 | 2,73 s | 2,60 s | 3.594 | 3.847 | 9,05 % |
| D10 | 2 | 2,70 s | 2,73 s | 3.590 | 3.664 | 11,18 % |

## Messwiederholungen

Pro Version wurden alle Seiten einmal zum Aufwärmen und anschließend dreimal in deterministisch gemischter Reihenfolge verarbeitet. Die folgende Tabelle zeigt die Summe der tatsächlich gemessenen Seitenzeiten je Durchlauf. Die Texte und Anzahlen der Textregionen waren je Seite innerhalb der drei Durchläufe identisch.

| Messdurchlauf | Bisheriger Stand | Aktueller Stand |
|---|---:|---:|
| 1 | 53,32 s | 53,62 s |
| 2 | 54,66 s | 53,73 s |
| 3 | 54,09 s | 54,08 s |

## Auswahl und Messverfahren

Verwendet wurden die zehn zuletzt erstellten, unterschiedlichen aktuellen Dokumentversionen, die für den Vergleich geeignet waren. Ausgeschlossen wurden als Demo gekennzeichnete Dokumente, gelöschte oder zur endgültigen Löschung vorgemerkte Dokumente sowie Dokumente mit noch offener Erfassung. Identische Dateien wurden anhand ihrer Prüfsumme nur einmal berücksichtigt; diese Prüfsummen wurden nicht in den Bericht übernommen. Die anonymen Kennungen wurden nach einer Durchmischung vergeben.

Alle Seiten wurden lokal mit PyMuPDF gerendert, gemäß der App mit einem Zoomfaktor von höchstens 3 und höchstens rund 2.000 Pixeln an der langen Seite. Beide Versionen erhielten exakt dieselben PNG-Bilder. Auf allen Seiten wurde OCR ausgeführt, auch wenn ein PDF bereits eingebetteten Text enthielt. Die vorhandenen Archivtexte und Embeddings wurden nicht für den Vergleich gelesen oder verändert.

Gemessen wurde die tatsächliche Funktion `ocr_image` aus dem jeweiligen Docker-Image. PNG-Decodierung, Bildvorverarbeitung, Textdetektion, Ausrichtungsprüfung und Texterkennung sind enthalten. Das Einlesen der PNG-Dateien, PDF-Rendering, Upload, Datenbankzugriffe, Metadatenvorschläge und Embeddings sind nicht enthalten. Die ausgewiesene OCR-Zeit ist daher nicht die komplette Verarbeitungszeit eines Uploads.

Die Seitenzeit ist der Median der drei Messungen. Der Gesamtwert ist die Summe dieser Seitenmediane, die Zeit je Seite deren Mittelwert. Textregionen werden wie in der App nach Position sortiert. Leere Texte und Konfidenzen unter 0,5 werden verworfen. Zwischen den ausgegebenen Zeilen wird ein Leerzeichen eingesetzt; Leerzeichen innerhalb einer Zeile, Großschreibung, Umlaute und Satzzeichen bleiben erhalten.

Die Textabweichung ist die Summe der Levenshtein-Distanzen zwischen alter und aktueller Ausgabe, geteilt durch die Summe der jeweils größeren Textlänge pro Seite. Zwei leere Ausgaben tragen keinen Unterschied bei. Gezählt werden Einfügungen, Löschungen und Ersetzungen. Die Größe ist symmetrisch und beschreibt Änderungen, ohne festzulegen, welche Ausgabe richtig ist.

## Umgebung und Software

Linux ARM64 unter Docker Desktop auf Apple Silicon, sechs logische CPUs für die Docker-VM, rund 11,7 GiB VM-Arbeitsspeicher. Jeder Messcontainer durfte alle sechs CPUs verwenden und hatte eine Speichergrenze von 4 GiB. ONNX verwendete die unveränderten Standardeinstellungen der jeweiligen App. Die Container liefen nacheinander, zuerst die bisherige und anschließend die aktuelle Version.

| Bestandteil | Bisheriger Stand | Aktueller Stand |
|---|---|---|
| Python | 3.12.16 | 3.14.10 |
| OCR-Paket | rapidocr-onnxruntime 1.4.4 | rapidocr 3.10.0 |
| Detektor | PP-OCRv4 | PP-OCRv6 Small |
| Erkennungsmodell | Latin PP-OCRv5 Mobile | Identische Modelldatei |
| Ausrichtungsmodell | PP-OCR Mobile v2 | Identische Modelldaten |
| ONNX Runtime | 1.32.0 | 1.32.0 |
| OpenCV | opencv-python 5.1.0.95 | opencv-python-headless 5.1.0.95 |
| NumPy / Pillow / PyMuPDF | 2.5.5 / 13.0.0 / 1.28.2 | Identische Versionen |
| Docker-Image-ID | `a1e75789f469` | `385b0f55f39a` |

Der Test vergleicht die vollständigen lokalen OCR-Anbindungen. Er isoliert nicht den Einfluss des Detektors von Änderungen an Python und RapidOCR. ONNX Runtime hatte bereits vor der Umstellung Version 1.32.0.

## Datenschutz und Grenzen

Das Archivvolume wurde ausschließlich lesbar in einen isolierten Vorbereitungscontainer eingebunden. Die Messcontainer erhielten nur temporär gerenderte Seiten und keinen Archivzugriff. Alle beteiligten Container liefen ohne Netzwerkzugriff. Es wurden weder Hetzner-Anfragen noch andere Cloud-Aufrufe durchgeführt. Die Benchmark-Protokolle enthielten nur Fortschrittszahlen und technische Statusmeldungen.

Testskripte, Seitenbilder und rohe OCR-Ausgaben lagen ausschließlich in einem temporären Verzeichnis außerhalb des Projekts. Sie wurden nach Abschluss gelöscht. Es wurden keine Testfälle mit echten Dokumenten in das Repo aufgenommen. Im Projekt bleibt nur dieser anonymisierte Ergebnisbericht samt notwendigem Veröffentlichungsmanifest. Originale, bestehende OCR-Texte, Embeddings und Dokumentversionen wurden nicht verändert.

Die zehn Dokumente sind eine kleine, nicht repräsentative Stichprobe aus einem einzelnen lokalen Archiv. Der Rechner wurde nicht exklusiv für den Benchmark reserviert. Die feste Ausführungsreihenfolge und mögliche Hintergrundlast begrenzen die Aussagekraft kleiner Zeitunterschiede. Der erste Aufruf wurde nur einmal gemessen, Betriebssystem-Caches wurden nicht geleert. Es wurden keine Konfidenzintervalle berechnet.

Für eine belastbare Qualitätsbewertung wäre zusätzlich ein privat geprüfter Solltext oder eine Sichtprüfung ausgewählter Abweichungen erforderlich. Die Fehlerraten aus dem separaten synthetischen Test sind nicht auf diese Dokumente übertragbar. Ein identischer späterer Wiederholungslauf benötigt eine erneute lokale Auswahl, da keine Dokumentzuordnung und keine Testkopien aufbewahrt werden.
