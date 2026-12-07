# Lokaler OCR-Vergleich vom 7. Dezember 2026

## Ergebnis

Der aktuelle Stand liefert auf diesen zwölf künstlichen deutschen Seiten insgesamt weniger Textfehler. Ein Geschwindigkeitsgewinn ist nicht erkennbar. Bei den künstlich verschlechterten Scans ist die aktuelle Version ungenauer. Beide Versionen lassen teilweise ganze Textzeilen aus; das bleibt ein konkreter Qualitätsmangel.

| Messgröße | Bisheriger Stand | Aktueller Stand |
|---|---:|---:|
| Sekunden je Seite, Mittel der Seitenmediane | 1,03 | 1,05 |
| Zeichenfehlerrate einschließlich Leerzeichen | 15,62 % | 9,97 % |
| Wortfehlerrate | 16,27 % | 10,29 % |
| Zeichenfehlerrate ohne Leerraum, Kontrollmessung | 15,52 % | 9,92 % |
| Exakte Prüfangaben einschließlich eines längeren Satzes | 60/63 | 63/63 |
| Erster OCR-Aufruf einschließlich Modellinitialisierung | 1,26 s | 1,42 s |

Die aktuelle Version benötigt in diesem Lauf 2,73 % mehr Zeit. Die Zeichenfehlerrate sinkt um 5,65 Prozentpunkte, entsprechend 36,18 % weniger Zeichenfehler. Das ist eine Beobachtung dieses kleinen Tests und keine allgemeine Leistungszusage.

## Vergleich nach Bildqualität

| Variante, jeweils vier Seiten | Zeit alt | Zeit aktuell | Zeichenfehler alt | Zeichenfehler aktuell |
|---|---:|---:|---:|---:|
| Klar | 1,05 s | 1,10 s | 17,36 % | 10,45 % |
| Künstlich verschlechtert | 1,04 s | 1,01 s | 8,95 % | 15,07 % |
| Um 2 Grad gedreht | 0,99 s | 1,05 s | 20,56 % | 4,39 % |

## Was konkret schiefgeht

Die Unterschiede entstehen überwiegend durch ausgelassene Zeilen. Beispielsweise fehlt im aktuellen OCR-Ergebnis der klaren Stromabrechnung der sichtbare Satz „Die bereits gezahlten Abschläge haben wir berücksichtigt. Bitte prüfen Sie die“. Die Lücke wurde zusätzlich direkt in der Ausgabe von `ocr_image` geprüft und entsteht nicht erst beim Sortieren oder Berechnen der Fehlerrate. Eine genaue Zuordnung zu Detektor, interner Filterung oder Erkennung wurde nicht untersucht.

Alle 60 kurzen Prüfangaben, darunter Beträge, Vertragsnummern, Daten und Namen, werden von beiden Versionen exakt gefunden. Die zusätzlichen drei Prüfungen betreffen den Satz „unter Angabe Ihres Namens und der Mitgliedsnummer: 48261“ in den drei Vereinsbriefvarianten. Diesen findet nur die aktuelle Version vollständig. Die Quote 63/63 bedeutet deshalb nicht, dass die gesamten Dokumente vollständig erkannt wurden.

## Verglichene Stände

| Komponente | Bisheriger Stand | Aktueller Stand |
|---|---|---|
| Lokales Docker-Image | `raypage:0.1.0-candidate`, ID `a1e75789f469` | `hetzner_inference-raypage:latest`, ID `385b0f55f39a` |
| Python | 3.12.16 | 3.14.10 |
| OCR-Paket | rapidocr-onnxruntime 1.4.4 | rapidocr 3.10.0 |
| Textdetektor | ch_PP-OCRv4_det_infer.onnx | PP-OCRv6_det_small.onnx |
| Buchstabenerkennung | latin_PP-OCRv5_rec_mobile.onnx | Identische Modelldatei |
| Ausrichtungsmodell | ch_ppocr_mobile_v2.0_cls_infer.onnx | Identische Modelldaten, Dateiname endet auf cls_mobile.onnx |
| ONNX Runtime | 1.32.0 | 1.32.0 |
| OpenCV | opencv-python 5.1.0.95 | opencv-python-headless 5.1.0.95 |
| NumPy / Pillow / PyMuPDF | 2.5.5 / 13.0.0 / 1.28.2 | Identische Versionen |

Korrektur zur früheren Beschreibung des Updates: ONNX Runtime war bereits im bisherigen Stand auf Version 1.32.0. Der Test vergleicht die vollständigen lokalen OCR-Anbindungen der beiden Images. Er isoliert nicht den Einfluss von Python, RapidOCR oder Detektor einzeln.

