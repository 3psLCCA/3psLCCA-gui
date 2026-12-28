"""
Shared helpers for fetching commonly needed values from project chunks.

Every helper takes the controller of the project it reads: a page passes its
own self.controller, so each window reads only its own project.

    from ...components.utils.common_requested_data import get_currency, get_bridge_data
    currency = get_currency(self.controller)
    bridge   = get_bridge_data(self.controller)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus, SafeChunkEngine

from .countries_data import COUNTRIES, COUNTRY_TO_CODE, COUNTRY_TO_CURRENCY, CURRENCIES


# ── Known chunks ─────────────────────────────────────────────────────────────

_ALL_CHUNKS = [
    "general_info",
    "bridge_data",
    "financial_data",
    "maintenance_data",
    "demolition_data",
    "traffic_and_road_data",
    "str_foundation",
    "str_sub_structure",
    "str_super_structure",
    "str_misc",
    "transport_data",
    "machinery_emissions_data",
    "social_cost_data",
    "diversion_emissions",
]

# Every chunk the pages save into. The pages read each other's data
# (currency, units, traffic), so one lost chunk (saved, but no copy can be
# read) blocks the whole project: a page built on {} could crash, and its
# first save would write over the damaged files (CORE_UPDATE_TODO §7).
# They are also the inputs of an analysis (input_fingerprint).
PROJECT_CHUNKS = (
    "general_info", "bridge_data", "str_component_registry", "str_foundation",
    "str_sub_structure", "str_super_structure", "str_misc", "transport_data",
    "traffic_and_road_data", "financial_data", "machinery_emissions_data",
    "diversion_emissions", "social_cost_data", "maintenance_data", "demolition_data",
)

# Project statuses (SafeChunkEngine.project_status) never compared: the last
# session did not close cleanly, or version.json can't be read. Opening the
# project recovers it and calculates again.
NOT_COMPARABLE = ("crashed", "corrupted")


# ── Generic ───────────────────────────────────────────────────────────────────

def get_chunk(controller, chunk_name: str) -> dict:
    """Return a chunk as last saved, including saves not yet written to disk."""
    return controller.get_chunk(chunk_name)


def input_fingerprint(project_path) -> str | None:
    """A hash of every input chunk as saved in the project folder, open or
    closed (read_closed_chunk: wal.log, then the files); None when one is
    lost. The comparison cache keeps the fingerprint of the inputs it was
    calculated from: a different one means the inputs changed since (edited
    or restored files), so its results are stale."""
    h = hashlib.sha256()
    for name in PROJECT_CHUNKS:
        read = SafeChunkEngine.read_closed_chunk(Path(project_path), name)
        if read["status"] is ChunkStatus.LOST:
            return None
        h.update(json.dumps([name, read["data"]], sort_keys=True).encode("utf-8"))
    return h.hexdigest()


def get_all_data(controller) -> dict:
    """Return all known chunks as a flat dict keyed by chunk name."""
    return {name: get_chunk(controller, name) for name in _ALL_CHUNKS}


# ── project name ──────────────────────────────────────────────────────────────

def get_project_name(controller) -> str:
    """The project's name from its version file, the only place it is kept;
    Rename changes it. general_info holds no name."""
    return controller.engine.display_name


# ── general_info ──────────────────────────────────────────────────────────────
# Every page reads currency, country or units from general_info. If that chunk
# is missing or blank (its files and manifest.json deleted), these readers fall
# back so the pages still work; they only read, nothing is written or repaired.
# Last resort: the New Project dialog's first choices.

def get_general_info(controller) -> dict:
    return get_chunk(controller, "general_info")


def get_currency(controller) -> str:
    """general_info, else the currency of the project country."""
    return (get_general_info(controller).get("project_currency")
            or COUNTRY_TO_CURRENCY.get(get_project_country(controller), CURRENCIES[0]))


def get_project_country(controller) -> str:
    """general_info, else Bridge Data (it saves the country too), else the default."""
    return (get_general_info(controller).get("project_country")
            or get_bridge_data(controller).get("project_country")
            or COUNTRIES[0])


def get_project_iso3(controller) -> str:
    """Return the ISO3 code for the project country, or '' if not found."""
    country = get_project_country(controller)
    return COUNTRY_TO_CODE.get(country.upper(), "")


def get_unit_system(controller) -> str:
    """"metric" or "imperial", chosen when the project was created (lower case,
    whatever was saved); "metric" when none is saved, the only one offered."""
    return (get_general_info(controller).get("unit_system") or "metric").lower()



# ── bridge_data ───────────────────────────────────────────────────────────────

def get_bridge_data(controller) -> dict:
    """Return the bridge data chunk.

    Expected schema::

        {
            "bridge_name":                  str,    # e.g. "Mumbai Project"
            "user_agency":                  str,
            "project_country":              str,
            "location":                     str,
            "bridge_type":                  str,    # e.g. "Girder"
            "span":                         float,
            "carriageway_width":            float,  # overall width of the bridge
            "num_lanes":                    int,
            "vehicle_path_direction":       str,    # e.g. "One Way"
            "footpath":                     str,    # e.g. "No footpath"
            "design_life":                  int,    # e.g. 75
            "analysis_period":              int,    # e.g. 100
            "year_of_construction":         int,    # e.g. 2026
            "duration_construction_months": float,  # e.g. 5.2
        }
    """
    return get_chunk(controller, "bridge_data")


def deck_area(bridge: dict | None) -> float:
    """Span x overall width in m2; 0 when either is not entered.
    The overall width is saved under the older key ``carriageway_width``."""
    bridge = bridge or {}
    return float(bridge.get("span") or 0) * float(bridge.get("carriageway_width") or 0)


def get_analysis_period(controller) -> int | None:
    # Saved on the Bridge Data page
    val = get_bridge_data(controller).get("analysis_period")
    return int(val) if val is not None else None


# ── financial_data ────────────────────────────────────────────────────────────

def get_financial_data(controller) -> dict:
    """Return the financial data chunk.

    Expected schema::

        {
            "discount_rate":         float,  # e.g. 6.7
            "discount_rate_source":  str,
            "inflation_rate":        float,  # e.g. 5.15
            "inflation_rate_source": str,
            "interest_rate":         float,  # e.g. 7.75
            "interest_rate_source":  str,
            "investment_ratio":      float,  # e.g. 0.5
            "investment_ratio_source": str,
        }
    """
    return get_chunk(controller, "financial_data")


# ── maintenance_data ──────────────────────────────────────────────────────────

def get_maintenance_data(controller) -> dict:
    """Return the maintenance data chunk.

    Expected schema::

        {
            "routine_inspection_cost":          float,  # % of construction cost, e.g. 0.1
            "routine_inspection_freq":          int,    # years, e.g. 1
            "periodic_maintenance_cost":        float,  # % of construction cost, e.g. 0.6
            "periodic_maintenance_carbon_cost": float,  # % of construction carbon cost, e.g. 0.55
            "periodic_maintenance_freq":        int,    # years, e.g. 5
            "major_inspection_cost":            float,  # % of construction cost, e.g. 0.5
            "major_inspection_freq":            int,    # years, e.g. 5
            "major_repair_cost":                float,  # % of construction cost, e.g. 10.0
            "major_repair_carbon_cost":         float,  # % of construction carbon cost, e.g. 0.55
            "major_repair_freq":                int,    # years, e.g. 60
            "major_repair_duration":            int,    # months, e.g. 3
            "bearing_rate":                         float,  # currency per bearing (SOR)
            "number_of_bearings":                   int,
            "bearing_replacement_freq":             int,    # years, e.g. 25
            "bearing_replacement_duration":         int,    # days, e.g. 2
            "expansion_joint_rate":                 float,  # currency per running metre (SOR)
            "expansion_joint_length":               float,  # running metres
            "expansion_joint_replacement_freq":     int,    # years, e.g. 25
            "expansion_joint_replacement_duration": int,    # days, e.g. 2
        }
    """
    return get_chunk(controller, "maintenance_data")


# ── traffic_and_road_data ─────────────────────────────────────────────────────

def get_traffic_and_road_data(controller) -> dict:
    """Return the traffic and road data chunk.

    Expected schema::

        {
            "alternate_road_carriageway": str,    # e.g. "SL"
            "additional_reroute_distance_km": float,
            "mode":                      str,    # e.g. "India"
            "remarks":                   str,    # HTML-formatted rich text
            "vehicle_data": {
                "small_cars": {
                    "vehicles_per_day": int,
                    "accident_percentage": float,
                    "pwr": float,
                },
                # ... other vehicles
            },
            "peak_hour_distribution": {
                "peak_hour_1": float,
                # ... up to num_peak_hours
            },
            "num_peak_hours": int,
            "wpi": {
                "selected_profile_name": str,
                "data_snapshot": {
                    "base": dict,
                    "selected": dict,
                    "ratio": dict,
                }
            }
        }
    """
    return get_chunk(controller, "traffic_and_road_data")


# ── transport_data ────────────────────────────────────────────────────────────

def get_transport_data(controller) -> dict:
    return get_chunk(controller, "transport_data")


# ── machinery_emissions_data ──────────────────────────────────────────────────

def get_machinery_emissions_data(controller) -> dict:
    """Return the machinery emissions data chunk.

    The schema varies by ``mode``.

    **Mode: "detailed"**::

        {
            "mode":         str,    # "detailed"
            "default_days": int,    # e.g. 0
            "detailed": {
                "rows": [
                    {
                        "name":   str,    # e.g. "Backhoe loader (JCB)"
                        "source": str,    # e.g. "Diesel" | "Electricity (Grid)"
                        "rate":   float,  # fuel/energy consumption rate
                        "hrs":    float,  # hours per day
                        "days":   int,    # number of days used
                        "ef":     float,  # emission factor (kgCO2e), e.g. 2.66 for Diesel, 0.675 for Grid
                    },
                    # ... more rows
                ]
            },
            "lumpsum":      dict,   # present but unused in this mode
            "remarks":      str,    # HTML-formatted rich text
            "total_kgCO2e": float,  # e.g. 0.0
        }

    **Mode: "lumpsum"**::

        {
            "mode":         str,    # "lumpsum"
            "default_days": int,
            "detailed":     dict,   # present but unused in this mode
            "lumpsum": {
                "elec_consumption_per_day": float,  # kWh/day
                "elec_days":                int,
                "elec_ef":                  float,  # emission factor for electricity
                "fuel_consumption_per_day": float,  # litres/day
                "fuel_days":                int,
            },
            "remarks":      str,    # HTML-formatted rich text
            "total_kgCO2e": float,
        }
    """
    return get_chunk(controller, "machinery_emissions_data")


# ── social_cost_data ──────────────────────────────────────────────────────────

def get_social_cost_data(controller) -> dict:
    """Return the social cost data chunk.

    Expected schema::

        {
            "mode": str,           # e.g. "ricke" or "custom"
            "cost": float,
            "ricke": {
                "iso3":                  str,
                "ssp":                   str,
                "rcp":                   str,
                "dmg_func":              str,
                "dmg_params":            str,
                "climate_uncertainty":   str,
                "discounting":           str,
                "percentile":            str,
                "usd_to_local_rate":     float,
                "cpi_ratio":             float,
            },
            "custom": {
                "scc_value": float,
            },
        }
    """
    return get_chunk(controller, "social_cost_data")


# ── diversion_emissions ───────────────────────────────────────────────────────

def get_diversion_emissions_data(controller) -> dict:
    """Return the diversion emissions data chunk.

    The schema varies by ``mode``.

    **Mode: "Calculate by Vehicle"**::

        {
            "mode":                       str,    # "Calculate by Vehicle"
            "emission_factors": {
                "small_cars":             float,  # e.g. 0.103
                "big_cars":               float,  # e.g. 0.269
                "two_wheelers":           float,  # e.g. 0.035
                "ordinary_buses":                float,  # e.g. 0.455
                "deluxe_buses":                float,  # e.g. 0.606
                "lcv":                    float,  # e.g. 0.307
                "hcv":                    float,  # e.g. 0.593
                "mcv":                    float,  # e.g. 0.738
            },
            "total_calculated_emissions": float,  # e.g. 578.49
            "remarks":                    str,    # HTML-formatted rich text
        }

    **Mode: "Enter Directly"**::

        {
            "mode":                  str,    # "Enter Directly"
            "total_direct_emissions": float, # e.g. 1000.0
            "remarks":               str,    # HTML-formatted rich text
        }
    """
    return get_chunk(controller, "diversion_emissions")
