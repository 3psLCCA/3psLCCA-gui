"""SOR numbers in the structure work and BOQ reports.

Rule: each database (SOR or custom database) in a report gets a number, in
the order it first appears (category, component, item; trashed items
skipped). The number follows the change mark, as one superscript (abc¹, edf§ 2).
Numbers are used only with two or more databases; with one, the legend names
it. Excel and manual rows never get a number.
"""
import re

import pytest

from three_ps_lcca_gui.code_to_typst import boq_typst, structure_work_data_typst as swd
from three_ps_lcca_gui.code_to_typst.typst_helpers import THIN_SPACE
from three_ps_lcca_gui.gui.components.structure.material_flags import (
    db_label, material_db_key, report_databases,
)
from three_ps_lcca_gui.gui.components.utils.common_requested_data import set_controller
from three_ps_lcca_gui.gui.components.utils.definitions import STRUCTURE_CHUNKS

BIHAR = "INDIA/Bihar/RCD SOR 2025"
MAHA = "INDIA/Maharashtra/PWD SSR 2022-23"
KARN = "INDIA/Karnataka/KPWD SOR 2023-24"
CUSTOM = "custom::My Rates"


def db_item(name, key, modified=False, trash=False):
    original = {"action": "custom_db" if key.startswith("custom::") else "internal_db",
                "db_key": key, "src_id": "A1", "name": name, "unit": "cum",
                "rate": 100.0, "rate_src": "SOR"}
    rate = 101.0 if modified else 100.0
    return {"values": {"material_name": name, "src_id": "A1", "unit": "cum",
                       "quantity": 2.0, "rate": rate, "rate_source": "SOR"},
            "meta": {"db_original": original}, "state": {"in_trash": trash}}


def excel_item(name):
    original = {"action": "excel", "name": name, "unit": "cum", "rate": 5.0, "quantity": 1.0}
    return {"values": {"material_name": name, "unit": "cum", "quantity": 1.0, "rate": 5.0},
            "meta": {"db_original": original}, "state": {}}


def manual_item(name):
    return {"values": {"material_name": name, "unit": "cum", "quantity": 1.0, "rate": 5.0},
            "meta": {}, "state": {}}


class Ctrl:
    def __init__(self, chunks):
        self.chunks = chunks
        self.info = {"project_name": "P", "project_currency": "INR"}

    def get_fresh_chunk(self, name):
        return self.info if name == "general_info" else self.chunks.get(name, {})

    get_chunk = get_fresh_chunk


def reports(chunks):
    ctrl = Ctrl(chunks)
    set_controller(ctrl)
    parts = boq_typst.boq_parts(ctrl)
    return swd.structure_work_data_to_typst(ctrl), parts["tables"] + "\n" + parts["legend"]


def cell(name, *sup):
    """The material cell as Typst: name and one superscript (mark, number)."""
    return f'[#"{name}"#super("{THIN_SPACE.join(sup)}")]'


def db_list(*labels):
    """Regex for the numbered "Databases:" line listing *labels* in order."""
    return r'"Databases: "' + r".*".join(
        rf'#super\("{n}"\)#h\(0\.17em\)#"{label}' for n, label in enumerate(labels, 1))


C1, C2, C3, C4 = (c for c, _ in STRUCTURE_CHUNKS)


# ── material_db_key / report_databases / db_label ────────────────────────

@pytest.mark.parametrize("item,key", [
    (db_item("a", BIHAR), BIHAR),
    (db_item("a", CUSTOM), CUSTOM),
    (excel_item("a"), ""),
    (manual_item("a"), ""),
    ({}, ""), (None, ""), ({"meta": None}, ""), ({"meta": {"db_original": "x"}}, ""),
    ({"meta": {"db_original": {"action": "internal_db"}}}, ""),
    ({"meta": {"db_original": {"action": "internal_db", "db_key": 5}}}, ""),
    ({"meta": {"db_original": {"action": "internal_db", "db_key": f"  {BIHAR} "}}}, BIHAR),
    ({"meta": {"source": "db", "source_db_key": BIHAR}}, ""),   # no snapshot: no database
])
def test_material_db_key(item, key):
    assert material_db_key(item) == key


def test_report_databases_first_seen_order_no_repeats():
    items = [db_item("a", MAHA), excel_item("x"), db_item("b", BIHAR),
             db_item("c", MAHA, True), manual_item("m"), db_item("d", CUSTOM),
             db_item("e", KARN)]
    assert report_databases(items) == [MAHA, BIHAR, CUSTOM, KARN]


