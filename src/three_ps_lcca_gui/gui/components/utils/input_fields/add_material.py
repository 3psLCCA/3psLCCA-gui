FIELD_DEFINITIONS = {
    # ── Basic Info ──────────────────────────────────────────────────────────
    "material_name": {
        "label": "Material Name",
        "explanation": "Name of the material or work item as it appears in your project schedule.",
        "required": True,
    },
    "quantity": {
        "label": "Quantity",
        "explanation": "Total quantity of this material required on site, expressed in your project unit (Unit A).",
        "required": True,
    },
    "unit": {
        "label": "Unit",
        "explanation": "The site/project unit for quantity. Example: m3, kg, m, nos.",
        "required": True,
    },
    "rate": {
        "label": "Rate (Cost)",
        "explanation": "Unit cost of this material in your project currency.",
        "required": False,
    },
    "rate_source": {
        "label": "Rate Source",
        "explanation": "Reference for the rate used. Example: DSR 2023, Market Rate, Quoted Rate.",
        "required": False,
    },
    # Keys below are paths into the nested values dict:
    #   carbon_emissions {value, unit, cf, src}
    #   reuse   {percentage, rate, unit, cf}
    #   scrap   {percentage, rate, unit, cf}
    #   dumping {rate, unit, cf}          (dumping share is derived, not stored)
    # ── Carbon Emission ─────────────────────────────────────────────────────
    "carbon_emissions.value": {
        "label": "Emission Factor",
        "explanation": (
            "Carbon emission factor from a standard reference (e.g. ICE Database, IPCC), "
            "in kgCO₂e per the unit chosen in Per Unit. "
            "Example: 0.159 kgCO₂e/kg for ready-mix concrete."
        ),
        "required": False,
    },
    "carbon_emissions.unit": {
        "label": "Per Unit",
        "explanation": (
            "Unit the emission factor is given per, as in the reference. "
            "Example: kg for 0.159 kgCO₂e/kg. "
            "If it is a different kind from the material unit (e.g. kg vs m3), "
            "a conversion factor is asked under Conversion Factors."
        ),
        "required": False,
    },
    "carbon_emissions.src": {
        "label": "Emission Factor Source",
        "explanation": "Reference database or standard used for the emission factor. Example: ICE v3.0, IPCC AR6, ecoinvent.",
        "required": False,
    },
    # ── End-of-life ─────────────────────────────────────────────────────────
    # The quantity is split across reuse, scrap and dumping after demolition.
    # Each route's value = quantity x share x rate x conversion factor.
    # Dumping takes the rest (100 - reuse - scrap). A rate of 0 leaves that
    # route out; all three rates at 0 leaves the material out.
    "reuse.percentage": {
        "label": "Reuse Share (%)",
        "explanation": "Share of the material quantity that is reused after demolition. Example: 20.",
        "required": False,
    },
    "reuse.rate": {
        "label": "Reuse Rate",
        "explanation": (
            "Value received per unit of reused material, in the project currency per the reuse unit. "
            "Entered as a positive number; it is counted as a credit. "
            "Enter 0 to leave reuse out."
        ),
        "required": False,
    },
    "reuse.unit": {
        "label": "Reuse Unit",
        "explanation": (
            "Unit the reuse rate is quoted per. Example: t. "
            "If it is a different kind from the material unit, "
            "a conversion factor is asked under Conversion Factors."
        ),
        "required": False,
    },
    "scrap.percentage": {
        "label": "Scrap Share (%)",
        "explanation": "Share of the material quantity sold as scrap after demolition. Example: 70.",
        "required": False,
    },
    "scrap.rate": {
        "label": "Scrap Rate",
        "explanation": (
            "Salvage value received per unit of scrap, in the project currency per the scrap unit. "
            "Entered as a positive number; it is counted as a credit. "
            "Example: if recovered scrap steel sells for 50 per kg, enter 50. "
            "Enter 0 to leave scrap out."
        ),
        "required": False,
    },
    "scrap.unit": {
        "label": "Scrap Unit",
        "explanation": (
            "Unit the scrap rate is quoted per. Example: kg. "
            "If it is a different kind from the material unit, "
            "a conversion factor is asked under Conversion Factors."
        ),
        "required": False,
    },
    "dumping.percentage": {
        "label": "Dumping Share (%)",
        "explanation": (
            "The rest of the material quantity: 100 - reuse share - scrap share. "
            "Worked out for you; it cannot be typed."
        ),
        "required": False,
    },
    "dumping.rate": {
        "label": "Dumping Rate",
        "explanation": (
            "Cost of dumping per unit of material, in the project currency per the dumping unit. "
            "Entered as a positive number; it is counted as a cost. "
            "Enter 0 to leave dumping out."
        ),
        "required": False,
    },
    "dumping.unit": {
        "label": "Dumping Unit",
        "explanation": (
            "Unit the dumping rate is quoted per. Example: m3. "
            "If it is a different kind from the material unit, "
            "a conversion factor is asked under Conversion Factors."
        ),
        "required": False,
    },
    # ── Conversion Factors ──────────────────────────────────────────────────
    # Asked once per kind of unit (Mass, Area, ...) that differs from the
    # material unit; the value is written as cf into every group using it.
    "conversion_factor": {
        "label": "Conversion Factor",
        "explanation": (
            "How many of the shown unit are in 1 material unit. "
            "Asked once for each kind of unit (mass, area, ...) used by the carbon emission "
            "or end-of-life inputs that differs from the material unit, and used by all of them. "
            "Example: material in m3 with scrap rate per kg - enter the density, e.g. 7850 kg per m3 for steel. "
            "Formula: Value = Quantity × Share × Rate × Conversion Factor."
        ),
        "required": False,
    },
    # ── Categorization ──────────────────────────────────────────────────────
    "grade": {
        "label": "Grade",
        "explanation": "Material grade or specification. Example: M25 for concrete, Fe500 for rebar.",
        "required": False,
    },
    "type": {
        "label": "Type",
        "explanation": "Material category. Example: Concrete, Steel, Masonry, Timber.",
        "required": False,
    },
}


