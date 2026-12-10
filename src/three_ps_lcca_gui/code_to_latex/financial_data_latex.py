from ..gui.components.financial_data.main import FINANCIAL_FIELDS
from ..gui.components.utils.form_builder.form_definitions import FieldDef
from ..gui.project_controller import ProjectController
from .common_code import fields_to_latex

CHUNK = "financial_data"


def financial_data_to_latex(controller: ProjectController) -> str:
    data = controller.get_chunk(CHUNK)
    fields = [entry for entry in FINANCIAL_FIELDS if isinstance(entry, FieldDef) and not entry.key.endswith("_source")]
    return fields_to_latex(fields, data, "Financial data summary", "tab:financial_data", parameter_summary=True)
