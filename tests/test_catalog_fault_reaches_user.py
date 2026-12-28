"""A missing or outdated material catalog (TPS-E101 / TPS-E102) reaches the
user from every place that reads it; none of them may turn it into an empty
list, an empty suggestion box or "database not found"."""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.faults import AppError, AppFault  # noqa: E402
from three_ps_lcca_gui.gui.components.global_info.main import GeneralInfo  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.registry import material_catalog  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets import material_dialog  # noqa: E402
from fake_project import SignalController, StoreEngine  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(params=[AppFault.CATALOG_MISSING, AppFault.CATALOG_OUTDATED])
def no_catalog(request, monkeypatch):
    def fail(*args, **kwargs):
        raise AppError(request.param, path="material_catalog.json", found=0, needed=1)
    monkeypatch.setattr(material_catalog, "get_registry", fail)
    return request.param


@pytest.mark.parametrize("read", [
    lambda: material_dialog._list_sor_options("India"),
    lambda: material_dialog._list_sor_sheet_components(),
    lambda: material_dialog._load_material_suggestions(),
    lambda: GeneralInfo(controller=SignalController(StoreEngine({})))._populate_sor_combo("India"),
], ids=["sor_options", "sor_sheet_components", "material_suggestions", "general_info_sor_list"])
def test_catalog_fault_is_not_swallowed(no_catalog, read):
    with pytest.raises(AppError) as err:
        read()
    assert err.value.fault is no_catalog
