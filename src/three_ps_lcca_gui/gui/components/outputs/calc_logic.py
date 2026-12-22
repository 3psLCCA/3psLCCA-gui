"""
gui/components/outputs/calc_logic.py
"""

import traceback

from PySide6.QtCore import QObject, Signal

from three_ps_lcca_core.core.main import run_full_lcc_analysis
from .data_preparer import DataPreparer


class _LCCAWorker(QObject):
    """Runs the full LCC analysis on a background thread."""

    finished = Signal(object, object, object)
    errored = Signal(object, str)

    def __init__(self, all_data: dict, analysis_period_years: int):
        super().__init__()
        self._all_data = all_data
        self._analysis_period_years = analysis_period_years
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            all_data = self._all_data
            if self._cancel:
                return
            is_global, input_data = DataPreparer.prepare_input(
                all_data, self._analysis_period_years
            )
            wpi = None if is_global else DataPreparer.prepare_wpi(all_data)
            if self._cancel:
                return
            # Core a5 never raises: it returns {success, errors, result, warnings}.
            # cash_flow=True: the timeline chart reads result["cash_flow"].
            # detect_clashes=False: every scheduled event is kept, even one that
            # falls in the same year as another activity.
            out = run_full_lcc_analysis(
                input_data, wpi=wpi, cash_flow=True, detect_clashes=False
            )
            if not out["success"]:
                raise ValueError("\n".join(out["errors"]))
            self.finished.emit(out["result"], all_data, input_data["initial_stage"])
        except Exception as exc:
            self.errored.emit(exc, traceback.format_exc())
