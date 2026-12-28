"""A stand-in for ProjectController in widget tests.

get_chunk reads the test's fake engine, as the app's controller reads its
engine, and raises RuntimeError with no engine (no project open), as the app's
does. EmptyProject is an open project with nothing saved yet. general_info
always holds what the New Project dialog saves, so get_currency,
get_unit_system and the other common_requested_data helpers find it.
StoreEngine and SignalController: a project kept in a dict whose saves are
kept and send chunk_updated, as the app's controller does.
"""
import copy
import json

from PySide6.QtCore import QObject, Signal

from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus

GENERAL_INFO = {
    "project_country": "India",
    "project_currency": "INR",
    "unit_system": "metric",
}


class EmptyProject:
    """An open project with no chunk saved; saves are ignored."""
    display_name = "Test project"  # the name in its version file

    @staticmethod
    def is_active():
        return True

    @staticmethod
    def read_chunk(chunk_name):
        return {"status": ChunkStatus.OK, "data": {}}

    @staticmethod
    def stage_update(data, chunk_name):
        pass


class FakeController:
    def __init__(self, engine=None):
        self.engine = engine

    def get_chunk(self, chunk_name):
        if self.engine is None:
            raise RuntimeError(f"get_chunk('{chunk_name}'): no project is open.")
        if chunk_name == "general_info":
            return dict(GENERAL_INFO)
        return self.engine.read_chunk(chunk_name)["data"]


class StoreEngine:
    """An open project kept in a dict."""
    display_name = "Test project"  # the name in its version file

    def __init__(self, store):
        self.store = store

    def is_active(self):
        return True

    def read_chunk(self, chunk_name):
        return {"status": ChunkStatus.OK, "data": copy.deepcopy(self.store.get(chunk_name, {}))}

    def stage_update(self, data, chunk_name):
        self.store[chunk_name] = json.loads(json.dumps(data))


class SignalController(QObject, FakeController):
    chunk_updated = Signal(str)
    material_trashed = Signal(str)
    project_loaded = Signal()
    project_renamed = Signal()

    def __init__(self, engine):
        QObject.__init__(self)
        FakeController.__init__(self, engine)

    def save_chunk_data(self, chunk_name, data):
        self.engine.stage_update(data, chunk_name)
        self.chunk_updated.emit(chunk_name)
