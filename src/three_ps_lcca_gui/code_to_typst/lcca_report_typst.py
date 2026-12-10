"""The LCCA report as a Typst PDF.

REPORT_SCHEMA is the report's section tree: the report dialog shows it for
choosing sections, and the report follows it in order. Each leaf renders
Typst for its section; a key turns it on or off (config from the dialog).
"""
from __future__ import annotations

import tempfile
import traceback
from pathlib import Path
from typing import Callable

from ..gui.components.utils.common_requested_data import set_controller
from ..report.constants import (
    KEY_PLOT_PILLAR_BARS, KEY_PLOT_PILLAR_DONUT, KEY_PLOT_STAGE_BARS,
    KEY_PLOT_SUSTAINABILITY_MATRIX,
)
from .appendices_typst import appendices_to_typst, appendix_counter
from .bridge_data_typst import bridge_data_to_typst
from .financial_data_typst import financial_data_to_typst
from .machinery_emissions_typst import machinery_emissions_to_typst
from .maintenance_data_typst import maintenance_data_to_typst
from .material_emissions_typst import material_emissions_to_typst
from .recycling_typst import recycling_to_typst
from .report_keys import *  # noqa: F401,F403  (the keys, for the dialog)
from .report_keys import (
    KEY_SHOW_APPENDIX_A, KEY_SHOW_APPENDIX_B, KEY_SHOW_APPENDIX_C, KEY_SHOW_AVG_TRAFFIC,
    KEY_SHOW_BRIDGE_DESC, KEY_SHOW_CONSTRUCTION, KEY_SHOW_FINANCIAL, KEY_SHOW_INTRODUCTION,
    KEY_SHOW_LCCA_RESULTS, KEY_SHOW_MATERIAL_EMISSION, KEY_SHOW_ONSITE_EMISSION,
    KEY_SHOW_PEAK_HOUR, KEY_SHOW_RECYCLING, KEY_SHOW_ROAD_TRAFFIC, KEY_SHOW_SOCIAL_CARBON,
    KEY_SHOW_SUMMARY, KEY_SHOW_TOC, KEY_SHOW_TRANSPORT_EMISSION, KEY_SHOW_USE_STAGE,
    KEY_SHOW_VEHICLE_EMISSION,
)
from .results_typst import results_to_typst
from .social_cost_data_typst import social_cost_data_to_typst
from .structure_work_data_typst import structure_work_data_to_typst
from .traffic_typst import (
    diversion_emissions_to_typst, global_traffic_fields_to_typst,
    peak_hour_distribution_to_typst, traffic_fields_to_typst, traffic_mode,
    vehicle_data_to_typst, wpi_tables_to_typst,
)
from .transport_emissions_typst import transport_emissions_to_typst
from .typst_helpers import (
    call, clearpage, compile_pdf, controller_chunk, document, front_matter, image_figure,
    logo_asset, paragraph, rich_paragraph, s, section, strong, subsection, subsubsection,
)

FRAMEWORK_IMAGE = Path(__file__).resolve().parent / "images" / "framework.png"


def _log(msg: str) -> None:
    """Print a diagnostic; the console's encoding (cp1252 on Windows cannot
    print e.g. CO₂) must not turn it into a crash of the export."""
    try:
        print(msg)
    except Exception:
        print(msg.encode("ascii", "backslashreplace").decode("ascii"))


def _part(controller, title: str, exporter: Callable) -> str:
    """The section's Typst. If it fails, a note in the report says so (and
    the error is printed), so missing data is never silent."""
    try:
        return exporter(controller) or ""
    except Exception as exc:
        _log(f"[lcca_report_typst] {title} failed:\n{traceback.format_exc()}")
        return rich_paragraph(call("emph", s(f"{title} could not be generated: {exc}")))


def _ref(label: str) -> str:
    """Reference to *label* ("the table below" if there is no such table)."""
    return call("maybe-ref", call("label", s(label)))


def _with_intro(heading: str, intro: list, controller, title: str, exporter: Callable) -> str:
    """*heading*, a paragraph (*intro*, Typst code parts) and the section;
    "" when the section has nothing to show."""
    content = _part(controller, title, exporter)
    if not content.strip():
        return ""
    return "\n\n".join([heading, rich_paragraph(*intro), content])


