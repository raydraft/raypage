"""Check model-supplied calculations against the current paragraph's citations."""

import re
from dataclasses import dataclass
from decimal import Decimal

from .evidence import Source, mentions, support


@dataclass(frozen=True)
class Operand:
    sid: int
    position: int
    value: Decimal
    unit: str


def _operand(spec, sources, used, text):
    if not isinstance(spec, dict):
        return None
    sid = spec.get("source")
    if isinstance(sid, str) and sid.isdecimal() and len(sid) < 6:
        sid = int(sid)
    src = sources.get(sid) if type(sid) is int else None
    raw = str(spec.get("amount"))
    if not src or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,6})?", raw):
        return None
    # The model's amount selects a cited occurrence. Its sign and unit must
    # be unambiguous in the source, even if the answer suggests a unit.
    amount = Decimal(raw)
    candidates = [
        v for v in src.values if v.kind == "quantity" and abs(v.value) == amount and src.quoted(v)
    ]
    if len({(v.unit, v.value) for v in candidates}) != 1:
        return None
    for v in candidates:
        if (sid, v.start) in used:
            continue
        if v.value < 0 and not src.describes_payment(v, text):
            continue
        return Operand(sid, v.start, abs(v.value), v.unit)
    return None


def _format(value, unit):
    digits = max(
        2 if unit.split("/")[0] in ("EUR", "USD", "GBP", "CHF") else 0,
        -value.normalize().as_tuple().exponent,
    )
    return f"{value:,.{digits}f}".translate(str.maketrans(",.", ".,"))


@dataclass(frozen=True)
class Calculation:
    operands: tuple[Operand, ...]
    operation: str

    @property
    def unit(self):
        return self.operands[0].unit

    @property
    def result(self):
        if self.operation == "sum":
            return sum(o.value for o in self.operands)
        return self.operands[0].value - self.operands[1].value

    def equation(self):
        op = " + " if self.operation == "sum" else " − "
        values = op.join(_format(o.value, self.unit) for o in self.operands)
        return f"Berechnung: {values} = {_format(self.result, self.unit)} {self.unit}."

    def supports(self, claim):
        # A difference may be stated as a magnitude. The equation retains
        # the original order and sign. Neither determines the prose's subject.
        return (
            claim.kind == "quantity"
            and claim.unit == self.unit
            and claim.value in (self.result, abs(self.result))
        )


def calculate(item, sources: dict[int, Source], text: str):
    if not isinstance(item, dict):
        return None
    operation = item.get("operation")
    values = item.get("values")
    if operation not in ("sum", "subtract") or not isinstance(values, list) or not 2 <= len(values) <= 20:
        return None
    if operation == "subtract" and len(values) != 2:
        return None
    operands = []
    versions = {}
    seen = set()
    for spec in values:
        operand = _operand(spec, sources, seen, text)
        if not operand:
            return None
        seen.add((operand.sid, operand.position))
        src = sources[operand.sid]
        if operation == "sum" and versions.setdefault(src.document, src.version) != src.version:
            return None
        operands.append(operand)
        if (
            operation == "sum"
            and len(operands) == 1
            and all(v == spec for v in values)
            and src.monthly_count(operand.position) == len(values)
        ):
            operands *= len(values)
            break
    unit = operands[0].unit
    if unit.split("/")[0] in ("%", "‰", "°C"):
        return None  # Percentage points and temperature differences need separate semantics.
    if any(v.unit != unit for v in operands) or item.get("unit", unit) != unit:
        return None
    return Calculation(tuple(operands), operation)


def grounded_text(text: str, items, sources: dict[int, Source]) -> tuple[str, str | None]:
    """Check direct claims and calculations. Return the text to display and, if
    its numbers are not established, why: "calculation", "numbers" or
    "miscalculated". Only independently checked equations are ever appended."""
    if "{" in text or "}" in text:
        return text, "calculation"  # A placeholder stands where a result belongs.
    if not isinstance(items, list) or len(items) > 5:
        return text, "calculation"
    # A model may repeat its equation after the answer. Once every calculation
    # is checked, display the independent equation and never this duplicate.
    stated = text.partition("\nBerechnung:")[0].strip() if items else text
    claims = list(mentions(stated))
    equations, unstated = [], []
    for item in items:
        calc = calculate(item, sources, stated)
        if not calc:
            # A coincidentally identical number elsewhere in the excerpt
            # cannot repair a calculation with unverified inputs.
            return text, "calculation"
        for v in claims:
            if calc.supports(v):
                equations.append(calc.equation())
                claims.remove(v)
                break
        else:
            unstated.append(calc)
    loose = [v for v in claims if not any(support(v, stated, s) for s in sources.values())]
    if not loose:
        return "\n".join([stated, *equations]), None
    # Checked operands yield another result than the one the text states.
    wrong = [c for c in unstated if any(v.kind == "quantity" and v.unit == c.unit for v in loose)]
    if wrong:
        return "\n".join([stated, *equations, *(c.equation() for c in wrong)]), "miscalculated"
    return "\n".join([stated, *equations]), "numbers"
