"""Typst building blocks shared by the reports.

The document shell (page, running header and footer), the front matter,
headings, tables and the compile step. Builders
write Typst code mode: every piece of user text goes through ``s()``, which
turns it into a string literal, so no character in project data can change
the markup.

The look is Typst's own defaults, set only where the content needs it.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

DEFAULT_LOGO = Path(__file__).resolve().parents[1] / "gui" / "assets" / "logo" / "logo-3psLCCA.png"

DECIMAL_PLACES = 2        # amounts in report tables
DECIMAL_PLACES_RATIO = 4  # ratios (WPI)

EMDASH = "\u2014"
THIN_SPACE = "\u2009"
LOGO_NAME = "logo.png"  # the app logo, as copied next to the .typ file

# control characters Typst text cannot hold (newline is kept, tab is a space)
_DROP_CONTROL = {c: None for c in [*range(0x20), 0x7f] if c != 0x0a}


def s(text) -> str:
    """*text* as a Typst string literal (code mode), safe for any input."""
    text = str(text).replace("\t", " ").replace("\r\n", "\n").translate(_DROP_CONTROL)
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{text}"'


def call(name: str, *args: str, **kwargs: str) -> str:
    """One Typst function call; arguments are Typst code, not escaped."""
    params = [*args, *(f"{k.replace('_', '-')}: {v}" for k, v in kwargs.items())]
    return f"{name}({', '.join(params)})"


def seq(*parts: str) -> str:
    """Content block joining Typst code expressions: [#a#b#c]."""
    return "[" + "".join("#" + p for p in parts if p) + "]"


def bindings(**values: str) -> str:
    """Typst ``#let`` lines giving the fixed templates their values; names
    are written with ``-`` for ``_`` (report_title -> report-title)."""
    return "".join(f"#let {k.replace('_', '-')} = {v}\n" for k, v in values.items())


def strong(text: str) -> str:
    return call("strong", s(text))


def controller_chunk(controller, name: str) -> dict:
    """Chunk *name* from *controller* ({} if there is none or it cannot be read)."""
    for method_name in ("get_fresh_chunk", "get_chunk", "fetch_chunk"):
        method = getattr(controller, method_name, None)
        if callable(method):
            try:
                return method(name) or {}
            except Exception:
                pass
    return {}


def to_float(value):
    """*value* as a float, or None when it is not a number."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def num(value, decimals: int = DECIMAL_PLACES) -> str:
    """Typst string for a number with thousands separators; a dash when it
    is not a number."""
    value = to_float(value)
    return s(EMDASH if value is None else f"{value:,.{decimals}f}")


# ── Tables ────────────────────────────────────────────────────────────────────

def span(n_cols: int, content: str, align: str = "left") -> str:
    """One cell across *n_cols* columns."""
    return call("table.cell", content, colspan=str(n_cols), align=align)


def centered(content: str) -> str:
    return call("table.cell", content, align="center")


def table(widths: list, aligns: list, header: list[str], rows: list[str],
          width: str = "") -> str:
    """Table with its *header* repeated on every page. *widths* are Typst
    lengths or fractions; *header* and *rows* hold Typst code (rows may
    include spans)."""
    body = [call("table.header", *header)] if header else []
    tbl = call(
        "table",
        *body, *rows,
        columns="(" + ", ".join(widths) + ",)",
        align="(" + ", ".join(aligns) + ",)",
    )
    return call("block", tbl, width=width) if width else tbl


def simple_table(headers: list, rows: list, caption: str, label: str = "",
                 aligns: list | None = None, widths: list | None = None) -> str:
    """Captioned table: bold *headers* (plain text) and *rows* (lists of Typst
    code). Columns are left-aligned unless *aligns* says otherwise. Narrow
    tables size columns to their content; wider ones share the page width."""
    n = len(headers)
    if widths is None:
        widths = ["auto"] * n if n <= 4 else ["1.6fr"] + ["1fr"] * (n - 1)
    return figure(table(widths, aligns or ["left"] * n,
                        [strong(h) for h in headers], [c for row in rows for c in row]),
                  caption, label)


def image_figure(file_name: str, caption: str, label: str = "") -> str:
    """Numbered figure of an image copied next to the .typ file."""
    fig = "#" + call("figure", call("image", s(file_name), width="88%"), caption=s(caption))
    return fig + (f" <{label}>" if label else "")


def figure(content: str, caption: str, label: str = "") -> str:
    """Numbered table with its caption above (one List of Tables entry)."""
    fig = "#" + call("figure", content, kind="table", caption=s(caption))
    return fig + (f" <{label}>" if label else "")


# ── Headings and text ─────────────────────────────────────────────────────────

def section(title: str) -> str:
    return "#" + call("heading", s(title), level="1")


def subsection(title: str) -> str:
    return "#" + call("heading", s(title), level="2")


def subsubsection(title: str) -> str:
    return "#" + call("heading", s(title), level="3")


def clearpage() -> str:
    return "#pagebreak(weak: true)"


def paragraph(text: str) -> str:
    return "#" + call("par", s(text))


def rich_paragraph(*parts: str) -> str:
    """Paragraph joining Typst code expressions, e.g. s("x"), strong("y")."""
    return "#" + call("par", seq(*parts))


# ── Document shell ────────────────────────────────────────────────────────────

_SHELL = r"""
#set document(title: report-title)
#set text(lang: "en")
#set heading(numbering: "1.1")

// A display equation wider than the text is scaled down to fit.
#show math.equation.where(block: true): it => layout(size => {
  let natural = measure(it).width
  if natural <= size.width { it } else {
    let r = size.width / natural * 100%
    scale(x: r, y: r, reflow: true, it)
  }
})

