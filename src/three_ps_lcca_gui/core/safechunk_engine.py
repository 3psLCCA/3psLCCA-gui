"""
SafeChunkEngine v3.0

Project structure:
  chunks/x.lcca              - current save
  chunks_bak/x.lcca.bak      - mirror of the current save
  chunks_bak/x.lcca.ebak     - the previous save
  manifest.json              - chunk registry + SHA256 of .lcca (= .bak) and
                               .ebak; written at creation and on every save
  version.json               - project metadata
  project_meta.json          - author / editor history (always plain JSON)
  wal.log                    - crash protection, cleared on clean close
  checkpoints/
    manual/                  - user-created checkpoints, last 10
    auto/                    - auto on clean close if content changed, last 5
  .lock                      - PID, start time and computer of the instance
                               that has the project open
"""

import json
import hashlib
import errno
import os
import tempfile
import threading
import time
import uuid
import shutil
import socket
import sys
import zipfile
import psutil
import re
import zlib
import functools
import platformdirs
from dataclasses import dataclass
from enum import StrEnum, unique
from pathlib import Path
from typing import Optional, Callable


# ── Constants ─────────────────────────────────────────────────────────────────

LCCA_EXT = ".lcca"
BAK_EXT = ".lcca.bak"
NO_WRITE_ACCESS = "NO_WRITE_ACCESS"  # open/new status: the folder can't be written
RECOVER_WARNING = (
    "The manifest was rebuilt from the files on disk. The app cannot confirm "
    "that these files are complete, unchanged or the newest saves: a file that "
    "was changed, replaced or removed outside the app is now accepted as it is."
)
EBAK_EXT = ".lcca.ebak"
BLOB_EXT = ".blob"
MAGIC = b"\x4c\x43\x43\x41"  # LCCA in hex
ENGINE_VER = "3.1.0"
MANUAL_CHECKPOINT_RETENTION = None  # made by the user: never deleted automatically
AUTO_CHECKPOINT_RETENTION = 5
EXPORT_CHECKPOINT_RETENTION = 2
EXPORT_LABEL = "export"  # an export is a manual-folder checkpoint with this label and blobs
_ROUTINE_LOG = ("Commit successful.", "WAL cleared.", "Manifest hashes updated.",
                "Blob manifest hashes updated.")  # _log: not printed
MIN_ROTATE_AGE = 0.0  # seconds an ebak must age before being replaced; 0 = rotate on every save (set to 30.0 for production)
# chunk and blob names: what every file system takes as a file name, so a name
# that is accepted is also saved and read back under the same name
MAX_NAME_LEN = 120  # well under 255 per file name, with room for ".lcca.ebak"
_BAD_NAME_CHARS = frozenset('<>:"/\\|?*')
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{i}" for i in range(1, 10)] + [f"LPT{i}" for i in range(1, 10)]
)
LOCK_BUSY_RETRY = 3.0  # seconds a lock file another program holds (a sync client) is retried
LOCK_CHECK_INTERVAL = 5.0  # seconds between checks that this instance still holds .lock



class ChunkStatus(StrEnum):
    """What a chunk read (read_chunk) or delete (delete_chunk) found: named
    strings, not number codes. A StrEnum: equals "ok" etc. and prints as "ok"."""
    OK = "ok"                # read from staged memory or .lcca
    RECOVERED = "recovered"  # served from .lcca.bak (last save) or .lcca.ebak (one save behind)
    MISSING = "missing"      # never saved, or deleted
    LOST = "lost"            # a copy exists but none can be read, or manifest.json lists
                             # the chunk and every file is gone
    DELETED = "deleted"      # delete removed it
    FAILED = "failed"        # delete could not remove a file (see "error")


class FaultLevel(StrEnum):
    """ERROR: data lost or an action failed. WARNING: data comes back, but from
    a backup, unconfirmed or changed outside the app."""
    ERROR = "error"
    WARNING = "warning"


@unique
class FaultCode(StrEnum):
    """Every fault sent to on_fault: its number and its message template.
    SCE (SafeChunkEngine), then E = error or W = warning; the hundreds give the
    area. A number is never reused or changed; tests and callers check it by
    name (FaultCode.CHUNK_LOST == "SCE-E103"), never the text, which may change.
        1xx opening a project   2xx reading a chunk   3xx saving
        4xx checkpoints         5xx chunk and project management   6xx blobs"""

    def __new__(cls, number: str, template: str):
        obj = str.__new__(cls, number)
        obj._value_ = number
        obj.template = template
        return obj

    # 1xx opening a project
    NO_WRITE_ACCESS = ("SCE-E101",
        "No permission to write to the project folder {folder}. Move the project to "
        "a folder you can write to, or ask for write access.")
    OPEN_FAILED = ("SCE-E102", "Critical attach failure: {error}")
    CHUNK_RESTORED_FROM_BAK = ("SCE-W101",
        "Restored {count} damaged chunk(s) from the backup of the last save: {chunks}.")
    CHUNK_RESTORED_FROM_EBAK = ("SCE-W102",
        "Restored {count} damaged chunk(s) from the save before the last: {chunks}. "
        "They are one save behind.")
    CHUNK_LOST = ("SCE-E103",
        "Could not restore {count} chunk(s) - no valid backup found: {chunks}. "
        "Data for these chunks is permanently lost.")
    CHANGED_OUTSIDE = ("SCE-W103",
        "{count} chunk(s) were changed outside the app: {chunks}. They are loaded as "
        "found, so they may be old or not from this project - check them.")
    CHANGED_OUTSIDE_UNREADABLE = ("SCE-E104",
        "{count} chunk(s) were changed outside the app and none of their copies can "
        "be read: {chunks}.")
    MANIFEST_UNVERIFIED = ("SCE-W104",
        "manifest.json is missing or damaged, so the app cannot confirm that this "
        "project's files are complete, unchanged or the newest saves. Check your "
        "data; Project > Recover Manifest records the files as they are now.")
    BLOBS_MISSING_OR_DAMAGED = ("SCE-E105",
        "{count} blob(s) are missing or corrupt: {blobs}. These files need to be re-uploaded.")
    JOURNAL_ENTRIES_LOST = ("SCE-E106",
        "{count} unsaved change(s) from before the last crash could not be read from "
        "wal.log and are lost. Pages show their last saved values; check the latest edits.")
    JOURNAL_UNREADABLE = ("SCE-E107",
        "Unsaved changes from before the last crash could not be recovered: wal.log "
        "could not be read ({error}). It is kept, so they are tried again at the next open.")
    PROJECT_ALREADY_OPEN = ("SCE-E108",
        "The project is already open in another window on this computer. Close it "
        "there, or use Open anyway to move it to this window.")
    PROJECT_OPEN_ON_OTHER_PC = ("SCE-E109",
        "The project is open on computer {host}. Close it there, or use Open anyway "
        "if it is not open there (that computer crashed, or a sync service copied an "
        "old lock).")
    LOCK_FILE_BUSY = ("SCE-E110",
        "Another program is using the project's lock file {path}, so the project "
        "can't be opened. If the folder is synced (OneDrive, Dropbox), wait for the "
        "sync to finish and try again.")
    # 2xx reading a chunk
    CHUNK_SERVED_FROM_BAK = ("SCE-W201",
        "'{chunk_name}.lcca' is missing or unreadable - serving data from .lcca.bak, "
        "a backup of the last save.")
    CHUNK_SERVED_FROM_EBAK = ("SCE-W202",
        "'{chunk_name}.lcca' is missing or unreadable - serving data from .lcca.ebak, "
        "the save before the last - one save behind.")
    CHUNK_FILE_LOCKED = ("SCE-W203",
        "'{chunk_name}.lcca' could not be opened - serving data from {source}. "
        "Close programs that may hold it.")
    CHUNK_UNREADABLE_LOCKED = ("SCE-E201",
        "'{chunk_name}' could not be read: a file of it could not be opened. Close "
        "programs that may hold it and reopen the project.")
    # 3xx saving
    DATA_NOT_SERIALIZABLE = ("SCE-E301",
        "stage_update: data for '{chunk_name}' is not JSON-serializable: {error}")
    SAVE_REFUSED_CLOSING = ("SCE-E302", "'{chunk_name}' was not saved: the project was closing.")
    AUTOSAVE_FAILED = ("SCE-E303", "Autosave failed: {error}")
    SAVE_FAILED = ("SCE-E304", "Could not save {chunks}. Your changes to them may not be saved")
    MANIFEST_NOT_UPDATED = ("SCE-W301",
        "Saved, but manifest.json could not be updated. The next open checks the files again.")
    CLOSE_NOT_SAVED = ("SCE-E305",
        "Could not save {chunks} before closing. wal.log is kept, so the changes it "
        "holds come back when the project is opened again.")
    PROJECT_TAKEN_OVER = ("SCE-E306",
        "The project was opened in another window or on computer {host}. Saving has "
        "stopped here: changes made in this window are not saved. Close this window.")
    # 4xx checkpoints
    CHECKPOINT_FAILED = ("SCE-E401", "Checkpoint failed: {error}")
    CHECKPOINT_BLOBS_MISSING = ("SCE-W401",
        "Checkpoint restored (chunks only). {count} blob(s) expected by this checkpoint "
        "are missing from disk: {blobs}. Re-upload them.")
    RESTORE_FAILED = ("SCE-E402", "Restore failed: {error}")
    CHECKPOINT_DELETE_FAILED = ("SCE-E403", "delete_checkpoint failed: {error}")
    CHECKPOINT_UNSAVED = ("SCE-E404",
        "Checkpoint not created: unsaved changes could not be saved first.")
    # 5xx chunk and project management
    CHUNK_DELETE_FAILED = ("SCE-E501", "delete_chunk failed for '{chunk_name}': {error}")
    RENAME_FAILED = ("SCE-E502", "Rename failed: {error}")
    META_WRITE_FAILED = ("SCE-E503", "write_user_meta failed for '{key}': {error}")
    PROJECT_DELETE_FAILED = ("SCE-E504", "Delete failed: {error}")
    CHUNK_DELETE_MANIFEST_FAILED = ("SCE-E505",
        "delete_chunk '{chunk_name}': {error}. Nothing was deleted.")
    CHUNK_DELETE_FILE_FAILED = ("SCE-E506",
        "delete_chunk '{chunk_name}': {error}. It is still on disk.")
    # 6xx blobs
    BLOB_NAME_INVALID = ("SCE-E601",
        "Blob name {blob_name!r} rejected: it must not contain path separators or '..'.")
    BLOB_SOURCE_NOT_FOUND = ("SCE-E602", "store_blob: source file not found: {path}")
    BLOB_STORE_FAILED = ("SCE-E603", "store_blob failed for '{blob_name}': {error}")
    BLOB_NOT_FOUND = ("SCE-E604",
        "Blob '{blob_name}' not found. It may have been deleted or never uploaded.")
    BLOB_UNREADABLE = ("SCE-E605",
        "Blob '{blob_name}' could not be read: {error}. The file may be corrupt - re-upload it.")
    BLOB_DAMAGED = ("SCE-E606",
        "Blob '{blob_name}' is damaged or was changed outside the app - re-upload it.")
    BLOB_DELETE_FAILED = ("SCE-E607", "delete_blob failed for '{blob_name}': {error}")
    BLOB_NAME_REQUIRED = ("SCE-E608",
        "store_blob: blob_name is required when data is bytes (no filename to derive from).")



@dataclass(frozen=True)
class Fault:
    """What on_fault receives. str(fault) is what the user sees:
    "SCE-E103: <message>", so the number can be quoted in a report."""
    level: FaultLevel
    code: FaultCode
    message: str

    @classmethod
    def of(cls, code: FaultCode, **fields) -> "Fault":
        """The fault for *code*, its template filled with *fields*."""
        level = FaultLevel.WARNING if code.startswith("SCE-W") else FaultLevel.ERROR
        return cls(level, code, code.template.format(**fields))

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


# ── Encoding ──────────────────────────────────────────────────────────────────


def _encode_payload(payload: str, readable: bool = False) -> bytes:
    """
    Encodes a chunk's already-serialized compact JSON (from stage_update),
    avoiding a second json.dumps pass on the hot save path.

    readable=True  - plain UTF-8 JSON
    readable=False - MAGIC + zlib compressed JSON (binary)
    """
    if readable:
        return json.dumps(json.loads(payload), indent=4).encode("utf-8")
    return MAGIC + zlib.compress(payload.encode("utf-8"), level=6)


def _decode(raw: bytes) -> dict:
    """
    Decodes bytes to dict.
    Supports both binary LCCA format and plain JSON (dev mode).
    Raises ValueError if file is not a valid LCCA or JSON file.
    """
    if raw[:4] == MAGIC:
        try:
            return json.loads(zlib.decompress(raw[4:]).decode("utf-8"))
        except Exception as e:
            raise ValueError(f"Corrupt LCCA binary data: {e}")
    # Only attempt plain JSON if the content is valid UTF-8 text.
    # This prevents a defective binary file (with corrupted MAGIC) from being
    # silently misinterpreted as a readable-mode JSON file.
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("Not a valid LCCA file: binary data with no LCCA magic.")
    try:
        return json.loads(text)
    except Exception:
        raise ValueError("Not a valid LCCA file.")


# ── Decorator ─────────────────────────────────────────────────────────────────


def requires_active(func=None, *, default_factory=None, writes=False):
    """
    Blocks the call when the engine is inactive, and with writes=True also
    when the project was taken over (_check_lock): another instance holds it,
    so this one must write nothing to it.

    default_factory (optional) builds the value returned for a blocked call,
    so methods keep their documented return type even when inactive
    (e.g. fetch_chunk -> {}, list_blobs -> []).
    Without it, a blocked call returns None (original behaviour).

    Usable bare (@requires_active) or called (@requires_active(default_factory=dict)).
    """

    def decorate(f):
        @functools.wraps(f)
        def wrapper(self, *args, **kwargs):
            if not self._engine_active:
                self._log(f"Blocked: '{f.__name__}' called on inactive engine.")
                return default_factory() if default_factory is not None else None
            if writes and not self._check_lock():
                self._log(f"Blocked: '{f.__name__}': the project was taken over.")
                return default_factory() if default_factory is not None else None
            return f(self, *args, **kwargs)

        return wrapper

    if func is not None:
        return decorate(func)
    return decorate


# ── Engine ────────────────────────────────────────────────────────────────────


