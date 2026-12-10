from ..gui.components.utils.form_builder.form_definitions import FieldDef, Section
from .html_to_typst import format_remarks_typst
from .typst_helpers import EMDASH, figure, rich_paragraph, s, span, strong, table


def fields_to_typst(fields: list, data: dict, caption: str, label: str,
                    unit_overrides: dict = None) -> str:
    """Title | Value-and-unit table from a list of Section/FieldDef entries and
    a data dict, followed by the remarks in *data*.

    Args:
        fields:         FIELDS list (mix of Section and FieldDef)
        data:           chunk dict {key: value}
        caption:        table caption string
        label:          Typst label, e.g. "tab:bridge_data"
        unit_overrides: optional {field_key: unit_string} to replace FieldDef.unit
    """
    rows: list[str] = []
    for entry in fields:
        if isinstance(entry, Section):
            rows.append(span(2, strong(entry.title)))
        elif isinstance(entry, FieldDef):
            raw = data.get(entry.key, "")
            value = EMDASH if raw in ("", None) else str(raw)
            unit = (unit_overrides or {}).get(entry.key, entry.unit) or ""
            if unit:
                value = f"{value} {unit}"
            rows += [s(entry.title), s(value)]

    tbl = table(["1fr", "1fr"], ["left", "right"], [], rows)
    out = figure(tbl, caption, label)
    remarks = format_remarks_typst(data)
    return out + ("\n\n" + remarks if remarks else "")


def entered_value_block(paragraph: str, details: list) -> str:
    """A summary paragraph (Typst code) followed by one bold "Label: value"
    line per detail (label as text, value as Typst code)."""
    lines = [rich_paragraph(strong(label + ":"), "h(0.5em)", value) for label, value in details]
    return "\n\n".join([paragraph, *lines])
