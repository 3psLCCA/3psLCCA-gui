"""
gui/components/utils/unit_resolver.py
======================================
Pure-dict unit analysis - mirrors the logic in material_dialog.py.

No SymPy dependency. All lookups use the same UNIT_TO_SI / UNIT_DIMENSION
tables from definitions.py that drive the MaterialDialog UI, so the two
subsystems can never diverge.

Public API:
    get_unit_info(code, custom_units=None)         -> (to_si, dimension)
    suggest_cf(mat_code, denom_code, ...)          -> float | None
    kinds_to_ask / cf_for_unit / answer_for_cf     -> one cf answer per kind
    cf_answers(values) / carbon_cf(values)         -> a material's saved answers / carbon's cf
    analyze_conversion_sympy(mat, denom, cf, ...)  -> dict  (main entry point)
"""

import re

from .definitions import UNIT_TO_SI, UNIT_DIMENSION, SI_BASE_UNITS, _all_units

# "<mass>CO₂e": the mass before a CO₂ / CO2 label with an optional "e", any case
_CO2_SUFFIX = re.compile(r"^(.+?)co[2₂]e?$", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Global custom-units cache
# Loaded once from custom_materials.db at startup (or on demand).
# All functions in this module consult this cache automatically so callers
# don't have to thread a custom_units list through every call.
# ---------------------------------------------------------------------------

_custom_units_cache: list[dict] = []


def load_custom_units() -> None:
    """(Re-)load all user-defined custom units from the DB into the cache.

    Call this once at app startup and again whenever the user adds/deletes
    a custom unit via the UI.
    """
    global _custom_units_cache
    try:
        from ..structure.registry.custom_material_db import CustomMaterialDB
        _custom_units_cache = CustomMaterialDB().list_custom_units()
    except Exception as exc:
        print(f"[unit_resolver] Could not load custom units: {exc}")
        _custom_units_cache = []


def get_custom_units() -> list[dict]:
    """Return the current in-process custom-units list."""
    return _custom_units_cache


def get_known_units() -> set[str]:
    """Return the full set of recognised unit codes (canonical + aliases + custom).

    Derived from UNIT_TO_SI, _UNIT_ALIASES, and the custom units cache so
    there is a single source of truth - no hardcoded lists elsewhere.
    """
    custom = {c["symbol"] for c in _custom_units_cache if c.get("symbol")}
    return set(UNIT_TO_SI.keys()) | set(_UNIT_ALIASES.keys()) | custom


# ---------------------------------------------------------------------------
# Aliases - normalise SOR / registry strings to canonical unit codes.
# Flattened from units.json at import time - no hardcoded entries here.
# Covers both simple codes (sqm, cum) and SOR strings (Sqm., M.T., Nos.)
# ---------------------------------------------------------------------------

def _build_aliases() -> dict[str, str]:
    """Return alias→canonical_code from every unit's aliases list in units.json."""
    result: dict[str, str] = {}
    for code, unit_data in _all_units.items():
        for alias in unit_data.get("aliases", []):
            key = alias.strip().lower()
            if key and key not in result:
                result[key] = code
    return result

_UNIT_ALIASES: dict[str, str] = _build_aliases()


# ---------------------------------------------------------------------------
# Core helper - (unit_to_si, kind) of a unit code; MaterialDialog uses it directly
# ---------------------------------------------------------------------------

def get_unit_info(
    code: str,
    custom_units: list | None = None,
) -> tuple[float | None, str | None]:
    """Return (to_si, dimension) for *code*.

    Handles simple, alias, and compound unit expressions.
    Returns (None, None) when the unit is completely unknown.

    Cases handled (in order):
      1. Empty / None                   → (None, None)
      2. Direct canonical registry hit  → UNIT_TO_SI / UNIT_DIMENSION
      3. Custom unit lookup             → global cache or caller-supplied list
      4. Alias normalisation            → e.g. sqm→m2, M.T.→tonne
      5. CO₂e label stripped            → kgCO₂e/kgCO2e → kg
      6. Power notation                 → m^2, kg^1  (base ** exp)
      7. Ratio (slash-separated)        → kg/mm, kgCO₂e/sqm, kg-mm/m-m^2
      8. Product (dash-separated)       → sqm-mm, kg-mm, m-m2-kg
    """
    # ── Case 1: empty ─────────────────────────────────────────────────────────
    if not code:
        return None, None

    # Normalize whitespace and repeated dashes so compound units are robust.
    # Step 1: strip outer whitespace.
    # Step 2: remove spaces around operators / and ^ (e.g. "kg / mm" → "kg/mm").
    # Step 3: replace remaining spaces with dash (e.g. "sqm mm" → "sqm-mm").
    # Step 4: collapse repeated dashes (e.g. "sqm - mm" → "sqm--mm" → "sqm-mm").
    code = code.strip()
    for _op in ("/", "^"):
        code = _op.join(p.strip() for p in code.split(_op))
    code = code.replace(" ", "-")
    while "--" in code:
        code = code.replace("--", "-")

    # ── Case 2: direct canonical registry ─────────────────────────────────────
    si_val = UNIT_TO_SI.get(code)
    dim = UNIT_DIMENSION.get(code)
    if si_val is not None:
        return si_val, dim

    # ── Case 3: custom units (global cache + caller-supplied list) ─────────────
    for source in (_custom_units_cache, custom_units or []):
        cu = next((c for c in source if c.get("symbol") == code), None)
        if cu:
            return float(cu.get("to_si", 1.0)), cu.get("dimension")

    # ── Case 4: alias normalisation (sqm→m2, Sqm.→m2, M.T.→tonne, …) ─────────
    alias = _UNIT_ALIASES.get(code.lower())
    if alias and alias != code:
        return get_unit_info(alias, custom_units)

    # ── Case 5: CO₂e label stripped (kgCO₂e → kg, tco2 → tonne) ──────────────
    # CO₂ or CO2, any case, "e" optional: the app counts every one as CO₂e
    co2 = _CO2_SUFFIX.match(code)
    if co2:
        return get_unit_info(co2.group(1), custom_units)

    # ── Case 6: power notation (m^2, kg^1) - no slash or dash ─────────────────
    if "^" in code and "/" not in code and "-" not in code:
        base, _, exp_str = code.partition("^")
        try:
            exp = float(exp_str)
            si, dim = get_unit_info(base.strip(), custom_units)
            if si is not None:
                return si ** exp, dim
        except (ValueError, TypeError):
            pass

    # ── Case 7: ratio - split on first "/" ─────────────────────────────────────
    # Numerator and denominator may themselves be products or power expressions.
    # e.g.  kg/mm  →  1.0 / 0.001 = 1000   (dim "Mass/Length")
    #       kg-mm/m-m^2  →  (1.0*0.001) / (1.0*1.0) = 0.001
    if "/" in code:
        num_str, _, den_str = code.partition("/")
        num_si, num_dim = get_unit_info(num_str.strip(), custom_units)
        den_si, den_dim = get_unit_info(den_str.strip(), custom_units)
        if num_si is not None and den_si is not None:
            combined_dim = (
                f"{num_dim}/{den_dim}" if num_dim and den_dim else None
            )
            return num_si / den_si, combined_dim
        return None, None

    # ── Case 8: product - dash-separated parts ─────────────────────────────────
    # Each part is resolved independently (may itself be a power expression).
    # e.g.  sqm-mm  →  1.0 * 0.001 = 0.001   (dim "Area*Length")
    #       kg-mm-m →  1.0 * 0.001 * 1.0 = 0.001
    if "-" in code:
        parts = [p.strip() for p in code.split("-") if p.strip()]
        total_si = 1.0
        dims: list[str] = []
        for part in parts:
            si, dim = get_unit_info(part, custom_units)
            if si is None:
                return None, None
            total_si *= si
            if dim and dim not in dims:
                dims.append(dim)
        return total_si, "*".join(dims) if dims else None

    return None, None


# ---------------------------------------------------------------------------
# CF suggestion - mirrors MaterialDialog._update_cf
# ---------------------------------------------------------------------------

def has_co2_label(text: str) -> bool:
    """True when *text* names CO₂ with any prefix (kgCO₂e, tCO2e, gCO2, CO₂;
    any case, ₂ or 2), e.g. a full emission unit where only the 'per' unit
    was expected."""
    return "co2" in (text or "").lower().replace("₂", "2")  # co2e too


def split_carbon_unit(text: str) -> tuple[float, str] | None:
    """A full emission unit '<mass>CO₂e/<per unit>' as (kg in its mass, per
    unit), e.g. 'tCO2/m3' -> (1000.0, 'm3'). The per unit is everything after
    the first '/'. None when the part before it is not exactly a mass with a
    CO₂ label (CO₂ or CO2, 'e' optional, any case)."""
    num, sep, den = (text or "").strip().partition("/")
    if not sep or not den.strip() or not has_co2_label(num):
        return None
    kg, dim = get_unit_info(num.strip())
    return (kg, den.strip()) if dim == "Mass" else None


def suggest_cf(
    mat_code: str,
    denom_code: str,
    custom_units: list | None = None,
) -> float | None:
    """Return the auto-suggested conversion factor, or None if not determinable.

    Logic identical to MaterialDialog._update_cf:
      • mat == denom      → 1.0  (hidden field in the UI)
      • same dimension    → mat_si / denom_si  (unit conversion)
      • different dims    → None  (user must supply a physical value, e.g. density)
    """
    if mat_code == denom_code:
        return 1.0

    mat_si, mat_dim = get_unit_info(mat_code, custom_units)
    denom_si, denom_dim = get_unit_info(denom_code, custom_units)

    if (mat_si is not None and denom_si is not None
            and mat_dim is not None and mat_dim == denom_dim):
        return mat_si / denom_si

    return None


# ---------------------------------------------------------------------------
# Conversion Factor - one question per kind of unit
# ---------------------------------------------------------------------------

def _ask_key(unit_code: str) -> tuple[str, str]:
    """(kind, ask_unit) for a unit that needs a conversion factor.

    A kind with an SI base unit (Mass -> kg) is asked once, in that base
    unit. A unit with no such kind (unknown or compound), or whose base unit
    the app doesn't list (Time -> s), is asked for itself.
    """
    _, dim = get_unit_info(unit_code)
    base = SI_BASE_UNITS.get(dim) if dim else None
    if base and get_unit_info(base)[0] is not None:
        return dim, base
    return unit_code, unit_code


def kinds_to_ask(mat_unit: str, units) -> dict[str, str]:
    """Kinds of unit the user must give a conversion factor for.

    *units* are the group units (carbon, reuse, scrap, dumping); empty ones
    are skipped. A unit needs asking only when suggest_cf cannot work it out
    (a different kind from *mat_unit*). Returns {kind: ask_unit}, in first-
    seen order, keyed by the answer key: the ask unit, which is one per kind,
    e.g. {"kg": "kg"} - ask "kg in 1 <mat_unit>".
    """
    asks: dict[str, str] = {}
    for u in units:
        if not u or suggest_cf(mat_unit, u) is not None:
            continue
        _, ask_unit = _ask_key(u)
        asks.setdefault(ask_unit, ask_unit)
    return asks


def cf_for_unit(mat_unit: str, unit: str, answers: dict) -> float | None:
    """The cf for one group: how many *unit* are in 1 *mat_unit*.

    Worked out by suggest_cf when it can; otherwise taken from *answers*
    ({ask_unit: value in ask_unit per 1 mat_unit}, keyed as kinds_to_ask
    returns) and scaled to *unit*, e.g. {"kg": 7850} -> 7.85 for unit "t".
    None when the kind is not answered.
    """
    auto = suggest_cf(mat_unit, unit)
    if auto is not None:
        return auto
    _, ask_unit = _ask_key(unit)
    value = answers.get(ask_unit)
    if value is None:
        return None
    if ask_unit == unit:
        return float(value)
    ask_si, _ = get_unit_info(ask_unit)
    unit_si, _ = get_unit_info(unit)
    return float(value) * ask_si / unit_si


def answer_for_cf(mat_unit: str, unit: str, cf) -> tuple[str, float | None] | None:
    """The reverse of cf_for_unit: (ask_unit, answer in ask_unit) for a cf,
    e.g. cf 7.85 for unit "t" -> ("kg", 7850). The answer is None when cf is
    blank or 0. None overall when the unit converts by itself (nothing to ask)."""
    if suggest_cf(mat_unit, unit) is not None:
        return None
    _, ask_unit = _ask_key(unit)
    try:
        cf = float(cf)
    except (TypeError, ValueError):
        return ask_unit, None
    if cf <= 0:
        return ask_unit, None
    if ask_unit == unit:
        return ask_unit, cf
    ask_si, _ = get_unit_info(ask_unit)
    unit_si, _ = get_unit_info(unit)
    return ask_unit, cf * unit_si / ask_si


def cf_answers(values: dict) -> dict:
    """The material's saved answers for its current unit; {} when none or stale."""
    return (values.get("cf") or {}).get(values.get("unit")) or {}


def carbon_cf(values: dict) -> float | None:
    """Carbon's cf: how many of its unit are in 1 material unit, from the
    saved answers. None when either unit is missing or the factor isn't
    given - never a silent 1."""
    unit = values.get("unit") or ""
    den = (values.get("carbon_emissions") or {}).get("unit") or ""
    return cf_for_unit(unit, den, cf_answers(values)) if unit and den else None


def eol_rate(values: dict, route: str) -> float | None:
    """An End-of-life route's rate per 1 material unit (the rate is saved per
    the route's own unit). None when there is no rate, or the factor between
    the units isn't given."""
    r = (values.get("end_of_life") or {}).get(route) or {}
    rate, unit, mat = r.get("rate"), r.get("unit") or "", values.get("unit") or ""
    if rate is None or not mat:
        return None
    cf = cf_for_unit(mat, unit or mat, cf_answers(values))
    return None if cf is None else float(rate) * cf


def eol_fields(values: dict) -> dict:
    """A material's End-of-life as flat fields {reuse_pct, reuse_rate, scrap_pct,
    scrap_rate, dumping_rate} (the Excel columns): shares as saved, rates per
    the material unit (None when blank or not convertible)."""
    routes = values.get("end_of_life") or {}
    return {
        "reuse_pct": (routes.get("reuse") or {}).get("percentage"),
        "reuse_rate": eol_rate(values, "reuse"),
        "scrap_pct": (routes.get("scrap") or {}).get("percentage"),
        "scrap_rate": eol_rate(values, "scrap"),
        "dumping_rate": eol_rate(values, "dumping"),
    }



# ---------------------------------------------------------------------------
# Main analysis - replaces the old SymPy-based analyze_conversion_sympy
# ---------------------------------------------------------------------------

def analyze_conversion_sympy(
    mat_unit: str,
    carbon_unit_denom: str,
    conv_factor,
    custom_units: list | None = None,
) -> dict:
    """Analyse whether *conv_factor* is plausible for the given unit pair.

    Returns a dict matching the original shape so all existing callers work:
        {
            "kg_factor":      float | None,
            "is_suspicious":  bool,
            "comment":        str,
            "debug_dim_match": bool,
        }

    Suspicion rules mirror MaterialDialog._update_cf / validate_and_accept:
      0. CF ≤ 0                  → always suspicious.
      1. Same unit code          → CF should be 1; flag if not.
      2. Same dimension, diff unit → expected CF = mat_si/denom_si; flag if >1% off.
      3. Material is Mass        → kg_factor = mat_si; flag if CF = 1 (placeholder).
      4. Denominator is Mass     → CF converts qty → mass; flag if CF = 1 (placeholder).
      5. Different non-mass dims → flag only if CF = 1 (likely placeholder).
      6. Unknown units           → string-equality fallback.
    """
    res = {
        "kg_factor": None,
        "is_suspicious": False,
        "comment": "",
        "debug_dim_match": False,
    }

    try:
        cf = float(conv_factor)
    except (TypeError, ValueError):
        cf = 0.0

    # ── Case 0: invalid CF ────────────────────────────────────────────────────
    if cf <= 0:
        res.update(is_suspicious=True, comment="CF must be positive.")
        return res

    mat_si, mat_dim = get_unit_info(mat_unit, custom_units)
    denom_si, denom_dim = get_unit_info(carbon_unit_denom, custom_units)

    res["debug_dim_match"] = (mat_dim is not None) and (mat_dim == denom_dim)

    # ── Case 6: unknown unit(s) - string-equality fallback ───────────────────
    if mat_si is None or denom_si is None:
        if mat_unit == carbon_unit_denom:
            res["comment"] = "Unknown unit, but units match by string."
        else:
            suspicious = abs(cf - 1.0) < 1e-6
            res.update(
                is_suspicious=suspicious,
                comment=(
                    "Unknown units; CF=1 may be a placeholder."
                    if suspicious
                    else "Unknown units; cannot verify CF."
                ),
            )
        return res

    # ── Case 1: identical unit codes ──────────────────────────────────────────
    if mat_unit == carbon_unit_denom:
        suspicious = abs(cf - 1.0) > 1e-6
        res.update(
            kg_factor=(mat_si if mat_dim == "Mass" else None),
            is_suspicious=suspicious,
            comment=(
                "Same unit - CF should be 1."
                if suspicious
                else "Same unit, CF=1 correct."
            ),
        )
        return res

    # ── Case 2: same dimension, different unit (e.g. tonne/kg, ft/m, m3/cft) ─
    if mat_dim == denom_dim:
        expected = mat_si / denom_si
        suspicious = abs(cf - expected) / max(abs(expected), 1e-12) > 0.01
        res.update(
            kg_factor=(mat_si if mat_dim == "Mass" else None),
            is_suspicious=suspicious,
            comment=(
                f"Same dimension ({mat_dim}); expected CF≈{expected:g}, got {cf:g}."
                if suspicious
                else f"Same dimension ({mat_dim}), CF={cf:g} matches expected {expected:g}."
            ),
        )
        return res

    # ── Case 3: material is mass (kg, tonne, …) ───────────────────────────────
    # The factor is per a non-mass unit here (same dimension was Case 2), so
    # CF converts mass → that unit; CF=1 is a placeholder, as in Cases 4 and 5.
    if mat_dim == "Mass":
        suspicious = abs(cf - 1.0) < 1e-6
        res.update(
            kg_factor=mat_si,
            is_suspicious=suspicious,
            comment=(
                f"Material already in mass; kg_factor={mat_si:g}."
                + (f" CF=1 from Mass to {denom_dim} may be a placeholder." if suspicious else "")
            ),
        )
        return res

    # ── Case 4: denominator is mass - CF converts material quantity → mass ────
    if denom_dim == "Mass":
        # 1 mat_unit = cf denom_units; 1 denom_unit = denom_si kg
        kg_factor = cf * denom_si
        suspicious = abs(cf - 1.0) < 1e-6
        res.update(
            kg_factor=kg_factor,
            is_suspicious=suspicious,
            comment=(
                f"CF converts {mat_dim} → mass; kg_factor={kg_factor:g}."
                + (" CF=1 may be a placeholder." if suspicious else "")
            ),
        )
        return res

    # ── Case 5: different non-mass dimensions (e.g. Volume → Length) ─────────
    suspicious = abs(cf - 1.0) < 1e-6
    res.update(
        is_suspicious=suspicious,
        comment=(
            f"Different dimensions ({mat_dim} → {denom_dim}); CF=1 likely a placeholder."
            if suspicious
            else f"Cross-dimension CF ({mat_dim} → {denom_dim}) = {cf:g}."
        ),
    )
    return res
