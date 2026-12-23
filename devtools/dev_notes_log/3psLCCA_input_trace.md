# Input trace: every user input, from the page to core

Date: 2026-12-23. Branch `update-core`, core `three_ps_lcca_core` 2.1.1a5.
Paths below are relative to `src/three_ps_lcca_gui/gui/components/` unless they start with `core/` (= `.venv/Lib/site-packages/three_ps_lcca_core/`).

Line numbers are as of this date. The negative emission factor fixes of the same day (dialog validator, `check_material`, formula preview, Material Emissions warnings) are already included.

How it was checked:
- **Ran**: one-off scripts (not kept in the repo). They called core with made-up inputs, built the dialog and pages offscreen with a fake in-memory controller, and read the shipped Ricke database. No project file was used.
- **Read**: everything else.

---

## 0. How data reaches core (applies to every page)

| Step | Where | What happens |
|---|---|---|
| Autosave | `base_widget.py:172` `_on_field_changed` | Every `build_form` field saves the whole page via `controller.save_chunk_data` (`project_controller.py:105`). That stages the chunk and emits `chunk_updated(name)`. |
| Pages that bypass it | `machinery_emissions.py:884`, `traffic_emissions.py:396`, Excel import (`excel_importer.py:1965`, `:1897`) | These call `engine.stage_update` directly, so no `chunk_updated` is emitted. |
| Validate | `outputs/outputs_page.py:1416` `run_validation` | Calls every page's `validate()` (or `validate_tabs()`). **An error blocks the run. A warning shows a "Proceed" button** (`outputs_page.py:1170-1201`). |
| Collect | `outputs_page.py:1446` `run_calculation` | `all_data[chunk] = page.get_data()["data"]`. This reads the **live widgets** (or a recompute from the structure chunks), not the saved chunk. |
| Map | `outputs/data_preparer.py:60` `prepare_input` | Values are passed as saved. A blank `per_or_val` becomes `None`, which core rejects. |
| Core | `core/inputs/input.py:50` `validate_input`, then `core/core/main.py:220` | Core collects every error and also returns `warnings`. |
| Core warnings | `outputs/calc_logic.py:40-45`, `outputs/comparison_page.py:404-409` | **`out["warnings"]` is never read: core's warnings are dropped.** |

Core's sign rule (`core/inputs/validate/stages.py:1-5`): positive is a cost or an emission, negative is a credit or a CO₂ removal, and core keeps every sign.

---

## 1. General Information (`global_info/main.py`, chunk `general_info`)

| Field | Required | Allowed values (check) | Saved as | Read by | Core | Issues |
|---|---|---|---|---|---|---|
| Project Name | yes (`:39`), blank = error (`validation_helpers.py:189`) | text | `project_name` | `get_project_name`, reports | no | - |
| Project Code, Description, Remarks | no | text | same keys | reports only | no | - |
| Assessor, Logo, Organisation name/address/country/email/phone | no | text; phone regex `form_builder.py:375`; logo is a compressed image (base64) | same keys | reports (title page) | no | Email has no format check. |
| Reviewer name/org/address/country/email/phone | no | as above | same keys | reports | no | - |
| Country | locked (`:192`) | set at project creation | `project_country` | `get_project_country`, Traffic mode (`traffic_data/main.py:921`), Ricke ISO3 | no (only picks the mode) | Bridge Data also keeps its own copy (`project_manager.py:89`). |
| Currency | locked | set at creation | `project_currency` | `get_currency`, every money label | no | - |
| Unit System | locked | `"metric"`/`"imperial"` from `new_project_dialog.py:156` | `unit_system` | `get_unit_system`, then `definitions.construction_units` (`definitions.py:85`) in MaterialDialog, Material Emissions edit, End-of-life edit, Excel import edit | no | **BUG 1 (ran):** `load_data_dict` (`:328`) shows "Metric" in the QLineEdit. Any later edit on this page saves `unit_system = "Metric"`. `construction_units("Metric")` then raises `KeyError`, so every MaterialDialog fails to open. |
| Material Suggestions | no | combo of SOR keys (`:333`) | `sor_database` (db_key, `:389`) | MaterialDialog suggestions | no | - |

---

## 2. Bridge Data (`bridge_data/main.py`, chunk `bridge_data`)

A spinbox with a `default` treats its **minimum as blank**: a required field left at its minimum is an error (`validation_helpers.py:193-200`). Warn rules are at `bridge_data/main.py:199`.