## Testmaterial und Durchführung

Es wurden ausschließlich fiktive Dokumente verwendet: Stromabrechnung, Vereinsbrief, Gebührenbescheid und Versicherungsmitteilung. Jede Vorlage wurde in drei Varianten geprüft. Es wurden keine privaten Archivdokumente, Tokens oder Cloud-Dienste verwendet.

Die vier Vorlagen enthalten zusammen 5.720 Zeichen einschließlich Leerzeichen. Mit den drei Varianten ergeben sich 17.160 Referenzzeichen. Die Bilder sind 1.414 × 2.000 Pixel groß. Ausgangspunkt war jeweils eine A4-Seite mit Helvetica, 11 Punkt Text, 14 Punkt Zeilenabstand und größerer Überschrift. Absätze wurden bei höchstens 88 Zeichen umbrochen.

1. Klar: unverändertes Rendering der Vorlage.
2. Künstlich verschlechtert: auf 707 × 1.000 Pixel verkleinert und wieder vergrößert, Gauß-Weichzeichnung mit Radius 0,65, reduzierte Kontraste, deterministisches Rauschen und JPEG-Qualität 45.
3. Schräg: klare Vorlage um 2 Grad gedreht, weißer Rand, keine Größenänderung.

Umgebung: Docker Desktop auf Apple Silicon, Linux ARM64, Docker Engine 29.8.0. Der Docker-VM standen sechs logische CPUs und rund 11,7 GiB RAM zur Verfügung. Beide Testcontainer durften alle sechs CPUs verwenden und hatten dieselbe Speichergrenze von 4 GiB. ONNX nutzte die unveränderten Standardeinstellungen der jeweiligen App. Die Container liefen nacheinander, zuerst alt und anschließend aktuell, jeweils ohne Netzwerkzugriff und mit schreibgeschütztem Root-Dateisystem.

Pro Image wurden die zwölf Seiten einmal zum Aufwärmen verarbeitet und anschließend dreimal in deterministisch gemischter Reihenfolge gemessen. Die erste Seite des Aufwärmdurchlaufs liefert den separat ausgewiesenen Initialisierungswert. Die Bilddateien waren vor dem Start der Uhr bereits im Speicher. Gemessen wurde `ocr_image` einschließlich PNG-Decodierung, Bildvorverarbeitung, Detektion, Ausrichtungsprüfung und Texterkennung. PDF-Rendering, Upload, Speicherung, Klassifizierung und Embeddings sind nicht enthalten.

Die Zeit je Seite ist der Median der drei Messungen. Der Gesamtwert ist der ungewichtete Mittelwert der zwölf Seitenmediane. Die Zeichenfehlerrate ist die Summe der Levenshtein-Distanzen geteilt durch die Summe der Referenzzeichen. Die Wortfehlerrate verwendet dieselbe Berechnung auf Wortfolgen. Fehlende, zusätzliche und ersetzte Zeichen zählen als Fehler.

Die Ausgabe wird wie in der App nach Zeilenposition sortiert; leere Texte und Konfidenzen unter 0,5 werden verworfen. Referenzzeilen und erkannte Zeilen werden jeweils durch ein Leerzeichen verbunden. Leerzeichen innerhalb einer erkannten Zeile werden nicht entfernt oder zusammengezogen. Großschreibung, Umlaute und Satzzeichen bleiben unverändert. Eine zusätzliche Kontrollmetrik entfernt auf beiden Seiten sämtlichen Leerraum. Alle drei Messdurchläufe lieferten je Bild und Version identischen Text.

## Einzelmessungen

Alle Zeiten in Sekunden. Je Zeile sind die drei gemessenen Laufzeiten angegeben. CER bezeichnet die Zeichenfehlerrate einschließlich Leerzeichen.

