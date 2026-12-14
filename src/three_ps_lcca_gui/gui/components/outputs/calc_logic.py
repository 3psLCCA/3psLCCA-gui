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
            # debug=False: with True, core dumps JSON files into a "debug"
            # folder relative to the working directory (the install folder
            # when started from a shortcut), which is read-only for an
            # all-users install. report=False: the GUI does not show the report pages.
            results = run_full_lcc_analysis(
                input_data, wpi=wpi, debug=False, report=False
            )
            self.finished.emit(results, all_data, input_data["construction_costs"])
        except Exception as exc:
            self.errored.emit(exc, traceback.format_exc())
