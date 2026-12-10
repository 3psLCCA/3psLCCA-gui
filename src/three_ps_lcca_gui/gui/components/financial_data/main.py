from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from three_ps_lcca_gui.gui._CONFIG import HIDE_SUGGESTED_VALUES_BTN
from ..base_widget import ScrollableForm
from ..utils.form_builder.form_definitions import FieldDef, Section
from ..utils.form_builder.form_builder import build_form
from ..utils.validation_helpers import clear_field_styles, freeze_form, freeze_widgets, validate_form, confirm_clear_all



FINANCIAL_FIELDS = [
    Section("Financial Data"),
    FieldDef(
        "discount_rate",
        "Discount Rate",
        "The average rate used to convert future cash flows into present value. Reflects the time value of money and investment risk (Real discount rate, not inflation adjusted).",
        "float",
        options=(0.0, 100.0, 2),
        unit="(%)",
        required=True,
        doc_slug=["Financial_data", "Discount_rate"],
    ),
    FieldDef("discount_rate_source", "Source: Discount Rate", "", "text"),
    FieldDef(
        "inflation_rate",
        "Inflation Rate",
        "Expected average annual increase in consumer price index or WPI over time.",
        "float",
        options=(0.0, 100.0, 2),
        unit="(%)",
        required=True,
        doc_slug=["Financial_data", "Inflation_rate"],
    ),
    FieldDef("inflation_rate_source", "Source: Inflation Rate", "", "text"),
    FieldDef(
        "interest_rate",
        "Interest Rate",
        "The borrowing or lending rate applied to capital financing.",
        "float",
        options=(0.0, 100.0, 2),
        unit="(%)",
        required=True,
        doc_slug=["Financial_data", "Interest_rate"],
    ),
    FieldDef("interest_rate_source", "Source: Interest Rate", "", "text"),
    FieldDef(
        "investment_ratio",
        "Investment Ratio",
        "Proportion of total cost financed through investment (0 to 1).",
        "float",
        options=(0.0, 1.0, 4),
        required=True,
        doc_slug=["Financial_data", "Investment_ratio"],
    ),
    FieldDef("investment_ratio_source", "Source: Investment Ratio", "", "text"),
]

FINANCIAL_WARN_RULES = {
    "discount_rate": (0.01, 30.0,
                      "Discount Rate is 0 - please verify the value",
                      "Discount Rate exceeds 30% - values this high are uncommon; confirm the rate reflects the project's real discount rate (not a nominal rate)"),
    "inflation_rate": (0.0, 25.0,
                       None,
                       "Inflation Rate exceeds 25% - this is unusually high; confirm it represents the expected annual price increase for the project region"),
    "interest_rate": (0.0, 35.0,
                      None,
                      "Interest Rate exceeds 35% - this is atypically high; verify it reflects the actual borrowing or lending rate applicable to this project"),
}

SUGGESTED_VALUES = {
    # ── Economic Parameters ───────────────────────────────────────────────
    "discount_rate": 6.70,
    "inflation_rate": 5.15,
    "interest_rate": 7.75,
    # ── Sources ───────────────────────────────────────────────────────────
    "discount_rate_source": (
        "CEIC Data. Long-Term Interest Rate – India. "
        "https://www.ceicdata.com/en/indicator/india/long-term-interest-rate, 2026."
    ),
    "inflation_rate_source": (
        "World Bank. Inflation, consumer prices (annual %) – India (Indicator: FP.CPI.TOTL.ZG). "
        "https://data.worldbank.org/indicator/FP.CPI.TOTL.ZG?locations=IN, 2026."
    ),
    "interest_rate_source": (
        "National Asset Reconstruction Company Ltd. (NABFID). NABFID Lending Rate. "
        "https://nabfid.org/nabfid-lending-rate, 2026."
    ),
}


class FinancialData(ScrollableForm):
    def __init__(self, controller=None):
        super().__init__(controller=controller, chunk_name="financial_data")

        self.required_keys = build_form(self, FINANCIAL_FIELDS, max_cols=2)  # value + its source per row

        # ── Buttons row ───────────────────────────────────────────────────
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

    # ── Suggested values ──────────────────────────────────────────────────────

    def load_suggested_values(self):
        for key, val in SUGGESTED_VALUES.items():
            widget = getattr(self, key, None)
            if widget is None:
                continue
            if isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                widget.setValue(val)
            elif isinstance(widget, QLineEdit):
                widget.setText(val)
            widget.setStyleSheet("")

        self._on_field_changed()

        if self.controller and self.controller.engine:
            self.controller.engine._log("Financial: Suggested values applied.")

    # ── Clear All ─────────────────────────────────────────────────────────────

    def clear_all(self):
        if not confirm_clear_all(self):
            return

        for entry in FINANCIAL_FIELDS:
            if isinstance(entry, Section):
                continue
            widget = getattr(self, entry.key, None)
            if widget is None:
                continue
            if isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                widget.setValue(widget.minimum())
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(0)
            elif hasattr(widget, "clear"):
                widget.clear()
            widget.setStyleSheet("")

        self._on_field_changed()

        if self.controller and self.controller.engine:
            self.controller.engine._log("Financial: All fields cleared.")

    # ── Validation ────────────────────────────────────────────────────────────

    def freeze(self, frozen: bool = True):
        freeze_form(FINANCIAL_FIELDS, self, frozen)
        freeze_widgets(frozen, self.btn_load_suggested, self.btn_clear_all)

    def clear_validation(self):
        clear_field_styles(FINANCIAL_FIELDS, self)

    def validate(self):
        result = validate_form(FINANCIAL_FIELDS, self, warn_rules=FINANCIAL_WARN_RULES)
        result["warnings"].extend(self._rate_warnings())
        return result

    def _rate_warnings(self) -> list[str]:
        """Cross-field checks: how the rates relate to each other."""
        discount = self.discount_rate.value()
        inflation = self.inflation_rate.value()
        interest = self.interest_rate.value()
        ratio = self.investment_ratio.value()
        warnings = []
        # The core discounts with (1 + inflation) / (1 + discount) per year,
        # so inflation above discount means a negative real discount rate.
        if inflation > discount:
            warnings.append(
                f"Inflation Rate ({inflation:g}%) is higher than Discount Rate "
                f"({discount:g}%), giving a negative real discount rate - "
                "please verify the values"
            )
        # Interest only matters when part of the cost is financed.
        if ratio > 0 and interest == 0:
            warnings.append(
                f"Interest Rate is 0 while part of the cost is financed "
                f"(Investment Ratio {ratio:g}) - please verify the value"
            )
        elif ratio > 0 and interest < inflation:
            warnings.append(
                f"Interest Rate ({interest:g}%) is lower than Inflation Rate "
                f"({inflation:g}%) - please verify the values"
            )
        return warnings

    def get_data(self) -> dict:
        return {"chunk": "financial_data", "data": self.get_data_dict()}


