from PySide6.QtWidgets import QWidget, QVBoxLayout, QTabWidget
from PySide6.QtCore import Qt, Signal
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.material_emissions import MaterialEmissions
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.transport_emissions import (
    TransportEmissions,
)
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.machinery_emissions import (
    MachineryEmissions,
)
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.traffic_emissions import TrafficEmissions
from three_ps_lcca_gui.gui.components.carbon_emission.widgets.scc_widget import SCCWidget
from three_ps_lcca_gui.gui.components.utils.form_builder.form_builder import make_section_label


class CarbonEmissionTabView(QWidget):
    tab_changed = Signal(str)  # emits the tab name when user clicks a tab

    def __init__(self, controller=None, on_step=None):
        super().__init__()

        # page title and margins as on Construction Works Data (structure/main.py)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24, 20, 24, 16)
        main_layout.setSpacing(16)
        main_layout.addWidget(make_section_label("Carbon Emissions Data", pad_top=4, pad_bottom=0))

        self.tab_view = QTabWidget()

        tabs = [
            (SCCWidget, "Social Cost of Carbon"),
            (MaterialEmissions, "Material Emissions"),
            (TransportEmissions, "Transportation Emissions"),
            (MachineryEmissions, "Machinery/Equipment Emissions"),
            (TrafficEmissions, "Traffic Rerouting Emissions"),
        ]
        for k, (cls, title) in enumerate(tabs, 1):
            # on_step(tab_name, k, total) reports each sub-tab before it is
            # built, so the loading UI can say what is happening.
            if on_step:
                on_step(title, k, len(tabs))
            self.tab_view.addTab(cls(controller=controller), title)

        main_layout.addWidget(self.tab_view)
        self.tab_view.currentChanged.connect(self._on_tab_changed)

    def freeze(self, frozen: bool = True):
        for i in range(self.tab_view.count()):
            tab = self.tab_view.widget(i)
            if hasattr(tab, "freeze"):
                tab.freeze(frozen)

    def validate_tabs(self) -> dict[str, dict]:
        """Return per-tab validation dicts keyed by tab title."""
        per_tab = {}
        for i in range(self.tab_view.count()):
            tab = self.tab_view.widget(i)
            if not hasattr(tab, "validate"):
                continue
            result = tab.validate()
            name = self.tab_view.tabText(i)
            if isinstance(result, dict):
                errors = list(result.get("errors", []))
                warnings = list(result.get("warnings", []))
            else:
                from three_ps_lcca_gui.gui.components.utils.form_builder.form_definitions import ValidationStatus
                status, issues = result
                errors = list(issues) if status == ValidationStatus.ERROR else []
                warnings = list(issues) if status == ValidationStatus.WARNING else []
            if errors or warnings:
                per_tab[name] = {"errors": errors, "warnings": warnings}
        return per_tab

    def validate(self) -> dict:
        all_errors = []
        all_warnings = []
        for name, res in self.validate_tabs().items():
            all_errors.extend(f"{name}: {msg}" for msg in res["errors"])
            all_warnings.extend(f"{name}: {msg}" for msg in res["warnings"])
        return {"errors": all_errors, "warnings": all_warnings}

    def get_data(self) -> dict:
        data = {}
        for i in range(self.tab_view.count()):
            tab = self.tab_view.widget(i)
            if hasattr(tab, "get_data"):
                result = tab.get_data()
                data[result["chunk"]] = result["data"]
        return {"chunk": "carbon_emission_data", "data": data}

    def _on_tab_changed(self, index: int):
        self.tab_changed.emit(self.tab_view.tabText(index))

    def select_tab(self, name):
        tabs = [
            "Social Cost of Carbon",
            "Material Emissions",
            "Transportation Emissions",
            "Machinery/Equipment Emissions",
            "Traffic Rerouting Emissions",
        ]
        if name in tabs:
            self.tab_view.setCurrentIndex(tabs.index(name))


