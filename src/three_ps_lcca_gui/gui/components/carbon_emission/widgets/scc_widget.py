from PySide6.QtWidgets import QFormLayout, QStackedWidget, QWidget

from three_ps_lcca_gui.gui._CONFIG import DEV_MODE
from ...base_widget import BaseDataWidget
from ...utils.form_builder.form_definitions import FieldDef
from ...utils.form_builder.form_builder import build_form
from ...utils.validation_helpers import freeze_form, clear_field_styles
from .scc_tabs.ricke import RickeWidget
from .scc_tabs.custom import CustomWidget
from three_ps_lcca_gui.gui.components.utils.common_requested_data import get_chunk

_SELECTOR_LABELS = ["K. Ricke et al. (Country-Level)", "Custom / Manual Override"]

_SELECTOR_FIELDS = [
    FieldDef("selector", "Mode", "", "combo", options=_SELECTOR_LABELS, combo_placeholder=""),
]


class SCCWidget(BaseDataWidget):
    def __init__(self, controller=None):
        super().__init__(controller=controller, chunk_name="social_cost_data")

        # ── selector form (header) ─────────────────────────────────────────────
        # Sits as the first row of the shown tab's form, so it scrolls with
        # the fields; that form gives the page margins
        self._header = QWidget()
        self.form = QFormLayout(self._header)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(8)
        build_form(self, _SELECTOR_FIELDS)

        # ── stacked content ────────────────────────────────────────────────────
        self._stack = QStackedWidget()
        # project_controller only to read the project (currency, country): with
        # controller set they would load and save a chunk of their own
        self._sub_a = RickeWidget(project_controller=controller)
        self._sub_b = CustomWidget(project_controller=controller)
        self._stack.addWidget(self._sub_a)  # index 0
        self._stack.addWidget(self._sub_b)  # index 1

        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)
        self.layout.addWidget(self._stack)
        self._on_mode_changed(0)

        self._field_map["selector"].currentIndexChanged.connect(self._on_mode_changed)

        # propagate sub-widget changes up so SCCWidget autosaves the full nested chunk
        self._sub_a.data_changed.connect(self._on_field_changed)
        self._sub_b.data_changed.connect(self._on_field_changed)

    def _on_mode_changed(self, idx: int):
        """Show the tab for the mode and move the Mode row to its top."""
        for sub in (self._sub_a, self._sub_b):
            if sub.form.indexOf(self._header) != -1:
                sub.form.takeRow(self._header)
        self._stack.setCurrentIndex(idx)
        self._stack.widget(idx).form.insertRow(0, self._header)

    def _active(self):
        return self._stack.currentWidget()

    def freeze(self, frozen: bool = True):
        freeze_form(_SELECTOR_FIELDS, self, frozen)
        for sub in (self._sub_a, self._sub_b):
            sub.freeze(frozen)

    def validate(self) -> dict:
        result = self._active().validate()
        if isinstance(result, dict):
            return result
        return {"errors": [], "warnings": []}

    def clear_validation(self):
        clear_field_styles(_SELECTOR_FIELDS, self)
        self._sub_a.clear_validation()
        self._sub_b.clear_validation()

    def get_data_dict(self) -> dict:
        if self.controller and self.controller.engine and self.controller.engine.is_active():
            chunk = get_chunk(self.controller, self.chunk_name)
        else:
            chunk = {}

        idx = self._field_map["selector"].currentIndex()
        label = _SELECTOR_LABELS[idx]
        chunk["source"] = label

        if idx == 0:
            chunk["ricke"] = self._sub_a.get_ricke_data()
            chunk["result"] = self._sub_a.get_result_data(label)
        else:
            chunk["custom"] = self._sub_b.get_custom_data()
            chunk["result"] = self._sub_b.get_result_data(label)

        return chunk

    def get_data(self) -> dict:
        chunk = {"chunk": "social_cost_data", "data": self.get_data_dict()}
        if DEV_MODE:
            print(f"[SCCWidget] storing chunk: {chunk}")
        return chunk

    def load_data(self, data: dict):
        self._loading = True
        try:
            source = data.get("source")
            # A new project has no source yet: Ricke is the first option
            idx = _SELECTOR_LABELS.index(source) if source in _SELECTOR_LABELS else 0
            self._field_map["selector"].setCurrentIndex(idx)
            self._sub_a.load_data_dict(data.get("ricke", {}))
            self._sub_b.load_data_dict(data.get("custom", {}))
        finally:
            self._loading = False

    def load_data_dict(self, data: dict):
        self.load_data(data)

    def refresh_from_engine(self):
        if not self.controller or not self.controller.engine:
            return
        if not self.controller.engine.is_active() or not self.chunk_name:
            return
        data = get_chunk(self.controller, self.chunk_name)
        if data:
            self.load_data(data)
        # the country lock sets Ricke's iso3: loading, not an edit to save
        self._loading = True
        try:
            self._sub_a.refresh_from_engine()
            self._sub_b.refresh_from_engine()
        finally:
            self._loading = False
