"""Tests for the LCCA report (code_to_typst/lcca_report_typst.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from three_ps_lcca_gui.code_to_typst import lcca_report_typst as rep  # noqa: E402
from three_ps_lcca_gui.code_to_typst.report_keys import (  # noqa: E402
    KEY_SHOW_APPENDIX_A, KEY_SHOW_FINANCIAL, KEY_SHOW_TITLE_PAGE,
)
from three_ps_lcca_gui.gui.components.utils.common_requested_data import set_controller  # noqa: E402


class Ctrl:
    def __init__(self, chunks=None):
        self.chunks = chunks or {}

    def get_fresh_chunk(self, name):
        return self.chunks.get(name, {})

    get_chunk = get_fresh_chunk


@pytest.fixture
def ctrl():
    c = Ctrl({"general_info": {"project_name": "P", "project_currency": "INR"},
              "bridge_data": {"bridge_name": "Test Bridge", "span": 30}})
    set_controller(c)
    return c


def _keys(items):
    for item in items:
        if item.get("key"):
            yield item["key"]
        yield from _keys(item.get("children", []))


def test_schema_has_no_title_page():
    assert KEY_SHOW_TITLE_PAGE not in set(_keys(rep.REPORT_SCHEMA))


def test_sections_in_order(ctrl):
    body = rep.lcca_report_body(ctrl)
    order = [body.index(k) for k in (
        '"Table of Contents"', '"Introduction to Life Cycle Cost Assessment"', '"Input data"',
        "<tab:bridge_data>", '"LCCA results"', '"Summary and conclusions"',
        "Appendix A: Assumptions", "Appendix B: Calculation methodology")]
    assert order == sorted(order)
    assert "No calculated LCCA results available." in body


def test_config_turns_sections_off(ctrl):
    body = rep.lcca_report_body(ctrl, {KEY_SHOW_APPENDIX_A: False, KEY_SHOW_FINANCIAL: False})
    assert "Appendix A: Assumptions" not in body and '"Financial inputs"' not in body
    assert "Appendix B: Calculation methodology" in body


def test_failing_section_is_noted_not_dropped(ctrl, monkeypatch):
    def boom(_):
        raise ValueError("bad data")
    monkeypatch.setattr(rep, "financial_data_to_typst", boom)
    body = rep.lcca_report_body(ctrl)
    assert "Financial inputs could not be generated: bad data" in body


def test_report_compiles_to_pdf(ctrl, tmp_path):
    out = rep.build_lcca_report_pdf(ctrl, tmp_path / "r.pdf")
    assert out.read_bytes()[:5] == b"%PDF-"


def test_report_with_every_section_off_still_compiles(ctrl, tmp_path):
    off = {k: False for k in _keys(rep.REPORT_SCHEMA)}
    out = rep.build_lcca_report_pdf(ctrl, tmp_path / "r.pdf", off)
    assert out.read_bytes()[:5] == b"%PDF-"
