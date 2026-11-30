"""
utils/wpi_hash.py

Hash utility for WPI data integrity checking.
Used both at build time (stamp_hashes.py) and at runtime (WPIManager).
"""

import hashlib
import json


def compute_hash(data: dict) -> str:
    """
    Compute a deterministic SHA-256 hash of a WPI data block.
    sort_keys=True ensures key ordering never affects the hash.
    """
    serialized = json.dumps(data, sort_keys=True, ensure_ascii=True)
    return "sha256:" + hashlib.sha256(serialized.encode()).hexdigest()


def _as_floats(value):
    if isinstance(value, dict):
        return {k: _as_floats(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_floats(v) for v in value]
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def numbers_hash(data: dict) -> str:
    """compute_hash with every whole number written as a float.

    wpi_db.json stores some values as whole numbers (135) but the WPI table
    gives them back as floats (135.0); this hashes both the same, so numbers
    read back from a table can be compared with an official profile."""
    return compute_hash(_as_floats(data))


def verify_hash(data: dict, stored_hash: str) -> bool:
    """
    Verify a data block against a stored hash string.
    Returns True if match, False if mismatch or missing.
    """
    if not stored_hash:
        return False
    return compute_hash(data) == stored_hash


