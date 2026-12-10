"""Cover page of the Bill of Quantities: project information, the
evaluating and reviewing agencies, signatures and the disclaimer."""
from __future__ import annotations

import base64
import errno
import tempfile
from datetime import date
from pathlib import Path

from .typst_helpers import LOGO_NAME, bindings, call, controller_chunk, s

DISCLAIMER_BOQ = (
    "Generated using 3psLCCA. Quantities, rates and amounts are taken from the "
    "user-provided structure data. The evaluating agency is solely responsible for "
    "the accuracy of the input data and for any use of this document."
)
DISCLAIMER_REPORT = (
    "Generated using 3psLCCA. The software is provided without any warranty, express or "
    "implied. The life cycle cost analysis (LCCA) results depend on user-provided inputs. "
    "The evaluating agency is solely responsible for the accuracy of the input data and "
    "for any use of the results."
)

_PERSON_FIELDS = ("Name", "Organization", "Address", "Email", "Phone")


def _first(data: dict, *keys: str, default: str = "") -> str:
    """The first of *keys* with a value in *data*, as text."""
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return str(value)
    return default


def _image_value_to_path(value: str, name: str) -> str:
    """Path of an image stored as a path or as base64 PNG/JPEG ("" if neither)."""
    if not value:
        return ""
    # A base64-encoded image is far longer than any real path, so probing it
    # with Path.exists() raises OSError (ENAMETOOLONG). Treat that as "not a
    # path" and fall through to base64 decoding; re-raise anything else.
    try:
        if Path(value).exists():
            return str(Path(value))
    except OSError as exc:
        if exc.errno != errno.ENAMETOOLONG:
            raise
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception:
        return ""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix = ".png"
    elif raw.startswith(b"\xff\xd8\xff"):
        suffix = ".jpg"
    else:
        return ""
    out_path = Path(tempfile.gettempdir()) / f"3ps_lcca_{name}{suffix}"
    out_path.write_bytes(raw)
    return str(out_path)


def official_date(today: date | None = None) -> str:
    """Date as written on official documents, e.g. '11 November 2026'."""
    d = today or date.today()
    return f"{d.day} {d:%B %Y}"


_ZWSP = "​"  # a line-break opportunity inside a long word


def fit(value: str, limit: int, chunk: int = 14) -> str:
    """Typst string for *value* that can never break the page: clipped to
    *limit* characters, with a break allowed inside any run longer than *chunk*."""
    value = " ".join(str(value or "").split())
    if len(value) > limit:
        value = value[:limit - 3].rstrip() + "..."
    words = [_ZWSP.join(w[i:i + chunk] for i in range(0, len(w), chunk)) for w in value.split(" ")]
    return s(" ".join(words))


_COVER = r"""
#let lab(body) = text(fill: luma(40%), body)

#page(
  numbering: none,
  header: none,
  footer: {
    line(length: 100%)
    grid(
      columns: (1fr, 1.5fr),
      column-gutter: 1em,
      [*3psLCCA* \ Osdag, IIT Bombay \ #link("https://3pslcca.github.io/")[3pslcca.github.io]],
      text(size: 0.8em, disclaimer),
    )
  },
  footer-descent: 1em,
  margin: (bottom: 4cm),
)[
  #grid(columns: (1fr, auto), align: (left + horizon, right + horizon), agency-logo, app-logo)
  #v(1fr)
  #kicker
  #text(size: 2em, weight: "bold", cover-title)
  #v(0.5em)
  #text(size: 1.4em, style: "italic", project-name)
  #v(1fr)

  #grid(
    columns: (auto, 1fr),
    gutter: 0.65em,
    grid.cell(colspan: 2, strong[Project information]),
    ..project-rows.map(((field, value)) => (lab(field), value)).flatten(),
  )
  #v(2em)

  // Evaluated by / Reviewed by side by side; kept whole, so when it does
  // not fit it moves to a continuation page.
  #block(breakable: false, grid(
    columns: (auto, 1fr, auto, 1fr),
    gutter: 0.65em,
    column-gutter: (0.65em, 2em, 0.65em),
    grid.cell(colspan: 2, strong[Evaluated by]),
    grid.cell(colspan: 2, strong[Reviewed by]),
    ..people-rows.map(((field, a, b)) => (lab(field), a, lab(field), b)).flatten(),
    ..range(2).map(_ => grid.cell(colspan: 2, {
      v(3em)
      line(length: 100%)
      lab[Signature]
    })),
  ))
]
"""


def _app_logo() -> str:
    return call("image", s(LOGO_NAME), height="1.5cm")


def _agency_logo(name: str) -> str:
    """The agency logo, 1.5 cm high (at most 7 cm wide), or a placeholder."""
    if not name:
        return "rect(height: 1.5cm, align(horizon, emph(\"[Agency Logo]\")))"
    return ("context { let natural = measure(image(%s)); "
            "if natural.width / natural.height * 1.5cm > 7cm { image(%s, width: 7cm) } "
            "else { image(%s, height: 1.5cm) } }") % (s(name), s(name), s(name))


def title_page(controller=None, heading: str = "Bill of Quantities", *,
               kicker: str = "", disclaimer: str = DISCLAIMER_REPORT,
               app_logo_path: str = "", general: dict | None = None) -> tuple[str, dict]:
    """Typst for the cover page, and {file name: path} of the agency logo it uses
    (copy next to the .typ file). The app logo is LOGO_NAME (typst_helpers.logo_asset).

    ``heading`` is plain text; ``kicker`` is an optional line above it.
    """
    g = general if general is not None else controller_chunk(controller, "general_info")
    name = _first(g, "project_name", default="Unnamed Project")
    pick = lambda *keys: _first(g, *keys)  # noqa: E731

    assets: dict = {}
    agency = _image_value_to_path(_first(g, "agency_logo", "logo_path", "agency_logo_path"), "agency_logo")
    agency_name = ""
    if agency:
        agency_name = "agency_logo" + Path(agency).suffix.lower()
        assets[agency_name] = Path(agency)

    evaluated = (pick("contact_person", "agency_contact_person", "evaluated_by"),
                 pick("agency_name", "evaluating_agency"), pick("agency_address"),
                 pick("agency_email"), pick("agency_phone"))
    reviewed = (pick("reviewed_by", "reviewer_name"),
                pick("reviewer_organization", "review_agency"), pick("reviewer_address"),
                pick("reviewer_email"), pick("reviewer_phone"))

    project_rows = [("Project code", pick("project_code")),
                    ("Description", pick("project_description", "remarks")),
                    ("Date", official_date())]
    project = [(f, fit(v, 80, 24)) for f, v in project_rows]
    people = [(f, fit(a, 160), fit(b, 160)) for f, a, b in zip(_PERSON_FIELDS, evaluated, reviewed)]
    rows = lambda items: "(" + "".join(  # noqa: E731
        "(" + ", ".join(cell if i else s(cell) for i, cell in enumerate(item)) + "), "
        for item in items) + ")"
    kicker_code = f'block(text(size: 1.2em, weight: "bold", {s(kicker)}))' if kicker else "none"

    cover = bindings(
        app_logo=_app_logo(), agency_logo=_agency_logo(agency_name), kicker=kicker_code,
        cover_title=fit(heading, 160, 30), project_name=fit(name, 80, 22),
        disclaimer=s(disclaimer), project_rows=rows(project), people_rows=rows(people),
    ) + _COVER
    return cover.strip(), assets
