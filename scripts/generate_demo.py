"""Erzeugt vollständig FIKTIVE Beispieldokumente (Strom, Wasser, Kfz-Rechnung).

Aufruf:  python scripts/generate_demo.py [Zielordner]
Keine echten Personen, Firmen oder Beträge."""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf as fitz

BANNER = "FIKTIVES BEISPIELDOKUMENT. Keine echte Rechnung. Nur zu Demozwecken."
FIXED_DATE = "D:20250115000000Z"


def _pdf(title: str, pages: list[list[str]]) -> bytes:
    doc = fitz.open()
    for n, lines in enumerate(pages, start=1):
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 40), BANNER, fontsize=9, fontname="helv", color=(0.7, 0, 0))
        y = 90
        for i, line in enumerate(lines):
            size = 16 if i == 0 else 11
            page.insert_text((50, y), line, fontsize=size, fontname="helv")
            y += 28 if i == 0 else 20
        page.insert_text((50, 810), f"Seite {n} von {len(pages)} (fiktiv)", fontsize=8, fontname="helv")
    doc.set_metadata({"title": title, "author": "Fiktive Musterstadtwerke", "creator": "generate_demo.py",
                      "producer": "generate_demo.py", "creationDate": FIXED_DATE, "modDate": FIXED_DATE})
    data = doc.tobytes(deflate=True, no_new_id=True)
    doc.close()
    return data


def _electricity(version: int) -> bytes:
    if version == 1:
        head = "Jahresabrechnung Strom 2025 (Originalrechnung)"
        total, result = "1.248,60 EUR", "Nachzahlung: 48,60 EUR"
        extra = "Dies ist die urspruengliche Rechnung vom 15.01.2026."
        sum_line = "Gesamtbetrag 2025 (brutto): 1.248,60 EUR"
        balance = "Bereits gezahlte Abschlaege 2025 (Vorauszahlung): 1.200,00 EUR"
    else:
        head = "Jahresabrechnung Strom 2025 (korrigierte Rechnung)"
        total, result = "1.198,60 EUR", "Guthaben: 1,40 EUR"
        extra = "Diese korrigierte Rechnung ersetzt die Rechnung vom 15.01.2026."
        sum_line = "Gesamtbetrag 2025 (brutto): 1.198,60 EUR"
        balance = "Bereits gezahlte Abschlaege 2025 (Vorauszahlung): 1.200,00 EUR"
    p1 = [head, "Fiktive Musterstadtwerke GmbH, Beispielweg 1, 00000 Musterstadt",
          "Kunde: Erika Mustermann (fiktiv), Kundennummer 100-200-300 (fiktiv)",
          "Vertragskonto: 4711-0815 (fiktiv), Lieferstelle: Beispielstrasse 5, Musterstadt",
          "Abrechnungszeitraum: 01.01.2025 bis 31.12.2025", extra,
          "Die Details zur Berechnung finden Sie auf den folgenden Seiten."]
    p2 = ["Rechnungsbetrag und Zahlungsergebnis 2025",
          "Verbrauch 2025: 3.120 kWh zu 32,00 ct/kWh brutto = 998,40 EUR (fiktiv)",
          "Grundpreis 2025: 12 Monate zu 20,85 EUR brutto = 250,20 EUR (fiktiv)",
          *( ["Abrechnungskorrektur: Gutschrift von 50,00 EUR brutto (fiktiv)"] if version == 2 else []),
          sum_line, balance, f"Ergebnis: {result}",
          f"Zu zahlender oder gutgeschriebener Saldo laut Rechnung: {total} abzueglich 1.200,00 EUR"]
    p3 = ["Hinweise und Zaehlerstaende",
          "Zaehlerstand 01.01.2025: 12.480 kWh; Zaehlerstand 31.12.2025: 15.600 kWh (fiktiv)",
          "Bei Fragen wenden Sie sich an den fiktiven Kundenservice: Telefon 0000 000000.",
          "Der Abschlagsplan fuer 2026 betraegt 100,00 EUR pro Monat (fiktiv).",
          "Alle Angaben in diesem Dokument sind frei erfunden."]
    return _pdf(head, [p1, p2, p3])


