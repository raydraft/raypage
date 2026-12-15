"""Source-bound numbers and checked calculations, without a model call."""

import json

import pytest

from backend import rag
from backend.evidence import mentions


def answer(text, *sources, operation=None, amounts=(), operands=None):
    rows = []
    refs = []
    for sid, source in enumerate(sources, 1):
        block, quote = source if isinstance(source, tuple) else (source, source)
        rows.append(
            dict(
                text=block,
                title="Kosten 911 EUR",
                version=1,
                document_id=str(sid),
                version_id=str(sid),
                is_latest=True,
                boxes="[]",
                page=1,
            )
        )
        refs.append(dict(id=sid, quote=quote))
    p = dict(text=text, sources=refs)
    if operation:
        values = operands if operands is not None else [dict(source=i, amount=a) for i, a in enumerate(amounts, 1)]
        p["calculations"] = [dict(operation=operation, values=values)]
    return rag._parse_answer(json.dumps({"paragraphs": [p]}), rows)


def accepted(result):
    """Quotes and numbers hold, so only the content check remains."""
    return [c["reason"] for c in result["checks"]] == ["unchecked"]


@pytest.mark.parametrize(
    "claim",
    [
        "Kosten: 1 EUR.",
        "Kosten: 911 EUR.",
        "Kosten: 95 EUR.",
        "Kosten: 99 EUR.",
        "Kosten: 2026 EUR.",
        "Kosten: 24 EUR.",
        "Verbrauch: 24 kWh.",
        "Verbrauch: 95 m³.",
        "Am 12.04.2026.",
        "Am 04.03.2026.",
        "Am 04.12.2025.",
        "Am 31.02.2026.",
        "Am 4. April 2026.",
        "Es waren 12 Mitglieder.",
    ],
)
def test_numbers_cannot_borrow_dates_metadata_identifiers_or_units(claim):
    source = "Am 04.12.2026 und 18.03.2025. Verbrauch 95 kWh, Preis W-99, Rechnung 24."
    assert not accepted(answer(claim, source))


@pytest.mark.parametrize("day", ["04.12.26", "4.12.2026", "4. Dezember 2026", "2026-12-04"])
def test_equivalent_dates(day):
    assert accepted(answer(f"Termin am {day}.", "Sitzung am 04.12.2026."))


def test_short_year_needs_century_evidence_and_range_requires_status():
    assert not accepted(answer("Am 04.12.2026.", "Historische Akte vom 04.12.26."))
    assert accepted(answer("Am 04.12.2026.", "Zeitraum 2000 bis 2099. Akte vom 04.12.26."))
    src = "Mitgliedschaft aktiv vom 01.01.2026 bis einschließlich 31.12.2026."
    assert accepted(answer("Am 13.12.2026 aktiv.", src))
    assert not accepted(answer("Am 13.12.2025 aktiv.", src))
    assert not accepted(answer("Am 13.12.2026 bezahlt.", src))


def test_occurrences_preserve_positions_and_typed_column_cells():
    text = "Einzel EUR\nBrutto EUR\n\n01\nSchrauben\n2 St.\n12,00\n24,00\n\nSumme 24,00 EUR."
    items = [v for v in mentions(text, document=True) if v.unit == "EUR" and v.value == 24]
    assert [text[i.start : i.end] for i in items] == ["24,00", "24,00 EUR"]
    assert accepted(answer("Das kostet 24 €.", text))
    assert not accepted(answer("Das kostet 24 €.", "Nummer der Akte\n24,00"))


@pytest.mark.parametrize(
    ("a", "b", "amounts", "result"),
    [
        ("3.200 kWh", "2.900 kWh", ("3200", "2900"), "6.100 kWh"),
        ("2,5 m³", "2 m3", ("2.5", "2"), "4,5 m³"),
        ("32 Cent je kWh", "30 Cent/kWh", ("32", "30"), "62 Cent/kWh"),
        ("0,10 EUR", "0,20 €", ("0.10", "0.20"), "0,30 EUR"),
        ("250 km", "35 km", ("250", "35"), "285 km"),
    ],
)
def test_original_amount_format_derives_units_from_quoted_values(a, b, amounts, result):
    r = answer(f"Zusammen {result}.", "Erster Wert " + a, "Zweiter Wert " + b,
               operation="sum", amounts=amounts)
    assert r["answer"].startswith(f"Zusammen {result}.\nBerechnung: ")
    assert len(r["citations"]) == 2


