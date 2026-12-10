"""Transport emissions: a summary row per delivery (vehicle), then one table
per delivery listing its materials, trips and emissions."""
import math

from ..gui.components.utils.common_requested_data import get_chunk, get_transport_data
from ..gui.components.utils.definitions import STRUCTURE_CHUNKS
from .html_to_typst import format_remarks_typst
from .typst_helpers import DECIMAL_PLACES, EMDASH, num, s, simple_table

_R = "right"


def _material_index() -> dict:
    index = {}
    for chunk_id, category in STRUCTURE_CHUNKS:
        for component, items in (get_chunk(chunk_id) or {}).items():
            for item in items or []:
                if item.get("id"):
                    index[item["id"]] = {"item": item, "category": category}
    return index


def _material_entry(entry):
    if isinstance(entry, dict):
        return entry.get("uuid"), float(entry.get("kg_factor", 1.0) or 0)
    return entry, 1.0


def _delivery(entry: dict, mat_index: dict) -> tuple[list, float]:
    """Rows of the delivery's material table (Typst cells) and its total emission."""
    vehicle, route = entry.get("vehicle", {}), entry.get("route", {})
    capacity = float(vehicle.get("capacity", 0) or 0)
    gross = float(vehicle.get("gross_weight", 0) or 0)
    empty = float(vehicle.get("empty_weight", max(0.0, gross - capacity)) or 0)
    distance = float(route.get("distance_km", 0) or 0)
    ef = float(vehicle.get("emission_factor", 0) or 0)

    rows, total = [], 0.0
    for mat in entry.get("materials", []):
        uuid, kg_factor = _material_entry(mat)
        record = mat_index.get(uuid)
        if record is None:
            rows.append([s("Unknown"), s(""), num(None), num(None), num(None), num(0)])
            continue
        v = record["item"].get("values", {})
        if record["item"].get("state", {}).get("in_trash", False):
            rows.append([s(v.get("material_name", "")), s(record["category"]),
                         num(None), num(None), num(None), num(0)])
            continue
        qty_kg = float(v.get("quantity", 0) or 0) * kg_factor
        trips = math.ceil(qty_kg / 1000.0 / capacity) if capacity > 0 else 0
        emission = (gross + empty) * trips * distance * ef
        total += emission
        rows.append([s(v.get("material_name", "")), s(record["category"]), num(kg_factor),
                     num(qty_kg), num(trips), num(emission)])
    return rows, total


def transport_emissions_to_typst(controller=None) -> str:
    data = get_transport_data()
    mat_index = _material_index()

    summary, details = [], []
    entries = [e for e in data.get("vehicles", []) if not e.get("state", {}).get("in_trash", False)]
    for no, entry in enumerate(entries, 1):
        vehicle, route = entry.get("vehicle", {}), entry.get("route", {})
        rows, total = _delivery(entry, mat_index)
        name = (vehicle.get("name") or "").strip()
        origin = (route.get("origin") or "").strip()
        distance = float(route.get("distance_km", 0) or 0)
        summary.append([s(f"Delivery {no}"), s(name or EMDASH), s(origin), num(distance),
                        num(vehicle.get("capacity", 0)), num(vehicle.get("gross_weight", 0)),
                        num(vehicle.get("emission_factor", 0)), num(total)])
        if rows:
            where = origin or f"{distance:.{DECIMAL_PLACES}f} km"
            details.append(simple_table(
                ["Material", "Category", "(kg) Conversion Factor", "Quantity (kg)", "Trips",
                 "Emissions (kgCO₂e)"], rows,
                f"Delivery {no}{': ' + name if name else ''} — From {where}",
                f"tab:transport_emissions_{no}", aligns=["left", "left"] + [_R] * 4))

    parts = []
    if summary:
        parts.append(simple_table(
            ["Delivery", "Vehicle", "From-To", "Distance (km)", "Capacity (t)", "Gross Wt (t)",
             "Emission Factor", "Total Emissions (kgCO₂e)"], summary,
            "Transport Emissions: Summary by Vehicle", "tab:transport_emissions_summary",
            aligns=["left"] * 3 + [_R] * 5))
    parts += details
    parts.append(format_remarks_typst(data))
    return "\n\n".join(p for p in parts if p)