# ── Sections ──────────────────────────────────────────────────────────────────

def introduction() -> str:
    return "\n\n".join([
        section("Introduction to Life Cycle Cost Assessment"),
        paragraph(
            "Life Cycle Cost is the total cost incurred by the bridge throughout its life. "
            "This report presents Life Cycle Cost Assessment (LCCA) based on the Three Pillars "
            "of Sustainability-Life Cycle Cost (3PS-LCC) framework, which considers the economic, "
            "social, and environmental pillars over the selected analysis period. The various "
            "life cycle stages and sustainability pillars considered in the 3PS-LCC framework "
            "are illustrated in Figure 1."),
        image_figure(FRAMEWORK_IMAGE.name, "3PS-LCC framework", "fig:framework"),
    ])


def _sub(title: str, controller, exporter: Callable) -> str:
    return subsection(title) + "\n\n" + _part(controller, title, exporter)


def _traffic_and_road(ctrl) -> str:
    heading = subsubsection("Traffic and Road Data")
    if traffic_mode() == "GLOBAL":
        return heading + "\n\n" + _part(ctrl, "Traffic and Road Data", global_traffic_fields_to_typst)
    return _with_intro(heading, [
        _ref("tab:traffic_and_road_data"),
        s(" presents the traffic and road parameters recorded for this project, including road "
          "classification, speed limits, and associated data used in the life cycle cost assessment."),
    ], ctrl, "Traffic and Road Data", traffic_fields_to_typst)


def _india_only(render: Callable) -> Callable:
    """Sections that exist only for traffic data entered in India mode."""
    return lambda ctrl: "" if traffic_mode() == "GLOBAL" else render(ctrl)


def _sum_result_numbers(value, key: str = "") -> float:
    if isinstance(value, (int, float)):
        return -float(value) if key == "total_scrap_value" else float(value)
    if isinstance(value, dict):
        return sum(_sum_result_numbers(v, k) for k, v in value.items())
    if isinstance(value, list):
        return sum(_sum_result_numbers(v) for v in value)
    return 0.0


def _valid_result_cache(controller) -> dict:
    cache = controller_chunk(controller, "comparison_cache")
    if isinstance(cache, dict) and cache.get("is_valid") and cache.get("results"):
        return cache
    return {}


def _largest_contributions(controller):
    """(stage, its %, pillar, its %) of the total life cycle cost, or None."""
    results = _valid_result_cache(controller).get("results", {})
    stages = [("initial_stage", "Initial stage"), ("use_stage", "Use stage"),
              ("end_of_life", "End-of-life"), ("reconstruction", "Reconstruction")]
    pillars = [("economic", "Economic"), ("environmental", "Environmental"), ("social", "Social")]
    stage_totals = {label: _sum_result_numbers(results.get(key, {}))
                    for key, label in stages if results.get(key)}
    pillar_totals = {label: sum(_sum_result_numbers(results.get(sk, {}).get(key, {}))
                                for sk, _ in stages)
                     for key, label in pillars}
    grand = sum(stage_totals.values())
    if not grand:
        return None
    stage, stage_value = max(stage_totals.items(), key=lambda kv: kv[1])
    pillar, pillar_value = max(pillar_totals.items(), key=lambda kv: kv[1])
    return stage, stage_value / grand * 100, pillar, pillar_value / grand * 100


def summary(controller) -> str:
    found = _largest_contributions(controller)
    blank = "____________"
    stage, stage_pct, pillar, pillar_pct = (
        (found[0], f"{found[1]:.2f}", found[2], f"{found[3]:.2f}") if found
        else (blank, blank, blank, blank))
    return "\n\n".join([
        clearpage(),
        section("Summary and conclusions"),
        paragraph("The LCCA results indicate the relative contribution of construction, road user, "
                  "and environmental costs, supporting informed and sustainable bridge planning "
                  "decisions."),
        rich_paragraph(s("The most contributing stage of the life cycle is "), strong(stage),
                       s(" contributing to around "), strong(f"{stage_pct}%"),
                       s(" of the total life cycle cost.")),
        rich_paragraph(s("The most contributing pillar is "), strong(pillar),
                       s(" contributing to around "), strong(f"{pillar_pct}%"),
                       s(" of the total life cycle cost.")),
    ])