@pytest.mark.parametrize(
    "first,second,expected",
    [
        ("50", "70", "50,00 − 70,00 = -20,00 EUR"),
        ("70", "50", "70,00 − 50,00 = 20,00 EUR"),
    ],
)
def test_difference_keeps_order_and_never_generates_direction(first, second, expected):
    text = "Die Differenz beträgt 20 EUR."
    r = answer(text, f"Bescheid {first} EUR.", f"Prognose {second} EUR.",
               operation="subtract", amounts=(first, second))
    assert r["answer"] == f"{text}\nBerechnung: {expected}. [1] [2]"


def test_reversed_operands_preserve_the_models_comparison():
    text = "Der Bescheid liegt 20 EUR unter der Prognose."
    r = answer(text, "Bescheid 50 EUR.", "Prognose 70 EUR.", operation="subtract", amounts=("50", "70"))
    assert r["answer"].startswith(text + "\nBerechnung: 50,00 − 70,00 = -20,00 EUR")


def test_operands_must_be_unambiguous_and_in_the_paragraphs_quotes():
    a = "Arbeitspreis 15 EUR. Grundpreis 20 EUR."
    b = "Anderer Betrag 4 EUR."
    kw = dict(operation="sum", amounts=("20", "4"))
    assert accepted(answer("Gesamt 24 EUR.", a, b, **kw))
    assert not accepted(answer("Gesamt 24 EUR.", (a, "Arbeitspreis 15 EUR."), b, **kw))
    assert not accepted(answer("Gesamt 24 EUR.", "Kosten 20 EUR, Verbrauch 20 kWh.", b, **kw))
    assert not accepted(answer("Gesamt 24 EUR.", "Verbrauch 20 kWh", b, **kw))
    assert not accepted(answer("Gesamt 24 EUR.", "Verbrauch 20", b, **kw))
    assert not accepted(answer("Gesamt 24 kWh.", a, b, **kw))
    assert not accepted(answer("Gesamt 24 EUR.", a, operation="sum", amounts=("20", "4")))


@pytest.mark.parametrize("value", ["5", "50", "120", "700"])
@pytest.mark.parametrize("label", [
    "Gutschrift -", "Gutschrift - ", "Erstattung −", "Korrektur -", "Belastung -",
    "Korrektur {v} EUR und Gutschrift -",
])
def test_negative_or_ambiguous_values_cannot_inflate_totals(value, label):
    src = f"{label.format(v=value)}{value} EUR."
    r = answer(f"Summe {int(value) + 10} EUR.", src, "Rechnung 10 EUR.",
               operation="sum", amounts=(value, "10"))
    assert not accepted(r)


def test_only_explicit_debits_can_support_amounts_paid():
    a, b = "SEPA-Lastschrift\n- 52,80 EUR", "SEPA-Lastschrift\n- 10 EUR"
    kw = dict(operation="sum", amounts=("52.80", "10"))
    assert accepted(answer("Zusammen 62,80 EUR abgebucht.", a, b, **kw))
    assert not accepted(answer("Der Saldo ist 62,80 EUR.", a, b, **kw))
    assert not accepted(answer("Zusammen 62,80 EUR abgebucht.", a, "Gutschrift -10 EUR", **kw))


@pytest.mark.parametrize("claim", [
    "{result}", "{comparison}", "30 EUR und 99 €", "31 EUR", "-30 EUR", "30 kWh",
])
def test_no_placeholder_or_unverified_result(claim):
    r = answer(claim, "Rechnung A 10 €", "Rechnung B 20 €", operation="sum", amounts=("10", "20"))
    assert not accepted(r)


@pytest.mark.parametrize(("claim", "status", "reason", "equation"), [
    ("Zusammen 31 EUR.", "incorrect", "miscalculated", True),
    ("Zusammen -30 EUR.", "incorrect", "miscalculated", True),
    ("Zusammen 30 EUR und 99 €.", "unconfirmed", "numbers", True),
    ("Zusammen 30 kWh.", "unconfirmed", "numbers", False),
    ("Zusammen {result}.", "unconfirmed", "calculation", False),
])
def test_only_a_checked_calculation_with_another_result_is_incorrect(claim, status, reason, equation):
    r = answer(claim, "Rechnung A 10 €", "Rechnung B 20 €", operation="sum", amounts=("10", "20"))
    assert r["checks"] == [{"status": status, "reason": reason}]
    assert r["answer"].startswith(claim) and r["answer"].endswith(" [1] [2]")
    # A wrong result is shown next to the equation the application checked.
    assert ("\nBerechnung: 10,00 + 20,00 = 30,00 EUR." in r["answer"]) == equation