def test_report_databases_skips_trash():
    items = [db_item("a", KARN, trash=True), db_item("b", BIHAR), db_item("c", KARN)]
    assert report_databases(items) == [BIHAR, KARN]


def test_report_databases_none():
    assert report_databases([excel_item("x"), manual_item("m")]) == []
    assert report_databases([]) == []


@pytest.mark.parametrize("key,label", [
    (BIHAR, "Bihar – RCD SOR 2025"),
    ("INDIA/Madhya_Pradesh/MPPWD SOR 2025", "Madhya Pradesh – MPPWD SOR 2025"),
    ("INDIA/Maharashtra/Nagpur/NMC/2022", "Maharashtra – Nagpur – NMC – 2022"),
    ("INDIA/MumbaiSOR", "MumbaiSOR"),
    ("INDIA", "INDIA"),
    (CUSTOM, "My Rates (Custom)"),
])
def test_db_label(key, label):
    assert db_label(key) == label


# ── cell and legend ──────────────────────────────────────────────────────

@pytest.mark.parametrize("source,number,sup", [
    ("db", 1, ("1",)),
    ("db_modified", None, ("§",)),
    ("db_modified", 2, ("§", "2")),
    ("custom_db", 3, ("¶", "3")),
    ("custom_db_modified", 4, ("‖", "4")),
    ("excel", None, ("†",)),
    ("excel_modified", None, ("‡",)),
    ("manual", None, ("#",)),
])
def test_mat_cell(source, number, sup):
    assert swd.mat_cell("abc", source, number) == cell("abc", *sup)


def test_mat_cell_database_value_has_no_mark():
    assert swd.mat_cell("abc", "db", None) == '"abc"'


def test_legend_without_databases():
    text = swd.legend("INR")
    assert "Database:" not in text and "Databases:" not in text


def test_legend_one_database_named_no_numbers():
    text = swd.legend("INR", [BIHAR])
    assert "Database: Bihar – RCD SOR 2025" in text and '#super("1")' not in text


def test_legend_numbers_databases_in_order():
    text = swd.legend("INR", [MAHA, CUSTOM, BIHAR])
    assert re.search(db_list("Maharashtra", r"My Rates \(Custom\)", "Bihar"), text)


# ── the reports ──────────────────────────────────────────────────────────

def test_three_sors_numbered_same_in_both_reports():
    chunks = {
        C1: {"Pile": [db_item("p1", MAHA), db_item("p2", BIHAR, True), manual_item("p3")]},
        C2: {"Pier": [db_item("q1", BIHAR), db_item("q2", MAHA, True), db_item("q3", CUSTOM)],
             "Old": [db_item("old", KARN, trash=True)]},
        C3: {"Deck": [db_item("d1", KARN, True), db_item("d2", CUSTOM, True),
                      excel_item("d3")]},
    }
    for text in reports(chunks):
        assert cell("p1", "1") in text
        assert cell("p2", "§", "2") in text
        assert cell("p3", "#") in text
        assert cell("q1", "2") in text
        assert cell("q2", "§", "1") in text
        assert cell("q3", "¶", "3") in text
        assert cell("d1", "§", "4") in text          # trashed Karnataka item took no number
        assert cell("d2", "‖", "4") not in text and cell("d2", "‖", "3") in text
        assert cell("d3", "†") in text
        assert re.search(db_list("Maharashtra", "Bihar", "My Rates", "Karnataka"), text)


def test_one_sor_no_numbers_legend_names_it():
    chunks = {C1: {"Pile": [db_item("p1", BIHAR), db_item("p2", BIHAR, True),
                            excel_item("p3"), manual_item("p4")]}}
    for text in reports(chunks):
        assert '"p1"' in text and '[#"p1"#super' not in text
        assert cell("p2", "§") in text
        assert "Database: Bihar – RCD SOR 2025" in text
        assert "Databases:" not in text


def test_one_sor_plus_custom_is_two_databases():
    chunks = {C1: {"Pile": [db_item("p1", BIHAR), db_item("p2", CUSTOM)]}}
    for text in reports(chunks):
        assert cell("p1", "1") in text and cell("p2", "¶", "2") in text


def test_second_sor_only_in_trash_means_one_database():
    chunks = {C1: {"Pile": [db_item("p1", BIHAR), db_item("p2", MAHA, trash=True)]}}
    for text in reports(chunks):
        assert "Database: Bihar" in text and '#super("1")' not in text


def test_no_database_no_database_line():
    chunks = {C1: {"Pile": [excel_item("p1"), manual_item("p2")]}}
    for text in reports(chunks):
        assert "Database" not in text.replace("Database value", "")
