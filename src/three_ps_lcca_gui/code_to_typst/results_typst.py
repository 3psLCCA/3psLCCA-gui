"""LCCA results: present values by life cycle stage and pillar, with stage
totals and the total life cycle cost. Mirrors the results table in the app
(lcc_plot LCCDetailsTable)."""
from ..gui.components.outputs.lcc_data import _CREDIT_KEYS, _MASTER_ROWS, _get, stage_totals
from ..gui.components.utils.common_requested_data import get_currency
from .typst_helpers import call, figure, num, s, span, strong, table

_CAT_LABELS = {"economic": "Economic", "environmental": "Environmental", "social": "Social"}

_REPORT_STAGES = [
    ("initial_stage", "Initial Stage"),
    ("use_stage",     "Use Stage"),
    ("end_of_life",   "End-of-Life Stage"),
]


def _stage_has_data(results: dict, stage: str) -> bool:
    """A stage is shown only when it has data, as in the app's results table.
    Reconstruction needs its economic data as a dict and some non-zero value."""
    if stage == "reconstruction":
        if not isinstance(results.get("reconstruction", {}).get("economic"), dict):
            return False
        rows = [(cat, key) for sk, cat, key, _ in _MASTER_ROWS if sk == "reconstruction"]
        return any(_get(results, "reconstruction", cat, key) != 0.0 for cat, key in rows)
    cat_keys: dict = {}
    for row_sk, cat, key, *_ in _MASTER_ROWS:
        if row_sk == stage:
            cat_keys.setdefault(cat.capitalize(), []).append(key)
    return bool(stage_totals(results, stage, cat_keys))


def results_to_typst(controller) -> str:
    cache = (controller.get_chunk("comparison_cache") or {}) if controller else {}
    if not cache.get("is_valid"):
        return ""
    results = cache.get("results", {})
    currency = cache.get("currency")
    if not currency or currency == "Currency":
        currency = get_currency()

    # Reconstruction has no block of its own: its rows open the End-of-Life
    # block, prefixed "Reconstruction | ", as in the app.
    has_recon = _stage_has_data(results, "reconstruction")
    rows: list[str] = []
    grand_total = 0.0
    for stage, title in _REPORT_STAGES:
        if not _stage_has_data(results, stage):
            continue
        rows.append(span(2, strong(title)))
        sources = (["reconstruction"] if stage == "end_of_life" and has_recon else []) + [stage]
        current_cat, stage_total = None, 0.0
        for source, cat, key, label in (r for r in _MASTER_ROWS if r[0] in sources):
            if cat != current_cat:
                rows.append(span(2, call("emph", s(_CAT_LABELS.get(cat, cat))), align="left"))
                current_cat = cat
            val = _get(results, source, cat, key)
            val = -val if key in _CREDIT_KEYS else val
            stage_total += val
            if source == "reconstruction":
                label = f"Reconstruction | {label}"
            rows += [call("pad", s(label), left="1.5em"), num(val)]
        grand_total += stage_total
        rows += [strong(f"Stage Total — {title}"), call("strong", num(stage_total))]
    rows += [strong("Total life cycle cost"), call("strong", num(grand_total))]

    tbl = table(["1fr", "auto"], ["left", "right"],
                [strong("Description"), strong(f"Present Value ({currency})")], rows)
    return figure(tbl, "Life Cycle Cost Analysis Results", "tab:lcca_results")