_FIGURES = [
    (KEY_PLOT_PILLAR_DONUT,          "LCC components results",                                "fig:pillar_donut"),
    (KEY_PLOT_STAGE_BARS,            "Distribution of 3PS and 3 stages of LCC",               "fig:stage_bars"),
    (KEY_PLOT_SUSTAINABILITY_MATRIX, "Distribution of 3PS and sustainability pillars of LCC", "fig:sustainability_matrix"),
    (KEY_PLOT_PILLAR_BARS,           "Distribution of various components of road user cost during construction", "fig:pillar_bars"),
]


def lcca_results(controller, plots: dict) -> str:
    parts = [clearpage(), section("LCCA results"), subsection("Life cycle cost results")]
    if not _valid_result_cache(controller):
        parts.append(rich_paragraph(call("emph", s("No calculated LCCA results available."))))
        return "\n\n".join(parts)
    parts += [
        rich_paragraph(
            _ref("tab:lcca_results"),
            s(" presents a comprehensive summary of the life cycle cost analysis results, expressed "
              "as present values. The costs are organised by life cycle stage (Initial Stage, Use "
              "Stage, Reconstruction, and End-of-Life) and further broken down by sustainability "
              "pillar: Economic, Environmental, and Social.")),
        _part(controller, "LCCA Results", results_to_typst),
    ]
    figures = [(plots[key], caption, label) for key, caption, label in _FIGURES if plots.get(key)]
    if figures:
        refs = []
        for n, (_, _, label) in enumerate(figures):
            refs += ([s(", ")] if n else []) + [_ref(label)]
        parts.append(rich_paragraph(
            s("The life cycle cost results are further illustrated through the following figures. "),
            *refs,
            s(" present the distribution of costs across the three sustainability pillars (Economic, "
              "Environmental, and Social) and the four life cycle stages, providing a visual overview "
              "of the relative contributions to the total life cycle cost.")))
        parts += [image_figure(name, caption, label) for name, caption, label in figures]
    return "\n\n".join(parts)


def appendix_c(controller) -> str:
    """WPI tables, on a landscape page."""
    tables = _part(controller, "WPI Tables", wpi_tables_to_typst)
    if not tables.strip():
        return ""
    return "\n".join([
        "#[",
        "#set page(flipped: true)",
        appendix_counter("C"),
        '#heading(level: 1, numbering: none)[Appendix C: Miscellaneous data]',
        tables,
        "]",
    ])


# ── Schema ────────────────────────────────────────────────────────────────────
# Leaves: render(controller, plots) -> Typst. Parents: optional header, children.

