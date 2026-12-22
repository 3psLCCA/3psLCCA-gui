from ..gui.components.financial_data.main import FINANCIAL_FIELDS
from ..gui.components.utils.common_requested_data import get_financial_data
from ..gui.project_controller import ProjectController
from .common_code import fields_to_latex


def financial_data_to_latex(controller: ProjectController) -> str:
    data = get_financial_data(controller)
    return fields_to_latex(FINANCIAL_FIELDS, data, "Financial Data Summary", "tab:financial_data")
