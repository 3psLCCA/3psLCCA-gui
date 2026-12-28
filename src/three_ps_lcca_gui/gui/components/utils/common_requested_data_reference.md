# `common_requested_data` — Function Reference

> Every helper takes the window's controller first: `get_currency(self.controller)`.
> Schemas shown for chunks where docstrings are available.

---

## Generic

### `get_chunk(controller, chunk_name) -> dict`
The chunk as last saved: the engine returns staged data first, so a save not yet written to disk is included. A fresh dict on every call; `{}` for a chunk never saved. Raises RuntimeError when no project is open.

### `get_all_data(controller) -> dict`
Return all known chunks as a flat dict keyed by chunk name.

---

## general_info

### `get_general_info(controller) -> dict`
Return the general info chunk.

### `get_currency(controller) -> str`
Return the project currency (`general_info["project_currency"]`).

### `get_project_country(controller) -> str`
Return the project country string.

### `get_project_iso3(controller) -> str`
ISO3 code of the project country.

### `get_unit_system(controller) -> str`
`"metric"` or `"imperial"` (`general_info["unit_system"]`).

### `get_project_name(controller) -> str`
The project name from the project's version file (`engine.display_name`), the
only place it is kept; Rename changes it. `general_info` holds no name.

---

## bridge_data

### `get_bridge_data(controller) -> dict`

```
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
```

### `deck_area(bridge: dict | None) -> float`
Span × overall width (`carriageway_width`) in m² from a bridge data dict; 0 when either is not entered. Used for the cost per m² of bridge (Results card, Comparison cards, PDF results table).

### `get_analysis_period(controller) -> int | None`
Returns `analysis_period["analysis_period"]`.

---

## financial_data

### `get_financial_data(controller) -> dict`

```
{
    "discount_rate":           float,  # e.g. 6.7
    "discount_rate_source":    str,
    "inflation_rate":          float,  # e.g. 5.15
    "inflation_rate_source":   str,
    "interest_rate":           float,  # e.g. 7.75
    "interest_rate_source":    str,
    "investment_ratio":        float,  # e.g. 0.5
    "investment_ratio_source": str,
}
```

---

## maintenance_data

### `get_maintenance_data(controller) -> dict`

```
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
```

---

## traffic_and_road_data

### `get_traffic_and_road_data(controller) -> dict`
Schema not yet documented.

---

## Structural (foundation / sub-structure / super-structure / misc)

Read with `get_chunk(controller, "str_foundation")` (also `str_sub_structure`, `str_super_structure`, `str_misc`). All four have the same shape — component names as keys, each value a list of work items.

**Shared work item schema:**

```
{
    "<ComponentName>": [
        {
            "id": str,              # UUID
            "values": {
                "src_id":                              str | None,   # e.g. "12.01"
                "material_name":                       str,
                "quantity":                            float,
                "unit":                                str,          # e.g. "m3", "m"
                "unit_to_si":                          float,        # multiplier → SI base unit
                "rate":                                float,        # cost per unit
                "rate_source":                         str | None,   # e.g. "Bihar SOR"
                "carbon_emissions": {                                # None when carbon is off
                    "value":                           float | None, # kgCO₂e per unit
                    "unit":                            str | None,   # denominator only, e.g. "kg"
                    "cf":                              float | None, # how many unit in 1 material unit, e.g. 2400
                    "src":                             str | None,   # e.g. "ICE v3.0"
                },
                "scrap_rate":                          float | None, # % scrapped during construction
                "post_demolition_recovery_percentage": float | None, # 0–100
                "transport_kg_factor":                 float | None, # kg/m³ for transport calcs
            },
            "meta": {
                "created_on":    str,   # ISO 8601 datetime
                "modified_on":   str,   # ISO 8601 datetime
                "source":        str,   # "manual" | "db" | "excel" | "db_modified" | "excel_modified"
                "source_db_key": str,   # e.g. "INDIA/Bihar/Darbhanga-2025"; "" if not from DB
                "db_original":   dict,  # snapshot of the record as ingested
            },
            "state": {
                "in_trash":                   bool,        # soft-deleted
                "included_in_carbon_emission": bool | None, # None = not yet decided
                "included_in_recyclability":   bool,
                "allow_edit_checked":          bool,
                "carbon_conversion_confirmed": list | None, # [unit, carbon unit, carbon cf] the user confirmed
                                                            # on Material Emissions; holds while these match
            },
        },
        # ... more work items
    ],
    # ... more component groups
}
```

---

## transport_data

### `get_transport_data(controller) -> dict`
Schema not yet documented.

---

## machinery_emissions_data

### `get_machinery_emissions_data(controller) -> dict`

**Mode: `"detailed"`**
```
{
    "mode":         str,    # "detailed"
    "default_days": int,
    "detailed": {
        "rows": [
            {
                "name":   str,    # e.g. "Backhoe loader (JCB)"
                "source": str,    # "Diesel" | "Electricity (Grid)"
                "rate":   float,  # fuel/energy consumption rate
                "hrs":    float,  # hours per day
                "days":   int,    # number of days used
                "ef":     float,  # emission factor kgCO2e — 2.69 Diesel, 0.71 Grid
            },
            # ... more rows
        ]
    },
    "lumpsum":      dict,   # present but unused in this mode
    "remarks":      str,    # HTML-formatted rich text
    "total_kgCO2e": float,
}
```

**Mode: `"lumpsum"`**
```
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
```

---

## social_cost_data

### `get_social_cost_data(controller) -> dict`

```
{
    "source": "K. Ricke et al. (Country-Level)",
    "ricke": {
        "iso3": "AFG",
        "ssp": "SSP1 (Sustainability)",
        "rcp": "Closest RCP (Default)",
        "dmg_func": "BHM SR (Short Run)",
        "dmg_params": "Bootstrap (Full Uncertainty)",
        "climate_uncertainty": "Expected (Central Projections)",
        "discounting": "Growth-adjusted (prtp=1%, η=1.5)",
        "percentile": "50.0% (Central)",
        "usd_to_local_rate": 95.0,
        "cpi_ratio": 1.0
    },
    "custom": {
        "entered_value": 0.0,
        "currency": "INR",
        "unit": "INR/kgCO₂e"
    },
    "result": {
        "selected_mode": "K. Ricke et al. (Country-Level)",
        "cost_of_carbon_local": 4.469941721470338,
        "currency": "INR",
        "unit": "INR/kgCO₂e"
    }
}
```

---

## diversion_emissions

### `get_diversion_emissions_data(controller) -> dict`

**Mode: `"Calculate by Vehicle"`**
```
{
    "mode": str,    # "Calculate by Vehicle"
    "emission_factors": {
        "small_cars":   float,  # e.g. 0.103
        "big_cars":     float,  # e.g. 0.269
        "two_wheelers": float,  # e.g. 0.035
        "ordinary_buses":      float,  # e.g. 0.455
        "deluxe_buses":      float,  # e.g. 0.606
        "lcv":          float,  # e.g. 0.307
        "hcv":          float,  # e.g. 0.593
        "mcv":          float,  # e.g. 0.738
    },
    "total_calculated_emissions": float,  # e.g. 578.49
    "remarks":                    str,    # HTML-formatted rich text
}
```

**Mode: `"Enter Directly"`**
```
{
    "mode":                   str,    # "Enter Directly"
    "total_direct_emissions": float,  # e.g. 1000.0
    "remarks":                str,    # HTML-formatted rich text
}
```
