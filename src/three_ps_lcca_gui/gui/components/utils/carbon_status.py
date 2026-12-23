"""Whether a material counts in the carbon total, and if not, why.

One check for the Material Emissions page, the trash warning and the
structure report, so they always agree. Worked out from the item each
time; nothing is saved. No Qt.
"""
from .unit_resolver import analyze_conversion_sympy, carbon_cf

REASON_INCOMPLETE = "Incomplete Data"
REASON_SUSPICIOUS = "Suspicious Data"
REASON_EXCLUDED = "Manually Excluded"

BLANK = {None, ""}  # a stored field with no value

# unit analysis per (unit, carbon unit, cf): the same few pairs repeat
_analysis_cache: dict = {}


def cached_analysis(unit: str, carbon_denom: str, conv_factor) -> dict:
    key = (unit, carbon_denom, str(conv_factor))
    if key not in _analysis_cache:
        _analysis_cache[key] = analyze_conversion_sympy(unit, carbon_denom, conv_factor)
    return _analysis_cache[key]


def carbon_group(v: dict) -> dict:
    """The item's nested carbon_emissions group {value, unit, src}; {} when off."""
    return v.get("carbon_emissions") or {}


def cf_missing(v: dict) -> bool:
    """Both units are set but the factor between them isn't given."""
    return bool(v.get("unit") and carbon_group(v).get("unit")) and carbon_cf(v) is None


def is_carbon_valid(item) -> bool:
    """Valid when the carbon_emissions value is non-zero and its cf is known
    (a missing carbon unit is left to the unit check: Suspicious Data)."""
    v = item.get("values", {})
    if cf_missing(v):
        return False
    try:
        emission_raw = carbon_group(v).get("value")
        if emission_raw in BLANK:
            return False
        return float(emission_raw) != 0
    except (TypeError, ValueError):
        return False


def conversion_key(v: dict) -> list:
    """What a unit-conversion check looks at: [material unit, carbon unit,
    carbon's cf]. Saved as state.carbon_conversion_confirmed when the user
    confirms it, so the confirmation holds only while these stay the same,
    whichever page changes them."""
    return [v.get("unit") or "", carbon_group(v).get("unit") or "", carbon_cf(v)]


def is_conversion_confirmed(item) -> bool:
    """The user confirmed this very conversion (both units set)."""
    v = item.get("values", {})
    key = conversion_key(v)
    return bool(key[0] and key[1]) and item.get("state", {}).get("carbon_conversion_confirmed") == key


def carbon_reason(item) -> str:
    """"" when the item counts in the carbon total, else why it doesn't."""
    v = item.get("values", {})
    if not is_carbon_valid(item):
        return REASON_INCOMPLETE
    if cached_analysis(*conversion_key(v))["is_suspicious"] and not is_conversion_confirmed(item):
        return REASON_SUSPICIOUS
    if item.get("state", {}).get("included_in_carbon_emission") is not True:
        return REASON_EXCLUDED
    return ""