class SafeChunkEngine:
    """
    SafeChunk Engine v3.0

    - Auto-saves every 1-2s via debounce + force-save deadlines, driven by a
      single long-lived scheduler thread (no thread creation per update)
    - stage_update serializes data to JSON once; staged reads return the same
      canonical form a post-commit read returns
    - Per-chunk recovery copies:
        .lcca       current save
        .lcca.bak   mirror of current (corruption recovery, not history)
        .lcca.ebak  previous save (second recovery copy)
    - WAL for crash protection
    - SHA256 integrity check on open
    - Auto-checkpoint on clean close (last 5 kept)
    - readable=True: plain JSON output; readable=False: binary LCCA (default)

    THREADING NOTE: on_status / on_sync / on_fault / on_dirty callbacks can
    fire from background timer threads (debounce / force-save), not just the
    caller's thread. UI consumers (Tkinter, Qt, ...) must marshal these
    callbacks onto the UI thread (e.g. root.after / Signal) before touching
    widgets.
    """

    VERSION = ENGINE_VER
    APP_NAME: str = None
    APP_AUTHOR: str = None
    APP_DATA_NAME: str = None  # separate AppData folder name for user files
    APP_VERSION: str = None    # app build written to version.json (set by the app at startup)
    CORE_VERSION: str = None   # threepslcca-core version written to version.json (set by the app
                               # at startup), to track which calculation engine an issue came from
    PROJECTS_DIR: str = None   # user-chosen projects folder (overrides AppData)

    @staticmethod
    def is_writable(folder) -> bool:
        """True when a file can be made in folder (an existing directory).
        Makes a real temp file, removed on close: os.access is wrong for
        Windows ACLs and network shares. Use when the user picks a folder;
        open and new still report NO_WRITE_ACCESS if it changes later."""
        path = Path(folder)
        if not path.is_dir():
            return False
        try:
            with tempfile.TemporaryFile(dir=path):
                return True
        except PermissionError:
            return False
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                return False
            raise

    @staticmethod
    def get_default_base_dir(
        use_local: bool = False,
        app_name: str = None,
        app_author: str = None,
        app_data_name: str = None,
        ignore_custom: bool = False,
    ) -> str:
        """
        Returns the default base directory for projects.
        use_local=True:  Returns "user_projects" (relative to current directory).
        use_local=False: Returns PROJECTS_DIR if set, else the platform-specific
                         AppData path (via platformdirs).
        ignore_custom=True: Skip PROJECTS_DIR and always return the AppData path.
        """
        if use_local:
            path = os.path.abspath(os.path.join("lcca", "user_projects"))
            os.makedirs(path, exist_ok=True)
            return path

        if SafeChunkEngine.PROJECTS_DIR and not ignore_custom:
            return SafeChunkEngine.PROJECTS_DIR

        # Resolve defaults
        name = app_name or SafeChunkEngine.APP_NAME
        author = app_author or SafeChunkEngine.APP_AUTHOR
        data_name = app_data_name or SafeChunkEngine.APP_DATA_NAME or name

        if not name or not author:
            # Fallback for safety: if not configured, use local folder instead of crashing
            # But log a warning so developer knows they forgot to configure it.
            print(
                "WARNING: SafeChunkEngine.APP_NAME/AUTHOR not set. "
                "Defaulting to local 'user_projects' folder."
            )
            path = os.path.abspath(os.path.join("lcca", "user_projects"))
            os.makedirs(path, exist_ok=True)
            return path

        # Legacy layout (pre-3.0.1): user_data_dir(candidate)/author/user_projects.
        # Checks both data_name (e.g. APP_DATA_NAME) and name (APP_NAME) so that
        # existing projects from previous installs don't silently disappear.
        for candidate in dict.fromkeys([data_name, name]):
            if candidate:
                legacy_path = os.path.join(platformdirs.user_data_dir(candidate), author, "user_projects")
                if os.path.isdir(legacy_path):
                    return legacy_path

        # Standard platform convention: user_data_dir(appname, appauthor)
        # (on Windows: AppData/Local/<author>/<name>)
        target_name = data_name or name
        full_path = os.path.join(
            platformdirs.user_data_dir(target_name, author), "user_projects"
        )
        os.makedirs(full_path, exist_ok=True)
        return full_path

    def __init__(
        self,
        project_id: str,
        display_name: str = None,
        app_version: str = None,
        debounce_delay: float = 1.0,
        force_save_delay: float = 2.0,
        base_dir: str = None,
        readable: bool = False,
        optimize: bool = True,
        on_fault: Optional[Callable[[Fault], None]] = None,
        take_over: bool = False,
    ):
        # ── Identity ──────────────────────────────────────────────────────────
        self.project_id = project_id
        self.display_name = display_name or project_id
        self.app_version = app_version or self.APP_VERSION or "unknown"
        self.debounce_delay = debounce_delay
        self.force_save_delay = force_save_delay

        # ── Resolve base_dir ──────────────────────────────────────────────────
        if base_dir is None:
            base_dir = self.get_default_base_dir()
        self.base_dir_path = Path(base_dir).resolve()
        
        self.readable = readable

        # ── Optimize mode ─────────────────────────────────────────────────────
        # When True (default):
        #   - WAL fsync is skipped (flush only) - reduces per-write disk stall
        #   - Integrity check is skipped on clean close - faster attach
        #   - WAL removes are batched per commit - fewer file rewrites
        # When False: original safe behaviour, every fsync is honoured.
        self.optimize = optimize

        # ── Paths ─────────────────────────────────────────────────────────────
        self.project_path = self.base_dir_path / self.project_id
        self.chunks_path = self.project_path / "chunks"
        self.chunks_bak_path = self.project_path / "chunks_bak"
        self.checkpoint_path = self.project_path / "checkpoints"
        self.checkpoint_manual = self.checkpoint_path / "manual"
        self.checkpoint_auto = self.checkpoint_path / "auto"
        self.manifest_path = self.project_path / "manifest.json"
        self.blob_manifest_path = self.project_path / "blob_manifest.json"
        self.blobs_path = self.project_path / "blobs"
        self.version_path = self.project_path / "version.json"
        self.project_meta_path = self.project_path / "project_meta.json"
        self.lock_path = self.project_path / ".lock"
        self.wal_path = self.project_path / "wal.log"

        # ── Threading ─────────────────────────────────────────────────────────
        # One write lock guards _staged_data and per-chunk disk writes.
        # A single long-lived scheduler thread replaces the old per-call
        # threading.Timer pair: stage_update just moves deadlines and notifies,
        # so no threads are created on the hot path.
        # Reentrant: _log calls on_status, and a status handler may call back
        # into the engine (is_dirty, read_chunk) on a thread that holds the lock.
        self._write_lock = threading.RLock()
        self._sched_cond = threading.Condition(self._write_lock)
        self._sched_thread = None
        self._sched_stop = False
        self._debounce_deadline = None  # monotonic time; None = not armed
        self._force_deadline = None

        # ── State ─────────────────────────────────────────────────────────────
        self._staged_data = {}  # chunk_name → compact JSON string (serialized once)
        self._session_dirty = False
        self._engine_active = False
        self._owns_lock = False  # True once this instance wrote .lock
        # take a lock another live instance or computer holds (reset_access)
        self._take_over = take_over
        # the text this instance writes into .lock: it owns the lock while
        # the file still holds it. Its TOKEN tells apart two windows of one
        # process, which share the PID, start time and computer
        self._my_lock = self._lock_text()
        # computer (or this one) that took the project over: saving stopped
        self._taken_over: Optional[str] = None
        # Why attach failed, for open/new to return: NO_WRITE_ACCESS,
        # PROJECT_ALREADY_OPEN, "OPEN_ON_OTHER_PC: <host>", LOCK_BUSY or
        # "OPEN_ERROR: ..."; None when attach succeeded
        self.attach_error: Optional[str] = None
        # manifest.json was missing or damaged at open (or still marked so):
        # the files can't be confirmed until recover_manifest() runs
        self._unverified = False
        # a save could not record its hashes: the next open must not take the
        # old hashes as proof of damage, so this session closes as unclean
        self._manifest_stale = False
        self.log_history = []
        # (chunk_name, status) already sent to on_fault this session, so a
        # recovered or lost chunk is reported once, not on every read
        self._reported_reads = set()
        # chunks whose .lcca was repaired from the older .ebak at open: read as
        # recovered (one save behind) until they are saved, deleted or restored
        self._behind = set()

        # ── Callbacks ─────────────────────────────────────────────────────────
        # May fire from background timer threads - see class docstring.
        # on_fault is given here, so faults from attach (damaged chunks) reach it.
        self.on_status: Optional[Callable[[str], None]] = None
        self.on_sync: Optional[Callable[[], None]] = None
        self.on_fault: Optional[Callable[[Fault], None]] = on_fault
        self.on_dirty: Optional[Callable[[bool], None]] = None

        # ── Boot ──────────────────────────────────────────────────────────────
        self._initialize_env()
        self.attach()

    # --------------------------------------------------------------------------
    # ADMIN FILE I/O  (manifest, version, meta - always plain JSON, never encrypted)
    # --------------------------------------------------------------------------

    def _write_admin(self, path: Path, data: dict) -> None:
        """Write an administrative file as plain JSON. Never encrypted.
        Uses atomic tmp -> fsync -> rename to prevent corruption on crash.
        Strips the internal '_corrupted' sentinel (set by _read_admin) so it
        can never leak into a persisted file. '_corrupted' is a reserved key."""
        if "_corrupted" in data:
            data = {k: v for k, v in data.items() if k != "_corrupted"}
        tmp = path.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(data, indent=4))
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(path)
        except Exception:
            try:
                tmp.unlink()
            except Exception:
                pass
            raise

    @staticmethod
    def _read_admin(path: Path, default: dict = None) -> dict:
        """Read an administrative file. Returns default ({}) if missing or corrupt.
        Static so static methods (list_all_projects, get_project_info) can call it too.
        Sets _corrupted flag on returned dict if file exists but could not be parsed,
        or holds JSON that is not an object (a list, a number): callers use .get."""
        if not path.exists():
            return default if default is not None else {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict):
            return data
        result = dict(default) if default is not None else {}
        result["_corrupted"] = True
        return result

    # --------------------------------------------------------------------------
    # ENVIRONMENT
    # --------------------------------------------------------------------------

    def _initialize_env(self):
        """Creates folder structure."""
        for path in [
            self.chunks_path,
            self.chunks_bak_path,
            self.checkpoint_manual,
            self.checkpoint_auto,
            self.blobs_path,
        ]:
            path.mkdir(parents=True, exist_ok=True)

    def _startup_gc(self):
        """
        Runs on attach. Removes:
          - Stale *.tmp files left by a crashed atomic write
        """
        # A restore stopped mid-swap (restore_checkpoint): chunks empty means the
        # old chunks were moved aside and the new ones never arrived, so the old
        # ones go back; otherwise the swap finished and the old ones are removed.
        old_chunks = self.project_path / "_restore_old_chunks"
        if old_chunks.exists():
            if not any(self.chunks_path.iterdir()):
                self.chunks_path.rmdir()
                old_chunks.rename(self.chunks_path)
                self._log("GC: Interrupted restore - previous chunks put back.")
            else:
                shutil.rmtree(old_chunks, ignore_errors=True)
        shutil.rmtree(self.project_path / "_restore_staging", ignore_errors=True)

        # Stale tmp files in chunks and chunks_bak
        for tmp in [*self.chunks_path.glob("*.tmp"), *self.chunks_bak_path.glob("*.tmp")]:
            try:
                tmp.unlink()
                self._log(f"GC: Removed stale tmp: {tmp.name}")
            except Exception:
                pass

        # Checkpoints a crash stopped mid-write (_write_checkpoint)
        for part in self.checkpoint_path.glob("*/*.part"):
            try:
                part.unlink()
                self._log(f"GC: Removed unfinished checkpoint: {part.name}")
            except Exception:
                pass

        # Stale tmp files from crashed admin writes (version.json.tmp, manifest.json.tmp)
        for tmp in self.project_path.glob("*.tmp"):
            if tmp.name.startswith(".lock."):
                continue  # another instance may be writing its lock right now
            try:
                tmp.unlink()
                self._log(f"GC: Removed stale admin tmp: {tmp.name}")
            except Exception:
                pass

        # A .bak or .ebak whose .lcca is gone is kept: read_chunk serves it
        # ("recovered"). Only delete_chunk removes backups.

        # Stale blob tmp files
        for tmp in self.blobs_path.glob("*.tmp"):
            try:
                tmp.unlink()
                self._log(f"GC: Removed stale blob tmp: {tmp.name}")
            except Exception:
                pass

    # --------------------------------------------------------------------------
    # LIFE CYCLE
    # --------------------------------------------------------------------------

    @staticmethod
    def _lock_text() -> str:
        try:
            create_time = psutil.Process(os.getpid()).create_time()
        except Exception:
            create_time = 0.0
        return (f"PID: {os.getpid()}\nCREATED: {create_time}\n"
                f"HOST: {socket.gethostname()}\nTOKEN: {uuid.uuid4().hex}\n")

    def _write_lock_file(self, path: Path = None, replace: bool = False):
        """Writes this instance's lock to .lock (or the given file): whole into a
        temp file first, then moved into place, so a lock is never seen half
        written and an empty or unreadable one is junk, not a lock being made.
        Without replace, raises FileExistsError if the file is there."""
        target = path or self.lock_path
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(self._my_lock)
        try:
            if replace:
                os.replace(tmp, target)
            elif os.name == "nt":
                os.rename(tmp, target)  # Windows: refuses an existing target
            else:
                os.link(tmp, target)  # POSIX rename would replace it
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _busy_retry(fn):
        """fn(), retried for LOCK_BUSY_RETRY seconds while another program (a
        sync client) keeps the file from being read or deleted."""
        deadline = time.monotonic() + LOCK_BUSY_RETRY
        while True:
            try:
                return fn()
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)

    @staticmethod
    def _lock_owner(lock_path: Path, retry: bool = True) -> tuple[str, Optional[str]]:
        """Who holds lock_path, as (state, host):
          "free"     none, junk, or its process is gone (a crash, or a sync
                     client put an old copy back)
          "live"     a running process on this computer (same PID and start
                     time: a PID alone is reused after a reboot), or one of another
                     Windows user, whose start time Windows does not give
          "other_pc" written on another computer, which this one can't check
          "busy"     another program keeps it from being read (retried for
                     LOCK_BUSY_RETRY seconds unless retry is False)"""
        def read():
            try:
                return lock_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return None
        try:
            text = SafeChunkEngine._busy_retry(read) if retry else read()
        except UnicodeDecodeError:
            return "free", None
        except OSError:
            return "busy", None
        if text is None:
            return "free", None
        fields = dict(line.split(": ", 1) for line in text.splitlines() if ": " in line)
        try:
            pid, created = int(fields["PID"]), float(fields["CREATED"])
            host = fields["HOST"].strip()
        except (KeyError, ValueError):
            return "free", None  # junk: a lock is never seen half written
        if host != socket.gethostname():
            return "other_pc", host
        try:
            alive = abs(psutil.Process(pid).create_time() - created) < 2.0
        except psutil.AccessDenied:
            alive = True  # it runs, as another Windows user: can't be checked
        except psutil.Error:
            alive = False
        return ("live" if alive else "free"), host

    @staticmethod
    def _is_lock_live(lock_path: Path) -> bool:
        """True if an instance here or on another computer holds lock_path, or
        another program keeps it from being read (shown as locked). Not
        retried: the home list must not wait on each busy project."""
        return SafeChunkEngine._lock_owner(lock_path, retry=False)[0] in (
            "live", "other_pc", "busy")

    def _claim_lock(self) -> tuple[str, Optional[str]]:
        """Takes .lock. Returns ("ok", None), or why not as _lock_owner's
        (state, host): "live", "other_pc" or "busy". With take_over
        (reset_access) a live or other-computer lock is taken too.

        A lock that is not live is replaced only while holding .lock.claim:
        two instances that both find it free cannot both delete it and each
        take the project, as the second finds the claim taken and is denied.
        A claim left by an instance that died is removed first."""
        try:
            self._write_lock_file()
            return "ok", None
        except FileExistsError:
            pass

        def blocking():
            state, host = self._lock_owner(self.lock_path)
            if self._take_over and state in ("live", "other_pc"):
                return None
            return None if state == "free" else (state, host)

        held = blocking()
        if held:
            return held
        claim = self.lock_path.with_name(".lock.claim")
        try:
            if claim.exists() and self._lock_owner(claim)[0] != "live":
                claim.unlink(missing_ok=True)
            self._write_lock_file(claim)
        except FileExistsError:
            return "live", None  # another instance is replacing the lock right now
        except PermissionError:
            return "busy", None
        try:
            held = blocking()
            if held:
                return held
            self._busy_retry(lambda: self.lock_path.unlink(missing_ok=True))
            self._log("Replaced the lock: " + ("taken over (reset_access)."
                      if self._take_over else "its process is gone."))
            self._write_lock_file()
            return "ok", None
        except FileExistsError:
            return "live", None
        except PermissionError:
            return "busy", None
        finally:
            claim.unlink(missing_ok=True)

    def _check_lock(self) -> bool:
        """True while this instance still owns .lock, checked before every
        write (stage_update, save, close, delete, checkpoint, blob, rename) and
        every LOCK_CHECK_INTERVAL seconds by the scheduler.
        A lock gone, junk or left by a process that is gone (a sync client put
        an old copy back) is written again; one that can't be read is assumed
        still ours. One held by another live instance or another computer means
        the project was taken over (reset_access): saving stops here and the
        user is told once."""
        if self._taken_over:
            return False
        try:
            if self.lock_path.read_text(encoding="utf-8") == self._my_lock:
                return True
        except FileNotFoundError:
            pass
        except (OSError, UnicodeDecodeError):
            return True
        state, host = self._lock_owner(self.lock_path)
        if state in ("free", "busy"):
            if state == "free":
                try:
                    self._write_lock_file(replace=True)
                except OSError as e:
                    self._log(f"Could not write the lock again: {e}")
            return True
        self._taken_over = host
        self._handle_error(FaultCode.PROJECT_TAKEN_OVER, host=host)
        return False

    def _release_lock(self):
        """Removes .lock if it is still this instance's, never another's."""
        if not self._owns_lock:
            return
        self._owns_lock = False
        try:
            if self.lock_path.read_text(encoding="utf-8") == self._my_lock:
                self._busy_retry(lambda: self.lock_path.unlink(missing_ok=True))
        except FileNotFoundError:
            pass
        except Exception as e:
            self._log(f"Could not remove lock: {e}")

    def attach(self):
        try:
            # ── Claim lock (atomic create - loses gracefully if raced) ───────
            state, host = self._claim_lock()
            if state != "ok":
                self._engine_active = False
                if state == "busy":
                    self.attach_error = "LOCK_BUSY"
                    self._handle_error(FaultCode.LOCK_FILE_BUSY, path=self.lock_path)
                elif state == "other_pc":
                    self.attach_error = f"OPEN_ON_OTHER_PC: {host}"
                    self._handle_error(FaultCode.PROJECT_OPEN_ON_OTHER_PC, host=host)
                else:
                    self.attach_error = "PROJECT_ALREADY_OPEN"
                    self._handle_error(FaultCode.PROJECT_ALREADY_OPEN)
                return
            self._owns_lock = True

            # ── Read existing version.json ────────────────────────────────────
            is_new_project = not self.version_path.exists()
            existing_version = self._read_admin(self.version_path)

            # ── Detect corrupt version.json ───────────────────────────────────
            if existing_version.pop("_corrupted", False):
                self._log(
                    "WARNING: version.json is corrupt and could not be parsed. "
                    "Treating session as unclean - integrity check will run."
                )
                existing_version["clean_close"] = False

            # ── Lock readable mode to what's stored on disk ───────────────────
            # If project already exists, readable is NEVER allowed to change.
            # A binary project must always stay binary.
            if existing_version and "readable" in existing_version:
                stored_readable = existing_version["readable"]
                if self.readable != stored_readable:
                    self._log(
                        f"WARNING: readable={self.readable} was requested but project "
                        f"is stored as readable={stored_readable}. Enforcing stored setting."
                    )
                    self.readable = stored_readable

            # ── Preserve display_name ─────────────────────────────────────────
            saved_name = existing_version.get("display_name")
            saved_name = saved_name.strip() if isinstance(saved_name, str) else ""
            if self.display_name and self.display_name != self.project_id:
                final_name = self.display_name
            elif saved_name and saved_name != self.project_id:
                final_name = saved_name
            else:
                final_name = self.project_id
            self.display_name = final_name

            # ── Cache close_count for first-run detection ─────────────────────
            self.close_count = existing_version.get("close_count", 0)

            # ── Mark session unclean immediately ──────────────────────────────
            # If we crash before detach(), clean_close stays False on disk
            # created_app_version: stamped once, only on a brand-new project;
            # _write_version keeps it from then on (older projects have none).
            if is_new_project:
                existing_version["created_app_version"] = self.app_version
            self._write_version(existing_version, clean_close=False)

            # ── Startup GC ────────────────────────────────────────────────────
            self._startup_gc()

            # ── Manifest: written at creation, so later missing means unverified
            # (new = no manifest and no chunk files; a lost version.json alone
            # does not make a project new)
            if not self.manifest_path.exists() and not self._chunk_names_on_disk():
                self._save_manifest(self._new_manifest())
            else:
                self._check_manifest_state()

            # ── WAL replay ────────────────────────────────────────────────────
            replayed = self._wal_replay()
            if replayed:
                self._session_dirty = True

            # ── Integrity check ───────────────────────────────────────────────
            # Every open, also after a clean close: a file changed outside the
            # app (a sync tool, a copy of another chunk's file) decodes fine,
            # and only its hash shows it is not what was saved.
            last_clean = existing_version.get("clean_close", True)
            if not last_clean:
                self._log(
                    "Last session was unclean - running integrity check after WAL replay."
                )
            damaged = self._verify_chunks(stale_ok=not last_clean)
            if damaged:
                self._log(
                    f"Integrity: {len(damaged)} chunk(s) failed hash check "
                    f"{damaged} - restoring from backup."
                )
                unrecovered, from_ebak = [], []
                listed = self._load_manifest().get("chunks", {})
                for name in damaged:
                    # after a crash the manifest may be one save behind, so a
                    # backup that decodes is taken; otherwise only a backup
                    # whose hash the manifest recorded
                    expect = None if not last_clean else listed.get(name, {})
                    source = self._restore_chunk_from_backup(name, expect)
                    if source is None:
                        unrecovered.append(name)
                    elif source == EBAK_EXT:
                        # reported just below; read_chunk then says recovered
                        from_ebak.append(name)
                        self._behind.add(name)
                        self._reported_reads.add((name, ChunkStatus.RECOVERED))
                from_bak = [n for n in damaged if n not in unrecovered and n not in from_ebak]
                if from_bak or from_ebak:
                    # a copy from .ebak has another hash: refreshed at close,
                    # or the next open would find it damaged again
                    self._session_dirty = True
                if from_bak:
                    self._handle_error(FaultCode.CHUNK_RESTORED_FROM_BAK, count=len(from_bak), chunks=from_bak)
                if from_ebak:
                    self._handle_error(FaultCode.CHUNK_RESTORED_FROM_EBAK, count=len(from_ebak), chunks=from_ebak)
                if unrecovered:
                    # No placeholder is written and the manifest entries stay,
                    # so read_chunk gives these chunks the status "lost"; this
                    # message reports them, not the read. No lock: the scheduler
                    # thread has not started yet.
                    for name in unrecovered:
                        self._reported_reads.add((name, ChunkStatus.LOST))
                    self._handle_error(FaultCode.CHUNK_LOST, count=len(unrecovered), chunks=unrecovered)

            # ── Files the manifest does not list ──────────────────────────────
            if not self._unverified:
                self._check_unlisted(crashed=not last_clean)

            # ── After a crash: record what is on disk now ─────────────────────
            # a save may have written its files but not its hashes
            if not last_clean:
                self._record_hashes({n: self._hashes_on_disk(n) for n in self._chunk_names_on_disk()})

            # ── Blob integrity check: every open, as for chunks ───────────────
            damaged_blobs = self._verify_blobs()
            if damaged_blobs:
                # Remove damaged blobs from manifest immediately so the same
                # error does not re-fire on every subsequent open.
                _bm = self._load_blob_manifest()
                _bl = _bm.get("blobs", {})
                for name in damaged_blobs:
                    _bl.pop(name, None)
                _bm["blobs"] = _bl
                self._write_admin(self.blob_manifest_path, _bm)
                # Marked dirty so the hashes are written on detach.
                self._session_dirty = True
                self._handle_error(FaultCode.BLOBS_MISSING_OR_DAMAGED, count=len(damaged_blobs), blobs=damaged_blobs)

            self._engine_active = True
            self._start_scheduler()
            self._log(
                f"Engine v{self.VERSION} attached to "
                f"'{self.display_name}' ({self.project_id})."
                + (f" WAL replayed {replayed} entries." if replayed else "")
                + (" [readable mode]" if self.readable else "")
                + (" [optimize=True]" if self.optimize else " [optimize=False]")
            )

        except Exception as e:
            self._engine_active = False
            self._stop_scheduler()
            # or the project stays locked until this app closes
            self._release_lock()
            if isinstance(e, PermissionError):
                self.attach_error = NO_WRITE_ACCESS
                self._handle_error(FaultCode.NO_WRITE_ACCESS, folder=self.project_path)
            else:
                self.attach_error = f"OPEN_ERROR: {e}"
                self._handle_error(FaultCode.OPEN_FAILED, error=e)

    def detach(self):
        """
        Safe close sequence:
          1. Force sync all staged data
          2. Stop the autosave scheduler
          3. Update manifest hashes
          4. Auto-checkpoint if session was dirty and everything was saved
          5. Save what another thread staged meanwhile, then close under the
             write lock: stage_update refuses from then on, and the WAL is
             cleared only if nothing is left unsaved. A save that failed (a
             full disk) keeps the WAL and an unclean version.json, so the next
             open replays it and nothing is lost.
          6. Remove stale tmps, write version.json
          7. Release lock
        """
        if not self._engine_active:
            return

        with self._write_lock:
            owned = self._check_lock()
        if not owned:
            self._detach_taken_over()
            return

        self._log("Detaching. Final sync...")
        saved = self.force_sync()
        if self._taken_over is not None:
            self._detach_taken_over()  # found by that last save
            return

        # ── Stop the autosave scheduler ───────────────────────────────────────
        self._stop_scheduler()

        # ── Blob manifest (chunk hashes are recorded at each save) ───────────
        if self._session_dirty:
            self._update_blob_manifest_hashes()

        # ── Auto-checkpoint if content changed since last checkpoint ──────────
        # not after a failed save: the checkpoint would miss the unsaved data
        if saved and self._session_dirty and self._checkpoint_needed():
            try:
                self._create_auto_checkpoint()
                self._log("Auto-close checkpoint created.")
            except Exception as e:
                self._log(f"Auto-close checkpoint failed: {e}")

        # ── Close: last save, then clear the WAL only if all is saved ─────────
        self._commit_to_disk()
        with self._write_lock:
            self._engine_active = False  # stage_update checks it under this lock
            unsaved = sorted(self._staged_data)
            if not unsaved:
                self._wal_clear()
        if unsaved:
            self._handle_error(FaultCode.CLOSE_NOT_SAVED, chunks=unsaved)

        # ── Final GC: remove any stale tmps ──────────────────────────────────
        for tmp in self.chunks_path.glob("*.tmp"):
            try:
                tmp.unlink()
            except Exception:
                pass

        # ── Write version.json: clean only if the WAL was cleared ─────────────
        # a save whose hashes were not recorded closes unclean, so the next
        # open checks the files by decoding them and records them again
        self._write_version(self._read_admin(self.version_path),
                            clean_close=not unsaved and not self._manifest_stale)

        # ── Release lock ──────────────────────────────────────────────────────
        self._release_lock()

        self._log("Engine detached cleanly." if not unsaved
                  else "Engine detached; unsaved changes kept in wal.log.")

    def _detach_taken_over(self):
        """Closes after another instance took the project: writes nothing to
        it (no WAL, version.json, checkpoint or lock change)."""
        self._stop_scheduler()
        with self._write_lock:
            self._engine_active = False
        self._owns_lock = False
        self._log("Engine detached; the project was taken over, nothing written.")

    def is_active(self) -> bool:
        return self._engine_active

    def is_dirty(self) -> bool:
        with self._write_lock:
            return bool(self._staged_data)

    # --------------------------------------------------------------------------
    # VERSION.JSON
    # --------------------------------------------------------------------------

    def _write_version(self, base: dict, clean_close: bool):
        """Writes version.json merging base dict with current engine state."""
        data = {
            **base,
            "engine_version": self.VERSION,
            "app_version": self.app_version,
            "core_version": self.CORE_VERSION or "unknown",
            "project_id": self.project_id,
            "display_name": self.display_name,
            "readable": self.readable,
            "clean_close": clean_close,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if clean_close:
            count = base.get("close_count", 0)
            data["close_count"] = (count if isinstance(count, int) else 0) + 1
        try:
            self._write_admin(self.version_path, data)
        except Exception as e:
            self._log(f"version.json write failed: {e}")

    # --------------------------------------------------------------------------
    # MANIFEST
    # --------------------------------------------------------------------------

    def _new_manifest(self, unverified: bool = False) -> dict:
        manifest = {"chunks": {}, "project_id": self.project_id,
                    "engine_version": self.VERSION}
        if unverified:
            manifest["unverified"] = True
        return manifest

    def _load_manifest(self) -> dict:
        """The manifest, or an empty one when it is missing or damaged
        (_check_manifest_state reports that at open)."""
        manifest = self._read_admin(self.manifest_path, default={"chunks": {}})
        if manifest.pop("_corrupted", False) or not isinstance(manifest.get("chunks"), dict):
            return {"chunks": {}}
        return manifest

    def _check_manifest_state(self):
        """At open: a missing or damaged manifest (or one still marked
        unverified) means the files can't be confirmed. The user is told on
        every open until recover_manifest() runs; saves still record hashes."""
        manifest = self._read_admin(self.manifest_path, default=None)
        broken = (manifest is None or manifest.pop("_corrupted", False)
                  or not isinstance(manifest.get("chunks"), dict))
        if broken:
            self._save_manifest(self._new_manifest(unverified=True))
        elif not manifest.get("unverified"):
            return
        self._unverified = True
        self._handle_error(FaultCode.MANIFEST_UNVERIFIED)

    def _save_manifest(self, manifest: dict) -> bool:
        try:
            # _write_admin is already atomic (tmp -> fsync -> rename)
            self._write_admin(self.manifest_path, manifest)
            return True
        except Exception as e:
            self._log(f"Manifest save failed: {e}")
            return False

    @staticmethod
    def _sha(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def _chunk_names_on_disk(self) -> set[str]:
        """Safe chunk names with any copy (.lcca, .bak, .ebak) on disk."""
        names = {f.name[: -len(LCCA_EXT)] for f in self.chunks_path.glob(f"*{LCCA_EXT}")}
        for ext in (BAK_EXT, EBAK_EXT):
            names |= {f.name[: -len(ext)] for f in self.chunks_bak_path.glob(f"*{ext}")}
        return {n for n in names if self._safe_chunk_name(n)}

    def _hashes_on_disk(self, chunk_name: str) -> dict:
        """Hashes of the copies of chunk_name that decode; None for the rest."""
        found = {}
        for key, path in (("hash", self.chunks_path / f"{chunk_name}{LCCA_EXT}"),
                          ("ebak_hash", self.chunks_bak_path / f"{chunk_name}{EBAK_EXT}")):
            try:
                raw = path.read_bytes()
                _decode(raw)
                found[key] = self._sha(raw)
            except Exception:
                found[key] = None
        return found

    def _record_hashes(self, updates: dict) -> bool:
        """Writes the hashes of updates {chunk: {"hash", "ebak_hash"}} into
        manifest.json; a None value removes that hash (the copy is gone or
        unreadable). False when the manifest could not be written: the session
        then closes unclean (see _manifest_stale)."""
        if not updates:
            return True
        with self._write_lock:
            manifest = self._read_admin(self.manifest_path, default=None)
            if (manifest is None or manifest.pop("_corrupted", False)
                    or not isinstance(manifest.get("chunks"), dict)):
                # lost or damaged mid-session: start again, marked unverified
                manifest = self._new_manifest(unverified=True)
                if not self._unverified:
                    self._unverified = True
                    self._handle_error(FaultCode.MANIFEST_UNVERIFIED)
            chunks = manifest["chunks"]
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            for name, hashes in updates.items():
                entry = chunks.get(name)
                entry = entry if isinstance(entry, dict) else {}
                for key, value in hashes.items():
                    if value is None:
                        entry.pop(key, None)
                    else:
                        entry[key] = value
                entry["saved_at"] = now
                chunks[name] = entry
            manifest["project_id"] = self.project_id
            manifest["engine_version"] = self.VERSION
            manifest["hashes_updated"] = now
            if self._save_manifest(manifest):
                return True
            self._manifest_stale = True
            return False

    @requires_active(default_factory=lambda: {"ok": False, "error": "no project is open"},
                     writes=True)
    def recover_manifest(self) -> dict:
        """Rebuilds manifest.json from the chunk files on disk, for the user
        to call when it was lost or damaged. It cannot tell an outside change
        from a real save, so it accepts every file as it is now; the returned
        "warning" says so and must be shown to the user.

        Unsaved edits are saved first. A chunk whose .lcca is missing or
        unreadable is restored from a backup that decodes. Chunks the newest
        checkpoint has that no longer exist are named, as they may be lost.
        Returns {"ok", "warning", "chunks", "restored", "unreadable",
        "missing_since_checkpoint", "checkpoint", "error"}.
        """
        report = {"ok": False, "warning": RECOVER_WARNING, "chunks": [], "restored": [],
                  "unreadable": [], "missing_since_checkpoint": [], "checkpoint": None,
                  "error": ""}
        if not self.force_sync():
            report["error"] = "unsaved changes could not be saved first"
            return report
        with self._write_lock:
            manifest = self._new_manifest()
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            for name in sorted(self._chunk_names_on_disk()):
                lcca = self.chunks_path / f"{name}{LCCA_EXT}"
                try:
                    _decode(lcca.read_bytes())
                except Exception:
                    if self._restore_chunk_from_backup(name, None) is None:
                        report["unreadable"].append(name)
                        continue
                    report["restored"].append(name)
                hashes = {k: v for k, v in self._hashes_on_disk(name).items() if v}
                manifest["chunks"][name] = {**hashes, "saved_at": now}
                report["chunks"].append(name)
            manifest["hashes_updated"] = now

            newest = sorted(
                list(self.checkpoint_auto.glob("cp_*.3ps"))
                + list(self.checkpoint_manual.glob("cp_*.3ps")),
                key=os.path.getmtime, reverse=True)
            for cp in newest:
                try:
                    with zipfile.ZipFile(cp) as zf:
                        old = json.loads(zf.read("manifest.json").decode("utf-8"))
                    old_names = set(old.get("chunks", {}))
                except Exception:
                    continue  # unreadable or without a manifest: try an older one
                report["checkpoint"] = cp.name
                report["missing_since_checkpoint"] = sorted(
                    old_names - set(manifest["chunks"]))
                break

            if not self._save_manifest(manifest):
                report["error"] = "manifest.json could not be written"
                return report
            self._unverified = False
            self._manifest_stale = False
            for name in report["restored"]:
                self._behind.add(name)
        report["ok"] = True
        self._log(f"Manifest recovered: {len(report['chunks'])} chunk(s). {RECOVER_WARNING}")
        return report

    def _verify_chunks(self, stale_ok: bool) -> list[str]:
        """
        Verifies each .lcca file against stored SHA256 in manifest.
        Returns list of chunk names that failed - empty list means all good.

        stale_ok (the last session crashed): a hash mismatch on a file that
        still DECODES cleanly means the manifest is stale (a crash after a
        save, before detach() refreshed the hashes), not that the file is
        damaged. Those files are kept and their manifest hash is refreshed -
        restoring from backup would silently roll back a valid newer save.
        After a clean close the hashes are current, so a mismatch means the
        file was changed outside the app: damaged, restored from backup.
        """
        manifest = self._load_manifest()
        chunks = manifest.get("chunks", {})
        damaged = []
        refreshed = []

        for chunk_name, info in chunks.items():
            if not isinstance(info, dict):
                continue
            stored_hash = info.get("hash")
            if not stored_hash:
                continue
            lcca = self.chunks_path / f"{chunk_name}{LCCA_EXT}"
            if not lcca.exists():
                damaged.append(chunk_name)
                continue
            try:
                raw = lcca.read_bytes()
                actual_hash = hashlib.sha256(raw).hexdigest()
                if actual_hash != stored_hash and not stale_ok:
                    damaged.append(chunk_name)
                elif actual_hash != stored_hash:
                    try:
                        _decode(raw)  # valid content, just a stale manifest
                        info["hash"] = actual_hash
                        info["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                        refreshed.append(chunk_name)
                    except Exception:
                        damaged.append(chunk_name)
            except OSError as e:
                # locked or denied (antivirus, a sync client): not damaged, so
                # no restore over it; read_chunk reports it (from a backup, or
                # "close programs that may hold it")
                self._log(f"Integrity: {chunk_name} could not be opened ({e}) - skipped.")
            except Exception:
                damaged.append(chunk_name)

        if refreshed:
            manifest["chunks"] = chunks
            self._save_manifest(manifest)
            self._log(
                f"Integrity: {len(refreshed)} chunk(s) had stale manifest hashes "
                f"but valid content {refreshed} - hashes refreshed, files kept."
            )

        return damaged

    def _check_unlisted(self, crashed: bool):
        """Copies of chunks the manifest does not list. A save records its
        hashes and delete_chunk removes every copy, so after a clean close
        these were made or changed outside the app: loaded as found (a
        missing .lcca restored from a backup that decodes), read as
        recovered, and reported. After a crash an unlisted .lcca that decodes
        is a save whose hashes were not written yet, and is kept silently."""
        listed = self._load_manifest().get("chunks", {})
        outside, unreadable = [], []
        for name in sorted(self._chunk_names_on_disk() - set(listed)):
            lcca = self.chunks_path / f"{name}{LCCA_EXT}"
            try:
                _decode(lcca.read_bytes())
                if crashed:
                    self._record_hashes({name: self._hashes_on_disk(name)})
                    continue
            except Exception:
                if self._restore_chunk_from_backup(name, None) is None:
                    unreadable.append(name)
                    continue
            self._record_hashes({name: self._hashes_on_disk(name)})
            self._behind.add(name)
            self._reported_reads.add((name, ChunkStatus.RECOVERED))
            outside.append(name)
        if outside:
            self._handle_error(FaultCode.CHANGED_OUTSIDE, count=len(outside), chunks=outside)
        if unreadable:
            for name in unreadable:
                self._reported_reads.add((name, ChunkStatus.LOST))
            self._handle_error(FaultCode.CHANGED_OUTSIDE_UNREADABLE, count=len(unreadable), chunks=unreadable)

    def _restore_chunk_from_backup(self, chunk_name: str, expect: dict | None) -> str | None:
        """
        Attempts to restore a damaged .lcca from .bak then .ebak.
        expect: the chunk's manifest entry; a backup is used only if its hash
        is the one recorded ("hash" for .bak, "ebak_hash" for .ebak), so a
        swapped backup is never restored. None: any backup that decodes (after
        a crash, or for a chunk the manifest does not list).
        Returns the extension restored from (BAK_EXT: the current save,
        EBAK_EXT: the previous one), or None if no valid backup was found.
        The restored file's hash is recorded.
        """
        lcca = self.chunks_path / f"{chunk_name}{LCCA_EXT}"
        bak = self.chunks_bak_path / f"{chunk_name}{BAK_EXT}"
        ebak = self.chunks_bak_path / f"{chunk_name}{EBAK_EXT}"

        for src, label, key in [(bak, BAK_EXT, "hash"), (ebak, EBAK_EXT, "ebak_hash")]:
            if not src.exists():
                continue
            try:
                raw = src.read_bytes()
                if expect is not None and self._sha(raw) != expect.get(key):
                    self._log(f"{label} for {chunk_name} is not the recorded save - not used.")
                    continue
                _decode(raw)  # verify before restoring
                shutil.copy2(src, lcca)
                self._record_hashes({chunk_name: {"hash": self._sha(raw)}})
                self._log(f"Restored {chunk_name} from {label}.")
                return label
            except Exception as e:
                self._log(f"{label} invalid/corrupt for {chunk_name}: {e}")

        # one fault for all of them follows in attach ("Could not restore ...")
        self._log(
            f"No valid backup found for '{chunk_name}' - "
            f".bak and .ebak are both missing or corrupt."
        )
        return None

    # --------------------------------------------------------------------------
    # WAL (WRITE-AHEAD LOG)
    # --------------------------------------------------------------------------

    def _wal_append(self, chunk_name: str, payload: str):
        """Synchronously appends a WAL entry before any disk write.

        payload is the chunk's already-serialized compact JSON. It is spliced
        into the record directly - no re-serialization - while keeping the
        v3.0 wire format byte-compatible, so an old engine can replay a WAL
        left behind by a crashed new-engine session.

        optimize=True  - flush only (no fsync). Faster; tiny crash window
                         between flush and the OS writing through to disk.
        optimize=False - full fsync, original safe behaviour.
        """
        try:
            entry = (
                f'{{"chunk":{json.dumps(chunk_name)},'
                f'"ts":{json.dumps(time.time())},'
                f'"data":{payload}}}'
            )
            crc = zlib.crc32(entry.encode()) & 0xFFFFFFFF
            record = json.dumps({"e": entry, "crc": crc}, separators=(",", ":")) + "\n"
            with open(self.wal_path, "a", encoding="utf-8") as f:
                f.write(record)
                f.flush()
                if not self.optimize:
                    os.fsync(f.fileno())
        except Exception as e:
            self._log(f"WAL append failed: {e}")

    def _wal_remove(self, chunk_name: str):
        """Removes committed entries for a single chunk. Thin wrapper over _wal_remove_batch."""
        self._wal_remove_batch([chunk_name])

    def _wal_remove_batch(self, chunk_names: list):
        """Removes committed entries for multiple chunks in a single WAL rewrite.

        optimize=True  - called once after all chunks in a commit are written,
                         avoiding O(n) rewrites per chunk.
        optimize=False - behaviour is identical; batching is always safe.

        Call it holding the write lock: stage_update appends under it, and an
        append between this read and the rewrite would be dropped.
        """
        if not self.wal_path.exists():
            return
        names = set(chunk_names)
        try:
            records, _bad = self._wal_records()
            remaining = [line for line, entry in records
                         if entry["chunk"] not in names]
            self._wal_rewrite(remaining)
        except Exception as e:
            self._log(f"WAL remove failed: {e}")

    def _wal_records(self) -> tuple[list[tuple[str, dict]], int]:
        """(line, entry) for each readable WAL line, in order, and the number of
        lines that could not be read."""
        records, problems = self._parse_wal(self.wal_path.read_bytes())
        for problem in problems:
            self._log(f"WAL: Skipping unreadable entry: {problem}")
        return records, len(problems)

    @staticmethod
    def _parse_wal(content: bytes) -> tuple[list[tuple[str, dict]], list[str]]:
        """(line, entry) for each readable WAL line, in order, and one problem
        for each line that could not be read. A line is read on its own, as
        bytes: a torn last line (a crash mid-append) or a damaged byte costs
        only that line, not the whole log."""
        records = []
        problems = []
        for raw_line in content.split(b"\n"):
            if not raw_line.strip():
                continue
            try:
                line = raw_line.decode("utf-8").strip()
                rec = json.loads(line)
                raw = rec["e"]
                if zlib.crc32(raw.encode()) & 0xFFFFFFFF != rec["crc"]:
                    raise ValueError("CRC mismatch")
                entry = json.loads(raw)
                if not isinstance(entry.get("chunk"), str):
                    raise ValueError("no chunk name")
                records.append((line, entry))
            except Exception as e:
                problems.append(str(e))
        return records, problems

    def _wal_rewrite(self, lines: list[str]):
        """Replaces the WAL with these lines, atomically: a crash mid-rewrite
        must not lose the entries of chunks still uncommitted. No lines: removed."""
        if lines:
            tmp = self.wal_path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(self.wal_path)
        else:
            self.wal_path.unlink(missing_ok=True)

    def _wal_replay(self) -> int:
        """
        Replays uncommitted WAL entries into _staged_data.
        Called on attach if WAL exists.
        Returns number of entries successfully replayed.
        The WAL is then rewritten with its readable lines only, so the next
        append starts on a line of its own instead of joining a torn one.
        """
        if not self.wal_path.exists():
            return 0

        replayed = 0
        try:
            records, bad = self._wal_records()
            for _line, entry in records:
                chunk_name = entry["chunk"]  # as saved: a name is never altered
                data = entry.get("data")
                if self._safe_chunk_name(chunk_name) and data is not None:
                    # Staged store holds compact JSON strings
                    self._staged_data[chunk_name] = json.dumps(
                        data, separators=(",", ":")
                    )
                    replayed += 1
                else:
                    bad += 1
            self._wal_rewrite([line for line, _entry in records])
            if bad:
                # once: the rewrite above keeps the readable lines only
                self._handle_error(FaultCode.JOURNAL_ENTRIES_LOST, count=bad)
        except Exception as e:
            self._log(f"WAL replay failed: {e}")
            self._handle_error(FaultCode.JOURNAL_UNREADABLE, error=e)

        return replayed

    def _wal_clear(self):
        """Removes WAL file on clean close."""
        try:
            if self.wal_path.exists():
                self.wal_path.unlink()
                self._log("WAL cleared.")
        except Exception as e:
            self._log(f"WAL clear failed: {e}")

    # --------------------------------------------------------------------------
    # CORE DATA OPERATIONS
    # --------------------------------------------------------------------------

    @requires_active
    def stage_update(self, data: dict, chunk_name: str):
        """
        Buffers data in memory and arms the debounce + force-save deadlines.
        Appends to WAL immediately for crash protection.

        Data is serialized to JSON exactly once, here - the same serialized
        form is used for the staged copy, the WAL record and the disk write.
        Consequences:
          - Non-JSON-serializable data is rejected immediately (logs a FAULT
            and returns) instead of failing at every later commit.
          - Fetching staged data returns the same JSON-canonical form a fetch
            after commit returns (tuples become lists, int keys become str).

        Re-staging content identical to what is already staged skips the WAL
        append and deadline updates - the pending save already covers it.
        With no save pending (the last one failed) it arms one, so saving the
        same data again retries. The dirty callbacks still fire.
        """
        if not self._safe_chunk_name(chunk_name):
            self._log(
                f"WARNING: stage_update rejected unsafe chunk_name: {chunk_name!r}"
            )
            return

        try:
            payload = json.dumps(data, separators=(",", ":"))
        except (TypeError, ValueError) as e:
            self._handle_error(FaultCode.DATA_NOT_SERIALIZABLE, chunk_name=chunk_name, error=e)
            return

        with self._sched_cond:
            # detach closed the engine after the decorator's check: the WAL may
            # be cleared already, so the data would be dropped without a word
            closed = not self._engine_active
            # another instance took the project: its wal.log must not get
            # this instance's edits, which a crash there would replay
            taken_over = not closed and not self._check_lock()
            if not closed and not taken_over:
                # saved again: a later damage of it is reported again
                self._behind.discard(chunk_name)
                self._reported_reads.discard((chunk_name, ChunkStatus.RECOVERED))
                self._reported_reads.discard((chunk_name, ChunkStatus.LOST))
                changed = self._staged_data.get(chunk_name) != payload
                if changed:
                    self._staged_data[chunk_name] = payload
                    self._wal_append(chunk_name, payload)
                if changed or (self._debounce_deadline is None
                               and self._force_deadline is None):
                    # Debounce resets on every change; force-save arms once per
                    # burst so continuous staging can't starve commits.
                    now = time.monotonic()
                    self._debounce_deadline = now + self.debounce_delay
                    if self._force_deadline is None:
                        self._force_deadline = now + self.force_save_delay
                    self._sched_cond.notify_all()
        if closed:
            self._handle_error(FaultCode.SAVE_REFUSED_CLOSING, chunk_name=chunk_name)
            return
        if taken_over:
            return  # PROJECT_TAKEN_OVER was reported once

        self._notify(self.on_dirty, True)
        self._notify(self.on_status, "Unsaved changes...")

    def read_chunk(self, chunk_name: str) -> dict:
        """
        Returns {"status": ChunkStatus, "data": dict}. data is a fresh dict per
        call, and {} for missing and lost.
        Order: staged memory → .lcca → .lcca.bak → .lcca.ebak. Writes nothing.
        recovered and lost are sent to on_fault once per session for each chunk.
        Raises RuntimeError when the engine is not active, ValueError for an
        unsafe chunk name: both are coding mistakes.
        """
        if not self._engine_active:
            raise RuntimeError(f"read_chunk('{chunk_name}'): no project is open.")
        if not self._safe_chunk_name(chunk_name):
            raise ValueError(f"read_chunk: unsafe chunk name {chunk_name!r}")
        with self._write_lock:
            payload = self._staged_data.get(chunk_name)
        if payload is not None:
            # Parse outside the lock; a fresh dict per call, so callers are isolated.
            return {"status": ChunkStatus.OK, "data": json.loads(payload)}

        status, data, source, errors = self._read_from_files(self.project_path, chunk_name)
        with self._write_lock:
            if status is ChunkStatus.OK and chunk_name in self._behind:
                status = ChunkStatus.RECOVERED  # reported at open
        if status in (ChunkStatus.RECOVERED, ChunkStatus.LOST):
            key = (chunk_name, status)
            with self._write_lock:
                new = key not in self._reported_reads
                self._reported_reads.add(key)
            if new:
                for ext, error in errors:
                    self._log(f"Read failed {chunk_name}{ext}: {str(error).rstrip('.')}. Trying next.")
                if status is ChunkStatus.RECOVERED:
                    locked = any(
                        ext == LCCA_EXT and isinstance(error, OSError)
                        and not isinstance(error, FileNotFoundError)
                        for ext, error in errors
                    )
                    if locked:
                        self._handle_error(FaultCode.CHUNK_FILE_LOCKED, chunk_name=chunk_name, source=source)
                    else:
                        self._handle_error(
                            FaultCode.CHUNK_SERVED_FROM_BAK if source == BAK_EXT
                            else FaultCode.CHUNK_SERVED_FROM_EBAK, chunk_name=chunk_name)
                elif any(isinstance(error, OSError) for _ext, error in errors):
                    # locked or denied (antivirus, a sync client): not lost
                    self._handle_error(FaultCode.CHUNK_UNREADABLE_LOCKED, chunk_name=chunk_name)
                else:
                    self._handle_error(FaultCode.CHUNK_LOST, count=1, chunks=[chunk_name])
        return {"status": status, "data": data}

    @requires_active(default_factory=dict)
    def fetch_chunk(self, chunk_name: str) -> dict:
        """Returns only the data of read_chunk ({} when inactive). Kept while
        callers move to read_chunk; to be removed (CORE_UPDATE_TODO §7)."""
        return self.read_chunk(chunk_name)["data"]

    @staticmethod
    def _read_from_files(project_path: Path, chunk_name: str):
        """Reads .lcca, then .lcca.bak, then .lcca.ebak; writes nothing.
        Returns (status, data, source, errors):
          ok / recovered: data of the first copy that can be read, source its extension
          lost: a copy exists but none can be read, or every file is gone and
                manifest.json lists the chunk (it was saved in an earlier session)
          missing: no file and no manifest entry (a missing or damaged manifest
                   counts as no entry)
        errors: one (ext, exception) for each copy that could not be read."""
        copies = (
            (project_path / "chunks" / f"{chunk_name}{LCCA_EXT}", LCCA_EXT),
            (project_path / "chunks_bak" / f"{chunk_name}{BAK_EXT}", BAK_EXT),
            (project_path / "chunks_bak" / f"{chunk_name}{EBAK_EXT}", EBAK_EXT),
        )
        errors = []
        for src, ext in copies:
            if not src.exists():
                continue
            try:
                data = _decode(src.read_bytes())
            except Exception as e:
                errors.append((ext, e))
                continue
            status = ChunkStatus.OK if ext == LCCA_EXT else ChunkStatus.RECOVERED
            return status, data, ext, errors
        if errors:
            return ChunkStatus.LOST, {}, None, errors
        manifest = SafeChunkEngine._read_admin(project_path / "manifest.json")
        if chunk_name in manifest.get("chunks", {}):
            return ChunkStatus.LOST, {}, None, errors
        return ChunkStatus.MISSING, {}, None, errors

    @staticmethod
    def read_closed_chunk(project_path, chunk_name: str) -> dict:
        """Reads a chunk of a project that is not open, without a lock or any
        write, in the order read_chunk uses. Returns {"status": ChunkStatus,
        "data": dict}, as read_chunk does; nothing is sent to on_fault.
        Raises ValueError for an unsafe chunk name, as read_chunk does.
        wal.log first: after a crash (or a close whose last save failed) it
        holds edits newer than the files, which opening the project replays."""
        if not SafeChunkEngine._safe_chunk_name(chunk_name):
            raise ValueError(f"read_closed_chunk: unsafe chunk name {chunk_name!r}")
        project_path = Path(project_path)
        try:
            records, _problems = SafeChunkEngine._parse_wal(
                (project_path / "wal.log").read_bytes())
        except OSError:
            records = []  # no WAL (the usual case), or it cannot be opened
        for _line, entry in reversed(records):
            if entry["chunk"] == chunk_name and isinstance(entry.get("data"), dict):
                return {"status": ChunkStatus.OK, "data": entry["data"]}
        status, data, _source, _errors = SafeChunkEngine._read_from_files(
            project_path, chunk_name)
        return {"status": status, "data": data}

    @requires_active
    def force_sync(self) -> bool:
        """Immediately flushes all staged data to disk. False if a chunk could
        not be written (it stays staged and in the WAL) or the project was taken
        over (PROJECT_TAKEN_OVER); None when inactive."""
        with self._write_lock:
            self._debounce_deadline = None
            self._force_deadline = None
        _committed, failed = self._commit_to_disk()
        return not failed and self._taken_over is None

    # --------------------------------------------------------------------------
    # AUTOSAVE SCHEDULER
    # --------------------------------------------------------------------------

    def _start_scheduler(self):
        if self._sched_thread is not None and self._sched_thread.is_alive():
            return
        self._sched_stop = False
        self._sched_thread = threading.Thread(
            target=self._scheduler_loop, daemon=True, name="SafeChunkScheduler"
        )
        self._sched_thread.start()

    def _stop_scheduler(self):
        with self._sched_cond:
            self._sched_stop = True
            self._debounce_deadline = None
            self._force_deadline = None
            self._sched_cond.notify_all()
        if self._sched_thread is not None and self._sched_thread.is_alive():
            self._sched_thread.join(timeout=5.0)
        self._sched_thread = None

    def _scheduler_loop(self):
        """
        Single long-lived autosave thread. Sleeps until the earliest armed
        deadline (or the next lock check when none is armed), fires a commit, and
        repeats. Replaces the old per-stage_update threading.Timer pair, so
        the hot path never creates threads.
        Every LOCK_CHECK_INTERVAL seconds it also checks that this instance
        still holds .lock: a lock a sync client put back is written again
        before a second instance takes it as free, and a take-over is seen
        (and saving stops) without waiting for the next save.
        """
        next_check = time.monotonic() + LOCK_CHECK_INTERVAL
        while True:
            fire_force = False
            with self._sched_cond:
                while not self._sched_stop:
                    now = time.monotonic()
                    if now >= next_check:
                        next_check = now + LOCK_CHECK_INTERVAL
                        if self._taken_over is None:
                            self._check_lock()
                    deadlines = [
                        d
                        for d in (self._debounce_deadline, self._force_deadline)
                        if d is not None
                    ]
                    if not deadlines:
                        self._sched_cond.wait(max(0.0, next_check - now))
                        continue
                    remaining = min(deadlines) - now
                    if remaining > 0:
                        self._sched_cond.wait(min(remaining, max(0.0, next_check - now)))
                        continue
                    break  # a deadline has passed - commit
                if self._sched_stop:
                    return
                fire_force = (
                    self._force_deadline is not None
                    and time.monotonic() >= self._force_deadline
                )
                self._debounce_deadline = None
                self._force_deadline = None
            try:
                self._commit_to_disk()
            except Exception as e:
                # this thread is the only autosave: it must outlive any error
                self._handle_error(FaultCode.AUTOSAVE_FAILED, error=e)
            if fire_force:
                self._log(f"Force-save fired after {self.force_save_delay}s.")

    # --------------------------------------------------------------------------
    # ATOMIC WRITE + ROTATION
    # --------------------------------------------------------------------------

    def _commit_to_disk(self):
        """Writes all staged chunks to disk atomically with rotation.

        Locking is per chunk, not per batch: the write lock is held only for
        one chunk's write (and fsync) at a time, so stage_update / fetch_chunk
        on other threads wait at most one chunk write instead of the whole
        commit. Before each write the chunk is re-checked against the staged
        snapshot - if it was re-staged with newer data or deleted mid-commit,
        the stale write is skipped.

        Callbacks (on_dirty / on_sync) fire OUTSIDE the lock, so a handler may
        safely call back into the engine (e.g. fetch_chunk) without deadlock.

        optimize=True  - committed chunks are removed from the WAL in a single
                         rewrite pass (or the WAL is dropped whole if nothing
                         is left staged).
        optimize=False - one WAL rewrite per chunk (original behaviour).

        Returns (committed, failed): the chunk names written and not written.
        """
        with self._write_lock:
            if not self._staged_data or not self._engine_active:
                return [], []
            if not self._check_lock():
                return [], sorted(self._staged_data)  # taken over: E306 said so
            snapshot = list(self._staged_data.items())

        failed = []
        committed = []
        hashes = {}
        for chunk_name, payload in snapshot:
            with self._write_lock:
                if self._staged_data.get(chunk_name) != payload:
                    continue  # re-staged with newer data or deleted mid-commit
                try:
                    hashes[chunk_name] = self._write_chunk(chunk_name, payload)
                    del self._staged_data[chunk_name]
                    committed.append(chunk_name)
                except Exception as e:
                    failed.append(chunk_name)
                    self._log(f"Commit failed for {chunk_name}: {e}")
        if hashes and not self._record_hashes(hashes):
            self._handle_error(FaultCode.MANIFEST_NOT_UPDATED)

        with self._write_lock:
            if committed:
                # Never remove WAL entries for chunks that were re-staged
                # during the commit - their newest entry is still uncommitted.
                # (Superseded older entries are harmless: replay applies lines
                # in order, so the latest one wins.)
                removable = [n for n in committed if n not in self._staged_data]
                if self.optimize:
                    if not self._staged_data and not failed:
                        self._wal_clear()  # everything committed - drop whole WAL
                    elif removable:
                        self._wal_remove_batch(removable)
                else:
                    for name in removable:
                        self._wal_remove(name)
            if committed or failed:
                self._session_dirty = True
            still_dirty = bool(self._staged_data)

        if failed:
            self._handle_error(FaultCode.SAVE_FAILED, chunks=failed)
        elif committed:
            self._notify(self.on_dirty, still_dirty)
            self._notify(self.on_sync)
            self._log("Commit successful.")
        return committed, failed

    def _write_chunk(self, chunk_name: str, payload: str):
        """
        Atomic write with rolling rotation. payload is the chunk's compact
        JSON string (serialized once in stage_update):
          lcca  → ebak   (previous current pushed back)
          new   → tmp → lcca  (atomic fsync + rename)
          lcca  → bak    (mirror of current, always identical to lcca)

        Result after each save:
          lcca  = current
          bak   = mirror of current (corruption recovery, NOT a history copy)
          ebak  = previous current (one save behind)

        Returns the hashes to record: {"hash": the new .lcca}, plus
        "ebak_hash" when .ebak was rotated (computed from the bytes in memory).

        MIN_ROTATE_AGE throttles the lcca → ebak rotation: an existing ebak
        younger than MIN_ROTATE_AGE seconds is kept, so rapid consecutive
        saves don't collapse the previous save into a near-identical copy.
        0 disables the throttle (rotate on every save).
        """
        lcca = self.chunks_path / f"{chunk_name}{LCCA_EXT}"
        bak = self.chunks_bak_path / f"{chunk_name}{BAK_EXT}"
        ebak = self.chunks_bak_path / f"{chunk_name}{EBAK_EXT}"

        encoded = _encode_payload(payload, self.readable)
        # a folder deleted while the project is open is made again
        self.chunks_path.mkdir(parents=True, exist_ok=True)
        self.chunks_bak_path.mkdir(parents=True, exist_ok=True)

        # Read the existing file ONCE - reused for both the unchanged-content
        # early-out and the rotation validity check below.
        existing = None
        if lcca.exists():
            try:
                existing = lcca.read_bytes()
            except Exception:
                existing = None

        # Skip if content unchanged - but not its mirror: a retry after a
        # failed .bak write finds .lcca already new, and only the .bak is old
        if existing is not None and existing == encoded:
            try:
                mirrored = bak.read_bytes() == encoded
            except OSError:
                mirrored = False
            if not mirrored:
                bak.write_bytes(encoded)
            return {"hash": self._sha(encoded)}

        # Current lcca → ebak before overwriting (only if valid - never rotate a corrupt file)
        hashes = {"hash": self._sha(encoded)}
        if existing is not None:
            rotate = True
            if MIN_ROTATE_AGE > 0 and ebak.exists():
                try:
                    # copy2 preserves mtime, so ebak's mtime is the time the
                    # rotated save was originally written - i.e. its real age.
                    if time.time() - ebak.stat().st_mtime < MIN_ROTATE_AGE:
                        rotate = False
                except Exception:
                    pass
            if rotate:
                try:
                    _decode(existing)
                    shutil.copy2(lcca, ebak)
                    hashes["ebak_hash"] = self._sha(existing)
                except Exception:
                    self._log(
                        f"WARNING: existing {chunk_name}.lcca is corrupt - skipping rotation to ebak."
                    )

        # Atomic write: tmp → fsync → rename
        tmp = lcca.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            f.write(encoded)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(lcca)

        # Mirror to bak from the bytes already in memory (no re-read of lcca)
        bak.write_bytes(encoded)
        return hashes

    # --------------------------------------------------------------------------
    # CHECKPOINTS
    # --------------------------------------------------------------------------

    def _checkpoint_needed(self) -> bool:
        """
        Returns True if current chunk state differs from last auto checkpoint.
        Compares manifest hashes - cheap and accurate.
        Always returns True if no checkpoint exists yet.
        """
        last_cps = sorted(
            self.checkpoint_auto.glob("cp_*.3ps"),
            key=os.path.getmtime,
            reverse=True,
        )
        if not last_cps:
            return True

        try:
            with zipfile.ZipFile(last_cps[0], "r") as zf:
                if "manifest.json" not in zf.namelist():
                    return True
                old_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))

            current_manifest = self._load_manifest()

            old_hashes = {
                k: v.get("hash") if isinstance(v, dict) else v
                for k, v in old_manifest.get("chunks", {}).items()
            }
            current_hashes = {
                k: v.get("hash") if isinstance(v, dict) else v
                for k, v in current_manifest.get("chunks", {}).items()
            }
            return old_hashes != current_hashes

        except Exception:
            return True  # if anything fails, create checkpoint to be safe

    def _create_auto_checkpoint(
        self, label: str = "auto_close", notes: str = "Automatic checkpoint on clean close.",
        keep: str | None = None, include_blobs: bool = False,
    ) -> str | None:
        """Creates an auto checkpoint in checkpoints/auto/.
        No blobs by default - must stay fast for clean close.
        keep: a checkpoint retention must not delete (the one about to be restored).
        include_blobs: before restoring one with blobs, which replaces them all."""
        return self._write_checkpoint(
            folder=self.checkpoint_auto,
            label=label,
            notes=notes,
            retention=AUTO_CHECKPOINT_RETENTION,
            include_blobs=include_blobs,
            keep=keep,
        )

    @requires_active(writes=True)
    def create_checkpoint(
        self, label: str = "manual", notes: str = "", include_blobs: bool = False
    ) -> str | None:
        """
        Creates a manual checkpoint in checkpoints/manual/.
        The user's own are all kept; an export (label EXPORT_LABEL, with blobs)
        keeps only the last EXPORT_CHECKPOINT_RETENTION exports.

        include_blobs=False (default): chunks only - fast, small ZIP.
        include_blobs=True: chunks + blobs - full snapshot, can be large.
          Use for a true point-in-time backup before major changes.
          Blob hashes are always recorded in checkpoint_meta.json regardless,
          so mismatches can be detected even when blobs are not included.
        """
        export = label == EXPORT_LABEL and include_blobs
        return self._write_checkpoint(
            folder=self.checkpoint_manual,
            label=label,
            notes=notes,
            retention=EXPORT_CHECKPOINT_RETENTION if export else MANUAL_CHECKPOINT_RETENTION,
            include_blobs=include_blobs,
        )

    def _checkpoint_type(self, zp: Path, meta: dict | None = None) -> str:
        """auto, manual or export. Older exports say "manual" in their meta: tell
        them by label and blobs (a checkpoint the user saves never has blobs)."""
        if zp.parent == self.checkpoint_auto:
            return "auto"
        if meta is None:
            try:
                with zipfile.ZipFile(zp, "r") as zf:
                    meta = json.loads(zf.read("checkpoint_meta.json").decode("utf-8"))
            except Exception:
                meta = {}
        export = meta.get("label") == EXPORT_LABEL and meta.get("includes_blobs")
        return "export" if export else "manual"

    def _write_checkpoint(
        self,
        folder: Path,
        label: str,
        notes: str,
        retention: int | None,
        include_blobs: bool = False,
        keep: str | None = None,
    ) -> str | None:
        """
        Core checkpoint writer.
        Writes ZIP + SHA256 to specified folder, enforces retention.

        include_blobs=False: chunks only - fast, no blob data in ZIP.
        include_blobs=True: chunks + blobs - full snapshot.

        Blob hashes are always written into checkpoint_meta.json regardless
        of include_blobs, so restore can detect blob mismatches even when
        blobs were not included in the ZIP.

        The ZIP is written as <name>.part and renamed once it and its .sha256
        are complete, so a failed or interrupted write never shows up as a
        checkpoint (an imported .3ps has no .sha256, so a missing one can't
        tell a half-written ZIP from a whole one).
        """
        if not self.force_sync():
            self._handle_error(FaultCode.CHECKPOINT_UNSAVED)
            return None

        # Chunk hashes are recorded at each save; blob hashes are refreshed
        # here so the checkpoint's blob manifest matches the blobs it packs.
        if self._session_dirty:
            self._update_blob_manifest_hashes()

        clean_label = re.sub(r"[^\w\-_]", "_", label)[:30]
        timestamp = (
            time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        )
        zip_name = f"cp_{clean_label}_{timestamp}.3ps"
        folder.mkdir(parents=True, exist_ok=True)  # deleted while open: made again
        zip_path = folder / zip_name
        n = 1
        while zip_path.exists():  # two in the same millisecond: never overwrite one
            zip_name = f"cp_{clean_label}_{timestamp}_{n}.3ps"
            zip_path = folder / zip_name
            n += 1
        part = folder / f"{zip_name}.part"
        sha_path = folder / f"{zip_name}.sha256"
        cp_type = self._checkpoint_type(
            zip_path, {"label": label, "includes_blobs": include_blobs})

        # Snapshot blob hashes at checkpoint time (always, regardless of include_blobs)
        blob_manifest = self._load_blob_manifest()
        blob_hashes = {
            name: info.get("hash") if isinstance(info, dict) else info
            for name, info in blob_manifest.get("blobs", {}).items()
        }

        try:
            # Binary-mode .lcca files are already zlib-compressed, but their
            # compressed streams can still carry long-range redundancy (zlib's
            # window is only 32 KB), so storing them uncompressed can balloon
            # checkpoints (measured up to 9x on repetitive data). Deflate
            # level 1 keeps that size win at a fraction of level 9's CPU cost.
            # Readable-mode chunks are plain JSON and use the default level.
            chunk_level = None if self.readable else 1
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in self.chunks_path.glob(f"*{LCCA_EXT}"):
                    zf.write(
                        f,
                        arcname=f"chunks/{f.name}",
                        compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=chunk_level,
                    )
                if self.manifest_path.exists():
                    zf.write(self.manifest_path, arcname="manifest.json")
                if self.version_path.exists():
                    zf.write(self.version_path, arcname="version.json")

                # Include blobs only when explicitly requested
                if include_blobs:
                    for f in self.blobs_path.glob(f"*{BLOB_EXT}"):
                        zf.write(f, arcname=f"blobs/{f.name}")
                    if self.blob_manifest_path.exists():
                        zf.write(self.blob_manifest_path, arcname="blob_manifest.json")

                zf.writestr(
                    "checkpoint_meta.json",
                    json.dumps(
                        {
                            "label": label,
                            "notes": notes,
                            "timestamp": timestamp,
                            "project_id": self.project_id,
                            "display_name": self.display_name,
                            "engine_ver": self.VERSION,
                            "app_ver": self.app_version,
                            "readable": self.readable,
                            "type": cp_type,
                            "includes_blobs": include_blobs,
                            "blob_hashes": blob_hashes,  # always recorded
                        },
                        indent=4,
                    ),
                )

            # Write SHA256 alongside ZIP, then give the ZIP its name
            sha = hashlib.sha256(part.read_bytes()).hexdigest()
            sha_path.write_text(sha)
            part.replace(zip_path)

            # Retention: only checkpoints of the same type count (an export never
            # deletes one the user made), and never `keep`. None: keep them all.
            zips = [] if retention is None else [
                z for z in sorted(folder.glob("cp_*.3ps"), key=os.path.getmtime)
                if z.name != keep and self._checkpoint_type(z) == cp_type
            ]
            while retention is not None and len(zips) > retention:
                oldest = zips.pop(0)
                oldest.unlink()
                sha_file = folder / f"{oldest.name}.sha256"
                if sha_file.exists():
                    sha_file.unlink()

            self._log(f"Checkpoint created: {folder.name}/{zip_name}")
            return zip_name

        except Exception as e:
            if not zip_path.exists():  # not yet renamed: nothing of it is kept
                for path in (part, sha_path):
                    try:
                        path.unlink(missing_ok=True)
                    except Exception:
                        pass
            self._handle_error(FaultCode.CHECKPOINT_FAILED, error=e)
            return None

    def _resolve_checkpoint_path(self, zip_name: str) -> Path | None:
        """Finds which folder (manual/auto) a checkpoint lives in."""
        for folder in (self.checkpoint_manual, self.checkpoint_auto):
            p = folder / zip_name
            if p.exists():
                return p
        return None

    def verify_checkpoint(self, zip_name: str) -> bool:
        """
        Verifies checkpoint SHA256.
        Returns True if verified or no .sha256 exists (an imported .3ps: the
        app copies it in to restore from; _write_checkpoint never leaves a ZIP
        without one). restore_checkpoint still tests every file in the ZIP.
        Returns False if hash mismatch or file missing.
        """
        zip_path = self._resolve_checkpoint_path(zip_name)
        if zip_path is None:
            return False

        sha_path = zip_path.parent / f"{zip_name}.sha256"
        if not sha_path.exists():
            return True  # legacy - no hash file, trust it

        try:
            stored = sha_path.read_text().strip()
            actual = hashlib.sha256(zip_path.read_bytes()).hexdigest()
            return stored == actual
        except Exception:
            return False

    @requires_active(default_factory=lambda: False, writes=True)
    def restore_checkpoint(self, zip_name: str) -> bool:
        """
        Restores project from checkpoint ZIP.
        Verifies SHA256 before extracting, then tests every file in the ZIP
        and decodes every chunk before anything on disk is replaced.

        The project's chunks become exactly the checkpoint's: a chunk the
        checkpoint does not have is removed, and so is manifest.json when the
        checkpoint has none. Unsaved edits are dropped only once the restore
        has succeeded; when it fails they stay staged and are saved as usual.

        If the checkpoint includes blobs (include_blobs=True was used),
        blobs on disk are fully replaced with the checkpoint's copies.

        If the checkpoint does not include blobs, chunk data is restored
        but blobs on disk are left untouched. A warning is logged listing
        any blobs whose current hash differs from what was recorded at
        checkpoint time, so the caller knows which files may be mismatched.
        """
        zip_path = self._resolve_checkpoint_path(zip_name)
        if zip_path is None:
            self._log(f"Checkpoint not found: {zip_name}")
            return False

        if not self.verify_checkpoint(zip_name):
            self._log(f"Restore aborted: {zip_name} failed SHA256 verification.")
            return False

        staging = self.project_path / "_restore_staging"
        old_chunks = self.project_path / "_restore_old_chunks"
        try:
            with self._write_lock:
                # no autosave mid-restore; the edits stay staged until it succeeds
                self._debounce_deadline = None
                self._force_deadline = None

            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir()

            with zipfile.ZipFile(zip_path, "r") as zf:
                bad = zf.testzip()  # CRC of every member: a damaged ZIP stops here
                if bad is not None:
                    raise ValueError(f"Damaged file in archive: '{bad}'")
                # ── ZIP bomb check ────────────────────────────────────────
                MAX_EXTRACT_BYTES = 512 * 1024 * 1024  # 512 MB
                total = sum(m.file_size for m in zf.infolist())
                if total > MAX_EXTRACT_BYTES:
                    raise ValueError(
                        f"Archive is too large to extract "
                        f"({total / 1024 / 1024:.0f} MB, limit 512 MB)."
                    )
                # ── ZIP Slip check - safe member-by-member extraction ─────
                staging_resolved = staging.resolve()
                for member in zf.infolist():
                    target = (staging / member.filename).resolve()
                    if not str(target).startswith(str(staging_resolved)):
                        raise ValueError(f"Unsafe path in archive: '{member.filename}'")
                    zf.extract(member, staging)

            # a checkpoint of a project with no chunks has no chunks folder
            new_chunks = staging / "chunks"
            new_chunks.mkdir(exist_ok=True)
            for f in new_chunks.glob(f"*{LCCA_EXT}"):
                _decode(f.read_bytes())  # raises for an unreadable chunk

            meta = {}
            meta_path = staging / "checkpoint_meta.json"
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:
                    pass

            with self._write_lock:
                # Swap: old chunks aside, new ones in, old removed. A crash
                # mid-swap is undone by _startup_gc.
                if old_chunks.exists():
                    shutil.rmtree(old_chunks)
                if self.chunks_path.exists():
                    self.chunks_path.rename(old_chunks)
                shutil.move(str(new_chunks), str(self.chunks_path))
                shutil.rmtree(old_chunks, ignore_errors=True)

                # Old backups belong to the replaced saves; each restored chunk
                # gets its .bak mirror now, so it has a backup like any save
                if self.chunks_bak_path.exists():
                    shutil.rmtree(self.chunks_bak_path)
                self.chunks_bak_path.mkdir(parents=True, exist_ok=True)
                for f in self.chunks_path.glob(f"*{LCCA_EXT}"):
                    shutil.copy2(f, self.chunks_bak_path / f"{f.name[: -len(LCCA_EXT)]}{BAK_EXT}")

                # Fresh manifest from the restored files: the checkpoint passed
                # its SHA256 check, and the old one lists chunks gone now
                manifest = self._new_manifest()
                for f in self.chunks_path.glob(f"*{LCCA_EXT}"):
                    manifest["chunks"][f.name[: -len(LCCA_EXT)]] = {
                        "hash": self._sha(f.read_bytes()),
                        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
                if not self._save_manifest(manifest):
                    self._manifest_stale = True
                self._unverified = False

                # restored: the unsaved edits it replaces are dropped now
                self._staged_data.clear()
                self._wal_clear()
                self._reported_reads.clear()
                self._behind.clear()

            # ── Blob restore ──────────────────────────────────────────────────
            if (staging / "blobs").exists():
                # Full blob restore - checkpoint was created with include_blobs=True
                if self.blobs_path.exists():
                    shutil.rmtree(self.blobs_path)
                shutil.move(str(staging / "blobs"), str(self.blobs_path))
                if (staging / "blob_manifest.json").exists():
                    shutil.move(
                        str(staging / "blob_manifest.json"),
                        str(self.blob_manifest_path),
                    )
                self._log("Blobs restored from checkpoint.")
            else:
                # Blobs not in checkpoint - check for mismatches and warn
                cp_blob_hashes = meta.get("blob_hashes", {})
                if cp_blob_hashes:
                    current_blob_manifest = self._load_blob_manifest()
                    current_hashes = {
                        name: info.get("hash") if isinstance(info, dict) else info
                        for name, info in current_blob_manifest.get("blobs", {}).items()
                    }
                    mismatched = [
                        name
                        for name, cp_hash in cp_blob_hashes.items()
                        if current_hashes.get(name) != cp_hash
                    ]
                    missing = [
                        name
                        for name in cp_blob_hashes
                        if not (self.blobs_path / f"{name}{BLOB_EXT}").exists()
                    ]
                    if missing:
                        self._handle_error(FaultCode.CHECKPOINT_BLOBS_MISSING, count=len(missing), blobs=missing)
                    elif mismatched:
                        self._log(
                            f"Checkpoint restored (chunks only). "
                            f"{len(mismatched)} blob(s) on disk differ from "
                            f"checkpoint state: {mismatched}. "
                            f"Use create_checkpoint(include_blobs=True) for a full snapshot."
                        )

            shutil.rmtree(staging, ignore_errors=True)
            self._log(f"Restored from checkpoint: {zip_name}")
            return True

        except Exception as e:
            shutil.rmtree(staging, ignore_errors=True)
            with self._sched_cond:
                if self._staged_data:  # not restored: save the edits as usual
                    self._debounce_deadline = time.monotonic() + self.debounce_delay
                    self._force_deadline = time.monotonic() + self.force_save_delay
                    self._sched_cond.notify_all()
            self._handle_error(FaultCode.RESTORE_FAILED, error=e)
            return False

    def list_checkpoints(self) -> list[dict]:
        """
        Lists all checkpoints (manual + auto) with metadata and verification.
        Unverified checkpoints include a warning message.
        """
        results = []
        for folder in (self.checkpoint_manual, self.checkpoint_auto):
            for zp in folder.glob("cp_*.3ps"):
                try:
                    verified = self.verify_checkpoint(zp.name)
                    meta = {}
                    try:
                        with zipfile.ZipFile(zp, "r") as zf:
                            meta = json.loads(
                                zf.read("checkpoint_meta.json").decode("utf-8")
                            )
                    except Exception:
                        pass

                    results.append(
                        {
                            "filename": zp.name,
                            "type": self._checkpoint_type(zp, meta),
                            "label": meta.get("label", ""),
                            "date": meta.get("timestamp", ""),
                            "notes": meta.get("notes", ""),
                            "verified": verified,
                            "includes_blobs": meta.get("includes_blobs", False),
                            "blob_count": len(meta.get("blob_hashes", {})),
                            "warning": (
                                ""
                                if verified
                                else "Integrity of this checkpoint could not be verified."
                            ),
                            "size_kb": round(zp.stat().st_size / 1024, 1),
                        }
                    )
                except Exception:
                    continue

        return sorted(results, key=lambda x: x["date"], reverse=True)

    def delete_checkpoint(self, zip_name: str) -> bool:
        """Deletes a checkpoint ZIP and its .sha256 sidecar."""
        zip_path = self._resolve_checkpoint_path(zip_name)
        if zip_path is None:
            self._log(f"delete_checkpoint: '{zip_name}' not found.")
            return False
        try:
            zip_path.unlink()
            sha_path = zip_path.parent / f"{zip_name}.sha256"
            if sha_path.exists():
                sha_path.unlink()
            self._log(f"Checkpoint deleted: {zip_name}")
            return True
        except Exception as e:
            self._handle_error(FaultCode.CHECKPOINT_DELETE_FAILED, error=e)
            return False

    # --------------------------------------------------------------------------
    # CHUNK LISTING AND DELETION
    # --------------------------------------------------------------------------

    def list_chunks(self) -> list[str]:
        """Returns names of all stored chunks."""
        return [f.name[: -len(LCCA_EXT)] for f in self.chunks_path.glob(f"*{LCCA_EXT}")]

    def delete_chunk(self, chunk_name: str) -> dict:
        """
        Permanently deletes a chunk and all its backup copies from disk.
        Clears any staged (unsaved) version from memory, removes WAL entries
        to prevent crash-replay resurrection, and prunes the manifest entry.
        Returns {"status": ChunkStatus, "error": str}:
          deleted: removed (also a lost chunk that had only a manifest entry left)
          missing: there was nothing to delete
          failed:  a file could not be removed; error says why (also sent to on_fault)
        Raises RuntimeError when the engine is not active, ValueError for an
        unsafe chunk name, as read_chunk does.
        """
        if not self._engine_active:
            raise RuntimeError(f"delete_chunk('{chunk_name}'): no project is open.")
        if not self._safe_chunk_name(chunk_name):
            raise ValueError(f"delete_chunk: unsafe chunk name {chunk_name!r}")
        if not self._check_lock():
            return {"status": ChunkStatus.FAILED,
                    "error": str(FaultCode.PROJECT_TAKEN_OVER)}

        lcca = self.chunks_path     / f"{chunk_name}{LCCA_EXT}"
        bak  = self.chunks_bak_path / f"{chunk_name}{BAK_EXT}"
        ebak = self.chunks_bak_path / f"{chunk_name}{EBAK_EXT}"

        try:
            # Manifest entry first: if it can't be written, nothing is deleted;
            # once it is, a failed manifest write can't leave a deleted chunk
            # listed, which the next open would report as lost
            # (_read_admin, not _load_manifest: a damaged manifest is not
            # rewritten here)
            manifest = self._read_admin(self.manifest_path, default={"chunks": {}})
            entry = None
            if not manifest.pop("_corrupted", False) and isinstance(manifest.get("chunks"), dict):
                entry = manifest["chunks"].pop(chunk_name, None)
                if entry is not None and not self._save_manifest(manifest):
                    error = "could not update manifest.json"
                    self._handle_error(FaultCode.CHUNK_DELETE_MANIFEST_FAILED, chunk_name=chunk_name, error=error)
                    return {"status": ChunkStatus.FAILED, "error": error}
            listed = entry is not None

            # All under the write lock, so a concurrent _commit_to_disk cannot
            # write or rotate the chunk between steps. Backups go first and
            # .lcca and the staged copy last: when a file cannot be removed the
            # delete stops there and the chunk still reads "ok", instead of
            # coming back from a backup as "recovered". Do NOT clear the
            # autosave deadlines here - they are shared across all chunks.
            with self._write_lock:
                was_staged = chunk_name in self._staged_data
                had_file = any(path.exists() for path in (lcca, bak, ebak))
                for path in (bak, ebak, lcca):
                    if path.exists():
                        try:
                            path.unlink()
                        except Exception as e:
                            error = f"could not remove {path.name}: {e}"
                            break
                else:
                    error = ""
                if not error:
                    self._staged_data.pop(chunk_name, None)
                    # Remove WAL entry so crash-replay can't resurrect the chunk
                    # on next open. Under the lock: a save of another chunk
                    # appended mid-rewrite would be dropped from the WAL.
                    self._wal_remove(chunk_name)
            if error:
                if listed:  # still on disk: listed again, with its hashes
                    self._record_hashes({chunk_name: self._hashes_on_disk(chunk_name)})
                self._handle_error(FaultCode.CHUNK_DELETE_FILE_FAILED, chunk_name=chunk_name, error=error)
                return {"status": ChunkStatus.FAILED, "error": error}

            with self._write_lock:
                self._behind.discard(chunk_name)
                self._reported_reads.discard((chunk_name, ChunkStatus.RECOVERED))
                self._reported_reads.discard((chunk_name, ChunkStatus.LOST))

            if not (was_staged or had_file or listed):
                self._log(f"delete_chunk: '{chunk_name}' not found.")
                return {"status": ChunkStatus.MISSING, "error": ""}
            self._session_dirty = True
            self._log(f"Chunk deleted: '{chunk_name}'.")
            return {"status": ChunkStatus.DELETED, "error": ""}

        except Exception as e:
            self._handle_error(FaultCode.CHUNK_DELETE_FAILED, chunk_name=chunk_name, error=e)
            return {"status": ChunkStatus.FAILED, "error": str(e)}

    # --------------------------------------------------------------------------
    # BLOB STORAGE  (binary files: images, PDFs, ZIPs, etc.)
    # No WAL, no memory staging, no deep copy - streamed directly to disk.
    # No backup copies - blobs are uploaded once and re-uploaded if lost.
    # Checkpoint stores blob hashes only - not the blobs themselves.
    # --------------------------------------------------------------------------

    def _load_blob_manifest(self) -> dict:
        if not self.blob_manifest_path.exists():
            self._log(
                "WARNING: blob_manifest.json is missing. "
                "Blobs cannot be verified, so fetch_blob refuses them "
                "until they are uploaded again."
            )
            return {"blobs": {}}
        manifest = self._read_admin(self.blob_manifest_path, default={"blobs": {}})
        if manifest.pop("_corrupted", False):
            self._log(
                "WARNING: blob_manifest.json is corrupt. "
                "Blob integrity check will recompute hashes from disk."
            )
            return {"blobs": {}}
        return manifest

    def _update_blob_manifest_hashes(self):
        """Prunes entries of blobs no longer on disk and writes blob_manifest.json.
        No hashing: store_blob records each hash when it writes the file, so a
        blob damaged on disk (its entry removed at open) is never re-hashed as
        good."""
        manifest = self._load_blob_manifest()
        blobs = manifest.get("blobs", {})

        # Prune entries for blobs no longer on disk.
        existing = {
            f.name[: -len(BLOB_EXT)] for f in self.blobs_path.glob(f"*{BLOB_EXT}")
        }
        for stale in [k for k in list(blobs) if k not in existing]:
            del blobs[stale]
            self._log(f"Blob manifest: removed stale entry for missing blob '{stale}'.")

        manifest["blobs"] = blobs
        manifest["project_id"] = self.project_id
        manifest["engine_version"] = self.VERSION
        manifest["hashes_updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write_admin(self.blob_manifest_path, manifest)
        self._log("Blob manifest hashes updated.")

    def _verify_blobs(self) -> list[str]:
        """
        Verifies each .blob file against stored SHA256 in blob_manifest.json.
        Returns list of blob names that failed - empty list means all good.
        """
        manifest = self._load_blob_manifest()
        blobs = manifest.get("blobs", {})
        damaged = []

        for blob_name, info in blobs.items():
            if not isinstance(info, dict):
                continue
            stored_hash = info.get("hash")
            if not stored_hash:
                continue
            blob_file = self.blobs_path / f"{blob_name}{BLOB_EXT}"
            if not blob_file.exists():
                damaged.append(blob_name)
                continue
            try:
                if hashlib.sha256(blob_file.read_bytes()).hexdigest() != stored_hash:
                    damaged.append(blob_name)
            except Exception:
                damaged.append(blob_name)

        return damaged

    @requires_active(writes=True)
    def store_blob(
        self,
        data: bytes | str | Path,
        blob_name: str = None,
        overwrite: bool = False,
    ) -> str | None:
        """
        Stores a binary file (image, PDF, ZIP, etc.) as a managed blob.

        data can be:
          - bytes        - raw binary data (blob_name required)
          - str / Path   - path to a file on disk (streamed, never fully loaded)

        blob_name (optional):
          - If omitted and data is a path, the filename is used automatically.
            e.g. store_blob("docs/2024_report.pdf") → blob_name = "2024_report.pdf"
          - If omitted and data is bytes, raises an error (no filename to derive from).
          - Collision handling depends on overwrite flag (see below).

        overwrite=False (default):
          - If blob_name already exists, auto-increments to avoid collision.
            e.g. "report.pdf" → "report_1.pdf" → "report_2.pdf"
          - The final stored name is always returned so caller knows what was used.
          - A file blob_manifest.json does not list (fetch_blob refuses it) is
            replaced under the same name: that is the user's re-upload.
        overwrite=True:
          - Replaces existing blob with the same name.

        Writes directly to disk with atomic tmp → fsync → rename.
        No WAL, no memory staging, no deep copy.

        Returns the final blob_name it was stored under on success, None on failure.
        """
        # ── Derive blob_name from path if not provided ────────────────────────
        if not blob_name:
            if isinstance(data, (str, Path)):
                blob_name = Path(data).name
            else:
                self._handle_error(FaultCode.BLOB_NAME_REQUIRED)
                return None

        blob_name = blob_name.strip()
        if not self._safe_name(blob_name):
            self._handle_error(FaultCode.BLOB_NAME_INVALID, blob_name=blob_name)
            return None

        # ── Collision handling ────────────────────────────────────────────────
        self.blobs_path.mkdir(parents=True, exist_ok=True)  # deleted while open
        if not overwrite:
            # Auto-increment: "report.pdf" → "report_1.pdf" → "report_2.pdf".
            # A file blob_manifest.json does not list is not a collision:
            # fetch_blob refuses it (damaged, or its manifest was lost), so the
            # user's re-upload replaces it under the same name.
            listed = self._read_admin(self.blob_manifest_path, default={"blobs": {}})
            listed = listed.get("blobs") if isinstance(listed.get("blobs"), dict) else {}
            stem = Path(blob_name).stem
            suffix = Path(blob_name).suffix  # e.g. ".pdf"
            candidate = blob_name
            counter = 1
            while ((self.blobs_path / f"{candidate}{BLOB_EXT}").exists()
                   and candidate in listed):
                candidate = f"{stem}_{counter}{suffix}"
                counter += 1
            if candidate != blob_name:
                self._log(
                    f"Blob '{blob_name}' already exists - "
                    f"storing as '{candidate}' instead."
                )
            blob_name = candidate

        blob_file = self.blobs_path / f"{blob_name}{BLOB_EXT}"
        tmp = self.blobs_path / f"{blob_name}.tmp"

        try:
            # Stream from path or write from bytes - atomic tmp → fsync → rename
            if isinstance(data, (str, Path)):
                src = Path(data)
                if not src.exists():
                    self._handle_error(FaultCode.BLOB_SOURCE_NOT_FOUND, path=src)
                    return None
                shutil.copy2(src, tmp)
                with open(tmp, "rb") as f:
                    os.fsync(f.fileno())
            else:
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())

            tmp.replace(blob_file)
            self._session_dirty = True
            # its hash now, not only at detach: after a crash the integrity
            # check would compare the new file with the old hash and call it
            # damaged (and drop it from the manifest)
            try:
                manifest = self._read_admin(self.blob_manifest_path, default={"blobs": {}})
                manifest.pop("_corrupted", None)
                blobs = manifest.get("blobs")
                if not isinstance(blobs, dict):
                    blobs = manifest["blobs"] = {}
                blobs[blob_name] = {
                    "hash": hashlib.sha256(blob_file.read_bytes()).hexdigest(),
                    "size": blob_file.stat().st_size,
                    "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._write_admin(self.blob_manifest_path, manifest)
            except Exception as e:
                self._log(f"Blob manifest update failed for '{blob_name}': {e}")
            self._log(
                f"Blob stored: '{blob_name}' "
                f"({blob_file.stat().st_size / 1024:.1f} KB)."
            )
            return blob_name

        except Exception as e:
            try:
                tmp.unlink()
            except Exception:
                pass
            self._handle_error(FaultCode.BLOB_STORE_FAILED, blob_name=blob_name, error=e)
            return None

    @requires_active
    def fetch_blob(self, blob_name: str) -> bytes | None:
        """
        Returns raw bytes for a stored blob.
        Returns None and fires on_fault if the blob is missing, unreadable, or
        not what was stored: its SHA256 must match blob_manifest.json (an entry
        a damaged blob had is removed at open, so it stays refused).
        """
        if not self._safe_name(blob_name):
            self._handle_error(FaultCode.BLOB_NAME_INVALID, blob_name=blob_name)
            return None
        blob_file = self.blobs_path / f"{blob_name}{BLOB_EXT}"

        if not blob_file.exists():
            self._handle_error(FaultCode.BLOB_NOT_FOUND, blob_name=blob_name)
            return None
        try:
            raw = blob_file.read_bytes()
        except Exception as e:
            self._handle_error(FaultCode.BLOB_UNREADABLE, blob_name=blob_name, error=e)
            return None
        info = self._load_blob_manifest().get("blobs", {}).get(blob_name)
        stored_hash = info.get("hash") if isinstance(info, dict) else None
        if stored_hash != hashlib.sha256(raw).hexdigest():
            self._handle_error(FaultCode.BLOB_DAMAGED, blob_name=blob_name)
            return None
        return raw

    @requires_active(default_factory=lambda: False, writes=True)
    def delete_blob(self, blob_name: str) -> bool:
        """
        Deletes a blob from disk and removes its entry from blob_manifest.json.
        Returns True on success, False if blob did not exist or deletion failed.
        """
        if not self._safe_name(blob_name):
            self._log(f"delete_blob: rejected unsafe blob_name: {blob_name!r}")
            return False
        blob_file = self.blobs_path / f"{blob_name}{BLOB_EXT}"

        if not blob_file.exists():
            self._log(f"delete_blob: '{blob_name}' not found.")
            return False

        try:
            blob_file.unlink()

            # Remove from manifest
            manifest = self._load_blob_manifest()
            manifest.get("blobs", {}).pop(blob_name, None)
            self._write_admin(self.blob_manifest_path, manifest)

            self._session_dirty = True
            self._log(f"Blob deleted: '{blob_name}'.")
            return True

        except Exception as e:
            self._handle_error(FaultCode.BLOB_DELETE_FAILED, blob_name=blob_name, error=e)
            return False

    @requires_active(default_factory=list)
    def list_blobs(self) -> list[dict]:
        """
        Returns metadata for all stored blobs.
        Includes name, size_kb, and saved_at from manifest.
        """
        manifest = self._load_blob_manifest()
        stored = manifest.get("blobs", {})
        results = []

        for blob_file in sorted(self.blobs_path.glob(f"*{BLOB_EXT}")):
            blob_name = blob_file.name[: -len(BLOB_EXT)]
            info = stored.get(blob_name, {})
            try:
                size = blob_file.stat().st_size
            except Exception:
                size = 0
            results.append(
                {
                    "blob_name": blob_name,
                    "size_kb": round(size / 1024, 1),
                    "saved_at": info.get("saved_at", "unknown"),
                }
            )

        return results

    # --------------------------------------------------------------------------
    # PROJECT MANAGEMENT
    # --------------------------------------------------------------------------

    # rename, write_user_meta and delete_project: refused (False) when this
    # instance does not hold the project, as another window may have it open
    @requires_active(default_factory=lambda: False, writes=True)
    def rename(self, new_display_name: str) -> bool:
        if not new_display_name.strip():
            return False
        self.display_name = new_display_name.strip()
        try:
            existing = self._read_admin(self.version_path)
            existing["display_name"] = self.display_name
            self._write_admin(self.version_path, existing)
            self._log(f"Renamed to '{self.display_name}'.")
            return True
        except Exception as e:
            self._handle_error(FaultCode.RENAME_FAILED, error=e)
            return False

    @requires_active(default_factory=lambda: False, writes=True)
    def write_user_meta(self, key: str, value) -> bool:
        """
        Writes a single key-value pair to project_meta.json.
        project_meta.json is always plain JSON and is the right place for
        any app-level or user-level flags/notes (e.g. "fit_for_comparison",
        custom tags, author notes). Keys are arbitrary strings; values must
        be JSON-serialisable. Existing keys are preserved.
        """
        try:
            existing = self._read_admin(self.project_meta_path)
            existing[key] = value
            self._write_admin(self.project_meta_path, existing)
            self._log(f"user_meta['{key}'] set to {value!r}.")
            return True
        except Exception as e:
            self._handle_error(FaultCode.META_WRITE_FAILED, key=key, error=e)
            return False

    @requires_active(default_factory=lambda: False, writes=True)
    def delete_project(self, confirmed: bool = False) -> bool:
        if not confirmed:
            return False
        try:
            self.detach()
            if self.project_path.exists():
                shutil.rmtree(self.project_path)
            return True
        except Exception as e:
            self._handle_error(FaultCode.PROJECT_DELETE_FAILED, error=e)
            return False

    # --------------------------------------------------------------------------
    # FACTORY METHODS
    # --------------------------------------------------------------------------

    @classmethod
    def new(
        cls,
        project_id: str = None,
        display_name: str = None,
        base_dir: str = None,
        readable: bool = False,
        **kwargs,
    ):
        """Creates a new project with a unique folder."""
        if base_dir is None:
            base_dir = cls.get_default_base_dir()
        
        root = Path(base_dir)
        try:
            root.mkdir(parents=True, exist_ok=True)

            base_name = project_id or "new_project"
            target_id = base_name
            counter = 1
            while (root / target_id).exists():
                target_id = f"{base_name}_{counter}"
                counter += 1

            instance = cls(
                target_id,
                display_name=display_name,
                base_dir=str(root),
                readable=readable,
                **kwargs,
            )
        except PermissionError:
            cls._report_no_write(kwargs.get("on_fault"), root)
            return None, NO_WRITE_ACCESS
        except Exception as e:
            return None, f"FAILED_TO_CREATE: {e}"
        if not instance.is_active():
            # attach failed (its fault was reported); the folder is the one
            # this call made, under a name no other project had
            shutil.rmtree(root / target_id, ignore_errors=True)
            if instance.attach_error == NO_WRITE_ACCESS:
                return None, NO_WRITE_ACCESS
            return None, "FAILED_TO_CREATE: the project could not be opened"
        return instance, "SUCCESS"

    @classmethod
    def _report_no_write(cls, on_fault, folder):
        """The folder could not be written before an engine existed to report it."""
        if on_fault:
            try:
                on_fault(Fault.of(FaultCode.NO_WRITE_ACCESS, folder=folder))
            except Exception:
                pass

    @classmethod
    def open(cls, project_id, base_dir=None, readable=False, **kwargs):
        if base_dir is None:
            base_dir = cls.get_default_base_dir()
            
        root = Path(base_dir)
        if not (root / project_id).exists():
            return None, "PROJECT_NOT_FOUND"

        # a .lock whose process is gone is replaced by attach (_claim_lock),
        # safely against a second instance doing the same

        # Always read readable mode from version.json to honour the project's stored setting.
        vf = root / project_id / "version.json"
        readable = cls._read_admin(vf).get("readable", False)

        try:
            instance = cls(
                project_id,
                base_dir=str(root),
                readable=readable,
                **kwargs,
            )
            if not instance.is_active():
                return None, instance.attach_error or "PROJECT_ALREADY_OPEN"
            return instance, "SUCCESS"
        except PermissionError:
            cls._report_no_write(kwargs.get("on_fault"), root / project_id)
            return None, NO_WRITE_ACCESS
        except Exception as e:
            return None, f"OPEN_ERROR: {e}"

    @classmethod
    def reset_access(cls, project_id, base_dir=None, **kwargs):
        """Opens the project in this window even though another window, app
        or computer holds its lock (open refused it with PROJECT_ALREADY_OPEN
        or OPEN_ON_OTHER_PC): the lock is taken over. The old holder finds out
        at its next save, stops saving and is told (PROJECT_TAKEN_OVER).
        Returns (engine, status) as open does; a lock another program keeps
        busy (LOCK_BUSY) is still refused."""
        return cls.open(project_id, base_dir=base_dir, take_over=True, **kwargs)

    # --------------------------------------------------------------------------
    # STATIC HELPERS
    # --------------------------------------------------------------------------

    @staticmethod
    def list_all_projects(base_dir: str = None) -> list[dict]:
        """
        Lightweight scan - reads only version.json and filesystem metadata.
        Safe to call frequently from the home screen.
        """
        if base_dir is None:
            base_dir = SafeChunkEngine.get_default_base_dir()
            
        root = Path(base_dir)
        if not root.exists():
            return []

        results = []
        for item in root.iterdir():
            if not item.is_dir():
                continue
            if not (item / "chunks").exists():
                continue

            info = {
                "project_id": item.name,
                "display_name": item.name,
                "created_at": None,
                "last_modified": None,
                "status": "ok",
                "user_meta": {},
                "project_path": str(item),
            }

            # Lock status
            lock = item / ".lock"
            if lock.exists() and SafeChunkEngine._is_lock_live(lock):
                info["status"] = "locked"

            # version.json
            vf = item / "version.json"
            if vf.exists():
                data = SafeChunkEngine._read_admin(vf)
                if data.pop("_corrupted", False):
                    info["status"] = "corrupted"
                else:
                    name = data.get("display_name")
                    name = name.strip() if isinstance(name, str) else ""
                    if name and name != item.name:
                        info["display_name"] = name
                    if not data.get("clean_close", True) and info["status"] == "ok":
                        info["status"] = "crashed"

            # project_meta.json - app/user metadata (always plain JSON)
            pm = item / "project_meta.json"
            if pm.exists():
                info["user_meta"] = SafeChunkEngine._read_admin(pm)

            # Timestamps
            try:
                st = item.stat()
                info["created_at"] = time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(st.st_ctime)
                )
                info["last_modified"] = time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(st.st_mtime)
                )
            except Exception:
                pass

            results.append(info)

        return results

    @staticmethod
    def get_project_info(
        project_id: str,
        base_dir: str = None,
    ) -> dict | None:
        """Deep scan of a single project for the detail/info panel."""
        if base_dir is None:
            base_dir = SafeChunkEngine.get_default_base_dir()
            
        root = Path(base_dir)
        item = root / project_id
        if not item.exists():
            return None

        info = {
            "project_id": project_id,
            "display_name": project_id,
            "status": "ok",
            "created_at": None,
            "last_modified": None,
            "app_version": None,
            "engine_version": None,
            "chunk_count": 0,
            "checkpoint_count": 0,
            "last_checkpoint_date": None,
            "clean_close": True,
            "readable": False,
            "user_meta": {},
            "size_kb": 0,
            "project_path": str(item),
        }

        vf = item / "version.json"
        data = SafeChunkEngine._read_admin(vf)
        if data.pop("_corrupted", False):
            info["status"] = "corrupted"
        elif data:
            info["display_name"] = data.get("display_name", project_id)
            info["app_version"] = data.get("app_version")
            info["engine_version"] = data.get("engine_version")
            info["clean_close"] = data.get("clean_close", True)
            info["readable"] = data.get("readable", False)
            if not info["clean_close"]:
                info["status"] = "crashed"

        pm = item / "project_meta.json"
        if pm.exists():
            info["user_meta"] = SafeChunkEngine._read_admin(pm)

        lock = item / ".lock"
        if lock.exists() and SafeChunkEngine._is_lock_live(lock):
            info["status"] = "locked"

        chunks_path = item / "chunks"
        if chunks_path.exists():
            info["chunk_count"] = len(list(chunks_path.glob("*.lcca")))

        cp_path = item / "checkpoints"
        if cp_path.exists():
            zips = sorted(
                list((cp_path / "manual").glob("cp_*.3ps"))
                + list((cp_path / "auto").glob("cp_*.3ps")),
                key=os.path.getmtime,
                reverse=True,
            )
            info["checkpoint_count"] = len(zips)
            if zips:
                info["last_checkpoint_date"] = time.strftime(
                    "%Y-%m-%d %H:%M",
                    time.localtime(os.path.getmtime(zips[0])),
                )

        try:
            info["size_kb"] = round(
                sum(f.stat().st_size for f in item.rglob("*") if f.is_file()) / 1024,
                1,
            )
        except Exception:
            pass

        try:
            st = item.stat()
            info["created_at"] = time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(st.st_ctime)
            )
            info["last_modified"] = time.strftime(
                "%Y-%m-%d %H:%M", time.localtime(st.st_mtime)
            )
        except Exception:
            pass

        return info

    # --------------------------------------------------------------------------
    # DIAGNOSTICS
    # --------------------------------------------------------------------------

    def get_health_report(self) -> dict:
        return {
            "active": self._engine_active,
            "project_id": self.project_id,
            "display_name": self.display_name,
            "version": self.VERSION,
            "app_version": self.app_version,
            "readable_mode": self.readable,
            "optimize": self.optimize,
            "chunk_count": len(list(self.chunks_path.glob(f"*{LCCA_EXT}"))),
            "checkpoint_count": (
                len(list(self.checkpoint_manual.glob("cp_*.3ps")))
                + len(list(self.checkpoint_auto.glob("cp_*.3ps")))
            ),
            "pending_syncs": len(self._staged_data),
            "wal_exists": self.wal_path.exists(),
            "session_dirty": self._session_dirty,
        }

    # --------------------------------------------------------------------------
    # INTERNAL HELPERS
    # --------------------------------------------------------------------------

    @staticmethod
    def _safe_name(name: str) -> bool:
        """
        Returns True if name is safe to use as a filename component on
        Windows, macOS and Linux as it is, so data accepted under it is saved
        and read back under the same name. Rejects: empty, longer than
        MAX_NAME_LEN, path separators and the other characters Windows
        forbids, control characters, '..', a leading or trailing space and a
        trailing dot (Windows drops both), and Windows device names (CON, NUL).
        """
        if not isinstance(name, str) or not name or len(name) > MAX_NAME_LEN:
            return False
        if any(c in _BAD_NAME_CHARS or ord(c) < 32 for c in name):
            return False
        if ".." in name or name != name.strip() or name.endswith("."):
            return False
        if name.split(".")[0].upper() in _RESERVED_NAMES:
            return False
        return True

    @classmethod
    def _safe_chunk_name(cls, name: str) -> bool:
        """A safe name in lowercase only: Windows and macOS disks ignore case,
        so 'data' and 'Data' would share one file and one page would read the
        other's data."""
        return cls._safe_name(name) and name == name.lower()

    def _log(self, message: str):
        msg = f"[{time.strftime('%H:%M:%S')}] {message}"
        self.log_history.append(msg)
        if len(self.log_history) > 100:
            self.log_history.pop(0)
        # printed: started by launcher.py, that is the session log, so a report
        # shows the engine's warnings next to the errors. Not the routine lines
        # every autosave writes.
        if not message.startswith(_ROUTINE_LOG) and sys.stdout is not None:
            # one write, so another thread's line cannot land inside it
            sys.stdout.write(f"SafeChunkEngine {msg}\n")
        if self.on_status:
            try:
                self.on_status(message)
            except Exception as e:
                # not through _log: that would call on_status again
                self.log_history.append(f"[{time.strftime('%H:%M:%S')}] on_status raised {e!r}")

    def _notify(self, callback, *args):
        """Calls a UI callback (on_dirty, on_sync, on_status). One that raises
        is logged, never raised into the engine: in the autosave thread it
        would end autosave for the rest of the session."""
        if callback is None:
            return
        try:
            callback(*args)
        except Exception as e:
            self._log(f"{getattr(callback, '__name__', 'callback')} raised {e!r}")

    def _handle_error(self, code: FaultCode, **fields):
        fault = Fault.of(code, **fields)
        self._log(f"FAULT {fault}")
        if self.on_fault:
            try:
                self.on_fault(fault)
            except Exception as e:
                # never let the listener break the engine (a raise inside
                # attach would leave the project locked until restart)
                self._log(f"on_fault raised {e!r} for: {fault}")
            