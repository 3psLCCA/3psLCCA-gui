"""
gui/components/outputs/data_preparer.py
Map the raw UI data chunks to the input dicts of the core engine
(three_ps_lcca_core 2.1.1a5).

Values are passed as saved, with no defaults: a blank value reaches the
engine as None and the engine rejects it. Every page's data is read directly.

Core's sign rule: positive is a cost or an emission, negative is a credit,
a revenue or a removal of CO2. Core keeps every sign.
"""

import datetime

from three_ps_lcca_gui.gui.components.traffic_data.main import _HAS_PWR, _VEHICLES
from three_ps_lcca_gui.gui.components.utils.form_builder.percent_or_value import resolve_per_or_val


class DataPreparer:
    @staticmethod
    def _total_kgco2e(data: dict):
        """Initial construction emissions (material + transport + machinery)."""
        carbon = data["carbon_emission_data"]
        return sum(
            float(carbon[k]["total_kgCO2e"])
            for k in ("material_emissions_data", "transport_emissions_data",
                      "machinery_emissions_data")
        )

    @staticmethod
    def _construction_cost(data: dict):
        return data["construction_work_data"]["grand_total"]

    @staticmethod
    def _amount(chunk: dict, key: str, base):
        """The amount for one event: a % is turned into an amount of its base.

        per_or_val fields save {"type": "percent"|"value", "value": x}.
        None when it is blank or the base is missing.
        """
        return resolve_per_or_val(chunk.get(key), base).amount

    @staticmethod
    def _rate_times(chunk: dict, rate_key: str, qty_key: str):
        """rate x quantity (e.g. rate per bearing x number of bearings); None
        when either is blank, so the engine reports the missing input."""
        rate, qty = chunk.get(rate_key), chunk.get(qty_key)
        return None if rate is None or qty is None else rate * qty

    @staticmethod
    def prepare_wpi(data: dict) -> dict | None:
        """The engine's wpi dict, or None when no WPI is chosen (the engine then says so)."""
        wpi_data = data["traffic_and_road_data"]["wpi"]
        ratio = wpi_data["data_snapshot"]["ratio"]
        if not ratio:
            return None
        return {"WPI": ratio, "year": wpi_data["selected_profile_year"]}

    @staticmethod
    def prepare_input(data: dict, override_analysis_period=None) -> tuple[bool, dict]:
        """(is_global, the engine's input dict). The analysis period is Bridge
        Data's, unless the comparison gives its own (override_analysis_period)."""
        financial = data["financial_data"]
        bridge = data["bridge_data"]
        traffic = data["traffic_and_road_data"]
        carbon = data["carbon_emission_data"]
        maint = data["maintenance_data"]
        demol = data["demolition_data"]
        analysis_period_years = (bridge["analysis_period"] if override_analysis_period is None
                                 else override_analysis_period)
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

        # Social cost of carbon only from the SCC tab, saved per kgCO2e; the engine takes it per tCO2e
        scc_per_kg = carbon["social_cost_data"]["result"]["cost_of_carbon_local"]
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
        diversion = carbon["diversion_emissions"]
        expected = "Enter Directly" if is_global else "Calculate by Vehicle"
        if diversion.get("mode") != expected:
            raise ValueError(
                "The traffic diversion emissions do not match the traffic mode.\n"
                "Open the Carbon Emission page, traffic diversion tab, and try again."
            )
        if is_global:
            kg_per_day = diversion["direct_entry"]["total_direct_emissions"]
            input_data["daily_road_user_cost_with_vehicular_emissions"] = {
                "total_daily_ruc": traffic["global_entry"]["road_user_cost_per_day"],
                "total_carbon_emission": {"total_emission_kgCO2e": kg_per_day},
            }
            return True, input_data

        peak = traffic.get("peak_hour_distribution")
        factors = diversion["emission_factors"]
        vehicle_data = {}
        for key, _ in _VEHICLES:
            v = traffic["vehicle_data"][key]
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

        All values are JSON-safe; any other type raises TypeError.
        """
        def _sanitize(obj):
            """A JSON-safe copy: dict keys as text, tuples as lists. Any other
            type is a bug in the page that saved it, so it raises."""
            if obj is None or isinstance(obj, (bool, int, float, str)):
                return obj
            if isinstance(obj, dict):
                return {str(k): _sanitize(v) for k, v in obj.items()}
            if isinstance(obj, (list, tuple)):
                return [_sanitize(i) for i in obj]
            raise TypeError(f"Can't export a {type(obj).__name__} value: {obj!r}")

        return {
            "format": "3psLCCAFile",
            "version": "1.0",
            "exported_at": datetime.datetime.now().isoformat(),
            "inputs": _sanitize(all_data),
            "computed": _sanitize(lcc_breakdown),
            "results": _sanitize(results),
        }
