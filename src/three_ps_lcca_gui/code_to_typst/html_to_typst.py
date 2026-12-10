from bs4 import BeautifulSoup

from .typst_helpers import call, s, seq


def html_to_text(html_text: str) -> str:
    """Plain text of HTML rich text (from RemarksEditor): tags stripped,
    entities decoded. Escaping is left to s()."""
    if not html_text:
        return ""
    # separator=" " keeps words apart when tags are stripped
    text = BeautifulSoup(html_text, "html.parser").get_text(separator=" ")
    return " ".join(text.split())


def format_remarks_typst(data: dict, key: str = "remarks", label: str = "Notes") -> str:
    """A bold "Notes:" paragraph with the remarks in *data* ("" when empty)."""
    text = html_to_text(data.get(key, ""))
    if not text:
        return ""
    return "#" + call("par", seq(call("strong", s(label + ":")), "h(0.4em)", s(text)))
