from ..gui.components.bridge_data.main import BRIDGE_FIELDS
from ..gui.project_controller import ProjectController
from .common_code import fields_to_latex


CHUNK = "bridge_data"


def bridge_data_to_latex(controller: ProjectController) -> str:
    data = controller.get_chunk(CHUNK)
    return fields_to_latex(
        BRIDGE_FIELDS, data, "Bridge data summary", "tab:bridge_data",
        unit_overrides={"design_life": "(year)", "analysis_period": "(year)", "duration_construction_months": "(month)",
                        "working_days_per_month": "(day)", "days_per_month": "(day)"})