// A reference to a table or figure that may not be in the report (its
// section had nothing to show).
#let maybe-ref(target) = context {
  if query(target).len() > 0 { ref(target) } else [the table below]
}

// Long words in narrow table columns break with a hyphen.
#show table: set text(hyphenate: true)

// Long tables continue on the next page.
#show figure.where(kind: table): set block(breakable: true)

// The running header shows the last chapter heading on the page, or the
// one still in force; pages without page numbering (the cover) have none.
#let running-title() = {
  let here-page = here().page()
  let on-page = query(heading.where(level: 1)).filter(h => h.location().page() == here-page)
  let found = if on-page.len() > 0 { on-page } else { query(heading.where(level: 1).before(here())) }
  if found.len() > 0 {
    let hd = found.last()
    if hd.numbering != none {
      numbering(hd.numbering, counter(heading).at(hd.location()).first())
      [ ]
    }
    hd.body
  }
}

#set page(
  paper: "a4",
  numbering: none,
  header: context if here().page-numbering() != none {
    grid(columns: (1fr, auto), align: horizon, running-title(), header-logo)
  },
  // "Page N of M" counts only the arabic-numbered body; the roman front
  // matter shows just its own number.
  footer: context {
    let pattern = here().page-numbering()
    if pattern != none {
      set align(center)
      if pattern == "1" [
        Page #counter(page).display(pattern) of #counter(page).final().first()
      ] else [
        Page #counter(page).display(pattern)
      ]
    }
  },
)
"""


def document(body: str, title: str, logo: bool = True) -> str:
    """Wrap a report body in the shared shell (page, header, footer).
    With *logo*, the header shows LOGO_NAME (copied next to the .typ file)."""
    header_logo = (call("image", s(LOGO_NAME), height="0.65cm") if logo
                   else s("3PS LCCA"))
    return (bindings(report_title=s(title), header_logo=header_logo)
            + _SHELL + "\n" + body + "\n")


def front_matter(figures: bool = True) -> str:
    """Table of contents, list of tables and list of figures (left out when
    *figures* is False), numbered i, ii, ...; the body then starts at page 1."""
    lists = [
        '#outline(title: "Table of Contents")',
        "#pagebreak()",
        '#heading(numbering: none, "List of Tables")',
        "#outline(title: none, target: figure.where(kind: table))",
    ]
    if figures:
        lists += [
            "#pagebreak()",
            '#heading(numbering: none, "List of Figures")',
            "#outline(title: none, target: figure.where(kind: image))",
        ]
    return "\n".join([
        '#set page(numbering: "i")',
        "#counter(page).update(1)",
        *lists,
        '#set page(numbering: "1")',
        "#counter(page).update(1)",
    ])


# ── Compile ───────────────────────────────────────────────────────────────────

def logo_asset(app_logo_path: str = "") -> dict:
    """{LOGO_NAME: path} for the app logo ({} when the file is missing)."""
    logo = Path(app_logo_path) if app_logo_path and Path(app_logo_path).is_file() else DEFAULT_LOGO
    return {LOGO_NAME: logo} if logo.is_file() else {}


def compile_pdf(source: str, pdf_path, assets: dict | None = None) -> None:
    """Compile Typst *source* to *pdf_path*. *assets* maps file names used in
    the source to files to copy next to it. Raises RuntimeError on Typst
    errors; nothing is written then."""
    import typst

    out = Path(pdf_path)
    with tempfile.TemporaryDirectory(prefix="3pslcca_typst_") as tmp:
        work = Path(tmp)
        for name, src in (assets or {}).items():
            shutil.copyfile(src, work / name)
        main = work / "report.typ"
        main.write_text(source, encoding="utf-8")
        try:
            pdf = typst.compile(str(main), root=str(work))
        except typst.TypstError as exc:
            raise RuntimeError(f"Typst failed to build the PDF:\n{exc}") from exc
    out.write_bytes(pdf)