def _water() -> bytes:
    p1 = ["Wasserabrechnung 2025", "Fiktive Wasserwerke Musterstadt AG, Brunnenallee 2, 00000 Musterstadt",
          "Kunde: Max Beispiel (fiktiv), Kundennummer 555-666 (fiktiv)",
          "Abrechnungszeitraum: 01.01.2025 bis 31.12.2025", "Details siehe Folgeseiten."]
    p2 = ["Abrechnungsbetrag Wasser 2025",
          "Frischwasser: 96 m3 zu 2,10 EUR/m3 = 201,60 EUR (fiktiv)",
          "Abwasser: 96 m3 zu 1,05 EUR/m3 = 100,80 EUR (fiktiv)",
          "Grundgebuehr: 10,05 EUR (fiktiv)", "Gesamtbetrag Wasser 2025: 312,45 EUR",
          "Gezahlte Abschlaege: 300,00 EUR", "Nachzahlung: 12,45 EUR"]
    p3 = ["Hinweise", "Die Nachzahlung wird in 14 Tagen faellig (fiktiv).",
          "Zaehlernummer W-123456 (fiktiv). Alle Angaben sind frei erfunden."]
    return _pdf("Wasserabrechnung 2025", [p1, p2, p3])


def _car() -> bytes:
    p1 = ["Werkstattrechnung Kfz 2025", "Fiktive Autowerkstatt Beispiel GmbH, Schraubenweg 7, 00000 Musterstadt",
          "Kunde: Erika Mustermann (fiktiv), Fahrzeug: Beispielwagen 1.6, Kennzeichen XX-AB 123 (fiktiv)",
          "Rechnungsdatum: 12.06.2025, Kilometerstand: 84.200 km (fiktiv)"]
    p2 = ["Rechnungspositionen und Gesamtbetrag",
          "Inspektion nach Herstellervorgabe: 289,00 EUR netto (fiktiv)",
          "Bremsbelaege vorn inkl. Einbau: 245,00 EUR netto (fiktiv)",
          "Motoroel und Filter: 78,50 EUR netto (fiktiv)", "Zwischensumme netto: 612,50 EUR",
          "Umsatzsteuer 19 Prozent: 116,38 EUR", "Rechnungsbetrag brutto: 728,88 EUR"]
    p3 = ["Garantie und Hinweise", "Auf die Arbeiten gewaehren wir 12 Monate Garantie (fiktiv).",
          "Naechste Hauptuntersuchung faellig: 06/2026 (fiktiv). Alle Angaben sind frei erfunden."]
    return _pdf("Werkstattrechnung Kfz 2025", [p1, p2, p3])


def generate_demo_documents() -> list[dict]:
    """Liste von {doc_key,title,filename,note,data}; Reihenfolge: Versionen je Dokument aufsteigend."""
    return [
        {"doc_key": "electricity2025", "title": "Stromabrechnung 2025 (fiktiv)",
         "filename": "demo_strom_2025_v1.pdf", "note": "Demo: Originalrechnung (fiktiv)", "data": _electricity(1)},
        {"doc_key": "electricity2025", "title": "Stromabrechnung 2025 (fiktiv)",
         "filename": "demo_strom_2025_v2_korrigiert.pdf", "note": "Demo: korrigierte Rechnung (fiktiv)",
         "data": _electricity(2)},
        {"doc_key": "water2025", "title": "Wasserabrechnung 2025 (fiktiv)",
         "filename": "demo_wasser_2025.pdf", "note": "Demo (fiktiv)", "data": _water()},
        {"doc_key": "car2025", "title": "Kfz-Werkstattrechnung 2025 (fiktiv)",
         "filename": "demo_kfz_rechnung_2025.pdf", "note": "Demo (fiktiv)", "data": _car()},
    ]


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo_output")
    out.mkdir(parents=True, exist_ok=True)
    for item in generate_demo_documents():
        (out / item["filename"]).write_bytes(item["data"])
        print(out / item["filename"])
