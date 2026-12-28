"""Every bundled SOR JSON in registry/material_database has the required fields.

Checks per file:
  1. The app's own schema check (material_catalog.check_integrity_by_path):
     all keys present, rate/conversion_factor numeric or null, component valid.
  2. The fields an SOR entry cannot do without have a value:
     name, unit and rate_src non-empty, rate a number.
  3. Every value has its type (devtools/material_json_check.py).
  4. carbon_emission_units_den is only the 'per' unit (kg), never a full
     unit with a <mass>CO₂ part (kgCO₂e/kg): the app adds kgCO₂e itself.
And once per run: dev_notes/material_database_summary.md is rewritten.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from three_ps_lcca_gui.faults import AppError, AppFault
from three_ps_lcca_gui.gui.components.structure.registry import material_catalog
from three_ps_lcca_gui.gui.components.utils.unit_resolver import has_co2_label

DB_ROOT = Path(material_catalog.__file__).parent / "material_database"
FILES = sorted(DB_ROOT.rglob("*.json"))
REQUIRED_TEXT = ("name", "unit", "rate_src")


def _load_json_check():
    path = Path(__file__).resolve().parent.parent / "devtools" / "material_json_check.py"
    spec = importlib.util.spec_from_file_location("_material_json_check", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod      # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


json_check = _load_json_check()


def _ids(paths):
    return [p.relative_to(DB_ROOT).as_posix() for p in paths]


def test_database_files_found():
    assert FILES, f"no JSON files under {DB_ROOT}"


def test_shipped_catalog_is_current():
    """The bundled material_catalog.json must match SCHEMA_VERSION and list
    every database file. Otherwise the installed app rebuilds it inside the
    install folder, which is read-only for an all-users install, and fails.
    Fix: run material_catalog.build_registry() and commit the result."""
    manifest = json.loads(Path(material_catalog.CATALOG_MANIFEST_PATH).read_text(encoding="utf-8"))
    meta = manifest["_meta"]
    assert meta["schema_version"] == material_catalog.SCHEMA_VERSION
    assert meta["total_files"] == len(FILES)


@pytest.mark.parametrize("path", FILES, ids=_ids(FILES))
def test_schema(path):
    report = material_catalog.check_integrity_by_path(str(path))
    assert report["status"] == "OK", "\n".join(report["errors"][:20])


@pytest.mark.parametrize("path", FILES, ids=_ids(FILES))
def test_required_values(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = []
    for sheet in data:
        for i, item in enumerate(sheet.get("data", [])):
            ref = f"{sheet.get('sheetName', '?')}[{i}] {item.get('src_id', '')} {item.get('name', '?')!r}"
            for key in REQUIRED_TEXT:
                val = item.get(key)
                if not isinstance(val, str) or not val.strip():
                    problems.append(f"{ref}: empty '{key}'")
            rate = item.get("rate")
            if isinstance(rate, bool) or not isinstance(rate, (int, float)):
                problems.append(f"{ref}: rate is {rate!r}")
    assert not problems, f"{len(problems)} problem(s):\n" + "\n".join(problems[:20])


@pytest.mark.parametrize("path", FILES, ids=_ids(FILES))
def test_carbon_den_has_no_co2(path):
    """The den is the 'per' unit only: 'kg', not 'kgCO₂e/kg' or 'kgCO₂/kg'.
    A CO₂ part makes it an unknown unit, so its conversion factor is lost."""
    data = json.loads(path.read_text(encoding="utf-8"))
    problems = []
    for sheet in data:
        for i, item in enumerate(sheet.get("data", [])):
            den = item.get("carbon_emission_units_den")
            if isinstance(den, str) and has_co2_label(den):
                problems.append(f"{sheet.get('sheetName', '?')}[{i}] {item.get('src_id', '')} "
                                f"{item.get('name', '?')!r}: den {den!r}")
    assert not problems, f"{len(problems)} den(s) with CO₂:\n" + "\n".join(problems[:20])


@pytest.mark.parametrize("path", FILES, ids=_ids(FILES))
def test_types(path):
    """Types as in devtools/material_json_check.py, e.g. rate a number >= 0,
    carbon_emission a number >= 0 or null, carbon units and source given
    whenever carbon_emission is."""
    s = json_check.check_file(path)
    assert not s.read_error, s.read_error
    assert not s.problems, f"{len(s.problems)} problem(s):\n" + "\n".join(s.problems[:20])


XLSX_WITH_JSON = [p.with_suffix(".xlsx") for p in FILES if p.with_suffix(".xlsx").exists()]


@pytest.mark.parametrize("xlsx", XLSX_WITH_JSON, ids=_ids(XLSX_WITH_JSON))
def test_json_matches_excel_counts(xlsx):
    """The JSON has as many materials, and as many carbon emission values, as
    a count taken straight from its .xlsx (formula text read as a value).
    Catches values lost in conversion, e.g. formulas with no stored answer
    turning into null."""
    s = json_check.check_file(xlsx.with_suffix(".json"))
    diff = json_check.compare_with_excel(s)
    assert not diff, "; ".join(diff)


def test_write_summary():
    """Writes dev_notes/material_database_summary.md (materials, materials
    without emission, type problems, Excel files without JSON)."""
    results, out = json_check.write_summary()
    text = out.read_text(encoding="utf-8")
    assert len(results) == len(FILES)
    assert f"| Materials | {sum(r.materials for r in results)} |" in text


def test_missing_catalog_is_a_numbered_fault_not_a_rebuild(tmp_path):
    """The catalog ships with the app and is only read (the app folder is
    read-only in an all-users install): missing gives TPS-E101, no file written."""
    path = tmp_path / "material_catalog.json"
    with pytest.raises(AppError) as err:
        material_catalog.get_registry(str(path))
    assert err.value.fault is AppFault.CATALOG_MISSING
    assert not path.exists()


def test_outdated_catalog_is_a_numbered_fault_not_a_rebuild(tmp_path):
    path = tmp_path / "material_catalog.json"
    old = json.dumps({"_meta": {"schema_version": material_catalog.SCHEMA_VERSION - 1}})
    path.write_text(old, encoding="utf-8")
    with pytest.raises(AppError) as err:
        material_catalog.get_registry(str(path))
    assert err.value.fault is AppFault.CATALOG_OUTDATED
    assert path.read_text(encoding="utf-8") == old

