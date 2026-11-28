import re
import unicodedata
from collections import defaultdict
from decimal import Decimal


UNIT_ALIASES = {
    "cm": ("cm", "centimeter", "centimeters", "centimetre", "centimetres"),
    "mm": ("mm", "millimeter", "millimeters", "millimetre", "millimetres"),
    "m": ("m", "meter", "meters", "metre", "metres"),
    "km": ("km", "kilometer", "kilometers", "kilometre", "kilometres"),
    "g": ("g", "gram", "grams"),
    "kg": ("kg", "kilogram", "kilograms"),
    "mL": ("mL", "ml", "milliliter", "milliliters", "millilitre", "millilitres"),
    "L": ("L", "l", "liter", "liters", "litre", "litres"),
    "°C": ("°C", "° C", "degrees Celsius", "डिग्री सेल्सियस", "ডিগ্রি সেলসিয়াস"),
    "°F": ("°F", "° F", "degrees Fahrenheit"),
}

CANONICAL_UNIT = {
    alias: unit for unit, aliases in UNIT_ALIASES.items() for alias in aliases
}
UNIT_PATTERN = "|".join(
    re.escape(alias) for alias in sorted(CANONICAL_UNIT, key=len, reverse=True)
)
QUANTITY = re.compile(
    rf"(?<![\w.,+\-−])(?P<amount>[+\-−]?\d+(?:\.\d+)?)[ \t\u00a0]*"
    rf"(?P<unit>{UNIT_PATTERN})(?!\w)"
)


def quantities_by_amount(text):
    quantities = defaultdict(list)
    for match in QUANTITY.finditer(text):
        amount = "".join(
            str(unicodedata.decimal(char)) if char.isdecimal() else char
            for char in match["amount"]
        ).replace("−", "-")
        quantities[Decimal(amount)].append((CANONICAL_UNIT[match["unit"]], match))
    return quantities


def check_units(source, translation):
    original = quantities_by_amount(source)
    translated = quantities_by_amount(translation)
    flags = []

    for amount, source_matches in original.items():
        target_matches = translated.get(amount, [])
        if len(source_matches) != 1 or len(target_matches) != 1:
            continue

        expected_unit, source_match = source_matches[0]
        actual_unit, target_match = target_matches[0]
        if expected_unit == actual_unit:
            continue

        flags.append({
            "category": "number",
            "severity": "major",
            "field": "translation",
            "span": list(target_match.span("unit")),
            "evidence": (
                f"Source quantity {source_match[0]!r} became {target_match[0]!r}. "
                f"The unit changed from {expected_unit} to {actual_unit}."
            ),
            "check": "unit_preservation",
        })

    return flags