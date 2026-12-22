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
        "conversion": {who: inp.text() for who, inp in d._cf_inputs.items()},
        "cf_answers": dict(d._cf_answers),
        "eol_on": d.eol_chk.isChecked(),
        "reuse_pct": d.reuse_pct_in.text(),
        "reuse_rate": d.reuse_rate_in.text(),
        "scrap_pct": d.scrap_pct_in.text(),
        "scrap_rate": d.scrap_rate_in.text(),
        "dumping_rate": d.dumping_rate_in.text(),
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
    d._cf_inputs["Carbon"].setText("2400")
    d.eol_chk.setChecked(True)
    d.reuse_pct_in.setText("20")
    d.reuse_rate_in.setText("2000")
    d.scrap_pct_in.setText("70")
    d.scrap_rate_in.setText("50")
    d.dumping_rate_in.setText("300")
    d._lock_autofilled_fields(True)


@pytest.fixture
def fresh(qapp):
    d = MaterialDialog("Excavation", currency="INR", unit_system="metric")
    state = _state(d)
    d.deleteLater()
    return state


@pytest.fixture
def dialog(qapp):
    d = MaterialDialog("Excavation", currency="INR", unit_system="metric")
    _fill_from_db(d)
    yield d
    d.deleteLater()


def test_add_to_table_resets_every_field(dialog, fresh):
    dialog._reset_for_next()
    # The reset runs after the 800 ms "✓ Added" pause. Wait for it rather than
    # a fixed time: late in a full run the first event-loop pass also deletes
    # earlier tests' widgets, which can take longer than the margin.
    for _ in range(100):
        QTest.qWait(50)
        if dialog.save_btn.text() == "Add to Table":
            break
    assert _state(dialog) == fresh
    assert not dialog.carbon_chk.isChecked()
    assert dialog.save_btn.isEnabled() and dialog.save_btn.text() == "Add to Table"


def test_closing_during_added_pause_is_safe(qapp):
    """Closing the dialog before the reset fires must not touch deleted widgets."""
    import sys
    errors, hook = [], sys.excepthook
    sys.excepthook = lambda *exc: errors.append(exc[1])
    try:
        d = MaterialDialog("Excavation", currency="INR", unit_system="metric")
        d._reset_for_next()
        d.deleteLater()
        QTest.qWait(1200)
    finally:
        sys.excepthook = hook
    assert errors == []


def test_category_change_resets_every_field(dialog, fresh):
    dialog._on_type_filter_changed()
    assert _state(dialog) == fresh
    assert not dialog.carbon_chk.isChecked()


def test_category_change_keeps_fields_when_editing(qapp):
    data = {"values": {"material_name": "Backfilling", "quantity": 100, "unit": "m3",
                       "rate": 1000, "rate_source": "SOR 2023"},
            "meta": {}, "state": {}}
    d = MaterialDialog("Excavation", data=data, currency="INR", unit_system="metric")
    d._on_type_filter_changed()
    assert d.name_in.text() == "Backfilling"
    assert d.qty_in.text() == "100"
    assert d.rate_in.text() == "1000"
    d.deleteLater()


def test_reset_twice_is_stable(dialog, fresh):
    dialog._clear_fields()
    dialog._clear_fields()
    assert _state(dialog) == fresh
