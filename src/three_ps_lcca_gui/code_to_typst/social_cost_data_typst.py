from ..gui.components.carbon_emission.widgets.scc_tabs.ricke import RICKE_FIELDS
from ..gui.components.utils.common_requested_data import get_currency, get_social_cost_data
from .common_code import fields_to_typst
from .typst_helpers import DECIMAL_PLACES, EMDASH, call, rich_paragraph, s, to_float

_RICKE_SOURCES = {"K. Ricke et al. (Country-Level)", "ricke"}
_EXPLORER_URL = "https://country-level-scc.github.io/explorer/"


def _amount(value) -> str:
    value = to_float(value)
    return EMDASH if value is None else f"{value:.{DECIMAL_PLACES}f}"


def _result_para(data: dict) -> str:
    cost = _amount(data.get("result", {}).get("cost_of_carbon_local"))
    return rich_paragraph(
        s("The applied Social Cost of Carbon is "),
        call("strong", s(f"{cost} {get_currency()}/kgCO₂e")),
        s(". For further reference, see "),
        call("link", s(_EXPLORER_URL), s("Country-level SCC Explorer")),
        s("."),
    )


def _custom_para(data: dict) -> str:
    custom = data.get("custom", {})
    value = custom.get("entered_value") if custom.get("entered_value") is not None else custom.get("scc_value")
    source = (custom.get("source") or "").strip() or "Source not mentioned"
    comments = (custom.get("comments") or "").strip()
    return rich_paragraph(
        s("The Social Cost of Carbon (SCC) is entered manually as "),
        call("strong", s(f"{_amount(value)} {get_currency()}/kgCO₂e")),
        s(f". Source: {source}." + (f" {comments}" if comments else "")),
    )


def social_cost_data_to_typst(controller=None) -> str:
    data = get_social_cost_data()
    source = data.get("source") or data.get("mode", "")
    if source in _RICKE_SOURCES:
        table = fields_to_typst(
            RICKE_FIELDS, data.get("ricke", {}),
            "Social Cost of Carbon: Ricke et al. Parameters", "tab:scc_ricke_params",
            unit_overrides={"usd_to_local_rate": f"({get_currency()}/USD)"},
        )
        return table + "\n\n" + _result_para(data)
    return _custom_para(data)