REPORT_SCHEMA = [
    {
        "title": "Table of contents",
        "key": KEY_SHOW_TOC,
        "render": lambda ctrl, plots: front_matter(),
    },
    {
        "title": "Introduction",
        "key": KEY_SHOW_INTRODUCTION,
        "render": lambda ctrl, plots: introduction(),
    },
    {
        "title": "Input data",
        "key": None,
        "render_header": lambda: clearpage() + "\n\n" + section("Input data"),
        "children": [
            {
                "title": "Bridge geometry and description",
                "key": KEY_SHOW_BRIDGE_DESC,
                "render": lambda ctrl, plots: _sub("Bridge geometry and description", ctrl, bridge_data_to_typst),
            },
            {
                "title": "Financial inputs",
                "key": KEY_SHOW_FINANCIAL,
                "render": lambda ctrl, plots: _sub("Financial inputs", ctrl, financial_data_to_typst),
            },
            {
                "title": "Construction data",
                "key": KEY_SHOW_CONSTRUCTION,
                "render": lambda ctrl, plots: _sub("Construction data", ctrl, structure_work_data_to_typst),
            },
            {
                "title": "Maintenance data",
                "key": KEY_SHOW_USE_STAGE,
                "render": lambda ctrl, plots: _sub("Maintenance data", ctrl, maintenance_data_to_typst),
            },
            {
                "title": "Traffic data",
                "key": None,
                "render_header": lambda: subsection("Traffic data"),
                "children": [
                    {
                        "title": "Traffic and road data",
                        "key": KEY_SHOW_ROAD_TRAFFIC,
                        "render": lambda ctrl, plots: _traffic_and_road(ctrl),
                    },
                    {
                        "title": "Average daily traffic",
                        "key": KEY_SHOW_AVG_TRAFFIC,
                        "india_only": True,
                        "render": lambda ctrl, plots: _india_only(lambda c: _with_intro(
                            subsubsection("Average Daily Traffic"),
                            [_ref("tab:vehicle_data"),
                             s(" presents the average daily traffic composition across different vehicle "
                               "categories, which forms the basis for estimating road user costs and "
                               "diversion emissions during the construction phase.")],
                            c, "Vehicle Traffic Data", vehicle_data_to_typst))(ctrl),
                    },
                    {
                        "title": "Traffic diversion emissions",
                        "key": KEY_SHOW_VEHICLE_EMISSION,
                        "india_only": True,
                        "render": lambda ctrl, plots: _india_only(lambda c: _with_intro(
                            subsubsection("Traffic Diversion Emissions"),
                            [_ref("tab:diversion_emissions"),
                             s(" summarises the carbon emissions attributable to traffic diversion during "
                               "the construction phase, accounting for the additional travel distance "
                               "and vehicle composition on the diversion route.")],
                            c, "Traffic Diversion Emissions", diversion_emissions_to_typst))(ctrl),
                    },
                    {
                        "title": "Peak hour distribution",
                        "key": KEY_SHOW_PEAK_HOUR,
                        "india_only": True,
                        "render": lambda ctrl, plots: _india_only(lambda c: _with_intro(
                            subsubsection("Peak Hour Distribution"),
                            [_ref("tab:peak_hour_distribution"),
                             s(" presents the peak hour traffic distribution used to assess "
                               "congestion-related impacts and road user costs during the "
                               "construction phase.")],
                            c, "Peak Hour Distribution", peak_hour_distribution_to_typst))(ctrl),
                    },
                ],
            },
            {
                "title": "Environmental input data",
                "key": None,
                "render_header": lambda: subsection("Environmental input data"),
                "children": [
                    {
                        "title": "Social cost of carbon",
                        "key": KEY_SHOW_SOCIAL_CARBON,
                        "render": lambda ctrl, plots: _with_intro(
                            subsubsection("Social Cost of Carbon"),
                            [s("The social cost of carbon (SCC) quantifies the monetary value of "
                               "environmental damage caused by each unit of CO₂e emitted. The following "
                               "section presents the SCC values and parameters adopted in this assessment.")],
                            ctrl, "Social Cost Data", social_cost_data_to_typst),
                    },
                    {
                        "title": "Material emission factors",
                        "key": KEY_SHOW_MATERIAL_EMISSION,
                        "render": lambda ctrl, plots: _with_intro(
                            subsubsection("Material Emission Factors"),
                            [_ref("tab:material_emissions_included"),
                             s(" lists the materials included in the carbon emissions calculation along "
                               "with their respective emission factors, quantities, and total CO₂e "
                               "contributions. Materials excluded from the assessment are detailed in "),
                             _ref("tab:material_emissions_excluded"), s(".")],
                            ctrl, "Material Emissions", material_emissions_to_typst),
                    },
                    {
                        "title": "Transport emissions",
                        "key": KEY_SHOW_TRANSPORT_EMISSION,
                        "render": lambda ctrl, plots: _with_intro(
                            subsubsection("Transport Emissions"),
                            [_ref("tab:transport_emissions_summary"),
                             s(" presents the estimated carbon emissions from transporting materials to "
                               "and from the project site, calculated based on vehicle type, load "
                               "capacity, and travel distance.")],
                            ctrl, "Transport Emissions", transport_emissions_to_typst),
                    },
                    {
                        "title": "On-site emissions",
                        "key": KEY_SHOW_ONSITE_EMISSION,
                        "render": lambda ctrl, plots: _with_intro(
                            subsubsection("Machinery and Equipment Emissions"),
                            [s("The following section presents the carbon emissions from machinery and "
                               "equipment operated on-site during the construction phase, calculated "
                               "based on fuel and electricity consumption, operational hours, and "
                               "corresponding emission factors.")],
                            ctrl, "Machinery and Equipment Emissions", machinery_emissions_to_typst),
                    },
                ],
            },
            {
                "title": "Recycling data",
                "key": KEY_SHOW_RECYCLING,
                "render": lambda ctrl, plots: _sub("Recycling data", ctrl, recycling_to_typst),
            },
        ],
    },
    {
        "title": "LCCA results",
        "key": KEY_SHOW_LCCA_RESULTS,
        "render": lambda ctrl, plots: lcca_results(ctrl, plots),
    },
    {
        "title": "Summary and conclusions",
        "key": KEY_SHOW_SUMMARY,
        "render": lambda ctrl, plots: summary(ctrl),
    },
    {
        "title": "Appendices",
        "key": None,
        "children": [
            {
                "title": "Appendix A: Assumptions",
                "key": KEY_SHOW_APPENDIX_A,
                "render": lambda ctrl, plots: appendices_to_typst(
                    {KEY_SHOW_APPENDIX_A: True, KEY_SHOW_APPENDIX_B: False}),
            },
            {
                "title": "Appendix B: Calculation methodology",
                "key": KEY_SHOW_APPENDIX_B,
                "render": lambda ctrl, plots: appendices_to_typst(
                    {KEY_SHOW_APPENDIX_A: False, KEY_SHOW_APPENDIX_B: True}),
            },
            {
                "title": "Appendix C: Miscellaneous data",
                "key": KEY_SHOW_APPENDIX_C,
                "india_only": True,
                "render": lambda ctrl, plots: _india_only(appendix_c)(ctrl),
            },
        ],
    },
]


