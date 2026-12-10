"""Appendices of the LCCA report, as Typst.

The text is in appendices/*.typ (Typst markup); edit it there.
"""
from __future__ import annotations

from pathlib import Path

from .report_keys import KEY_SHOW_APPENDIX_A, KEY_SHOW_APPENDIX_B
from .typst_helpers import clearpage

APPENDIX_DIR = Path(__file__).resolve().parent / "appendices"


def appendix_counter(letter: str) -> str:
    """Tables numbered A-1, A-2, ... from here on (B-1, ... for "B")."""
    letter = letter.upper()
    return "\n".join([
        "#counter(figure.where(kind: table)).update(0)",
        f'#set figure(numbering: n => "{letter}-" + str(n))',
    ])


def appendix_text(letter: str) -> str:
    return (APPENDIX_DIR / f"appendix_{letter.lower()}.typ").read_text(encoding="utf-8")


def appendices_to_typst(config: dict | None = None) -> str:
    config = config or {}
    parts = []
    for letter, key in (("A", KEY_SHOW_APPENDIX_A), ("B", KEY_SHOW_APPENDIX_B)):
        if config.get(key, True):
            parts += [clearpage(), appendix_counter(letter), appendix_text(letter)]
    if not parts:
        return ""
    # scoped, so the appendix table numbering (A-1, B-1, ...) ends with them
    return "#[\n" + "\n\n".join(parts) + "\n]"
