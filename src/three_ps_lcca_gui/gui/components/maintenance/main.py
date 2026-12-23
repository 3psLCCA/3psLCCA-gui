"""
gui/components/maintenance/main.py
"""

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QWidget,
    QDoubleSpinBox,
    QSpinBox,
)

from three_ps_lcca_gui.gui._CONFIG import HIDE_SUGGESTED_VALUES_BTN
from ..base_widget import ScrollableForm
from ..utils.common_requested_data import get_currency
from ..utils.form_builder.form_definitions import FieldDef, Section
from ..utils.form_builder.form_builder import build_form
from ..utils.form_builder.percent_or_value import PERCENT, PercentOrValueInput, sync_currency
from ..utils.validation_helpers import (
    clear_field_styles,
    freeze_form,
    freeze_widgets,
    validate_form,
    confirm_clear_all,
)



MAINTENANCE_FIELDS = [
    # ── Routine Maintenance ──────────────────────────────────────────────
    Section("Routine Maintenance"),
    FieldDef(
        "routine_inspection_cost",
        "Routine Inspection Cost",
        "[Cost of one routine inspection, as a percentage of the initial construction cost or as an amount.]",
        "per_or_val",
        options=3,
        unit="Currency",
        percent_of="initial_construction_cost",
        required=True,
        doc_slug=["Maintenance_repair", "Routine_inspection_cost"],
    ),
    FieldDef(
        "routine_inspection_freq",
        "Routine Inspection Frequency",
        "[Interval between routine inspections (expressed in years).]",
        "int",
        options=(0, 50),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            50,
            "Routine Inspection Frequency seems unusual - expected between 1 and 50 years",
        ),
        doc_slug=["Maintenance_repair", "Routine_inspection_frequency"],
    ),
    # ── Periodic Maintenance ─────────────────────────────────────────────
    Section("Periodic Maintenance"),
    FieldDef(
        "periodic_maintenance_cost",
        "Periodic Maintenance Cost",
        "[Cost of one periodic maintenance, as a percentage of the initial construction cost or as an amount.]",
        "per_or_val",
        options=3,
        unit="Currency",
        percent_of="initial_construction_cost",
        required=True,
        doc_slug=["Maintenance_repair", "Periodic_maintenance_cost"],
    ),
    FieldDef(
        "periodic_maintenance_carbon_cost",
        "Periodic Maintenance Carbon Emissions",
        "[Carbon emissions of one periodic maintenance, as a percentage of the initial construction emissions or as an amount in kgCO₂e.]",
        "per_or_val",
        options=3,
        unit="kgCO₂e",
        percent_of="initial_carbon_emissions",
        required=True,
        doc_slug=["Maintenance_repair", "Periodic_maintenance_carbon_cost"],
    ),
    FieldDef(
        "periodic_maintenance_freq",
        "Periodic Maintenance Frequency",
        "[Interval between periodic maintenance works (expressed in years).]",
        "int",
        options=(0, 100),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            100,
            "Periodic Maintenance Frequency seems unusual - expected between 1 and 100 years",
        ),
        doc_slug=["Maintenance_repair", "Periodic_maintenance_frequency"],
    ),
    # ── Major Works ──────────────────────────────────────────────────────
    Section("Major Inspection"),
    FieldDef(
        "major_inspection_cost",
        "Major Inspection Cost",
        "[Cost of one major inspection, as a percentage of the initial construction cost or as an amount.]",
        "per_or_val",
        options=3,
        unit="Currency",
        percent_of="initial_construction_cost",
        required=True,
        doc_slug=["Maintenance_repair", "Major_inspection_cost"],
    ),
    FieldDef(
        "major_inspection_freq",
        "Major Inspection Frequency",
        "[Interval between major inspections (expressed in years).]",
        "int",
        options=(0, 100),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            100,
            "Major Inspection Frequency seems unusual - expected between 1 and 100 years",
        ),
        doc_slug=["Maintenance_repair", "Major_inspection_frequency"],
    ),
    Section("Major Repair"),
    FieldDef(
        "major_repair_cost",
        "Major Repair Cost",
        "[Cost of one major repair, as a percentage of the initial construction cost or as an amount.]",
        "per_or_val",
        options=3,
        unit="Currency",
        percent_of="initial_construction_cost",
        required=True,
        doc_slug=["Maintenance_repair", "Major_repair_cost"],
    ),
    FieldDef(
        "major_repair_carbon_cost",
        "Major Repair Carbon Emissions",
        "[Carbon emissions of one major repair, as a percentage of the initial construction emissions or as an amount in kgCO₂e.]",
        "per_or_val",
        options=3,
        unit="kgCO₂e",
        percent_of="initial_carbon_emissions",
        required=True,
        doc_slug=["Maintenance_repair", "Major_repair_carbon_cost"],
    ),
    FieldDef(
        "major_repair_freq",
        "Major Repair Frequency",
        "[Interval between major repair works (expressed in years).]",
        "int",
        options=(0, 100),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            100,
            "Major Repair Frequency seems unusual - expected between 1 and 100 years",
        ),
        doc_slug=["Maintenance_repair", "Major_repair_frequency"],
    ),
    FieldDef(
        "major_repair_duration",
        "Major Repair Duration",
        "[Duration of major repair works (expressed in months).]",
        "int",
        options=(0, 60),
        unit="(months)",
        required=True,
        default=0,
        warn=(
            1,
            60,
            "Major Repair Duration seems unusual - expected between 1 and 60 months",
        ),
        doc_slug=["Maintenance_repair", "Major_repair_duration"],
    ),
    # ── Bearings ─────────────────────────────────────────────────────────
    Section("Bearing Replacement"),
    FieldDef(
        "bearing_rate",
        "Bearing Replacement Cost per Bearing",
        "[Cost of replacing one bearing, as given in the schedule of rates.]",
        "float",
        options=(0.0, 1e15, 2),
        unit="(Currency/bearing)",
        required=True,
        default=0.0,
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_cost"],
    ),
    FieldDef(
        "number_of_bearings",
        "Number of Bearings",
        "[Total number of bearings replaced at each replacement.]",
        "int",
        options=(0, 10000),
        required=True,
        default=0,
    ),
    FieldDef(
        "bearing_replacement_freq",
        "Bearing Replacement Frequency",
        "[Interval between bearing replacements (expressed in years).]",
        "int",
        options=(0, 100),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            100,
            "Bearing Replacement Frequency seems unusual - expected between 1 and 100 years",
        ),
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_frequency"],
    ),
    FieldDef(
        "bearing_replacement_duration",
        "Bearing Replacement Duration",
        "[Duration of one bearing replacement (expressed in days).]",
        "int",
        options=(0, 365),
        unit="(days)",
        required=True,
        default=0,
        warn=(
            1,
            365,
            "Bearing Replacement Duration seems unusual - expected between 1 and 365 days",
        ),
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_duration"],
    ),
    # ── Expansion Joints ─────────────────────────────────────────────────
    Section("Expansion Joint Replacement"),
    FieldDef(
        "expansion_joint_rate",
        "Expansion Joint Replacement Cost per Running Metre",
        "[Cost of replacing one running metre of expansion joint, as given in the schedule of rates.]",
        "float",
        options=(0.0, 1e15, 2),
        unit="(Currency/m)",
        required=True,
        default=0.0,
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_cost"],
    ),
    FieldDef(
        "expansion_joint_length",
        "Total Length of Expansion Joints",
        "[Total length of all expansion joints replaced at each replacement (in running metres).]",
        "float",
        options=(0.0, 99999.0, 2),
        unit="(m)",
        required=True,
        default=0.0,
    ),
    FieldDef(
        "expansion_joint_replacement_freq",
        "Expansion Joint Replacement Frequency",
        "[Interval between expansion joint replacements (expressed in years).]",
        "int",
        options=(0, 100),
        unit="(year)",
        required=True,
        default=0,
        warn=(
            1,
            100,
            "Expansion Joint Replacement Frequency seems unusual - expected between 1 and 100 years",
        ),
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_frequency"],
    ),
    FieldDef(
        "expansion_joint_replacement_duration",
        "Expansion Joint Replacement Duration",
        "[Duration of one expansion joint replacement (expressed in days).]",
        "int",
        options=(0, 365),
        unit="(days)",
        required=True,
        default=0,
        warn=(
            1,
            365,
            "Expansion Joint Replacement Duration seems unusual - expected between 1 and 365 days",
        ),
        doc_slug=["Maintenance_repair", "Bearing_expansion_joint_replacement_duration"],
    ),
]


