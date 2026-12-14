"""Numeric evidence in German document excerpts. Offsets refer to the original text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_MONTHS = (
    "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".lower().split()
)
_MONTH = "|".join(_MONTHS)
_NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?"
# Match dates, identifiers and times before looking for scalar quantities. A date
# is never a bag of three independent numbers. Keep unknown centuries unknown.
_TOKEN = re.compile(
    rf"(?P<iso>\d{{4}}-\d{{1,2}}-\d{{1,2}})(?!\d)"
    rf"|(?P<day>\d{{1,2}})\.\s*(?P<month>\d{{1,2}}\.|(?:{_MONTH})\s+)\s*(?P<year>\d{{4}}|\d{{2}})(?!\d)"
    rf"|(?P<month_only>\b(?:{_MONTH}))\s+(?P<month_year>\d{{4}})(?!\d)"
    r"|(?P<code>\b[A-ZÄÖÜ]{1,10}[-/]\d+(?:[-/]\d+)*|\d{1,2}:\d{2}(?::\d{2})?)"
    r"|(?P<number>\d+(?:[.,'’]\d+)*)",
    re.I,
)
# Units are read at the number, including compound prices such as Cent je kWh.
# Never infer the currency from the requested result or a model default.
_UNIT = re.compile(
    r"[ \t\xa0]*(?P<unit>€|%|‰|°C|Euro|EUR|Cent|ct|CHF|USD|GBP|kWh|MWh|Wh|kW|MW|"
    r"kg|mg|km|cm|mm|ml|Liter|Stunden?|Std\.|Tagen?|Minuten?|Jahren?|Monaten?|"
    r"Personen|Kinder|Mitgliedschaften|Mitglieder|Stück|Prozent|m[²³23]|[glmhw])"
    r"(?:[ \t]*(?:/|je\b|pro\b)[ \t]*(?P<per>kWh|MWh|Wh|m[³3²2]|km|kg|Liter|Stunde|Jahr|Monat|Tag|"
    r"Quartal|Woche|Person|Stück)\b)?",
    re.I,
)
_ALIASES = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "ct": "Cent",
    "cent": "Cent",
    "m3": "m³",
    "m2": "m²",
    "prozent": "%",
    "liter": "l",
    "stunden": "h",
    "stunde": "h",
    "std.": "h",
    "tage": "Tag",
    "tagen": "Tag",
    "monate": "Monat",
    "monaten": "Monat",
    "jahre": "Jahr",
    "jahren": "Jahr",
}
for _symbol in (
    "CHF",
    "USD",
    "GBP",
    "kWh",
    "MWh",
    "Wh",
    "kW",
    "MW",
    "°C",
    "Personen",
    "Kinder",
    "Mitgliedschaften",
    "Mitglieder",
    "Stück",
    "Jahr",
    "Monat",
    "Tag",
    "Quartal",
    "Woche",
    "Person",
):
    _ALIASES[_symbol.lower()] = _symbol


def unit_name(unit):
    return _ALIASES.get(unit.lower(), unit.lower())


def starts_with_unit(text):
    m = _UNIT.match(text)
    return bool(m and (m.end() == len(text) or not text[m.end()].isalpha()))


@dataclass(frozen=True)
class Mention:
    kind: str
    value: Decimal | date | tuple | str | int
    start: int
    end: int
    unit: str = ""


def _calendar(match):
    if match["month_only"]:
        return "month", (int(match["month_year"]), _MONTHS.index(match["month_only"].lower()) + 1)
    if match["iso"]:
        year, month, day = map(int, match["iso"].split("-"))
    else:
        year, day = int(match["year"]), int(match["day"])
        token = match["month"].strip()
        month = int(token[:-1]) if token.endswith(".") else _MONTHS.index(token.lower()) + 1
        if len(match["year"]) == 2:
            date(2000 + year, month, day)  # Check the day without guessing the century.
            return "short_date", (year, month, day)
    return "date", date(year, month, day)


def _column_unit(text, start, end):
    """Only decimal cells below matching currency headings in the same table."""
    if not re.fullmatch(r"-?[\d.]+,\d{2}", text[start:end]):
        return ""
    if text[text.rfind("\n", 0, start) + 1 : start].strip("- \t") or text[end:].split("\n", 1)[0].strip():
        return ""
    lines = text[:start].splitlines()[-32:]
    headings = [re.fullmatch(r"(?:[a-zäöüß]+ +)?(EUR|USD|GBP|CHF)", line.strip(), re.I) for line in lines]
    units = [m[1].upper() for m in headings if m]
    if len(units) >= 2 and len(set(units)) == 1:
        return units[0]
    return ""


def mentions(text: str, *, document=False):
    """Preserve each occurrence, including repeated values and OCR word joins."""
    end = 0
    for m in _TOKEN.finditer(text):
        start = m.start()
        if start < end:
            continue
        end = m.end()
        if m["code"]:
            yield Mention("code", m[0].lower(), start, end)
        elif not m["number"]:
            try:
                kind, value = _calendar(m)
            except ValueError:
                kind, value = "invalid", m[0]
            yield Mention(kind, value, start, end)
        else:
            # Consume an entire punctuation-delimited token. Do not recover
            # the last two digits of a foreign decimal as a separate amount.
            if not re.fullmatch(_NUMBER, m[0]):
                kind = "invalid" if starts_with_unit(text[end:]) else "code"
                yield Mention(kind, m[0], start, end)
                continue
            amount = Decimal(m[0].replace(".", "").replace(",", "."))
            unit = ""
            suffix = _UNIT.match(text, end)
            if suffix:
                name = suffix["unit"]
                # Single letters in running text are not unit symbols. OCR can
                # fuse full words to the next word (e.g. "50Kindereingetragen").
                if (
                    suffix.end() == len(text)
                    or not text[suffix.end()].isalpha()
                    or name.lower() in ("kinder", "personen", "euro")
                ):
                    unit = unit_name(name)
                    if suffix["per"]:
                        unit += "/" + unit_name(suffix["per"])
                    end = suffix.end()
            if document and not unit:
                unit = _column_unit(text, start, end)
            if unit:
                prefix = text[max(0, start - 100) : start]
                # Never turn tolerances, trailing signs or unrecognised rates
                # into positive, freely additive amounts.
                if (
                    re.search(r"(?:[±–—]|\+\s*/?\s*[-−])[ \t]*$", prefix)
                    or re.match(r"[-−–](?!\w)|[ \t]*(?:/|je\b|pro\b)[ \t]*\w", text[end:], re.I)
                ):
                    yield Mention("invalid", text[start:end], start, end)
                    continue
                sign = re.search(r"(?<!\w)(?:−[ \t]*|-)$", prefix)
                # In a bank statement a spaced hyphen can indicate a debit.
                # Do not silently negate bullet lists or label separators.
                if not sign and re.search(
                    r"\b(?:Überweisung|Abbuchung|Lastschrift|Belastung|Gutschrift|Erstattung)\b", prefix, re.I
                ):
                    sign = re.search(r"(?<!\w)-[ \t]+$", prefix)
                if sign:
                    start -= len(sign[0])
                    amount = -amount
                yield Mention("quantity", amount, start, end, unit)
            elif re.fullmatch(r"(?:19|20)\d{2}", m[0]):
                yield Mention("year", int(m[0]), start, end)
            else:
                yield Mention("number", amount, start, end)


def spans(text, quote):
    # The citation checker has already verified the quote. Preserve the source
    # offsets even when the answer used different whitespace.
    pattern = r"\s+".join(map(re.escape, quote.split()))
    return tuple(m.span() for m in re.finditer(pattern, text, re.I)) if pattern else ()


@dataclass
class Source:
    sid: int
    text: str
    document: str
    version: str
    values: tuple[Mention, ...]
    quotes: tuple[tuple[int, int], ...]

    @classmethod
    def cited(cls, sid, row, quotes):
        text = row["text"]
        return cls(
            sid,
            text,
            row["document_id"],
            row["version_id"],
            tuple(mentions(text, document=True)),
            tuple(span for q in quotes for span in spans(text, q)),
        )

    def quoted(self, value):
        return any(a <= value.start and value.end <= b for a, b in self.quotes)

    def describes_payment(self, value, answer):
        """Only explicit outgoing transactions can support positive expenses."""
        if value.unit not in ("EUR", "USD", "GBP", "CHF"):
            return False
        prefix = self.text[max(0, value.start - 80) : value.start].rstrip()
        return bool(
            re.search(r"\b(?:Überweisung|Abbuchung|Lastschrift|Belastung)[: ]*$", prefix, re.I)
            and re.search(
                r"\b(?:überwiesen|überweisung|bezahlt|gezahlt|abgebucht|lastschrift|abbuchung)\b",
                answer,
                re.I,
            )
        )

    def monthly_count(self, position):
        """A single quoted monthly amount may recur over an explicit month range."""
        for a, b in self.quotes:
            if a <= position < b:
                period = re.search(
                    rf"\b({_MONTH})\s+bis\s+(?:einschließlich\s+)?({_MONTH})\s+\d{{4}}\b"
                    r"[^.!?\d]{0,80}\b(?:monatlich|Monatsersten)\b[^.!?\d]{0,80}$",
                    self.text[a:position],
                    re.I,
                )
                if period:
                    return _MONTHS.index(period[2].lower()) - _MONTHS.index(period[1].lower()) + 1
        return None


def _short_matches(short, full):
    return short == (full.year % 100, full.month, full.day)


def _date_support(claim, answer, src):
    """A date must match as a whole. A status may refer to a day inside a stated period."""
    for i, v in enumerate(src.values):
        if v.kind == claim.kind and v.value == claim.value:
            return v
        if v.kind == "month" and claim.kind == "year" and claim.value == v.value[0]:
            return v
        if v.kind == "date":
            if claim.kind == "short_date" and _short_matches(claim.value, v.value):
                return v
            if claim.kind == "year" and claim.value == v.value.year:
                return v
            if claim.kind == "month" and claim.value == (v.value.year, v.value.month):
                return v
            if (
                claim.kind == "month"
                and claim.value == (v.value.year + 1, 1)
                and (v.value.month, v.value.day) == (12, 31)
                and re.match(r"[.\s]*ab Januar\b(?!\s+\d)", src.text[v.end :], re.I)
            ):
                return v
            if claim.kind == "date" and i + 1 < len(src.values):
                nxt = src.values[i + 1]
                between = src.text[v.end : nxt.start].strip()
                if (
                    nxt.kind == "date"
                    and v.value < claim.value < nxt.value
                    and re.fullmatch(r"bis(?:\s+einschließlich)?|[–-]", between, re.I)
                    and re.search(r"\b(?:aktiv|gültig|Mitglied|Stand|Stichtag)\b", answer, re.I)
                ):
                    return v
        if v.kind == "short_date" and claim.kind == "date" and _short_matches(v.value, claim.value):
            # A historical archive can contain "26" in more than one century.
            century = claim.value.year // 100 * 100
            if re.search(rf"\b{century}\s+bis\s+{century + 99}\b", src.text):
                return v
    return None


def support(claim: Mention, answer: str, src: Source) -> Mention | None:
    if claim.kind == "invalid":
        return None
    if claim.kind in ("date", "short_date", "year", "month"):
        return _date_support(claim, answer, src)
    for v in src.values:
        if (
            v.kind == claim.kind == "quantity"
            and claim.value == v.value
            and claim.unit in (v.unit + "/Jahr", v.unit + "/Monat")
        ):
            period = claim.unit.split("/")[1]
            if re.search(rf"\b(?:je|pro) {period}\b", src.text[max(0, v.start - 24) : v.end + 24], re.I):
                return v
        if claim.kind == v.kind and claim.unit == v.unit:
            if claim.value == v.value:
                return v
            # A debit is commonly expressed as the positive expenditure.
            if (
                claim.kind == "quantity"
                and claim.value > 0
                and v.value == -claim.value
                and src.describes_payment(v, answer)
            ):
                return v
    return None
