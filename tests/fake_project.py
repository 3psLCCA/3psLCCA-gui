"""A stand-in for ProjectController in widget tests.

get_chunk reads the test's fake engine, as the app's controller reads its
engine, and raises RuntimeError with no engine (no project open), as the app's
does. EmptyProject is an open project with nothing saved yet. general_info
always holds what the New Project dialog saves, so get_currency,
get_unit_system and the other common_requested_data helpers find it.
"""
from three_ps_lcca_gui.core.safechunk_engine import ChunkStatus

GENERAL_INFO = {
    "project_name": "Test project",
    "project_country": "India",
    "project_currency": "INR",
    "unit_system": "metric",
}


class EmptyProject:
    """An open project with no chunk saved; saves are ignored."""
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
