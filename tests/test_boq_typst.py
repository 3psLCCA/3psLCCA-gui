"""Tests for the Bill of Quantities PDF (code_to_typst/boq_typst.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from three_ps_lcca_gui.code_to_typst import boq_typst  # noqa: E402
from three_ps_lcca_gui.code_to_typst.typst_helpers import s  # noqa: E402
from three_ps_lcca_gui.gui.components.structure import excel_exporter as ex  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.common_requested_data import set_controller  # noqa: E402
from three_ps_lcca_gui.gui.components.utils.definitions import STRUCTURE_CHUNKS  # noqa: E402

FIRST, SECOND = STRUCTURE_CHUNKS[0][0], STRUCTURE_CHUNKS[1][0]


def _item(name, qty, rate, unit="cum", trash=False, source="db"):
    return {
        "values": {"material_name": name, "quantity": qty, "rate": rate, "unit": unit},
        "state": {"in_trash": trash},
        "meta": {"source": source},
    }


class Ctrl:
    def __init__(self, chunks, info=None):
        self.chunks = chunks
        self.info = info or {"project_name": "Bridge & Co_1", "project_currency": "INR"}

    def get_fresh_chunk(self, name):
        return self.info if name == "general_info" else self.chunks.get(name, {})

    get_chunk = get_fresh_chunk


def _ctrl(**over):
    chunks = {FIRST: {
        "Pier": [_item("Concrete M30", 10, 100), _item("Steel & Bar", 2, 250.5),
                 _item("Old", 5, 5, trash=True)],
        "Cap": [_item("Form_work", "3", "2")],
    }}
    chunks.update(over)
    c = Ctrl(chunks)
    set_controller(c)
    return c


@pytest.fixture
def parts():
    return boq_typst.boq_parts(_ctrl())


def test_numbering_and_totals(parts):
    text = parts["tables"] + parts["summary"]
    for no in ("1.1.1", "1.1.2", "1.2.1"):
        assert s(no) in text
    assert "Subtotal - Pier" in text and "Subtotal - Cap" in text and "GRAND TOTAL" in text
    assert "1,501.00" in text and "1,507.00" in text  # Pier 1000 + 501; Cap 6
    assert parts["n_items"] == 3 and parts["grand"] == pytest.approx(1507.0)


def test_trashed_items_skipped(parts):
    assert "Old" not in parts["tables"]


def test_names_are_typst_strings(parts):
    assert s("Steel & Bar") in parts["tables"] and s("Form_work") in parts["tables"]


def test_string_numbers_coerced(parts):
    assert "6.00" in parts["tables"]


def test_bad_values_become_zero():
    parts = boq_typst.boq_parts(Ctrl({FIRST: {"X": [_item("A", None, "abc")]}}))
    assert "0.00" in parts["tables"] and "GRAND TOTAL" in parts["summary"]


@pytest.mark.parametrize("chunks", [{}, {FIRST: {"X": [_item("A", 1, 1, trash=True)]}}])
def test_nothing_to_show_returns_none(chunks):
    c = Ctrl(chunks)
    set_controller(c)
    assert boq_typst.boq_parts(c) is None


def test_one_table_per_category_and_numbering():
    c = Ctrl({FIRST: {"A": [_item("m", 1, 1)]}, SECOND: {"B": [_item("n", 2, 3)]}})
    set_controller(c)
    parts = boq_typst.boq_parts(c)
    assert s("1.1.1") in parts["tables"] and s("2.1.1") in parts["tables"]
    assert f"<tab:boq_{FIRST}>" in parts["tables"] and f"<tab:boq_{SECOND}>" in parts["tables"]
    assert "GRAND TOTAL" not in parts["tables"] and "7.00" in parts["summary"]


def test_document_order():
    c = _ctrl(bridge_data={"bridge_name": "T", "span": 30})
    source, assets = boq_typst.boq_document(c)
    order = [source.index(k) for k in (
        "Total Initial Construction Cost", '"Input data"', "<tab:bridge_data>",
        '"Detailed bill of quantities"', f"<tab:boq_{FIRST}>", '"Summary of costs"',
        "<tab:boq_summary>")]
    assert order == sorted(order)
    assert "logo.png" in assets


def test_export_writes_pdf(tmp_path):
    c = _ctrl()
    c.info["project_name"] = 'Odd "#$*_<x>\\ name'
    out = tmp_path / "boq.pdf"
    ex.export_boq_pdf(c, str(out))
    assert out.read_bytes()[:5] == b"%PDF-"


def test_export_with_no_items_still_writes_pdf(tmp_path):
    c = _ctrl(**{FIRST: {}})
    out = tmp_path / "boq.pdf"
    ex.export_boq_pdf(c, str(out))
    assert out.read_bytes()[:5] == b"%PDF-"


def test_pdf_format_needs_typst(monkeypatch):
    fmt = next(f for f in ex.BOQ_FORMATS if f["ext"] == ".pdf")
    assert fmt["requires"] == "typst"
    assert ex.format_available(fmt) == (True, "")
    monkeypatch.setattr(ex.importlib.util, "find_spec", lambda name: None)
    assert ex.format_available(fmt) == (False, "pip install typst")
