"""
gui/components/outputs/data_preparer.py
Map the raw UI data chunks to the input dicts of the core engine
(three_ps_lcca_core 2.1.1a5).

Values are passed as saved, with no defaults: a blank value reaches the
engine as None and the engine rejects it.

Core's sign rule: positive is a cost or an emission, negative is a credit,
a revenue or a removal of CO2. Core keeps every sign.
"""

import datetime

from three_ps_lcca_gui.gui.components.traffic_data.main import _HAS_PWR, _VEHICLES
from three_ps_lcca_gui.gui.components.utils.form_builder.percent_or_value import resolve_per_or_val


class DataPreparer:
    @staticmethod
    def _total_kgco2e(data: dict):
        """Initial construction emissions (material + transport + machinery), or None."""
        carbon = data.get("carbon_emission_data") or {}
        try:
            return sum(
                float(carbon[k]["total_kgCO2e"])
                for k in ("material_emissions_data", "transport_emissions_data",
                          "machinery_emissions_data")
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _construction_cost(data: dict):
        return (data.get("construction_work_data") or {}).get("grand_total")

    @staticmethod
    def _amount(chunk: dict, key: str, base):
        """The amount for one event: a % is turned into an amount of its base.

        per_or_val fields save {"type": "percent"|"value", "value": x}.
        None when it is blank or the base is missing.
        """
        return resolve_per_or_val((chunk or {}).get(key), base).amount

    @staticmethod
    def _rate_times(chunk: dict, rate_key: str, qty_key: str):
        """rate x quantity (e.g. rate per bearing x number of bearings); None when either is not saved."""
        rate, qty = (chunk or {}).get(rate_key), (chunk or {}).get(qty_key)
        return None if rate is None or qty is None else rate * qty

    @staticmethod
    def prepare_wpi(data: dict) -> dict:
        """The engine's wpi dict, or None when no WPI is chosen (the engine then says so)."""
        wpi_data = (data.get("traffic_and_road_data") or {}).get("wpi") or {}
        ratio = (wpi_data.get("data_snapshot") or {}).get("ratio")
        if not ratio:
            return None
        wpi = {"WPI": ratio}
        year = wpi_data.get("selected_profile_year")
        if year is not None:
            wpi["year"] = year
        return wpi

    @staticmethod
    def prepare_input(data: dict, analysis_period_years) -> tuple[bool, dict]:
        """(is_global, the engine's input dict)."""
        financial = data.get("financial_data")
        if financial is None:
            raise ValueError(
                "Financial Data is missing from the calculation inputs.\n"
                "Fill in the Financial Data page and try again."
            )
        bridge = data.get("bridge_data") or {}
        traffic = data.get("traffic_and_road_data") or {}
        carbon = data.get("carbon_emission_data") or {}
        maint = data.get("maintenance_data") or {}
        demol = data.get("demolition_data") or {}
        # End-of-life page totals: reuse and scrap as a value (positive = money
        # back), dumping as a cost (positive = money paid).
        eol_totals = data["end_of_life_data"]["route_totals"]
        reuse_value = eol_totals["reuse"]
        scrap_value = eol_totals["scrap"]
        dumping_cost = eol_totals["dumping"]
        mode = traffic.get("mode")
        if mode not in ("INDIA", "GLOBAL"):
            raise ValueError(
                "The traffic mode is not set.\n"
                "Open the Traffic Data page and try again."
            )
        is_global = mode == "GLOBAL"
        # Projects saved before rate x quantity have none of these keys
        if any(maint.get(k) is None for k in ("bearing_rate", "number_of_bearings",
                                               "expansion_joint_rate", "expansion_joint_length")):
            raise ValueError(
                "Bearing and expansion joint costs are not entered.\n"
                "Open the Maintenance page, enter the rates and quantities, and try again."
            )

        # Social cost of carbon only from the SCC tab, saved per kgCO2e; the engine takes it per tCO2e
        scc_per_kg = ((carbon.get("social_cost_data") or {}).get("result") or {}).get("cost_of_carbon_local")
        scc_per_t = None if scc_per_kg is None else float(scc_per_kg) * 1000

        cost = DataPreparer._construction_cost(data)
        kg = DataPreparer._total_kgco2e(data)
        amt = DataPreparer._amount

        input_data = {
            "general_parameters": {
                "service_life_years": bridge.get("design_life"),
                "analysis_period_years": analysis_period_years,
                "discount_rate_percent": financial.get("discount_rate"),
                "inflation_rate_percent": financial.get("inflation_rate"),
                "interest_rate_percent": financial.get("interest_rate"),
                "investment_ratio": financial.get("investment_ratio"),
                "social_cost_of_carbon_per_tco2e": scc_per_t,
                "construction_period_months": bridge.get("duration_construction_months"),
                "use_global_road_user_calculations": is_global,
            },
            # Construction; core uses the same values for each reconstruction
            "initial_stage": {
                "construction": {
                    "cost": cost,
                    "emissions_in_kgCO2e": kg,
                },
            },
            "use_stage": {
                "routine": {
                    "inspection": {
                        "cost_per_inspection": amt(maint, "routine_inspection_cost", cost),
                        "interval_in_years": maint.get("routine_inspection_freq"),
                    },
                    "maintenance": {
                        "cost_per_maintenance": amt(maint, "periodic_maintenance_cost", cost),
                        "kgCO2e_per_maintenance": amt(maint, "periodic_maintenance_carbon_cost", kg),
                        "interval_in_years": maint.get("periodic_maintenance_freq"),
                    },
                },
                "major": {
                    "inspection": {
                        "cost_per_inspection": amt(maint, "major_inspection_cost", cost),
                        "interval_in_years": maint.get("major_inspection_freq"),
                    },
                    "repair": {
                        "cost_per_repair": amt(maint, "major_repair_cost", cost),
                        "kgCO2e_per_repair": amt(maint, "major_repair_carbon_cost", kg),
                        "interval_in_years": maint.get("major_repair_freq"),
                        "duration_in_months": maint.get("major_repair_duration"),
                    },
                },
                "replacement_of_bearings": {
                    "cost_per_replacement": DataPreparer._rate_times(maint, "bearing_rate", "number_of_bearings"),
                    "interval_in_years": maint.get("bearing_replacement_freq"),
                    "duration_in_days": maint.get("bearing_replacement_duration"),
                },
                "replacement_of_expansion_joints": {
                    "cost_per_replacement": DataPreparer._rate_times(maint, "expansion_joint_rate", "expansion_joint_length"),
                    "interval_in_years": maint.get("expansion_joint_replacement_freq"),
                    "duration_in_days": maint.get("expansion_joint_replacement_duration"),
                },
            },
            # 2026-12-21: Demolition and disposal vs the End-of-life routes.
            # Demolition is taking the bridge down; disposal here means only
            # clearing the site. Dumping is a separate step, not a double count:
            # the municipal corporation takes the material to the dumping yard.
            # Reuse, scrap and dumping carry no carbon emissions for now, so their
            # kgCO2e is sent to core as 0, and the final table and the output page
            # show no carbon for them.
            # Core applies all four at every demolition: before each reconstruction
            # and at the final one.
            # Core takes every route as a cost (positive = paid, negative = credit),
            # so reuse and scrap are sent with their sign flipped and dumping as is.
            # A negative rate on the page carries through: a reuse or scrap that
            # costs money reaches core as a positive cost, a dumping that earns
            # money as a negative one.
            # 2026-12-21: total LCC = ... - reuse - scrap + dumping. Core's reuse_cost
            # and scrap_cost come back negative and dumping_cost positive, so every
            # output just adds them up; never flip them again.
            "end_of_life": {
                "demolition": {
                    "cost": amt(demol, "demolition_cost_pct", cost),
                    "emissions_in_kgCO2e": amt(demol, "demolition_carbon_cost_pct", kg),
                    "duration_in_months": demol.get("demolition_duration"),
                },
                "reuse": {
                    "cost": -reuse_value,
                    "emissions_in_kgCO2e": 0,  # 2026-12-21: no carbon yet
                },
                "scrap": {
                    "cost": -scrap_value,
                    "emissions_in_kgCO2e": 0,  # 2026-12-21: no carbon yet
                },
                "dumping": {
                    "cost": dumping_cost,
                    "emissions_in_kgCO2e": 0,  # 2026-12-21: no carbon yet
                },
            },
        }

        # The diversion tab's mode follows the traffic mode: INDIA calculates, GLOBAL is entered directly
        diversion = carbon.get("diversion_emissions") or {}
        expected = "Enter Directly" if is_global else "Calculate by Vehicle"
        if diversion.get("mode") != expected:
            raise ValueError(
                "The traffic diversion emissions do not match the traffic mode.\n"
                "Open the Carbon Emission page, traffic diversion tab, and try again."
            )
        if is_global:
            kg_per_day = (diversion.get("direct_entry") or {}).get("total_direct_emissions")
            input_data["daily_road_user_cost_with_vehicular_emissions"] = {
                "total_daily_ruc": (traffic.get("global_entry") or {}).get("road_user_cost_per_day"),
                "total_carbon_emission": {"total_emission_kgCO2e": kg_per_day},
            }
            return True, input_data

        peak = traffic.get("peak_hour_distribution")
        factors = diversion.get("emission_factors") or {}
        vehicle_data = {}
        for key, _ in _VEHICLES:
            v = (traffic.get("vehicle_data") or {}).get(key) or {}
            vehicle_data[key] = {
                "vehicles_per_day": v.get("vehicles_per_day"),
                "kgCO2e_per_km": factors.get(key),
                "accident_share_percent": v.get("accident_percentage"),
            }
            if key in _HAS_PWR:
                vehicle_data[key]["power_weight_ratio"] = v.get("pwr")

        input_data["traffic_and_road_data"] = {
            "vehicle_data": vehicle_data,
            "accident_severity_distribution": {
                "minor_percent": traffic.get("severity_minor"),
                "major_percent": traffic.get("severity_major"),
                "fatal_percent": traffic.get("severity_fatal"),
            },
            "road_and_detour": {
                "alternate_road_lane_type": traffic.get("alternate_road_carriageway"),
                "carriage_width_in_m": traffic.get("carriage_width_in_m"),
                "road_roughness_mm_per_km": traffic.get("road_roughness_mm_per_km"),
                "road_rise_m_per_km": traffic.get("road_rise_m_per_km"),
                "road_fall_m_per_km": traffic.get("road_fall_m_per_km"),
                "additional_reroute_distance_km": traffic.get("additional_reroute_distance_km"),
                "additional_travel_time_min": traffic.get("additional_travel_time_min"),
                "crash_rate_accidents_per_million_road_km_per_day": traffic.get("crash_rate_accidents_per_million_km"),
                "work_zone_multiplier": traffic.get("work_zone_multiplier"),
                "peak_hour_traffic_fraction_per_hour": None if peak is None else list(peak.values()),
                "hourly_capacity": traffic.get("hourly_capacity"),
                "force_free_flow_off_peak": traffic.get("force_free_flow_off_peak"),
            },
        }
        return False, input_data

    @staticmethod
    def build_export_dict(all_data: dict, lcc_breakdown: dict, results: dict) -> dict:
        """
        Build the full export dict written to a .3ps file.

        Structure
        ---------
        {
          "format":      "3psLCCAFile",
          "version":     "1.0",
          "exported_at": "<ISO timestamp>",
          "inputs":  { ... },   # raw UI data from all pages
          "computed": { ... },  # the initial_stage block sent to core
          "results": { ... }    # core's "result" (run_full_lcc_analysis)
        }

        All values are sanitised to JSON-safe primitives.
        """
        def _sanitize(obj):
            """Recursively coerce non-JSON-serialisable values to primitives."""
            if obj is None or isinstance(obj, (bool, str)):
                return obj
            if isinstance(obj, float):
                return float(obj)
            if isinstance(obj, int):
                return int(obj)
            if isinstance(obj, dict):
                return {str(k): _sanitize(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [_sanitize(i) for i in obj]
            try:
                from dataclasses import asdict, fields
                fields(obj)
                return _sanitize(asdict(obj))
            except TypeError:
                pass
            try:
                return _sanitize(obj._asdict())
            except AttributeError:
                pass
            return str(obj)

        return {
            "format": "3psLCCAFile",
            "version": "1.0",
            "exported_at": datetime.datetime.now().isoformat(),
            "inputs": _sanitize(all_data),
            "computed": _sanitize(lcc_breakdown),
            "results": _sanitize(results),
        }