| Field | Required | Allowed values (check) | Saved as | Read by | Core key and behaviour | Issues |
|---|---|---|---|---|---|---|
| Name of the Bridge (`:35`) | no | text | `bridge_name` | report only | - | Saved, used only in reports. |
| Owner (`:40`) | no | text | `user_agency` | report only | - | Same. |
| Country (`:48`) | locked | text | `project_country` | not read from here | - | Duplicate of `general_info.project_country`. |
| Alignment & Location (`:73`) | no | text | `location` | report only | - | Same. |
| Type of Bridge (`:81`) | no | combo; the placeholder is saved as "-- select --" | `bridge_type` | report only | - | Same. |
| Span (`:97`) | no | float 0–99999 m; warn >5000 | `span` | `deck_area` (`common_requested_data.py:105`): Results cost/m² (`outputs_page.py:1373`), Comparison (`comparison_page.py:524`) | - | 0 makes cost per m² 0 with no message. |
| Overall Width (`:106`) | no | float 0–9999 m; warn <1.5 or >50 | `carriageway_width` | `deck_area` only | - | The name is easy to confuse with Traffic's `carriage_width_in_m` (rerouting road). They are separate fields. |
| Number of Lanes (`:115`) | no | int 0–50; warn >16 | `num_lanes` | report only | - | Saved, never used in a calculation. |
| Vehicle Path Direction (`:123`) | no | One/Two Way (no placeholder, so always set) | `vehicle_path_direction` | report only | - | Same. |
| Footpath (`:131`) | no | combo | `footpath` | report only | - | Same. |
| Design Life (`:152`) | **yes**; 0 = error | int 0–999 years; warn <10 or >200 | `design_life` | data_preparer `:95` | `general_parameters.service_life_years`, `number(above=0)` (`core/inputs/validate/general.py:7`). Sets the rebuild cycle. | Agree (both refuse 0). |
| Analysis Period (`:163`) | **yes**; 0 = error | int 0–999; warn >500 | `analysis_period` | data_preparer `:69` (Comparison may override, `comparison_page.py:398`), timeline, history | `analysis_period_years`, `above=0` | Agree. The app has no cross-check; see "Core-only cross checks" below. |
| Year of Construction (`:173`) | **yes** | int 2000–2500, default this year; warns when in the past (`:309`) | `year_of_construction` | Results header and timeline only (`outputs_page.py:1368`, `timeline_chart.py:98`) | not sent | **(ran)** 2000 is the spinbox minimum, so it counts as blank: entering 2000 gives "required" error. |
| Duration of Construction (`:185`) | **yes**; 0 = error | float 0–1200 months; warn >240 | `duration_construction_months` | data_preparer `:102`; Machinery max days (`machinery_emissions.py:285`) | `construction_period_months`, `min=0`. Core accepts 0 (ran) and uses it in the time cost of loan and the schedule. | **(ran)** App stricter: 0 is an error, core accepts it. |