@pytest.mark.parametrize(
    "a,b,amounts,result",
    [
        ("12.50 CHF", "7.50 CHF", ("50", "50"), "100 CHF"),
        ("1,234.56 USD", "123.45 USD", ("56", "45"), "101 USD"),
        ("3,5 %", "2,5 %", ("3.5", "2.5"), "6 %"),
        ("10 °C", "20 °C", ("10", "20"), "30 °C"),
        ("2 ‰", "3 ‰", ("2", "3"), "5 ‰"),
        ("120 EUR/Monat", "120 EUR/Jahr", ("120", "120"), "240 EUR"),
    ],
)
def test_ambiguous_decimals_and_non_additive_units(a, b, amounts, result):
    r = answer(result, "Beleg A: " + a + ".", "Beleg B: " + b + ".", operation="sum", amounts=amounts)
    assert not accepted(r)


def test_bullets_are_not_debits_and_month_can_prove_year():
    r = answer("Summe 200 EUR.", "- 120,00 EUR Grundpreis", "- 80,00 EUR Arbeitspreis",
               operation="sum", amounts=("120", "80"))
    assert r["answer"].startswith("Summe 200 EUR.\nBerechnung: ")
    assert accepted(answer("Ab 2024: 85 EUR.", "Ab März 2024: 85 EUR."))
    assert accepted(answer("Ab Januar 2026.", "Ende 31.12.2025. Ab Januar keine Beiträge."))


def test_repetition_requires_separate_occurrences_or_explicit_schedule():
    p = "Von März bis einschließlich Mai 2026 ist jeweils am Monatsersten ein Abschlag von 95,00 EUR fällig."
    ops = [{"source": 1, "amount": "95"}] * 3
    assert accepted(answer("Summe 285 EUR.", p, operation="sum", operands=ops))
    assert not accepted(answer("Summe 190 EUR.", p, operation="sum", operands=ops[:2]))
    assert not accepted(answer("Summe 190 EUR.", "Kosten 95 EUR.", operation="sum", operands=ops[:2]))
    assert accepted(answer("Summe 190 EUR.", "A 95 EUR, B 95 EUR.", operation="sum", operands=ops[:2]))


@pytest.mark.parametrize("src", [
    "Gutschrift –50 EUR.", "Toleranz ±50 EUR.", "Toleranz +/- 50 EUR.", "Gutschrift 50,00 EUR-.",
])
def test_ambiguous_signs_never_become_positive_operands(src):
    r = answer("Summe 60 EUR.", src, "Rechnung 10 EUR.", operation="sum", amounts=("50", "10"))
    assert not accepted(r)


@pytest.mark.parametrize("rate", ["pro Quartal", "je Woche", "pro Person", "/Stück", "pro Palette"])
def test_periods_and_unrecognized_rates_do_not_become_plain_amounts(rate):
    r = answer("240 EUR", f"Beleg A: 120 EUR {rate}.", "Beleg B: 120 EUR.",
               operation="sum", amounts=("120", "120"))
    assert not accepted(r)


def test_one_time_fee_does_not_inherit_the_repetition_of_a_monthly_charge():
    src = "Von Januar bis Dezember 2026 monatlich 50,00 EUR Abschlag. Einmalige Gebühr 95,00 EUR."
    ops = [{"source": 1, "amount": "95"}] * 12
    assert not accepted(answer("Summe 1.140 EUR.", src, operation="sum", operands=ops))


def test_invalid_sum_cannot_be_authorized_by_a_coincidental_total():
    src = "Verbrauch 20 kWh. Rabatt 24 EUR."
    r = answer("Gesamt 24 EUR.", src, "Anderer Betrag 4 EUR.", operation="sum", amounts=("20", "4"))
    assert not accepted(r)


def test_model_equation_is_replaced_by_one_checked_equation():
    r = answer("Summe 45 EUR.\nBerechnung: 20 + 250 = 270 EUR.",
               "Position A 20 EUR.", "Position B 25 EUR.", operation="sum", amounts=("20", "25"))
    assert r["answer"] == "Summe 45 EUR.\nBerechnung: 20,00 + 25,00 = 45,00 EUR. [1] [2]"
