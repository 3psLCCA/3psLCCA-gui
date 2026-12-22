import zipfile

from PySide6.QtCore import QObject, Signal, QTimer
from three_ps_lcca_gui.core.safechunk_engine import FaultCode, SafeChunkEngine
from three_ps_lcca_gui.gui import error_handler


# why an open was refused because of the project's lock: shown by the
# project manager with Open anyway / Try again, not as an error to report
OPEN_LOCK_FAULTS = (FaultCode.PROJECT_ALREADY_OPEN, FaultCode.PROJECT_OPEN_ON_OTHER_PC,
                    FaultCode.LOCK_FILE_BUSY)


class ProjectController(QObject):
    """
    Central mediator between the SafeChunkEngine and the UI.
    """

    status_message = Signal(str)
    sync_completed = Signal()
    fault_occurred = Signal(object)  # a core Fault
    dirty_changed = Signal(bool)
    project_loaded = Signal()
    about_to_restore = Signal()  # a checkpoint restore is about to replace the project's data
    chunk_updated = Signal(str)
    material_trashed = Signal(str)   # emits the material UUID when moved to trash

    def __init__(self):
        super().__init__()
        self.engine = None
        self.active_project_id = None
        self.active_display_name = None
        self._chunk_cache: dict = {}
        self.open_fault = None  # the OPEN_LOCK_FAULTS fault of the last refused open

    # --------------------------------------------------------------------------
    # PROJECT LIFE CYCLE
    # --------------------------------------------------------------------------

    def init_project(
        self,
        project_id: str,
        is_new: bool = False,
        display_name: str = None, # type: ignore
        reset: bool = False,
    ) -> bool:
        """reset: Open anyway, taking the project from the window or computer
        that holds it (SafeChunkEngine.reset_access)."""
        if self.engine:
            self.close_project()
        self.open_fault = None

        if is_new:
            self.engine, status = SafeChunkEngine.new(
                project_id,
                display_name=display_name,
                readable=False,
                on_fault=self._emit_fault,
            )
        else:
            opener = SafeChunkEngine.reset_access if reset else SafeChunkEngine.open
            self.engine, status = opener(project_id, on_fault=self._emit_fault)

        if self.engine and self.engine.is_active():
            self.active_project_id = self.engine.project_id
            self.active_display_name = self.engine.display_name

            self.engine.on_sync = lambda: self.sync_completed.emit()
            self.engine.on_status = lambda msg: self.status_message.emit(msg)
            self.engine.on_dirty = lambda dirty: self.dirty_changed.emit(dirty)

            QTimer.singleShot(0, self.project_loaded.emit)
            return True

        return False

    def _emit_fault(self, fault):
        # given to the engine before it opens, so faults from opening (damaged
        # chunks) arrive too; the window connects fault_occurred before this
        if fault.code in OPEN_LOCK_FAULTS:
            self.open_fault = fault
            return
        self.fault_occurred.emit(fault)

    def close_project(self):
        """Force-syncs and detaches the engine cleanly."""
        if self.engine:
            try:
                self.engine.force_sync()
                self.engine.detach()
            except Exception as e:
                # the window may already be disconnected (flush), so record it
                # directly: numbered in the log, snackbar on the active window
                error_handler.record(f"Error during close: {e}",
                                     source="ProjectController", exc=e)
            finally:
                self.engine = None
                self.active_project_id = None
                self.active_display_name = None
                self._chunk_cache.clear()
                self.dirty_changed.emit(False)

    # --------------------------------------------------------------------------
    # DATA
    # --------------------------------------------------------------------------

    def save_chunk_data(self, chunk_name: str, data: dict):
        """Passes data to the engine's staging area (debounced write)."""
        if self.engine and self.engine.is_active():
            self._chunk_cache[chunk_name] = data
            self.engine.stage_update(data, chunk_name)
            self.chunk_updated.emit(chunk_name)

    def get_chunk(self, chunk_name: str) -> dict:
        """Returns chunk data - from cache if available, otherwise reads engine."""
        if not self.engine or not self.engine.is_active():
            return {}
        if chunk_name not in self._chunk_cache:
            self._chunk_cache[chunk_name] = self.engine.fetch_chunk(chunk_name)
        return self._chunk_cache[chunk_name]

    def delete_chunk(self, chunk_name: str) -> dict:
        """Deletes the chunk from the engine and from the cache, so get_chunk
        no longer returns it. Returns the engine's {"status", "error"}.
        Raises RuntimeError when no project is open (a coding mistake)."""
        if not self.engine or not self.engine.is_active():
            raise RuntimeError(f"delete_chunk('{chunk_name}'): no project is open.")
        self._chunk_cache.pop(chunk_name, None)
        return self.engine.delete_chunk(chunk_name)

    def get_fresh_chunk(self, chunk_name: str) -> dict:
        """Force-flushes staged data to disk then reads the chunk from file.

        Ensures any engine.stage_update() calls made outside save_chunk_data()
        are committed before reading, so the returned data is always current.
        Also invalidates the controller cache entry for chunk_name.
        """
        if not self.engine or not self.engine.is_active():
            return {}
        self.engine.force_sync()
        self._chunk_cache.pop(chunk_name, None)
        return self.engine.fetch_chunk(chunk_name)

    def is_dirty(self) -> bool:
        return self.engine.is_dirty() if self.engine else False

    # --------------------------------------------------------------------------
    # CHECKPOINTS
    # --------------------------------------------------------------------------

    def save_checkpoint(self, label: str = "manual", notes: str = "") -> str | None:
        """Creates a manual checkpoint."""
        if self.engine and self.engine.is_active():
            return self.engine.create_checkpoint(label=label, notes=notes)
        return None

    def load_checkpoint(self, zip_name: str) -> bool:
        """Restores project from a checkpoint ZIP."""
        if self.engine and self.engine.is_active():
            path = self.engine._resolve_checkpoint_path(zip_name)
            if path is None:
                return False  # no such checkpoint: don't save one before failing
            # a checkpoint with blobs replaces them all on restore: keep the current ones too
            try:
                with zipfile.ZipFile(path) as zf:
                    has_blobs = any(n.startswith("blobs/") for n in zf.namelist())
            except (zipfile.BadZipFile, OSError):
                return False  # damaged or can't be opened: it can't be restored
            # First, so the window can unlock and clear its results; force_sync then saves that
            self.about_to_restore.emit()
            self.engine.force_sync()
            # Save the current data first, so the restore can be undone. Made by the
            # app, so auto; retention there must not delete the checkpoint restored.
            saved = self.engine._create_auto_checkpoint(
                label="Before restore", notes=f"Data just before restoring {zip_name}.",
                keep=zip_name, include_blobs=has_blobs)
            if not saved:
                return False
            success = self.engine.restore_checkpoint(zip_name)
            if success:
                self._chunk_cache.clear()
                self.sync_completed.emit()
                self.project_loaded.emit()
            return success
        return False

    def list_checkpoints(self) -> list:
        return self.engine.list_checkpoints() if self.engine else []

    def delete_checkpoint(self, zip_name: str) -> bool:
        if self.engine and self.engine.is_active():
            return self.engine.delete_checkpoint(zip_name)
        return False

    def recover_manifest(self) -> dict:
        """Rebuilds manifest.json from the files on disk; see the engine's
        recover_manifest. Pages reload when a chunk was restored from a backup."""
        if not (self.engine and self.engine.is_active()):
            return {"ok": False, "error": "no project is open"}
        report = self.engine.recover_manifest()
        if report.get("restored"):
            self._chunk_cache.clear()
            self.project_loaded.emit()
        return report

    # --------------------------------------------------------------------------
    # DIAGNOSTICS
    # --------------------------------------------------------------------------

    def get_engine_logs(self) -> list:
        return list(self.engine.log_history) if self.engine else []

    def get_health_report(self) -> dict:
        return self.engine.get_health_report() if self.engine else {}


