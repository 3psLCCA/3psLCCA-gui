"""Every character in the shipped SOR databases that the reports print
(material name, rate source) must compile in a report.

(The LaTeX reports stopped at characters without a definition, such as
≤ and ≥ in "Depth ≤3m" of the Bihar SOR.)
"""
import json
from pathlib import Path

from three_ps_lcca_gui.code_to_typst.typst_helpers import (
    compile_pdf, document, paragraph, s, simple_table,
)

DB_ROOT = (Path(__file__).resolve().parents[1] / "src" / "three_ps_lcca_gui" / "gui"
           / "components" / "structure" / "registry" / "material_database")
PRINTED = ("name", "rate_src")


def _walk(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in PRINTED and isinstance(value, str):
                yield value
            else:
                yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def printed_characters() -> str:
    chars = set()
    for path in DB_ROOT.rglob("*.json"):
        for text in _walk(json.loads(path.read_text(encoding="utf-8"))):
            chars.update(ch for ch in text if ord(ch) > 127)
    return "".join(sorted(chars))


def test_le_ge_are_among_them():
    chars = printed_characters()
    assert "≤" in chars and "≥" in chars


def test_every_printed_character_compiles(tmp_path):
    chars = printed_characters()
    body = "\n\n".join(paragraph(f"U+{ord(ch):04X}: a{ch}b") for ch in chars)
    body += "\n\n" + simple_table(["Characters"], [[s(chars)]], "All characters")
    out = tmp_path / "chars.pdf"
    compile_pdf(document(body, "Characters", logo=False), out)
    assert out.read_bytes()[:5] == b"%PDF-"