**Core-only cross checks (no app check, the user sees core's raw key names):**
- `construction_period_months > analysis_period_years × 12` (`core/inputs/validate/general.py:20`).
- Construction months + demolition months > analysis period (`core/inputs/validate/stages.py:354`).
- Analysis period ÷ any interval > 10,000 occurrences (`stages.py:326`).
- Core *warnings* that are dropped (see §0): an interval ≥ service life "never happens, cost 0" (`stages.py:347`), and a repair duration longer than its interval (`stages.py:341`).

---

## 3. Financial Data (`financial_data/main.py`, chunk `financial_data`)

These spinboxes have **no `default`**, so the required check never fires and 0 always passes (`validation_helpers.py:207`).

| Field | Required | Allowed values (check) | Saved as | Read by | Core key and behaviour | Issues |
|---|---|---|---|---|---|---|
| Discount Rate (`:21`) | marked yes; 0 is accepted with a warning | float **0–100 %** (spinbox min 0); warn 0 or >30 (`:67`); warn inflation > discount (`:192`) | `discount_rate` | data_preparer `:97` | `discount_rate_percent`, `number(min=0)` (`general.py:8`). PWF = ((1+i)/(1+d))^t (`core/core/stage_cost/present_worth_factor.py:285`). **Core rejects negative values (ran: "must be >= 0").** | **SEMANTIC (ran):** the help text says "Real discount rate, not inflation adjusted", but core treats this field as the *nominal* rate and divides by inflation separately. With a real rate of 2 % and inflation of 5 %, core's effective real rate is −2.86 %, so future costs grow. **Negative real rate:** in core's model it exists only as inflation > discount. The app allows that (warning only) and core accepts it, so they **agree**. Typing a negative value in this field is blocked by both, so they also agree there. |
| Inflation Rate (`:32`) | as above | float 0–100; warn >25 | `inflation_rate` | data_preparer `:98` | `inflation_rate_percent`, `min=0` (ran: −1 rejected) | Deflation (negative) is blocked by both. |
| Interest Rate (`:43`) | as above | float 0–100; warn >35; warn 0 or < inflation when ratio > 0 | `interest_rate` | data_preparer `:99` | `interest_rate_percent`, `min=0`; used only in the time cost of loan (`costs.py:150`) | Agree. |
| Investment Ratio (`:54`) | as above | float 0–1 | `investment_ratio` | data_preparer `:100` | `investment_ratio`, 0–1 | Agree. |
| 4 × Source | no | text | `*_source` | reports | - | - |

---

## 4. Construction Works: Add/Edit Material dialog (`structure/widgets/material_dialog.py`)

Saved in chunks `str_foundation`, `str_sub_structure`, `str_super_structure`, `str_misc` as `{component: [item]}`. Written through `manager.add_material` (`structure/widgets/manager.py:359`), which emits `chunk_updated`. The rules are in `check_material` (`material_dialog.py:527`), shared with the Excel import. An "error" blocks the save. A "warning" asks "Continue?". A warning that marks its section incomplete blocks saving while that section's Include is ticked (`:2319`).

| Field | Required | Allowed values (check) | Saved as (`values.`) | Read by | Core | Issues |
|---|---|---|---|---|---|---|
| Material Name (`:1000`) | yes, error | text | `material_name` | all pages; duplicate check per component (Excel `:707`) | - | - |
| Item ID (`:1010`) | no | text | `src_id` | reports | - | - |
| Quantity (`:1037`) | yes; ≤0 or blank = error (`:546`) | validator ≥0 (`:894`) | `quantity` | cost (`structure/main.py:691`), carbon (`material_emissions.py:155`), transport (`transport_emissions.py:181`), End-of-life (`end_of_life/main.py:129`) | indirect: in `initial_stage.construction.cost` and `emissions_in_kgCO2e` | Never negative: app and core agree. |
| Unit (`:1048`) | yes, error | from `construction_units(unit_system)` | `unit`, `unit_to_si` | conversions; `unit_to_si` is never used for cost | - | Crashes if `unit_system` is "Metric" (BUG 1). |
| Rate (`:1063`) | yes, blank = error; <0 = error (`:553`); 0 = warning | validator ≥0 | `rate` | cost = Σ qty × rate (`structure/main.py:690`) | `initial_stage.construction.cost`, `min=0` | Agree. **BUG 2 (ran):** typing "." passes as Intermediate. `check_material` reads it as 0 and warns. After "Continue", `get_values` (`:2495`) runs `float(".")` and raises `ValueError`. |
| Rate Source | no | text | `rate_source` | reports | - | - |
| Carbon: Include (`:1089`) | - | checkbox | `state.included_in_carbon_emission` (True/False/None) | `carbon_status.carbon_reason` | - | - |
| Emission factor (`:1148`) | when Include is ticked: 0 or blank = incomplete (blocks); a **negative value is allowed** (`:564`) | signed validator (`:900`) | `carbon_emissions.value` | `calc_carbon` = qty × cf × EF (`material_emissions.py:155`) | part of `emissions_in_kgCO2e`, `number()`, any sign (`stages.py:236`; ran: −5e4 accepted) | **Agree on sign (ran: −500 saved and included).** **BUG 2b (ran):** with Include unticked, an EF of "-" or "." is not checked. `get_values` (`:2503`) runs `float("-")` and raises `ValueError`. |
| Per Unit (`:1154`) | when Include is ticked, blank = error | unit combo | `carbon_emissions.unit` | `carbon_cf`, suspicious-unit check (`carbon_status.py:71`) | - | - |
| Carbon Source | no | text | `carbon_emissions.src` | reports | - | - |
| Conversion Factor, per section (`:1138`) | when units differ and Include is ticked: blank = error (`:567`); same kind = warning | validator ≥0; 0 is dropped (`:2226`) | `values.cf = {unit: {SI unit: x}}` | carbon cf, transport kg per unit, End-of-life rate | - | Never negative: agree. The kg answer is shared by Carbon, Transport and End-of-life. A change in Transport changes carbon too (intended). |
| End-of-life: Include (`:1205`) | - | checkbox | `state.included_in_end_of_life` | End-of-life page | - | - |
| Reuse / Scrap share % (`:1234`, `:1236`) | negative = error; reuse + scrap >100 = error (`:594-597`) | `_ShareValidator` 0–100 | `end_of_life.{reuse,scrap}.percentage` | `eol_routes` (`end_of_life/main.py:129`) | not sent (only the totals are) | Never negative: agree. |
| Dumping share | shown only (100 − reuse − scrap) | - | not saved | `eol_shares` | - | - |
| Reuse / Scrap / Dumping rate (`:1235`, `:1237`, `:1241`) | all 0 or blank = incomplete; share > 0 with rate 0 = warning | signed validator: **negative allowed** | `end_of_life.<route>.rate` + `.unit` | route totals (`end_of_life/main.py:612`) | `end_of_life.{reuse,scrap,dumping}.cost`, `number()` any sign (`stages.py:286`; ran: +5e4 reuse and −5e4 dumping accepted) | **Agree.** The sign is flipped for reuse and scrap (`data_preparer.py:171,175`), as documented. "-" and "." become `None` through `_num`, so these fields are safe. |
| Allow editing DB values | - | checkbox | `state.allow_edit_checked` | locks; Transport kg lock | - | - |

---

## 5. Construction Works: Excel import (`structure/excel_importer.py`)

| Column | Check | Saved as | Differences from the dialog |
|---|---|---|---|
| All numeric columns (`:152`) | not a number = error (`:475`); a formula = warning (`:313`) | - | - |
| name, unit, quantity, rate, EF, carbon unit, conversion factor, EOL shares and rates | `check_material` (`:525`), the same rules as the dialog. A dialog "incomplete" becomes a warning: "imported excluded" (`:531`) | `_record_values` (`:575`) | Same rules. A negative EF is included (`:649`), as in the dialog. |
| Include carbon | `EF != 0 and carbon unit set` (`:649`) | `state.included_in_carbon_emission` | Agrees with "only 0 or blank is missing". |
| End-of-life | saved only when some **rate** is non-zero (`_eol_counts`, `:621`); Include = saved (`:651`) | `values.end_of_life` | **Shares typed with every rate blank are dropped.** The dialog keeps them (`material_dialog.py:2485`). Every route rate is per the material unit; the file has no per-unit column. |
| Conversion factor | not used when the units convert by themselves; a warning says so (`:521`) | `values.cf` | - |
| Rows with errors | skipped (`_collect` `:1746`, `_validate_for_engine` `:691`) | - | The class docstring (`:1531`) says "Import All imports everything (errors included)", but errors are always skipped. The docstring is stale. |
| Overwrite of a duplicate | `_engine.stage_update` (`:1965`) | - | No `chunk_updated`. Pages update only on show, through their snapshot check. |

---

## 6. Construction Works page totals (`structure/main.py`)

| Value | Check | Saved as | Read by | Core | Issues |
|---|---|---|---|---|---|
| Grand total = Σ qty × rate, Trash left out (`:686-698`) | per tab: total 0 = warning (`:632`) | not saved: `get_data()` → `construction_work_data.grand_total` | data_preparer `:32`; base of every % on Maintenance and Demolition | `initial_stage.construction.cost`, `min=0` (ran: 0 accepted) | Agree. Reports read `get_chunk("construction_work_data")` (`code_to_latex/maintenance_data_latex.py:15`), but that chunk is never saved, so the report shows only the %. Report bug, low priority. |

---

## 7. Carbon Emissions (`carbon_emission/`, `get_data` → `carbon_emission_data`, `main.py:81`)

### 7a. Material Emissions (`widgets/material_emissions.py`)
No inputs of its own. Edit opens MaterialDialog with `emissions_only=True` (`:537`); Include/Exclude is a toggle (`:528`). Both save through `save_chunk_data`.

| Value | Check | Read by | Core | Issues |
|---|---|---|---|---|
| Total kgCO₂e = Σ of counted items (`:569`); counted = `carbon_reason == ""` (`carbon_status.py:66`) | warnings only (`:622`): EF missing, cf missing, carbon unit missing, unit mismatch, an included item gives 0, total < 0 | data_preparer `_total_kgco2e` (`:21`) | `emissions_in_kgCO2e`, any sign | A negative EF per item gives no warning; a negative total does. Agrees with the rule. |

### 7b. Transportation (`widgets/transport_dialog.py`, chunk `transport_data`)
| Field | Check | Saved as | Read by | Core | Issues |
|---|---|---|---|---|---|
| Origin (`:224`) | no | `route.origin` | page, report | - | - |
| One-way distance (`:230`) | ≤0 = error (`:691`) | float 0–100,000 km, `route.distance_km` | `calc_vehicle_emission` (`transport_emissions.py:115`) | within the total kgCO₂e | Never negative: agree. |
| Vehicle name (`:247`) | no | `vehicle.name`, `vehicle_class` | page | - | - |
| Payload capacity (`:253`) | ≤0 = error | 0–1000 t | trips | - | - |
| Gross weight (`:260`) | ≤0 or < capacity = error (`:703-708`) | 0–2000 t; empty weight = gross − cap | emission | - | - |
| EF (`:267`) | ≤0 = error | 0–10 kgCO₂e/t·km | emission | - | - |
| Materials and kg per unit (`:547`) | ≥1 material, cargo > 0 (`:713-716`); kg validator 0–1e9 | `materials=[{uuid}]`; kg is written back into the material's `values.cf` (`transport_emissions.py:549`) | live | - | - |
| "Pool same materials" (`:299`) | - | **not saved** | dialog preview only | - | **Mismatch (read):** the dialog's trips and emission use pooling (`:456`, `:769`). The page and Results always count per material (`transport_emissions.py:187`). The saved `summary` block (`:800`) is never read anywhere (grep). The dialog preview can show a different number from Results. |

### 7c. Machinery (`widgets/machinery_emissions.py`, chunk `machinery_emissions_data`)
| Field | Check | Saved as | Core | Issues |
|---|---|---|---|---|
| Mode (detailed / lump sum) | - | `mode` | - | - |
| Row: name, source, rate, hrs/day, days, EF (`:387-405`) | `check_equipment` (`:296`): rate > 0; 0 < hrs ≤ 24; days ≥ 1 and ≤ construction days; EF > 0 (0 only for solar), negative = error; EF differs from default = warning | `detailed.rows[]` | within the total | **Mismatch (read):** `validate()` (`:930-936`) runs the dialog's errors again but reports them as **warnings** in Results, e.g. days longer than a construction period that was shortened later. |
| Lump sum: elec kWh/day, days, EF; fuel L/day, days, EF (`:174-225`) | spin ranges ≥0 only; only "total = 0" warns (`:914`) | `lumpsum.*` | within the total | No per-field check: fuel entered with EF 0 silently adds 0. Days are not checked against the construction period (the detailed rows are). |
| `default_days` | - | always 0: the widget is never created (only `hasattr` at `:821`) | - | Saved, never used. |
| Saving | `engine.stage_update` (`:884`) | - | - | No `chunk_updated`. Results reads the live widget, so the run is correct. |

### 7d. Social Cost of Carbon (`widgets/scc_widget.py`, chunk `social_cost_data`)
| Field | Check | Saved as | Read by | Core | Issues |
|---|---|---|---|---|---|
| Source selector | - | `source` | - | - | - |
| Ricke: ISO3, SSP, RCP, damage function, parameters, climate, discounting, percentile (`scc_tabs/ricke.py:159-222`) | combination missing in the DB = error (`:538`) | `ricke.*` | `get_cost` (`:549`) | `result.cost_of_carbon_local` × 1000 → `social_cost_of_carbon_per_tco2e`, `number()` **any sign** (`general.py:11`; ran: −100 accepted) | **(ran)** 30,399 of 247,860 DB rows have a negative median. When the lookup fails (an exception is swallowed at `:543`), `get_cost` returns None and 0.0 is saved (`:596`), so core silently prices carbon at 0. |
| USD rate (`:226`) | 1e-6–1e6; warn | `ricke.usd_to_local_rate` | multiplies the SCC | - | - |
| CPI ratio (`:240`) | 0–100, default 1; 0 = warning only | `ricke.cpi_ratio` | multiplies the SCC | - | A CPI of 0 makes the SCC 0 (warning only). |
| Custom SCC (`scc_tabs/custom.py:21`) | not required; 0 = warning | **spinbox 0–1e6: negative blocked** | `custom.scc_value`, `result.cost_of_carbon_local` | same as above | **Mismatch (ran + read):** Ricke can give a negative SCC and core accepts one, but a custom value cannot be negative. The reference doc names this key `entered_value`; the real key is `scc_value`. |
| Custom source, comments | no | `custom.source`, `custom.comments` | reports | - | - |

### 7e. Traffic Rerouting Emissions (`widgets/traffic_emissions.py`, chunk `diversion_emissions`)
| Field | Check | Saved as | Core | Issues |
|---|---|---|---|---|
| Mode | follows the Traffic mode; locked (`:466`); data_preparer raises if it differs (`:188`) | `mode` | - | Updated on show and on `chunk_updated` from traffic or bridge data (`:277`). |
| kgCO₂e/km per vehicle (`:156`) | 0–9999, no check | `emission_factors.<veh>` | India: `vehicle_data.<veh>.kgCO2e_per_km`, `min=0` (`core/inputs/validate/ruc/india.py:14`) | Never negative: agree. |
| Total (calculated) | display: vpd × EF × reroute km (`:221`) | `total_calculated_emissions` | not sent: core recomputes it with the same formula (`core/core/road_user_cost/total_carbon_emission/core.py:33`) | Saved, display only. |
| Total direct kgCO₂e/day (`:67`) | 0–1e12; 0 = warning | `direct_entry.total_direct_emissions` | Global: `total_carbon_emission.total_emission_kgCO2e`, `min=0` (`global_ruc.py:12`) | Agree. |
| Source, comments | no | `direct_entry.*` | - | - |
| Saving | `engine.stage_update` (`:401`) | - | - | No `chunk_updated`. |

---

## 8. Traffic Data (`traffic_data/main.py`, chunk `traffic_and_road_data`)

India mode only; checks run only when ADT > 0 (`:1211`), as in core (`india.py:141`). Fields with `required=True` but no `default` never get the generic required error. Only the specific checks listed below apply.

| Field | Required | Allowed values (check) | Saved as | Core key and behaviour | Issues |
|---|---|---|---|---|---|
| Mode (`:371`) | - | INDIA/GLOBAL; GLOBAL forced outside India (`:921`) | `mode` | `use_global_road_user_calculations` | - |
| Vehicles/day ×8 (`:438`) | - | int 0–9,999,999 | `vehicle_data.<v>.vehicles_per_day` | `min=0` | Agree. |
| Accident % ×8 (`:446`) | sum must be 100 ±0.1 = error (`:1297`) | 0–100 | `.accident_percentage` → `accident_share_percent` | `min=0`, sum 100 ±0.1 (`india.py:36`) | Agree. |
| PWR (hcv, mcv) (`:456`) | ≤0 with traffic = error (`:1325`) | 0–999.9 | `.pwr` → `power_weight_ratio` | `above=0`, optional | Agree. |
| Rerouting road configuration (`:171`) | not selected = error (`:1276`) | lane list | `alternate_road_carriageway` (IRC code) → `alternate_road_lane_type` | must be a known type (`india.py:75`) | Agree. |
| Carriageway width (`:181`) | ≤0 = error (`:1278`) | 0–999 m | `carriage_width_in_m` | `above=0` | Agree. |
| Hourly capacity (`:191`) | ≤0 = error | int 0–99,999 | `hourly_capacity` | `above=0`; differs from standard = core warning (dropped, §0) | - |
| Minor / Major / Fatal % (`:202-228`) | sum 0 or ≠100 (±1e-4) = error (`:1312-1318`) | 0–100, auto-balanced (`:657`) | `severity_*` | `min=0`, sum 100 ±0.1 | App's tolerance is tighter. Harmless. |
| Road roughness (`:231`) | speed ≤0 = error (`:1283`) | 2000–100,000 mm/km | `road_roughness_mm_per_km` | `above=0`; SpeedError (`core/core/main.py:262`) | Agree. |
| Road rise, fall (`:240`, `:255`) | 0 = warning | 0–9999 m/km | `road_rise_m_per_km`, `road_fall_m_per_km` | `min=0` | Agree. |
| Rerouting distance (`:270`) | 0 or >1000 = warning | 0–9999 km | `additional_reroute_distance_km` | `min=0` | Agree. |
| Rerouting time (`:285`) | as above | 0–9999 min | `additional_travel_time_min` | `min=0` | Agree. |
| Crash rate (`:300`) | 0 or >10,000 = warning | 0–999,999 | `crash_rate_accidents_per_million_km` → `crash_rate_accidents_per_million_road_km_per_day` | `min=0` | Agree. |
| Work zone multiplier (`:316`) | **0 = error** (min is the blank sentinel; message `:376`); <1 or >3 = warning | 0–10, default 1 | `work_zone_multiplier` | `min=0`; <1 or >3 = core warning | App stricter than core. The error text "Work Zone Multiplier is 0 - enter a value between 0 and 1" is confusing. |
| Number of peak hours (`:333`) | 0 = warning | int 0–24 | `num_peak_hours` (sizes the table only) | - | - |
| Peak hour shares (`:529`) | any 0 = error; 24 h must total 100 % (`:1331`) | 0–100 %, capped so the sum ≤ 100 | `peak_hour_distribution.peak_hour_N` (÷100) → list | each in (0, 1], sum ≤ 1, ≤ 24 values (`india.py:108`) | Agree. |
| Force free flow off-peak (`:737`) | - | checkbox, **not in the layout** (`:740` commented out), default True | `force_free_flow_off_peak` | `yes_no()` | Sent to core but the user can never set it. |
| WPI profile and table (`wpi_selector.py`, `wpi_table.py`) | none selected or a 0 value = error (`:1350`) | - | `wpi.*`; ratio = selected/base (`:599`) | each `above=0` (`india.py:166`) | If a **base** value is 0, the ratio is silently 1.0 (`:607`). |
| Global: road user cost/day (`:347`) | 0 = warning | 0–1e15 | `global_entry.road_user_cost_per_day` → `total_daily_ruc` | `min=0` | Agree. |
| Remarks, source, comments | no | text | - | - | - |

---

## 9. Maintenance and Repair (`maintenance/main.py`, chunk `maintenance_data`)

`per_or_val` fields (`percent_or_value.py`): blank = required error. Their range errors use the `FieldDef` defaults **min_pct 0, max_pct 100, min_val 0** (`form_definitions.py:422-425`), and the validator has no "-" unless a minimum is below 0 (`percent_or_value.py:127`). The % is of the construction cost or the construction kgCO₂e (`data_preparer.py:115-131`).

| Field | Required | Allowed values | Saved as | Core key and behaviour | Issues |
|---|---|---|---|---|---|
| Routine inspection cost (`:27`) | yes | 0–100 % or ≥0 currency | `routine_inspection_cost` {type, value} | `use_stage.routine.inspection.cost_per_inspection`, `min=0` | Agree. |
| Routine / periodic / major inspection / major repair / bearing / joint frequency | yes, 0 = error | int (0–50 or 0–100 years) | `*_freq` | `interval_in_years`, `above=0` | Agree. |
| Periodic maintenance cost, major inspection cost, major repair cost | yes | as above | `*_cost` | `min=0` | Agree. |
| Periodic maintenance carbon, major repair carbon (`:66`, `:131`) | yes | **% 0–100 or value ≥0** | `*_carbon_cost` | `kgCO2e_per_maintenance` / `kgCO2e_per_repair`, `number()` any sign (ran: −250 accepted) | **Sign (ran):** a negative amount cannot be typed in value mode, but in % mode 10 % of a negative construction total (−50,000 kg) gives −5,000 kg. Core takes that as a CO₂ removal at every maintenance. The two modes disagree, and a "maintenance stores carbon" result is probably not intended. |
| Major repair duration (`:158`) | yes, 0 = error | int 0–60 months | `major_repair_duration` | `duration_in_months`, `above=0` | Agree. Whole months only. |
| Bearing cost per bearing, number of bearings (`:175`, `:186`) | **yes, 0 = error (ran)** | float/int ≥0 | `bearing_rate`, `number_of_bearings` → rate × number (`data_preparer.py:44`) | `cost_per_replacement`, `min=0` (ran: 0 accepted) | **Mismatch:** a bridge with no bearings cannot be entered. Core also requires `duration_in_days > 0` (ran), so even at cost 0 core charges road user cost and vehicle emissions for every replacement closure. The only way out is an interval ≥ design life (core then warns, and that warning is dropped). |
| Bearing replacement duration (`:209`) | yes, 0 = error | int 0–365 days | `bearing_replacement_duration` | `above=0` | Agree. |
| Expansion joint rate, length (`:228`, `:239`) | **yes, 0 = error (ran)** | ≥0 | `expansion_joint_rate`, `expansion_joint_length` | `min=0` | Same as bearings. |
| Expansion joint frequency, duration | yes | as for bearings | `expansion_joint_replacement_*` | `above=0` | - |

---

## 10. Demolition (`demolition/main.py`, chunk `demolition_data`)

| Field | Required | Allowed values | Saved as | Core | Issues |
|---|---|---|---|---|---|
| Demolition & disposal cost (`:28`) | yes | % 0–100 or ≥0 | `demolition_cost_pct` | `end_of_life.demolition.cost`, `min=0` | Agree. |
| Demolition carbon (`:39`) | yes | **% 0–100 or value ≥0** (ran: −100 = error) | `demolition_carbon_cost_pct` | `demolition.emissions_in_kgCO2e`, `number()` any sign (ran: −5,000 accepted) | **Sign:** core accepts a negative value and the app blocks it in value mode. In % mode, a negative construction total gives a negative demolition carbon, as on Maintenance. |
| Duration (`:50`) | yes, **0 = error (ran)** | int 0–60 months | `demolition_duration` | `duration_in_months`, `min=0` (ran: 0 accepted) | App stricter. Whole months only, while construction duration is a float. The 0-months warning rule (`:65`) can never show, because the required error comes first. |

---

## 11. End-of-life (`end_of_life/main.py`)

No inputs of its own. Edit opens MaterialDialog with `end_of_life_only=True` (`:538`) and saves through `save_chunk_data`.

| Value | Check | Read by | Core | Issues |
|---|---|---|---|---|
| Route totals = Σ qty × share × rate per material unit (`:129`, `:612`), included and complete items only (`is_eol_complete` `:110`) | warnings only (`:632`) | data_preparer `:73-76` → reuse and scrap sent as **−value**, dumping as is | `end_of_life.{reuse,scrap,dumping}.cost`, any sign; `emissions_in_kgCO2e` sent as 0 | **Agree on negative rates.** Totals are not saved: `get_data()` → `end_of_life_data`, which the report reads with `get_chunk` (`code_to_latex/end_of_life_latex.py:95`) and gets nothing. Report bug, low priority. |

---

## 12. Sign summary (what was asked)

| Quantity | Rule | App | Core | Agree? |
|---|---|---|---|---|
| Material emission factor | may be negative; only 0 or blank is missing | negative allowed in the dialog (`material_dialog.py:564`, `:900`) and in Excel (`excel_importer.py:649`); counted (`carbon_status.py:47`) | total `emissions_in_kgCO2e` any sign | **Yes (ran).** The "-"/"." crash when Include is unticked is separate (BUG 2b). |
| End-of-life rates | may be negative | signed validator; `eol_problems` only flags 0 or blank | route cost any sign | **Yes (ran).** |
| Real discount rate | may be negative | possible only as inflation > discount (warning); the field itself is ≥0 | discount and inflation ≥0; inflation > discount accepted | **Yes in behaviour**, but the field's help text calls it the *real* rate while core uses it as the nominal one (§3). |
| Quantities | never negative | ≥0 validator, ≤0 = error | cost `min=0` | Yes. |
| Conversion factors | never negative | ≥0 validator, 0 = missing | n/a | Yes. |
| Shares (EOL %, accident %, severity %, peak %) | never negative | 0–100 ranges | `min=0` / (0, 1] | Yes. |
| Social cost of carbon | (core: may be negative) | Ricke can be negative; Custom cannot | any sign | **No:** the Custom tab blocks negatives. |
| Maintenance, repair, demolition carbon | (core: any sign) | value mode ≥0; % mode follows the sign of the construction total | any sign | **No:** the two modes disagree with each other. |

---

## 13. Saved but never used / used but never entered

- **Saved, report only:** Bridge `bridge_name`, `user_agency`, `location`, `bridge_type`, `num_lanes`, `vehicle_path_direction`, `footpath`; Bridge `year_of_construction` (Results header and timeline only).
- **Saved, never read:** `transport_data.vehicles[].summary` (dialog-time trips and emission); `machinery_emissions_data.default_days` (no widget, always 0); `diversion_emissions.total_calculated_emissions` (display; core recomputes it); `values.unit_to_si` (never used in cost or carbon).
- **Used but never entered:** `force_free_flow_off_peak` (checkbox hidden, sent to core); the Transport "Pool same materials" choice (affects only the dialog preview, not saved).
- **Duplicate:** `bridge_data.project_country` vs `general_info.project_country`.
- **Stale reference doc** (`utils/common_requested_data_reference.md`): it lists `carbon_emissions.cf`, `scrap_rate`, `post_demolition_recovery_percentage`, `transport_kg_factor`, `included_in_recyclability` and SCC `custom.entered_value`, none of which exist. It omits `values.cf`, `values.end_of_life`, `state.included_in_end_of_life`, `lumpsum.fuel_ef` and `diversion_emissions.direct_entry`.

---

## Mismatches and bugs, ranked by severity

1. **Crash: any edit on General Information breaks every material dialog.** `global_info/main.py:328` shows `unit_system` as "Metric", and the next autosave stores "Metric". `definitions.construction_units("Metric")` raises `KeyError`, so Add Material, the Material Emissions Edit, the End-of-life Edit and the Excel import row Edit all fail. *Confirmed by running*.
2. **Crash: Material dialog save with a half-typed number.** Rate "." passes the validator as Intermediate, is read as 0 with a warning, and after "Continue" `float(".")` raises (`material_dialog.py:2495`). An EF of "-" or "." with carbon Include unticked is not checked at all, and `float("-")` raises (`:2503`). *Confirmed by running*.
3. **Discount rate meaning.** The help text (`financial_data/main.py:24`) says "Real discount rate", but core uses it as the nominal rate together with inflation (`present_worth_factor.py:285`). A real rate of 2 % with 5 % inflation becomes an effective −2.86 %, and the app's own warning fires on exactly that input. *Confirmed by running* (core `ratio(5, 2)` = 1.0294; the page gives only a warning).
4. **Core warnings are thrown away.** `calc_logic.py:40-45` and `comparison_page.py:404-409` never read `out["warnings"]`, so these are never shown: interval ≥ service life ("never happens, cost 0"), repair duration > interval, capacity differs from the lane standard, work zone multiplier <1 or >3. *Confirmed by reading* (grep).
5. **Bridges without bearings or expansion joints.** The app makes rate and count >0 a required error (`maintenance/main.py:175-245`); core accepts 0 cost. Core still requires duration >0, so road user cost and vehicle emissions are charged for replacement closures that cannot happen. *Confirmed by running*.
6. **Carbon in % mode follows a negative construction total.** Maintenance, major repair and demolition carbon as a % of a negative (timber) total become negative, i.e. a CO₂ removal at every event. The value mode of the same fields cannot be negative. Core accepts both. *Confirmed by running* (`resolve_per_or_val` gives −5000; core accepts −250 and −5000).
7. **Custom SCC cannot be negative.** Ricke gives negative values (30,399 of 247,860 rows) and core accepts them, but `scc_tabs/custom.py:26` has min 0. *Confirmed by running*.
8. **Cross-field limits are left to core.** Construction + demolition months > analysis period, construction > analysis period, and >10,000 occurrences all come back as core errors with raw key paths (e.g. `general_parameters.construction_period_months ...`). The app has no friendly check. *Confirmed by reading* (`general.py:20`, `stages.py:326`, `stages.py:354`).
9. **Machinery: dialog errors become Results warnings.** `machinery_emissions.py:930-936` reports `check_equipment` errors (e.g. days longer than the construction period) as warnings, so the run proceeds. Lump sum has no per-field checks. *Confirmed by reading.*
10. **Transport dialog and Results disagree.** The dialog's trips and emission use "Pool same materials" (default on); the page and Results never pool. The choice is not saved, and the saved `summary` is never read. *Confirmed by reading* (grep).
11. **App stricter than core on 0 durations and multipliers.** Construction duration 0, demolition duration 0 and work zone multiplier 0 are errors in the app; core accepts them (work zone with a warning). The work zone error text is confusing. *Confirmed by running*.
12. **Ricke lookup failure becomes SCC 0.** `ricke.py:543` swallows the exception and `:596` saves 0.0, so carbon is priced at 0 with no error. *Confirmed by reading.*
13. **Excel import drops End-of-life shares when no rate is given** (`excel_importer.py:612`, `:621`); the dialog keeps them. The overwrite path saves without `chunk_updated` (`:1965`). The "Import All imports errors" docstring (`:1531`) is wrong. *Confirmed by reading.*
14. **Year of Construction 2000 cannot be entered** (the spinbox minimum is the blank sentinel). *Confirmed by running*.
15. **WPI base value 0 gives a ratio of 1.0 silently** (`traffic_data/main.py:607`). *Confirmed by reading.*
16. **Reports read chunks that are never saved** (`construction_work_data`, `carbon_emission_data`, `end_of_life_data`), so the maintenance report shows % without amounts and the End-of-life report is empty. Low priority (reports later; log in CORE_UPDATE_TODO §4b). *Confirmed by reading* (grep).
17. **Stale `common_requested_data_reference.md`** (see §13). *Confirmed by reading.*
18. **Pages that save without `chunk_updated`:** Machinery, Traffic Rerouting Emissions and the Excel overwrite path. Results reads live widgets, so the numbers are right, but other pages are not told. *Confirmed by reading.*
