"""Readers of general_info keep the app working when that chunk is missing or
blank (its files and manifest.json deleted): country falls back to Bridge Data,
then the default; currency and ISO3 follow the country; units are metric.
They only read: nothing is written."""
import pytest

from three_ps_lcca_gui.gui.components.utils import common_requested_data as crd

FULL = {"project_name": "P", "project_country": "Nepal",
        "project_currency": "NPR", "unit_system": "metric"}
BLANK = {"project_name": "", "project_country": "",
         "project_currency": "", "unit_system": ""}


class Controller:
    def __init__(self, chunks):
        self.chunks = chunks
        self.saved = []

    def get_chunk(self, chunk_name):
        return dict(self.chunks.get(chunk_name, {}))

    def save_chunk_data(self, chunk_name, data):
        self.saved.append(chunk_name)


def read_all(c):
    return (crd.get_project_country(c), crd.get_currency(c),
            crd.get_project_iso3(c), crd.get_unit_system(c), crd.get_project_name(c))


@pytest.mark.parametrize("chunks, expected", [
    # general_info saved: used as is
    ({"general_info": FULL}, ("Nepal", "NPR", "NPL", "metric", "P")),
    ({"general_info": FULL, "bridge_data": {"project_country": "India"}},
     ("Nepal", "NPR", "NPL", "metric", "P")),
    # general_info missing or saved blank: Bridge Data's country
    ({"bridge_data": {"project_country": "Nepal"}}, ("Nepal", "NPR", "NPL", "metric", "")),
    ({"general_info": BLANK, "bridge_data": {"project_country": "Nepal"}},
     ("Nepal", "NPR", "NPL", "metric", "")),
    # nothing holds a country: the New Project defaults
    ({}, ("India", "INR", "IND", "metric", "")),
    ({"general_info": BLANK, "bridge_data": {"project_country": ""}},
     ("India", "INR", "IND", "metric", "")),
])
def test_readers_fall_back(chunks, expected):
    c = Controller(chunks)
    assert read_all(c) == expected
    assert c.saved == []  # reading writes nothing


def test_saved_currency_wins_over_the_country():
    c = Controller({"general_info": {**BLANK, "project_currency": "USD"},
                    "bridge_data": {"project_country": "Nepal"}})
    assert crd.get_currency(c) == "USD"


@pytest.mark.parametrize("saved, read", [
    ("metric", "metric"), ("Metric", "metric"), ("METRIC", "metric"),
    ("imperial", "imperial"), ("Imperial", "imperial"),
])
def test_unit_system_is_read_in_lower_case(saved, read):
    c = Controller({"general_info": {**FULL, "unit_system": saved}})
    assert crd.get_unit_system(c) == read