def _render(item: dict, controller, config: dict, plots: dict) -> str:
    key = item.get("key")
    if key and not config.get(key, True):
        return ""
    if "children" in item:
        body = "\n\n".join(p for p in (_render(c, controller, config, plots)
                                        for c in item["children"]) if p.strip())
        if not body:
            return ""
        header = item["render_header"]() if "render_header" in item else ""
        return "\n\n".join(p for p in (header, body) if p)
    return item["render"](controller, plots) if "render" in item else ""


def lcca_report_body(controller=None, config: dict | None = None, plots: dict | None = None) -> str:
    parts = (_render(item, controller, config or {}, plots or {}) for item in REPORT_SCHEMA)
    return "\n\n".join(p for p in parts if p.strip())


def lcca_report_document(controller=None, config: dict | None = None,
                         plot_dir: str | Path | None = None) -> tuple[str, dict]:
    """Complete Typst source and {file name: path} of the images it uses.
    With *plot_dir*, the result charts are drawn into it."""
    plots: dict = {}
    assets = {**logo_asset(), FRAMEWORK_IMAGE.name: FRAMEWORK_IMAGE}
    cache = _valid_result_cache(controller)
    if plot_dir is not None and cache:
        try:
            from ..report.plot_exporter import generate_plots
            currency = (cache.get("currency")
                        or controller_chunk(controller, "general_info").get("project_currency")
                        or "INR")
            plots = generate_plots(cache["results"], str(plot_dir), str(currency))
            assets.update({name: Path(plot_dir) / name for name in plots.values()})
        except Exception:
            _log(f"[lcca_report_typst] chart generation failed:\n{traceback.format_exc()}")
    body = lcca_report_body(controller, config, plots)
    return document(body, "Bridge Life Cycle Cost Analysis Report"), assets


def build_lcca_report_pdf(controller, path: str | Path, config: dict | None = None) -> Path:
    """Compile the LCCA report to a PDF at *path*; returns the path."""
    set_controller(controller)
    with tempfile.TemporaryDirectory(prefix="3psLCCA_plots_") as plot_dir:
        source, assets = lcca_report_document(controller, config, plot_dir)
        compile_pdf(source, path, assets)
    return Path(path)
