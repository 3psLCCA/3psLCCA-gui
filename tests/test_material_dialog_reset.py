"""Add Material dialog: "Add to Table" and a search-category change return
every input to its new-dialog state.

Clearing the name in code does not emit textEdited, so the DB-filled values
(Item ID, unit, carbon, conversion factor, lock) used to stay behind.
"""
import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtTest import QTest  # noqa: E402

from three_ps_lcca_gui.gui.components.structure.widgets.material_dialog import MaterialDialog  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _state(d):
    return {
        "name": d.name_in.text(),
        "id": d.id_in.text(),
        "id_read_only": d.id_in.isReadOnly(),
        "qty": d.qty_in.text(),
        "unit": d.unit_in.currentIndex(),
        "unit_enabled": d.unit_in.isEnabled(),
        "rate": d.rate_in.text(),
        "rate_read_only": d.rate_in.isReadOnly(),
        "rate_source": d.src_in.text(),
        "emission": d.carbon_em_in.text(),
        "per_unit": d.carbon_denom_cb.currentIndex(),
        "per_unit_enabled": d.carbon_denom_cb.isEnabled(),
        "carbon_source": d.carbon_src_in.text(),
        "conversion": d.conv_factor_in.text(),
        "recycle_on": d.recycle_chk.isChecked(),
        "scrap": d.scrap_in.text(),
        "recovery": d.recycling_perc_in.text(),
        "allow_edit": d._allow_edit_chk.isChecked(),
        "db_item": d._sor_item is not None,
    }


def _fill_from_db(d):
    """Fill and lock the dialog the way picking a database suggestion does."""
    d._sor_item = {"name": "Asphaltic Plug joint"}
    d._sor_filled_name = "Asphaltic Plug joint"
    d.name_in.setText("Asphaltic Plug joint")
    d.id_in.setText("14.19")
    d.qty_in.setText("100")
    d.unit_in.setCurrentIndex(3)
    d.rate_in.setText("15.00")
    d.src_in.setText("Andhra Pradesh SOR 2025-2026")
    d.carbon_em_in.setText("0.11")
    d.carbon_denom_cb.setCurrentIndex(5)
    d.carbon_src_in.setText("IFC")
    d.conv_factor_in.setText("2400")
    d.recycle_chk.setChecked(True)
    d.scrap_in.setText("50")
    d.recycling_perc_in.setText("90")
    d._lock_autofilled_fields(True)


@pytest.fixture
def fresh(qapp):
    d = MaterialDialog("Excavation")
    state = _state(d)
    d.deleteLater()
    return state


@pytest.fixture
def dialog(qapp):
    d = MaterialDialog("Excavation")
    _fill_from_db(d)
    yield d
    d.deleteLater()


def test_add_to_table_resets_every_field(dialog, fresh):
    dialog._reset_for_next("Asphaltic Plug joint")
    QTest.qWait(1000)                       # reset runs after the "✓ Added" pause
    assert _state(dialog) == fresh
    assert not dialog.carbon_chk.isChecked()
    assert dialog.save_btn.isEnabled() and dialog.save_btn.text() == "Add to Table"


def test_category_change_resets_every_field(dialog, fresh):
    dialog._on_type_filter_changed()
    assert _state(dialog) == fresh
    assert not dialog.carbon_chk.isChecked()


def test_category_change_keeps_fields_when_editing(qapp):
    data = {"values": {"material_name": "Backfilling", "quantity": 100, "unit": "m3",
                       "rate": 1000, "rate_source": "SOR 2023"},
            "meta": {}, "state": {}}
    d = MaterialDialog("Excavation", data=data)
    d._on_type_filter_changed()
    assert d.name_in.text() == "Backfilling"
    assert d.qty_in.text() == "100"
    assert d.rate_in.text() == "1000"
    d.deleteLater()


def test_reset_twice_is_stable(dialog, fresh):
    dialog._clear_fields()
    dialog._clear_fields()
    assert _state(dialog) == fresh