| Seite | Zeiten alt | Zeiten aktuell | CER alt | CER aktuell |
|---|---|---|---:|---:|
| strom_klar | 0,99 / 0,98 / 0,99 | 1,04 / 1,06 / 1,15 | 6,62 % | 19,31 % |
| strom_schwach | 0,98 / 0,99 / 0,98 | 0,93 / 0,93 / 0,96 | 6,62 % | 13,23 % |
| strom_schraeg | 0,96 / 0,94 / 0,95 | 1,11 / 0,99 / 1,03 | 19,38 % | 0,00 % |
| verein_klar | 1,14 / 1,11 / 1,05 | 1,27 / 1,14 / 1,18 | 23,50 % | 0,00 % |
| verein_schwach | 1,08 / 1,10 / 1,09 | 1,04 / 1,17 / 1,05 | 11,99 % | 17,51 % |
| verein_schraeg | 1,13 / 1,05 / 1,05 | 1,23 / 1,09 / 1,10 | 23,09 % | 11,44 % |
| amt_klar | 0,99 / 1,01 / 1,01 | 1,06 / 1,07 / 1,05 | 23,64 % | 18,61 % |
| amt_schwach | 0,99 / 1,01 / 1,01 | 0,97 / 0,97 / 0,99 | 6,39 % | 18,46 % |
| amt_schraeg | 0,96 / 0,97 / 0,96 | 1,00 / 0,99 / 1,01 | 18,68 % | 0,00 % |
| versicherung_klar | 1,08 / 1,08 / 1,07 | 1,09 / 1,10 / 1,11 | 14,94 % | 5,64 % |
| versicherung_schwach | 1,07 / 1,09 / 1,08 | 1,04 / 1,09 / 1,13 | 10,32 % | 11,28 % |
| versicherung_schraeg | 1,00 / 1,01 / 1,00 | 1,07 / 1,06 / 1,17 | 20,83 % | 5,32 % |

## Grenzen und Konsequenz

Die Stichprobe umfasst nur vier unterschiedliche Vorlagen, keine Handschrift, keine mehrspaltigen Dokumente und keine echten Scans. Die Varianten sind nicht zwölf unabhängige Dokumenttypen. Die Ausführung auf einem gemeinsam genutzten Rechner und die feste Reihenfolge der beiden Images begrenzen die Aussagekraft kleiner Zeitunterschiede. Der erste Aufruf wurde nur einmal gemessen; Betriebssystem-Caches wurden nicht geleert. Es wurden keine Konfidenzintervalle oder Signifikanztests berechnet.

Der aktuelle Stand ist auf dieser Stichprobe insgesamt genauer, aber nicht durchgehend. Die weiterhin ausgelassenen Zeilen und die Verschlechterung auf schwachen Bildern verdienen eine gezielte Untersuchung. Dieser Bericht begründet weder einen automatischen Modellwechsel noch die Annahme, dass bestehende Dokumente vollständig erkannt wurden. Der App-Code wurde für den Benchmark nicht geändert.

Die temporären Generatoren, Messskripte, Testbilder und Rohdateien wurden nach der Auswertung entfernt. Nur dieser Bericht und die notwendigen Einträge im Veröffentlichungsmanifest bleiben im Projekt. Ein identischer späterer Wiederholungslauf benötigt daher neu angelegte Testdateien; die folgenden Prüfsummen dokumentieren die tatsächlich verwendeten Dateien.

## Prüfsummen der verwendeten Modelle

| Modell | SHA-256 |
|---|---|
| Alter Detektor | `d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9` |
| Aktueller Detektor | `090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f` |
| Latin-Erkennung, beide Stände | `b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a` |
| Ausrichtung, beide Stände | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |

## Prüfsummen der Testbilder

| Datei | SHA-256 |
|---|---|
| strom_klar.png | `0256969ffbcb23ce8653c6588a7c1b4748f596597dd11c4b0c47f58de2fc4b5f` |
| strom_schwach.png | `359fc93e8c69858fa3ee08563794e11b4b413bfa2aaf37314b95db968d1b514b` |
| strom_schraeg.png | `8a5b5f984a434728e141d77d76f3a220bd8313dff5414d277d992deff96b47d2` |
| verein_klar.png | `5983694672bf48bb59dcf5e8bb3e2684bd1e6c923075d19f863845f35c86edf7` |
| verein_schwach.png | `77038ce384bb7d7e961e5ce594decaac87438416b4f03f26291ddac8b3478a9b` |
| verein_schraeg.png | `e2787a5c51894ff961f9354c7d2437479c66dd1c9d9d0f14c625dc9f7f293238` |
| amt_klar.png | `936ebbcfdb0087e19c083a749454637941adfc61b3f50579d988dd9f2b4885a7` |
| amt_schwach.png | `cd92d6e31690f4abbf371a8beabec001934053ff2ee142f1ebb9e53c5657d9df` |
| amt_schraeg.png | `a2fffd5455387ff5045c938e6b06ea87dd1af1a4c2c9eda68231c55d0e4eb7e0` |
| versicherung_klar.png | `ddced197e283091f6186cbf581ac0e7feac351b79111fd2e1a97ba2afaef7df1` |
| versicherung_schwach.png | `01ee59a0664c3c92f0c89958fc6dee5900bd400d509bd79f44a1561117428f8f` |
| versicherung_schraeg.png | `b31c2e6ba45a0557c1574f7be33a9fdc6ff0d35bdf4ce2e1611f0162eccb2f76` |
