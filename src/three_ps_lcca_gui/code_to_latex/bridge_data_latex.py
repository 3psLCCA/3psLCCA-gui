from ..gui.components.bridge_data.main import BRIDGE_FIELDS
from ..gui.components.utils.common_requested_data import get_bridge_data
from ..gui.project_controller import ProjectController
from .common_code import fields_to_latex


def bridge_data_to_latex(controller: ProjectController) -> str:
    data = get_bridge_data(controller)
    return fields_to_latex(BRIDGE_FIELDS, data, "Bridge Data Summary", "tab:bridge_data")
