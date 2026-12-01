import re
import unicodedata

# Windows/DOS reserved device names (case-insensitive, with or without extensions).
# Windows also treats superscript ¹ ² ³ as digits here, so COM¹ and LPT² are reserved too.
_RESERVED_DIGITS = [*"0123456789", "¹", "²", "³"]
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL", "CLOCK$",
    *(f"COM{d}" for d in _RESERVED_DIGITS),
    *(f"LPT{d}" for d in _RESERVED_DIGITS),
}

# Cross-OS special directory entries & macOS/Windows system artifacts
OS_SPECIAL_NAMES = {
    ".", "..",
    ".DS_STORE", "DESKTOP.INI", "THUMBS.DB", "$RECYCLE.BIN",
}


_DEFAULT_FALLBACK = "folder"

# Format (Cf) characters that are kept: ZWNJ and ZWJ shape Indic/Persian text.
_KEEP_FORMAT_CHARS = {"‌", "‍"}


def _truncate(safe: str, max_bytes: int) -> str:
    """Cut to *max_bytes* UTF-8 bytes (Linux ext4/XFS/Btrfs & macOS APFS
    measure bytes, not chars) without splitting a character."""
    encoded = safe.encode("utf-8")
    if len(encoded) > max_bytes:
        safe = encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip(". _")
    return safe


def to_safe_folder_name(
    name: str,
    fallback: str = _DEFAULT_FALLBACK,
    max_bytes: int = 255,
    allow_hidden: bool = False,
) -> str:
    safe = _clean(name, max_bytes, allow_hidden)
    if safe:
        return safe
    # The fallback is cleaned the same way, so "a/b" or "CON" cannot slip
    # through; if it cleans to nothing, the default is the last resort.
    if fallback != _DEFAULT_FALLBACK:
        safe = _clean(fallback, max_bytes, allow_hidden)
    return safe or _DEFAULT_FALLBACK


def _clean(name, max_bytes: int, allow_hidden: bool) -> str:
    """The cleaned name, or "" when nothing usable is left."""
    # 1. Normalize Unicode (NFC works cleanly across Windows, Linux, and modern macOS APFS).
    #    Only None counts as "no name": 0 or False still become "0" / "False".
    safe = unicodedata.normalize("NFC", "" if name is None else str(name))

    # Lone surrogates (undecodable bytes from os.listdir/os.fsdecode on Linux)
    # cannot be encoded to UTF-8; turn them into '?' so step 2 replaces them.
    safe = safe.encode("utf-8", errors="replace").decode("utf-8")

    # Drop invisible format characters (zero-width space, BOM, soft hyphen,
    # bidi overrides like U+202E that make "gpj.exe" display as "exe.jpg").
    # ZWNJ/ZWJ stay: Indic and Persian words need them to render correctly.
    safe = "".join(
        ch for ch in safe
        if ch in _KEEP_FORMAT_CHARS or unicodedata.category(ch) != "Cf"
    )

    # 2. Replace illegal characters across all 3 OSes:
    #    - Linux/POSIX forbids '/' and '\x00' (NUL)
    #    - macOS Finder/HFS+ forbids ':' and '/'
    #    - Windows forbids < > : " / \ | ? * and ASCII control chars (0x00-0x1F)
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", safe)

    # 3. Collapse whitespace/underscores
    safe = re.sub(r"\s+", "_", safe)
    safe = re.sub(r"_+", "_", safe)

    # 4. Windows forbids trailing dots and spaces; leading dots create hidden folders on Linux/macOS
    safe = safe.rstrip(". _")
    safe = safe.lstrip("_ " if allow_hidden else "._ ")

    # 5. Enforce the byte limit before the checks below, so a cut name
    #    (e.g. "CONTROL" -> "CON") is still checked.
    safe = _truncate(safe, max_bytes)

    # 6. Nothing usable if empty or matches OS special entries (., .., .DS_Store, etc.)
    if not safe or safe.upper() in OS_SPECIAL_NAMES:
        return ""

    # 7. Block Windows reserved device names (including with extensions like "CON.txt").
    #    The "_" prefix can push it over the limit, so cut again ("_CON..." is never reserved).
    stem = safe.split(".")[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        safe = _truncate(f"_{safe}", max_bytes)

    return safe