SUGGESTED_VALUES = {
    # ── Routine Maintenance ──────────────────────────────────────────────
    "routine_inspection_cost": 0.1,
    "routine_inspection_freq": 1,
    # ── Periodic Maintenance ─────────────────────────────────────────────
    "periodic_maintenance_cost": 0.55,
    "periodic_maintenance_carbon_cost": 0.55,
    "periodic_maintenance_freq": 5,
    # ── Major Works ──────────────────────────────────────────────────────
    "major_inspection_cost": 0.5,
    "major_inspection_freq": 5,
    "major_repair_cost": 10.0,
    "major_repair_carbon_cost": 0.55,
    "major_repair_freq": 20,
    "major_repair_duration": 3,
    # ── Bearings and Expansion Joints (no suggested cost for each yet) ───
    "bearing_replacement_freq": 25,
    "bearing_replacement_duration": 2,
    "expansion_joint_replacement_freq": 25,
    "expansion_joint_replacement_duration": 2,
}


class Maintenance(ScrollableForm):

    def __init__(self, controller=None):
        super().__init__(controller=controller, chunk_name="maintenance_data")

        self.required_keys = build_form(self, MAINTENANCE_FIELDS)

        # ── Buttons row ──────────────────────────────────────────────────
        btn_row = QWidget()
        btn_layout = QHBoxLayout(btn_row)
        btn_layout.setContentsMargins(0, 10, 0, 10)
        btn_layout.setSpacing(10)

        self.btn_load_suggested = QPushButton("Load Suggested Values")
        self.btn_load_suggested.setObjectName("formActionBtn")
        self.btn_load_suggested.clicked.connect(self.load_suggested_values)

        self.btn_clear_all = QPushButton("Clear All")
        self.btn_clear_all.setObjectName("formActionBtn")
        self.btn_clear_all.setProperty("danger", True)
        self.btn_clear_all.clicked.connect(self.clear_all)

        if not HIDE_SUGGESTED_VALUES_BTN:
            btn_layout.addWidget(self.btn_load_suggested, 1)
        btn_layout.addWidget(self.btn_clear_all, 1)  # half the row: button + equal empty stretch
        btn_layout.addStretch(1)
        self.form.addRow(btn_row)

    # ── Suggested values ─────────────────────────────────────────────────
    def showEvent(self, event):
        super().showEvent(event)
        sync_currency(self, MAINTENANCE_FIELDS)
        self._sync_currency_suffix()

    def _sync_currency_suffix(self):
        currency = get_currency(self.controller)
        self.bearing_rate.setSuffix(f" ({currency}/bearing)")
        self.expansion_joint_rate.setSuffix(f" ({currency}/m)")

    def load_suggested_values(self):
        for key, val in SUGGESTED_VALUES.items():
            widget = getattr(self, key, None)
            if widget is None:
                continue
            if isinstance(widget, PercentOrValueInput):
                widget.set_value({"type": PERCENT, "value": val})
                widget.line.setStyleSheet("")
                continue
            if isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                widget.setValue(val)
            elif isinstance(widget, QComboBox):
                idx = widget.findText(str(val))
                if idx >= 0:
                    widget.setCurrentIndex(idx)
            elif isinstance(widget, QLineEdit):
                widget.setText(str(val))
            widget.setStyleSheet("")

        self._on_field_changed()

        if self.controller and self.controller.engine:
            self.controller.engine._log("Maintenance: Suggested values applied.")

    # ── Clear All ────────────────────────────────────────────────────────
    def clear_all(self):
        if not confirm_clear_all(self):
            return

        for entry in MAINTENANCE_FIELDS:
            if isinstance(entry, Section):
                continue
            widget = getattr(self, entry.key, None)
            if widget is None:
                continue
            if isinstance(widget, PercentOrValueInput):
                widget.set_value(None)
                widget.line.setStyleSheet("")
                continue
            if isinstance(widget, QLineEdit):
                widget.clear()
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(0)
            elif isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                widget.setValue(widget.minimum())
            widget.setStyleSheet("")

        self._on_field_changed()

        if self.controller and self.controller.engine:
            self.controller.engine._log("Maintenance: All fields cleared.")

    # ── Validation ───────────────────────────────────────────────────────
    def freeze(self, frozen: bool = True):
        freeze_form(MAINTENANCE_FIELDS, self, frozen)
        freeze_widgets(frozen, self.btn_load_suggested, self.btn_clear_all)

    def clear_validation(self):
        clear_field_styles(MAINTENANCE_FIELDS, self)

    def validate(self) -> dict:
        return validate_form(MAINTENANCE_FIELDS, self)

    def get_data(self) -> dict:
        return {"chunk": "maintenance_data", "data": self.get_data_dict()}
