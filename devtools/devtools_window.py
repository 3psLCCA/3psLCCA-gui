"""
devtools/devtools_window.py

3psLCCA Developer Tools - focused inspection and repair tool.

Purpose:
  Something broke. Open the project, find the bad chunk,
  fix it, export a new .3ps, reshare.

Workflow:
  1. Open  - project folder or .3ps archive
  2. Inspect - view chunks / metadata / blobs; run integrity check
  3. Fix   - edit chunk JSON directly in the tool, validate, save
  4. Share - create a binary .3ps (with or without blobs)
"""

import hashlib
import json
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from lcca_codec import decode_bytes, encode_dict
from wpi_tool import WpiDatabaseDialog

LCCA_EXT = ".lcca"
META_FILES = ("version.json", "manifest.json", "checkpoint_meta.json", "blob_manifest.json")

# Status icons shown in the chunk list
ICON_CLEAN    = "✓"
ICON_MISMATCH = "⚠"
ICON_CORRUPT  = "✕"
ICON_MODIFIED = "●"
ICON_CHANGED  = "Δ"   # changed on disk since the previous refresh
CHANGED_BG    = "#2a3550"

# Key diff: background per tag
DIFF_BG = {"add": "#1f3a2a", "mod": "#3d3a1c", "del": "#3a1f2a"}
_MISSING = object()      # key absent on one side
_UNREADABLE = object()   # previous version could not be decoded


def _lines(prefix: str, value, ind: int, comma: bool) -> list[str]:
    """`value` as pretty JSON lines, indented and prefixed."""
    pad = " " * ind
    lines = json.dumps(value, indent=4, ensure_ascii=False).splitlines()
    lines = [pad + (prefix if i == 0 else "") + line for i, line in enumerate(lines)]
    if comma:
        lines[-1] += ","
    return lines


def _side(out: list, left: list[str], right: list[str], tag):
    """Append rows pairing old lines with new ones; the shorter side gets blanks."""
    for i in range(max(len(left), len(right))):
        out.append((left[i] if i < len(left) else "",
                    right[i] if i < len(right) else "", tag))


def _pair_items(old: list, new: list) -> list[tuple]:
    """Pair list items by "id" when every item has one, else by position."""
    if all(isinstance(x, dict) and "id" in x for x in old + new):
        by_id = {x["id"]: x for x in old}
        new_ids = {x["id"] for x in new}
        return ([(by_id.get(x["id"], _MISSING), x) for x in new]
                + [(x, _MISSING) for x in old if x["id"] not in new_ids])
    n = max(len(old), len(new))
    return [(old[i] if i < len(old) else _MISSING,
             new[i] if i < len(new) else _MISSING) for i in range(n)]


def json_key_diff(old, new, prefix: str = "", ind: int = 0, comma: bool = False,
                  out: list | None = None) -> list:
    """`old` and `new` JSON side by side, compared key by key, as
    (old line, new line, tag) rows. tag: "add" | "mod" | "del" | None.
    Deleted keys are shown where they were (after the kept keys of their
    object); a modified value shows in full on both sides."""
    out = [] if out is None else out
    pad = " " * ind
    end = "," if comma else ""
    if old == new:
        lines = _lines(prefix, new, ind, comma)
        _side(out, lines, lines, None)
    elif isinstance(old, dict) and isinstance(new, dict):
        entries = ([(k, old.get(k, _MISSING), v) for k, v in new.items()]
                   + [(k, v, _MISSING) for k, v in old.items() if k not in new])
        out.append((pad + prefix + "{", pad + prefix + "{", None))
        for i, (k, o, n) in enumerate(entries):
            kp = json.dumps(k, ensure_ascii=False) + ": "
            _diff_entry(out, kp, o, n, ind + 4, i < len(entries) - 1)
        out.append((pad + "}" + end, pad + "}" + end, None))
    elif isinstance(old, list) and isinstance(new, list):
        pairs = _pair_items(old, new)
        out.append((pad + prefix + "[", pad + prefix + "[", None))
        for i, (o, n) in enumerate(pairs):
            _diff_entry(out, "", o, n, ind + 4, i < len(pairs) - 1)
        out.append((pad + "]" + end, pad + "]" + end, None))
    else:
        _side(out, _lines(prefix, old, ind, comma), _lines(prefix, new, ind, comma), "mod")
    return out


def _diff_entry(out, prefix, o, n, ind, comma):
    if o is _MISSING:
        _side(out, [], _lines(prefix, n, ind, comma), "add")
    elif n is _MISSING:
        _side(out, _lines(prefix, o, ind, comma), [], "del")
    else:
        json_key_diff(o, n, prefix, ind, comma, out)

class DevToolsWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("3psLCCA Developer Tools")
        self.setMinimumSize(960, 600)

        # ── Source state ──────────────────────────────────────────────────────
        self._source_label: str = ""
        self._source_dir: Path | None = None
        self._temp_dir: str | None = None

        # chunk name → original raw bytes (as loaded)
        self._chunk_raw: dict[str, bytes] = {}
        # chunk name → modified dict (only present if user saved edits)
        self._chunk_modified: dict[str, dict] = {}
        # chunk name → integrity status: "clean" | "mismatch" | "corrupt" | "unknown"
        self._chunk_status: dict[str, str] = {}

        # metadata file name → raw text
        self._meta_raw: dict[str, str] = {}
        # blob name → Path
        self._blob_paths: dict[str, Path] = {}

        # currently viewed item
        self._active_kind: str = ""   # "chunk" | "meta" | "blob"
        self._active_name: str = ""
        self._editing: bool = False

        # file → (mtime_ns, size) at the last load; auto refresh skips if equal
        self._sig: dict[str, tuple[int, int]] = {}
        # (kind, name) changed by the last refresh; per item, its data before its last change
        self._changed: set[tuple[str, str]] = set()
        self._prev_data: dict[tuple[str, str], object] = {}
        self._showing_diff: bool = False

        self._build_ui()
        self._set_status("Open a project folder or .3ps archive to begin.")

    # ── UI build ───────────────────────────────────────────────────────────────

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_toolbar())

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        splitter.addWidget(self._build_left_panel())
        splitter.addWidget(self._build_right_panel())
        splitter.setSizes([260, 700])
        root.addWidget(splitter, stretch=1)

        root.addWidget(self._build_bottom_bar())

    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(48)
        bar.setStyleSheet("background:#1e1e2e; border-bottom:1px solid #333;")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(8)

        title = QLabel("3psLCCA Developer Tools")
        f = QFont(); f.setPointSize(11); f.setBold(True)
        title.setFont(f)
        title.setStyleSheet("color:#cdd6f4;")
        layout.addWidget(title)
        layout.addStretch()

        layout.addWidget(self._tbtn("📁  Open Folder", self._open_folder))
        layout.addWidget(self._tbtn("📦  Open Archive (.3ps)", self._open_archive))
        layout.addWidget(self._tbtn("🔄  Refresh", self._refresh))

        self.chk_auto = QCheckBox("Auto every")
        self.chk_auto.setStyleSheet("color:#cdd6f4;")
        self.chk_auto.toggled.connect(self._toggle_auto_refresh)
        layout.addWidget(self.chk_auto)

        self.spin_auto = QSpinBox()
        self.spin_auto.setRange(1, 5)
        self.spin_auto.setValue(5)
        self.spin_auto.setSuffix(" s")
        self.spin_auto.valueChanged.connect(self._on_auto_interval)
        layout.addWidget(self.spin_auto)

        self._auto_timer = QTimer(self)
        self._auto_timer.timeout.connect(self._auto_refresh)

        sep = QLabel("|")
        sep.setStyleSheet("color:#444; padding:0 4px;")
        layout.addWidget(sep)

        return bar

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(220)
        panel.setMaximumWidth(300)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.chunk_list = self._side_list()
        self.meta_list  = self._side_list()
        self.blob_list  = self._side_list()

        layout.addWidget(self._section_header("CHUNKS"))
        layout.addWidget(self.chunk_list)
        layout.addWidget(self._section_header("METADATA"))
        layout.addWidget(self.meta_list)
        layout.addWidget(self._section_header("BLOBS"))
        layout.addWidget(self.blob_list)

        for lst in (self.chunk_list, self.meta_list, self.blob_list):
            lst.currentItemChanged.connect(self._on_item_selected)

        # Integrity check button
        self.btn_integrity = QPushButton("  Run Integrity Check")
        self.btn_integrity.setFixedHeight(32)
        self.btn_integrity.setEnabled(False)
        self.btn_integrity.setStyleSheet(
            "QPushButton { background:#313244; color:#cdd6f4; border:none;"
            " border-top:1px solid #333; text-align:left; padding-left:12px; font-size:12px; }"
            "QPushButton:hover:enabled { background:#45475a; }"
            "QPushButton:disabled { color:#555; }"
        )
        self.btn_integrity.clicked.connect(self._run_integrity_check)
        layout.addWidget(self.btn_integrity)
        layout.addStretch()
        return panel

    def _build_right_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header bar
        hdr = QWidget()
        hdr.setFixedHeight(36)
        hdr.setStyleSheet("background:#252535; border-bottom:1px solid #333;")
        hdr_layout = QHBoxLayout(hdr)
        hdr_layout.setContentsMargins(10, 0, 8, 0)
        hdr_layout.setSpacing(6)

        self.viewer_title = QLabel("No file selected")
        self.viewer_title.setStyleSheet("color:#888; font-size:12px;")
        hdr_layout.addWidget(self.viewer_title, stretch=1)

        # self.btn_edit   = self._small_btn("Edit",   self._start_edit)
        self.btn_edit   = self._small_btn("✏️",   self._start_edit)
        self.btn_revert = self._small_btn("Revert", self._revert_chunk)
        self.btn_save   = self._small_btn("Save",   self._save_chunk)
        self.btn_diff   = self._small_btn("Diff",   self._toggle_diff)
        self.btn_diff.setToolTip("What changed in this item at its last change on disk")
        for b in (self.btn_diff, self.btn_edit, self.btn_revert, self.btn_save):
            b.setEnabled(False)
            hdr_layout.addWidget(b)

        layout.addWidget(hdr)

        # JSON viewer / editor; in Diff the previous version shows on its left
        vf = QFont("Consolas", 10)
        vf.setStyleHint(QFont.Monospace)
        self.viewer_old = QPlainTextEdit()
        self.viewer = QPlainTextEdit()
        for v in (self.viewer_old, self.viewer):
            v.setReadOnly(True)
            v.setFont(vf)
            v.setStyleSheet(
                "QPlainTextEdit { background:#1a1a2e; color:#cdd6f4; border:none; }"
            )
        self.viewer_old.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.viewer_old.hide()
        # the two panes scroll together, row for row
        for a, b in ((self.viewer_old, self.viewer), (self.viewer, self.viewer_old)):
            a.verticalScrollBar().valueChanged.connect(b.verticalScrollBar().setValue)
            a.horizontalScrollBar().valueChanged.connect(b.horizontalScrollBar().setValue)
        panes = QSplitter(Qt.Horizontal)
        panes.addWidget(self.viewer_old)
        panes.addWidget(self.viewer)
        layout.addWidget(panes)
        return panel

    def _build_bottom_bar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(48)
        bar.setStyleSheet("background:#1e1e2e; border-top:1px solid #333;")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(10)

        self.btn_share = QPushButton("📤  Create .3ps...")
        self.btn_share.setFixedHeight(34)
        self.btn_share.setEnabled(False)
        self.btn_share.setStyleSheet(
            "QPushButton { background:#89b4fa; color:#1e1e2e; border:none;"
            " border-radius:4px; padding:0 16px; font-weight:bold; }"
            "QPushButton:hover:enabled { background:#b4d0f7; }"
            "QPushButton:disabled { background:#313244; color:#555; }"
        )
        self.btn_share.clicked.connect(self._create_archive)
        layout.addWidget(self.btn_share)

        self.chk_blobs = QCheckBox("Include blobs")
        self.chk_blobs.setChecked(True)
        self.chk_blobs.setStyleSheet("color:#888; font-size:12px;")
        layout.addWidget(self.chk_blobs)

        self.chk_integrity = QCheckBox("Recreate integrity hashes")
        self.chk_integrity.setChecked(True)
        self.chk_integrity.setToolTip(
            "Rebuild manifest.json with fresh SHA256 hashes for all chunks.\n"
            "Always recommended when chunks have been modified."
        )
        self.chk_integrity.setStyleSheet("color:#888; font-size:12px;")
        layout.addWidget(self.chk_integrity)

        self.chk_readable = QCheckBox("Readable chunks")
        self.chk_readable.setChecked(False)
        self.chk_readable.setToolTip(
            "Store chunk files as plain JSON instead of binary (MAGIC + zlib).\n"
            "Useful for manual inspection. Note: main app requires binary format."
        )
        self.chk_readable.setStyleSheet("color:#888; font-size:12px;")
        layout.addWidget(self.chk_readable)

        layout.addStretch()

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color:#585b70; font-size:11px;")
        layout.addWidget(self.status_label)
        return bar

    # ── Widget helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _tbtn(label: str, slot) -> QPushButton:
        btn = QPushButton(label)
        btn.setFixedHeight(32)
        btn.setStyleSheet(
            "QPushButton { background:#313244; color:#cdd6f4; border:1px solid #444;"
            " border-radius:4px; padding:0 10px; }"
            "QPushButton:hover { background:#45475a; }"
        )
        btn.clicked.connect(slot)
        return btn

    @staticmethod
    def _small_btn(label: str, slot) -> QPushButton:
        btn = QPushButton(label)
        btn.setFixedHeight(26)
        btn.setFixedWidth(64)
        btn.setStyleSheet(
            "QPushButton { background:#313244; color:#cdd6f4; border:1px solid #444;"
            " border-radius:3px; font-size:11px; }"
            "QPushButton:hover:enabled { background:#45475a; }"
            "QPushButton:disabled { color:#555; border-color:#333; background:#252535; }"
        )
        btn.clicked.connect(slot)
        return btn

    @staticmethod
    def _section_header(title: str) -> QLabel:
        lbl = QLabel(f"  {title}")
        lbl.setFixedHeight(22)
        lbl.setStyleSheet(
            "background:#252535; color:#585b70; font-size:10px;"
            " font-weight:bold; border-bottom:1px solid #2a2a3e;"
        )
        return lbl

    @staticmethod
    def _side_list() -> QListWidget:
        lst = QListWidget()
        lst.setStyleSheet(
            "QListWidget { background:#1e1e2e; color:#cdd6f4; border:none; font-size:12px; }"
            "QListWidget::item { padding:2px 0; }"
            "QListWidget::item:selected { background:#313244; }"
            "QListWidget::item:hover { background:#252535; }"
        )
        lst.setMaximumHeight(140)
        return lst

    # ── Open ───────────────────────────────────────────────────────────────────

    def _open_wpi_tool(self):
        dlg = WpiDatabaseDialog(self)
        dlg.exec()

    def _open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Open Project Folder")
        if not folder:
            return
        self._cleanup_temp()
        self._load_from_dir(Path(folder), label=Path(folder).name)

    def _open_archive(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Archive", "", "3ps Archive (*.3ps *.3psLCCA);;All Files (*)"
        )
        if not path:
            return

        if not zipfile.is_zipfile(path):
            self._warn("Invalid File", "Not a valid .3ps archive.")
            return

        self._cleanup_temp()
        tmp = tempfile.mkdtemp(prefix="3pslcca_dev_")
        self._temp_dir = tmp

        try:
            with zipfile.ZipFile(path, "r") as zf:
                tmp_resolved = Path(tmp).resolve()
                for member in zf.infolist():
                    target = (Path(tmp) / member.filename).resolve()
                    if not str(target).startswith(str(tmp_resolved)):
                        raise ValueError(f"Unsafe path in archive: '{member.filename}'")
                    zf.extract(member, tmp)
        except Exception as e:
            shutil.rmtree(tmp, ignore_errors=True)
            self._temp_dir = None
            self._warn("Open Failed", f"Could not extract archive:\n{e}")
            return

        self._load_from_dir(Path(tmp), label=Path(path).name)

    def _refresh(self):
        if not self._source_dir or not self._source_dir.exists():
            self._set_status("Nothing to refresh — open a project first.")
            return
        kind, name = self._active_kind, self._active_name
        scroll = self.viewer.verticalScrollBar().value()
        old_chunks = dict(self._chunk_raw)
        old_meta = dict(self._meta_raw)
        old_blobs = {n: self._file_sig(p) for n, p in self._blob_paths.items()}
        old_status = dict(self._chunk_status)
        old_prev = dict(self._prev_data)
        was_diff = self._showing_diff

        self._load_from_dir(self._source_dir, label=self._source_label)

        changed: set[tuple[str, str]] = set()
        prev: dict[tuple[str, str], object] = {}
        for n, raw in self._chunk_raw.items():
            if old_chunks.get(n) == raw:
                self._chunk_status[n] = old_status.get(n, "unknown")
            else:
                changed.add(("chunk", n))
                prev[("chunk", n)] = self._chunk_data(old_chunks[n]) if n in old_chunks else {}
        for n, text in self._meta_raw.items():
            if old_meta.get(n) != text:
                changed.add(("meta", n))
                prev[("meta", n)] = self._meta_data(old_meta[n]) if n in old_meta else {}
        for n, p in self._blob_paths.items():
            if old_blobs.get(n) != self._file_sig(p):
                changed.add(("blob", n))
        removed = (len(old_chunks.keys() - self._chunk_raw.keys())
                   + len(old_meta.keys() - self._meta_raw.keys())
                   + len(old_blobs.keys() - self._blob_paths.keys()))

        # Each item keeps its data from before its own last change
        live = ({("chunk", n) for n in self._chunk_raw}
                | {("meta", n) for n in self._meta_raw})
        self._prev_data = {k: v for k, v in {**old_prev, **prev}.items() if k in live}
        self._changed = changed
        self._refresh_lists()
        self._reselect(kind, name, scroll)
        if was_diff and (kind, name) in self._prev_data:
            self._toggle_diff()   # stays in Diff; jumps to the new change
            if (kind, name) not in changed:
                self.viewer.verticalScrollBar().setValue(scroll)
        if changed or removed:
            names = ", ".join(sorted(n for _, n in changed))
            self._set_status(
                f"{self._source_label}  -  {ICON_CHANGED} {len(changed)} changed"
                + (f": {names}" if names else "")
                + (f",  {removed} removed" if removed else "")
                + time.strftime("  (%H:%M:%S)")
            )

    @staticmethod
    def _file_sig(p: Path) -> tuple[int, int]:
        st = p.stat()
        return st.st_mtime_ns, st.st_size

    def _scan_sig(self, directory: Path) -> dict[str, tuple[int, int]]:
        files = list((directory / "chunks").glob(f"*{LCCA_EXT}"))
        files += [directory / n for n in META_FILES if (directory / n).exists()]
        blobs_dir = directory / "blobs"
        if blobs_dir.exists():
            files += [f for f in blobs_dir.iterdir() if f.is_file()]
        sig = {}
        for f in files:
            try:
                sig[str(f)] = self._file_sig(f)
            except OSError:   # deleted mid-scan; the next tick sees it
                pass
        return sig

    @staticmethod
    def _chunk_data(raw: bytes):
        try:
            return decode_bytes(raw)
        except Exception:
            return _UNREADABLE

    @staticmethod
    def _meta_data(raw: str):
        try:
            return json.loads(raw)
        except Exception:
            return _UNREADABLE

    def _reselect(self, kind: str, name: str, scroll: int):
        for lst in (self.chunk_list, self.meta_list, self.blob_list):
            for i in range(lst.count()):
                item = lst.item(i)
                if item.data(Qt.UserRole) == (kind, name):
                    lst.setCurrentItem(item)
                    self.viewer.verticalScrollBar().setValue(scroll)
                    return

    def _toggle_auto_refresh(self, on: bool):
        if on:
            self._auto_timer.start(self.spin_auto.value() * 1000)
        else:
            self._auto_timer.stop()

    def _on_auto_interval(self, secs: int):
        if self._auto_timer.isActive():
            self._auto_timer.start(secs * 1000)

    def _auto_refresh(self):
        # Never wipe unsaved edits
        if self._editing or self._chunk_modified:
            return
        if not self._source_dir or self._scan_sig(self._source_dir) == self._sig:
            return
        self._refresh()

    def _load_from_dir(self, directory: Path, label: str):
        self._source_dir = directory
        # Reset state
        self._chunk_raw.clear()
        self._chunk_modified.clear()
        self._chunk_status.clear()
        self._meta_raw.clear()
        self._blob_paths.clear()
        self._source_label = label
        self._editing = False
        self._changed.clear()
        self._prev_data.clear()
        self._sig = self._scan_sig(directory)

        # Load chunks
        chunks_dir = directory / "chunks"
        if chunks_dir.exists():
            for f in sorted(chunks_dir.glob(f"*{LCCA_EXT}")):
                self._chunk_raw[f.stem] = f.read_bytes()
                self._chunk_status[f.stem] = "unknown"

        # Load metadata
        for name in META_FILES:
            p = directory / name
            if p.exists():
                try:
                    self._meta_raw[name] = p.read_text(encoding="utf-8")
                except Exception:
                    pass

        # Load blobs
        blobs_dir = directory / "blobs"
        if blobs_dir.exists():
            for f in sorted(blobs_dir.iterdir()):
                if f.is_file() and not f.name.endswith(".sha256"):
                    self._blob_paths[f.name] = f

        self._refresh_lists()
        self._clear_viewer()
        self.btn_integrity.setEnabled(bool(self._chunk_raw))
        self.btn_share.setEnabled(bool(self._chunk_raw or self._meta_raw))

        self._set_status(
            f"{label}  -  {len(self._chunk_raw)} chunk(s), "
            f"{len(self._meta_raw)} metadata file(s), {len(self._blob_paths)} blob(s)"
        )

    # ── Left panel list ────────────────────────────────────────────────────────

    def _refresh_lists(self):
        for lst in (self.chunk_list, self.meta_list, self.blob_list):
            lst.blockSignals(True)
            lst.clear()
            lst.blockSignals(False)

        for name in self._chunk_raw:
            self.chunk_list.addItem(self._chunk_item(name))

        for name in self._meta_raw:
            item = QListWidgetItem(f"  {name}")
            item.setData(Qt.UserRole, ("meta", name))
            item.setForeground(QColor("#a6e3a1"))
            self._mark_changed(item)
            self.meta_list.addItem(item)

        for name in self._blob_paths:
            item = QListWidgetItem(f"  {name}")
            item.setData(Qt.UserRole, ("blob", name))
            item.setForeground(QColor("#fab387"))
            self._mark_changed(item)
            self.blob_list.addItem(item)

    def _mark_changed(self, item: QListWidgetItem):
        if item.data(Qt.UserRole) in self._changed:
            item.setText(f"{item.text()}  {ICON_CHANGED}")
            item.setBackground(QColor(CHANGED_BG))

    def _chunk_item(self, name: str) -> QListWidgetItem:
        status = self._chunk_status.get(name, "unknown")
        modified = name in self._chunk_modified

        if modified:
            icon = ICON_MODIFIED
            color = "#f9e2af"   # yellow
        elif status == "clean":
            icon = ICON_CLEAN
            color = "#a6e3a1"   # green
        elif status == "mismatch":
            icon = ICON_MISMATCH
            color = "#fab387"   # orange
        elif status == "corrupt":
            icon = ICON_CORRUPT
            color = "#f38ba8"   # red
        else:
            icon = "·"
            color = "#cdd6f4"   # default

        item = QListWidgetItem(f"  {icon} {name}")
        item.setData(Qt.UserRole, ("chunk", name))
        item.setForeground(QColor(color))
        self._mark_changed(item)
        return item

    def _update_chunk_item(self, name: str):
        for i in range(self.chunk_list.count()):
            item = self.chunk_list.item(i)
            if item and item.data(Qt.UserRole) == ("chunk", name):
                new_item = self._chunk_item(name)
                item.setText(new_item.text())
                item.setForeground(new_item.foreground())
                break

    # ── Viewer ─────────────────────────────────────────────────────────────────

    def _on_item_selected(self, current, _previous):
        if not current:
            return

        # Deselect other lists
        sender = self.sender()
        for lst in (self.chunk_list, self.meta_list, self.blob_list):
            if lst is not sender:
                lst.blockSignals(True)
                lst.clearSelection()
                lst.blockSignals(False)

        # If currently editing, ask before switching
        if self._editing:
            resp = QMessageBox.question(
                self, "Unsaved Changes",
                "You have unsaved edits. Discard and switch?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if resp == QMessageBox.No:
                return
            self._stop_edit()

        kind, name = current.data(Qt.UserRole)
        self._active_kind = kind
        self._active_name = name
        self._show_active()

    def _show_active(self):
        kind, name = self._active_kind, self._active_name
        self._showing_diff = False
        self.viewer_old.hide()
        self.viewer.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.viewer.setExtraSelections([])
        self.btn_diff.setText("Diff")
        self.btn_diff.setEnabled((kind, name) in self._prev_data)

        if kind == "chunk":
            self._show_chunk(name)
        elif kind == "meta":
            self._show_meta(name)
        elif kind == "blob":
            self._show_blob(name)

    def _show_chunk(self, name: str):
        # Use modified dict if available, else decode raw
        if name in self._chunk_modified:
            text = json.dumps(self._chunk_modified[name], indent=4, ensure_ascii=False)
            fmt = "binary (modified)"
        else:
            raw = self._chunk_raw[name]
            try:
                data = decode_bytes(raw)
                text = json.dumps(data, indent=4, ensure_ascii=False)
                fmt = "binary" if raw[:4] == b"\x4c\x43\x43\x41" else "readable"
            except Exception as e:
                text = f"// Cannot decode this chunk:\n// {e}"
                fmt = "corrupt"

        status = self._chunk_status.get(name, "unknown")
        status_str = {"clean": "✓ clean", "mismatch": "⚠ hash mismatch",
                      "corrupt": "✕ corrupt", "unknown": "· not checked"}.get(status, status)

        self.viewer_title.setText(f"{name}.lcca  [{fmt}]  {status_str}")
        self.viewer.setPlainText(text)
        self.viewer.setReadOnly(True)
        self._editing = False

        # Only enable Edit for decodable chunks
        can_edit = "corrupt" not in fmt
        self.btn_edit.setEnabled(can_edit)
        self.btn_revert.setEnabled(name in self._chunk_modified)
        self.btn_save.setEnabled(False)

    def _show_meta(self, name: str):
        raw = self._meta_raw.get(name, "")
        try:
            text = json.dumps(json.loads(raw), indent=4, ensure_ascii=False)
        except Exception:
            text = raw
        self.viewer_title.setText(name)
        self.viewer.setPlainText(text)
        self.viewer.setReadOnly(True)
        self.btn_edit.setEnabled(False)
        self.btn_revert.setEnabled(False)
        self.btn_save.setEnabled(False)

    def _show_blob(self, name: str):
        path = self._blob_paths[name]
        size = path.stat().st_size
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.viewer_title.setText(f"{name}  [binary blob]")
        self.viewer.setPlainText(
            f"// Binary blob - cannot display content.\n"
            f"//\n"
            f"// Name  : {name}\n"
            f"// Size  : {size:,} bytes  ({size / 1024:.1f} KB)\n"
            f"// SHA256: {sha}\n"
            f"// Path  : {path}"
        )
        self.viewer.setReadOnly(True)
        self.btn_edit.setEnabled(False)
        self.btn_revert.setEnabled(False)
        self.btn_save.setEnabled(False)

    def _clear_viewer(self):
        self.viewer_title.setText("No file selected")
        self.viewer.clear()
        self.viewer.setReadOnly(True)
        self.viewer.setExtraSelections([])
        self.viewer.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.viewer_old.hide()
        self._showing_diff = False
        self.btn_diff.setText("Diff")
        for b in (self.btn_diff, self.btn_edit, self.btn_revert, self.btn_save):
            b.setEnabled(False)
        self._active_kind = ""
        self._active_name = ""
        self._editing = False

    def _toggle_diff(self):
        if self._showing_diff:
            self._show_active()
            return
        key = (self._active_kind, self._active_name)
        if key not in self._prev_data:
            return
        old = self._prev_data[key]
        new = (self._chunk_data(self._chunk_raw[key[1]]) if key[0] == "chunk"
               else self._meta_data(self._meta_raw[key[1]]))
        if old is _UNREADABLE or new is _UNREADABLE:
            self.viewer.setPlainText("// Cannot compare: one version does not decode.")
            rows = []
        else:
            rows = json_key_diff(old, new)
            self.viewer_old.setPlainText("\n".join(r[0] for r in rows))
            self.viewer.setPlainText("\n".join(r[1] for r in rows))
            self.viewer.setLineWrapMode(QPlainTextEdit.NoWrap)  # rows must line up
            self.viewer_old.show()

        tags = [r[2] for r in rows]
        for v in (self.viewer_old, self.viewer):
            selections = []
            for i, tag in enumerate(tags):
                if not tag:
                    continue
                fmt = QTextCharFormat()
                fmt.setBackground(QColor(DIFF_BG[tag]))
                fmt.setProperty(QTextFormat.FullWidthSelection, True)
                sel = QTextEdit.ExtraSelection()
                sel.format = fmt
                sel.cursor = QTextCursor(v.document().findBlockByNumber(i))
                selections.append(sel)
            v.setExtraSelections(selections)
        first = next((i for i, tag in enumerate(tags) if tag), 0)
        self.viewer.setTextCursor(QTextCursor(self.viewer.document().findBlockByNumber(first)))
        self.viewer.centerCursor()

        counts = {t: tags.count(t) for t in DIFF_BG}
        self._showing_diff = True
        self.btn_diff.setText("JSON")
        self.btn_edit.setEnabled(False)
        self.viewer_title.setText(
            f"{key[1]}  [{ICON_CHANGED} last change: left before, right now — rows: "
            f"{counts['add']} added, {counts['mod']} modified, {counts['del']} deleted]"
        )

    # ── Edit / Save / Revert ───────────────────────────────────────────────────

    def _start_edit(self):
        if self._active_kind != "chunk":
            return
        self.viewer.setReadOnly(False)
        self.viewer.setStyleSheet(
            "QPlainTextEdit { background:#1a1a2e; color:#cdd6f4; border:none;"
            " border-left: 2px solid #f9e2af; }"
        )
        self.btn_edit.setEnabled(False)
        self.btn_save.setEnabled(True)
        self.btn_revert.setEnabled(True)
        self._editing = True
        self.viewer_title.setText(self.viewer_title.text().split("  [")[0] + "  [editing…]")

    def _stop_edit(self):
        self.viewer.setReadOnly(True)
        self.viewer.setStyleSheet(
            "QPlainTextEdit { background:#1a1a2e; color:#cdd6f4; border:none; }"
        )
        self._editing = False

    def _save_chunk(self):
        if self._active_kind != "chunk":
            return
        name = self._active_name
        text = self.viewer.toPlainText()

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            self._warn("Invalid JSON", f"Fix the error before saving:\n\n{e}")
            return
        if not isinstance(data, dict):
            self._warn("Invalid JSON", "Root value must be a JSON object {…}, not a list or scalar.")
            return

        self._chunk_modified[name] = data
        self._chunk_status[name] = "unknown"  # hash is now stale
        self._update_chunk_item(name)
        self._stop_edit()
        self._show_chunk(name)
        self._set_status(f"Saved edits to '{name}' - will be encoded to binary on export.")

    def _revert_chunk(self):
        if self._active_kind != "chunk":
            return
        name = self._active_name
        if name in self._chunk_modified:
            del self._chunk_modified[name]
        self._stop_edit()
        self._update_chunk_item(name)
        self._show_chunk(name)
        self._set_status(f"Reverted '{name}' to original.")

    # ── Integrity check ────────────────────────────────────────────────────────

    def _run_integrity_check(self):
        if not self._chunk_raw:
            return

        # Read expected hashes from manifest.json
        expected: dict[str, str] = {}
        manifest_raw = self._meta_raw.get("manifest.json", "")
        if manifest_raw:
            try:
                mf = json.loads(manifest_raw)
                for chunk_name, info in mf.get("chunks", {}).items():
                    if isinstance(info, dict):
                        expected[chunk_name] = info.get("sha256", "")
                    elif isinstance(info, str):
                        expected[chunk_name] = info
            except Exception:
                pass

        clean = mismatch = corrupt = 0

        for name, raw in self._chunk_raw.items():
            # Check decodability first
            try:
                decode_bytes(raw)
            except Exception:
                self._chunk_status[name] = "corrupt"
                corrupt += 1
                self._update_chunk_item(name)
                continue

            # Check hash if manifest has one
            if name in expected and expected[name]:
                actual = hashlib.sha256(raw).hexdigest()
                if actual == expected[name]:
                    self._chunk_status[name] = "clean"
                    clean += 1
                else:
                    self._chunk_status[name] = "mismatch"
                    mismatch += 1
            else:
                # No hash to compare - at least it decodes
                self._chunk_status[name] = "clean"
                clean += 1

            self._update_chunk_item(name)

        # Refresh active chunk viewer if it's a chunk
        if self._active_kind == "chunk" and self._active_name:
            self._show_chunk(self._active_name)

        summary = f"Integrity: {clean} clean"
        if mismatch:
            summary += f", {mismatch} hash mismatch"
        if corrupt:
            summary += f", {corrupt} corrupt"
        if not expected:
            summary += "  (no manifest hashes - checked decodability only)"

        self._set_status(summary)
        QMessageBox.information(self, "Integrity Check Complete", summary)

    # ── Create archive ─────────────────────────────────────────────────────────

    def _create_archive(self):
        if not self._chunk_raw and not self._meta_raw:
            return

        modified_count = len(self._chunk_modified)
        msg = f"{len(self._chunk_raw)} chunk(s)"
        if modified_count:
            msg += f"  ({modified_count} modified)"

        default_name = f"share_{time.strftime('%Y%m%d_%H%M%S')}.3ps"
        out_path, _ = QFileDialog.getSaveFileName(
            self, "Save .3ps Archive", default_name,
            "3psLCCA Archive (*.3ps)",
        )
        if not out_path:
            return
        if not out_path.endswith(".3ps"):
            out_path += ".3ps"

        include_blobs = self.chk_blobs.isChecked()
        recreate_integrity = self.chk_integrity.isChecked()
        use_readable = self.chk_readable.isChecked()
        errors = []

        try:
            with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:

                # Chunks - encode to chosen format; track bytes for hash rebuild
                chunk_encoded: dict[str, bytes] = {}
                for name, raw in self._chunk_raw.items():
                    try:
                        if name in self._chunk_modified:
                            data = self._chunk_modified[name]
                        else:
                            data = decode_bytes(raw)

                        if use_readable:
                            encoded = json.dumps(data, indent=4, ensure_ascii=False).encode("utf-8")
                        else:
                            encoded = encode_dict(data)

                        chunk_encoded[name] = encoded
                        zf.writestr(f"chunks/{name}.lcca", encoded)
                    except Exception as e:
                        errors.append(f"{name}.lcca: {e}")

                # Metadata - copy as-is except manifest and checkpoint_meta
                # (manifest rebuilt below if requested)
                for name, text in self._meta_raw.items():
                    if name in ("checkpoint_meta.json", "manifest.json"):
                        continue
                    if name == "version.json":
                        try:
                            vdata = json.loads(text)
                            vdata["readable"] = use_readable
                            zf.writestr(name, json.dumps(vdata, indent=4))
                        except Exception:
                            zf.writestr(name, text)
                        continue
                    zf.writestr(name, text)

                # Manifest - rebuild with fresh hashes or copy original
                if recreate_integrity and chunk_encoded:
                    orig_manifest = {}
                    try:
                        orig_manifest = json.loads(self._meta_raw.get("manifest.json", "{}"))
                    except Exception:
                        pass

                    new_chunks = {}
                    for name, encoded in chunk_encoded.items():
                        sha = hashlib.sha256(encoded).hexdigest()
                        # Use "hash" key (what SafeChunkEngine._verify_chunks reads).
                        # Strip any stale "hash"/"sha256" from orig_entry - chunks are
                        # re-encoded so those values are no longer valid.
                        orig_entry = orig_manifest.get("chunks", {}).get(name, {})
                        if isinstance(orig_entry, dict):
                            cleaned = {k: v for k, v in orig_entry.items()
                                       if k not in ("hash", "sha256")}
                            new_chunks[name] = {**cleaned, "hash": sha,
                                                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
                        else:
                            new_chunks[name] = {"hash": sha,
                                                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}

                    new_manifest = {
                        **orig_manifest,
                        "chunks": new_chunks,
                        "engine_version": orig_manifest.get("engine_version", "3.0.0"),
                        "hashes_updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    zf.writestr("manifest.json", json.dumps(new_manifest, indent=4))
                elif "manifest.json" in self._meta_raw:
                    zf.writestr("manifest.json", self._meta_raw["manifest.json"])

                # Regenerate checkpoint_meta.json
                orig_meta = {}
                try:
                    orig_meta = json.loads(self._meta_raw.get("checkpoint_meta.json", "{}"))
                except Exception:
                    pass

                # Resolve project_id: prefer orig_meta, fall back to version.json
                version_data = {}
                try:
                    version_data = json.loads(self._meta_raw.get("version.json", "{}"))
                except Exception:
                    pass
                archive_project_id = (
                    orig_meta.get("project_id")
                    or version_data.get("project_id")
                    or ""
                )

                new_meta = {
                    **orig_meta,
                    "label": orig_meta.get("label", "devtools-share"),
                    "notes": (
                        f"Created by 3psLCCA Developer Tools - "
                        f"{time.strftime('%Y-%m-%d %H:%M:%S')}"
                        + (f" - {modified_count} chunk(s) modified" if modified_count else "")
                    ),
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "engine_ver": orig_meta.get("engine_ver", "3.0.0"),
                    "project_id": archive_project_id,
                    "readable": use_readable,
                    "type": "manual",
                    "includes_blobs": include_blobs and bool(self._blob_paths),
                }

                # Blobs
                if include_blobs and self._blob_paths:
                    blob_hashes = {}
                    for name, path in self._blob_paths.items():
                        try:
                            zf.write(path, arcname=f"blobs/{name}")
                            blob_hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
                        except Exception as e:
                            errors.append(f"blobs/{name}: {e}")
                    new_meta["blob_hashes"] = blob_hashes

                zf.writestr("checkpoint_meta.json", json.dumps(new_meta, indent=4))

        except Exception as e:
            self._warn("Export Failed", f"Could not write archive:\n{e}")
            return

        # SHA256 sidecar
        try:
            sha = hashlib.sha256(Path(out_path).read_bytes()).hexdigest()
            Path(out_path + ".sha256").write_text(sha)
        except Exception:
            pass

        msg_parts = [f"Archive saved to:\n{out_path}"]
        if modified_count:
            msg_parts.append(f"\n{modified_count} chunk(s) contain your fixes.")
        if recreate_integrity:
            msg_parts.append("\nIntegrity hashes rebuilt - all chunks will pass verification.")
        if errors:
            msg_parts.append(f"\n\n{len(errors)} error(s):\n" + "\n".join(errors))

        QMessageBox.information(self, "Archive Created", "\n".join(msg_parts))
        fmt_note = " [readable]" if use_readable else " [binary]"
        integrity_note = " + hashes rebuilt" if recreate_integrity else ""
        self._set_status(f"Created: {Path(out_path).name}  ({msg}{fmt_note}{integrity_note})")

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _set_status(self, msg: str):
        self.status_label.setText(msg)

    def _warn(self, title: str, msg: str):
        QMessageBox.warning(self, title, msg)

    def _cleanup_temp(self):
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None

    def closeEvent(self, event):
        self._cleanup_temp()
        super().closeEvent(event)


