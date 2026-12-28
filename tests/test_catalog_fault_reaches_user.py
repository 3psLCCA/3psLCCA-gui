"""A missing or outdated material catalog (TPS-E101 / TPS-E102) does not block
the app: every place that reads it carries on without it (no suggestions, no
shipped SOR databases; manual and custom materials still work), and the user
is told: the fault is recorded (red snackbar with Report) and the SOR list or
the dialog's "Suggestions from" line shows its number. Checks numbers only."""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.faults import AppError, AppFault  # noqa: E402
from three_ps_lcca_gui.gui import error_handler  # noqa: E402
from three_ps_lcca_gui.gui.components.global_info.main import GeneralInfo  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.registry import material_catalog  # noqa: E402
from three_ps_lcca_gui.gui.components.structure.widgets import material_dialog  # noqa: E402
from fake_project import SignalController, StoreEngine  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
SAVED = "INDIA/Madhya_Pradesh/MPPWD SOR 2025"


@pytest.fixture(autouse=True)
def no_custom_databases(monkeypatch):
    """Never read the user's own custom databases."""
    monkeypatch.setattr(material_dialog, "CustomMaterialDB", None)


@pytest.fixture(params=[AppFault.CATALOG_MISSING, AppFault.CATALOG_OUTDATED])
def no_catalog(request, monkeypatch):
    """The catalog fails with this fault; returns the numbers recorded."""
    def fail(*args, **kwargs):
        raise AppError(request.param, path="material_catalog.json", found=0, needed=1)
    monkeypatch.setattr(material_catalog, "get_registry", fail)
    monkeypatch.setattr(material_dialog, "_reported_faults", set())
    recorded = []
    monkeypatch.setattr(error_handler, "record",
                        lambda message, **k: recorded.append(message.split(":")[0]))
    return request.param, recorded


class OneCustomDatabase:
    """Stands in for the user's custom databases: one named "Mine"."""
    def list_db_names(self):
        return ["Mine"]


def general_info():
    return GeneralInfo(controller=SignalController(StoreEngine({})))


def assert_kept_and_not_pickable(page, saved):
    cb = page.sor_database
    assert cb.currentData() == saved  # nothing chosen for the user, nothing lost
    assert not cb.model().item(cb.currentIndex()).isEnabled()
    assert page.get_data_dict()["sor_database"] == saved  # saving keeps it


@pytest.mark.parametrize("read, empty", [
    (lambda: material_dialog._list_sor_sheet_components(), []),
    (lambda: material_dialog._load_material_suggestions(db_keys=[SAVED]), {}),
    (lambda: material_dialog._list_sor_options("India"), []),
], ids=["sor_sheet_components", "material_suggestions", "sor_options"])
def test_each_reader_carries_on_and_records_the_fault(no_catalog, read, empty):
    fault, recorded = no_catalog
    assert read() == empty
    assert recorded and set(recorded) == {fault.value}


def test_a_fault_is_recorded_once_however_often_the_catalog_is_read(no_catalog):
    fault, recorded = no_catalog
    material_dialog._list_sor_options("India")
    material_dialog._list_sor_sheet_components()
    material_dialog._load_material_suggestions(db_keys=[SAVED])
    assert recorded == [fault.value]


def test_material_dialog_opens_and_says_why(no_catalog):
    fault, recorded = no_catalog
    d = material_dialog.MaterialDialog("Excavation", sor_db_key=SAVED,
                                       currency="INR", unit_system="metric")
    try:
        assert any(fault.value in label.text()
                   for label in d.findChildren(QtWidgets.QLabel))
        assert fault.value in recorded
    finally:
        d.deleteLater()


@pytest.mark.parametrize("saved", [SAVED, ""], ids=["saved_database", "none_saved"])
def test_general_info_list_says_why_and_keeps_the_saved_database(no_catalog, saved):
    fault, recorded = no_catalog
    page = general_info()
    page._populate_sor_combo("India", saved)
    cb = page.sor_database
    assert fault.value in cb.currentText() and fault.value in cb.toolTip()
    assert_kept_and_not_pickable(page, saved)
    assert fault.value in recorded


def test_with_custom_databases_the_list_can_be_used_and_keeps_the_saved_database(
        no_catalog, monkeypatch):
    fault, _ = no_catalog
    monkeypatch.setattr(material_dialog, "CustomMaterialDB", OneCustomDatabase)
    page = general_info()
    page._populate_sor_combo("India", SAVED)
    cb = page.sor_database
    assert cb.isEnabled() and cb.findData("custom::Mine") >= 0
    assert fault.value in cb.currentText()
    assert_kept_and_not_pickable(page, SAVED)


def test_a_deleted_custom_database_is_not_blamed_on_the_catalog(no_catalog):
    fault, _ = no_catalog
    page = general_info()
    page._populate_sor_combo("India", "custom::Gone")
    cb = page.sor_database
    assert "TPS-" not in cb.currentText()  # its own reason, not the catalog's
    assert fault.value in cb.toolTip()
    assert_kept_and_not_pickable(page, "custom::Gone")


def test_general_info_list_has_no_note_when_the_catalog_reads():
    page = general_info()
    page._populate_sor_combo("India", "")
    cb = page.sor_database
    assert cb.toolTip() == ""
    assert not any("TPS-" in cb.itemText(i) for i in range(cb.count()))
