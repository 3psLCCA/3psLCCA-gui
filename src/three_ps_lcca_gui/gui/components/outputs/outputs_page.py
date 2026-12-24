"""
gui/components/outputs/outputs_page.py
"""

import datetime
import json
import logging
import traceback as _tb_mod

from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
    QGraphicsDropShadowEffect,
)
from PySide6.QtGui import QFont, QColor
from PySide6.QtCore import Qt, QSize, QThread, QTimer, Signal

from three_ps_lcca_gui.gui.themes import get_token, theme_manager
try:
    from three_ps_lcca_gui.gui._CONFIG import COMPARISON_MODE
except ImportError:
    COMPARISON_MODE = True
from three_ps_lcca_gui.gui.styles import font as _f, btn_ghost
from three_ps_lcca_gui.gui.theme import (
    SP1,
    SP2,
    SP3,
    SP4,
    SP5,
    SP6,
    RADIUS_SM,
    RADIUS_MD,
    RADIUS_LG,
    FS_SM,       # 8pt  - Micro / Captions / Badges / Currency
    FS_MD,       # 10pt - Body copy / Buttons / Hints
    FS_SECTION,  # 14pt - Section headings / Breakdown values
    FS_DISP,     # 18pt - Page title / Hero KPI value
    FW_NORMAL,
    FW_MEDIUM,
    FW_SEMIBOLD,
    FW_BOLD,
    BTN_MD,
    BTN_LG,
    FONT_FAMILY,
)
from three_ps_lcca_gui.gui.components.base_widget import ScrollableForm
from three_ps_lcca_gui.gui.components.utils.export_file import export_file
from three_ps_lcca_gui.gui.components.utils.form_builder.form_definitions import (
    FieldDef,
    ValidationStatus,
)
from three_ps_lcca_gui.gui.components.utils.form_builder.form_builder import build_form
from three_ps_lcca_gui.gui.components.utils.common_requested_data import (
    get_chunk, get_currency, deck_area, input_fingerprint,
)
from three_ps_lcca_gui.gui.components.utils.validation_helpers import (
    clear_field_styles,
    freeze_form,
    validate_form,
)
from three_ps_lcca_gui.gui.components.utils.display_format import fmt_currency
from .lcc_plot import LCCBreakdownTable, LCCDetailsTable
from .plots_helper.Pie import LCCPieWidget
from .plots_helper.AggregateChart import AggregateChartWidget
from .plots_helper.timeline_chart import TimelineWindow
from .helper_functions.lifecycle_summary import compute_all_summaries
from .data_preparer import DataPreparer
from .report_section_dialog import ReportSectionDialog
from .calc_logic import _LCCAWorker
from .table_export import attach_table_context_menu, create_export_button

CHUNK = "outputs_data"
CHUNK_COMPARISON = "comparison_cache"

OUTPUTS_FIELDS = []

OUTPUTS_WARN_RULES = {}

_log = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────


def _divider() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setFixedHeight(1)
    line.setObjectName("resultsDivider")  # main.qss
    return line


def _section_heading(title: str) -> QLabel:
    lbl = QLabel(title)
    lbl.setWordWrap(True)
    lbl.setContentsMargins(0, SP6, 0, SP2)
    lbl.setFont(_f(FS_SECTION, FW_SEMIBOLD))
    return lbl


def _section_header_with_button(title: str, action_widget: QWidget) -> QWidget:
    """Header row with section title on left and an action widget on right."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, SP6, 0, SP2)
    h.setSpacing(SP3)

    lbl = QLabel(title)
    lbl.setFont(_f(FS_SECTION, FW_SEMIBOLD))
    h.addWidget(lbl)
    h.addStretch()
    h.addWidget(action_widget)
    return w


class LCCDetailsSection(QWidget):
    """Wraps LCCDetailsTable with a header and export action button."""

    def __init__(self, results: dict, currency: str, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"{type(self).__name__} {{ background: transparent; border: none; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.table = LCCDetailsTable(results, currency=currency)
        attach_table_context_menu(self.table, title="Consolidated Stage Summary", default_filename="stage_cost_summary.svg")
        btn = create_export_button(self.table, title="Consolidated Stage Summary", default_filename="stage_cost_summary.svg")
        hdr = _section_header_with_button("Consolidated Stage Summary", btn)
        lay.addWidget(hdr)

        desc = _section_description(
            "A consolidated presentation of costs across the three pillars (economic, social, and environmental) "
            "for each life cycle stage. This table facilitates the identification of phases that bear the most substantial burden."
        )
        lay.addWidget(desc)
        lay.addWidget(self.table)


class LCCBreakdownSection(QWidget):
    """Wraps LCCBreakdownTable with an itemized header and export action button."""

    def __init__(self, results: dict, currency: str, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"{type(self).__name__} {{ background: transparent; border: none; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.table = LCCBreakdownTable(results, currency=currency)
        attach_table_context_menu(self.table, title="Detailed Cost Breakdown", default_filename="detailed_cost_breakdown.svg")
        btn = create_export_button(self.table, title="Detailed Cost Breakdown", default_filename="detailed_cost_breakdown.svg")
        hdr = _section_header_with_button("Itemized Cost Breakdown", btn)
        lay.addWidget(hdr)

        desc = _section_description(
            "An itemised schedule of each individual cost component across all stages and pillars. "
            "All values are discounted to the year of assessment."
        )
        lay.addWidget(desc)
        lay.addWidget(self.table)


def _section_description(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setFont(_f(FS_MD))
    lbl.setObjectName("sectionDescription")  # main.qss
    return lbl


def _make_issue_card(page_name: str, issues: list, severity: str, navigate_cb) -> QFrame:
    """severity: 'error' or 'warning'"""
    border_color = get_token("danger" if severity == "error" else "warning")

    card = QFrame()
    card.setObjectName("issueCard")
    card.setStyleSheet(
        f"#issueCard {{"
        f"  border: 1px solid {get_token('surface_mid')};"
        f"  border-left: 4px solid {border_color};"
        f"  border-radius: {RADIUS_LG}px;"
        f"  background-color: {get_token('surface')};"
        f"}}"
    )
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SP3, SP3, SP3, SP3)
    layout.setSpacing(SP3)

    # header: page name only
    name_lbl = QLabel(page_name.upper())
    name_lbl.setFont(_f(FS_SM, FW_MEDIUM))
    name_lbl.setObjectName("issuePageName")  # main.qss
    layout.addWidget(name_lbl)

    # issue rows
    for issue in issues:
        msg = issue if isinstance(issue, str) else issue.get("msg", str(issue))

        row = QHBoxLayout()
        row.setSpacing(SP1)

        dot_wrapper = QWidget()
        dot_wrapper.setFixedWidth(10)
        dw_v = QVBoxLayout(dot_wrapper)
        dw_v.setContentsMargins(0, 0, 0, 0)
        dw_v.setSpacing(0)
        dw_v.addSpacing(6)
        dot = QFrame()
        dot.setFixedSize(6, 6)
        dot.setObjectName("issueDot")  # main.qss
        dot.setProperty("severity", severity)
        dw_v.addWidget(dot)
        dw_v.addStretch()
        row.addWidget(dot_wrapper, 0, Qt.AlignTop)

        txt_lbl = QLabel(msg)
        txt_lbl.setFont(_f(FS_MD))
        txt_lbl.setWordWrap(True)
        row.addWidget(txt_lbl, 1)

        layout.addLayout(row)

    # footer: button right-aligned below all issues
    footer = QWidget()
    f_lay = QHBoxLayout(footer)
    f_lay.setContentsMargins(0, 0, 0, SP2)
    f_lay.addStretch()

    go_btn = QPushButton("Fix Issues" if severity == "error" else "Fix Warnings")
    go_btn.setFixedHeight(BTN_MD)
    go_btn.setFixedWidth(140)
    go_btn.setFont(_f(FS_SM, FW_SEMIBOLD))
    if severity == "error":
        go_btn.setProperty("variant", "primary")  # see main.qss
    else:
        go_btn.setProperty("variant", "warning-outline")
    go_btn.setCursor(Qt.PointingHandCursor)
    go_btn.clicked.connect(lambda checked=False, p=page_name: navigate_cb(p))
    f_lay.addWidget(go_btn)

    layout.addWidget(footer)

    return card


# ──────────────────────────────────────────────────────────────
# Summary cards
# ──────────────────────────────────────────────────────────────


class ResponsiveTotalCard(QFrame):
    def __init__(self, total_value: float, results: dict, currency: str,
                 analysis_period: int = 0, year_of_construction: int = 0,
                 area: float = 0.0, parent=None):
        super().__init__(parent)
        self.setObjectName("kpiCard")
        self.setStyleSheet(
            f"#kpiCard {{"
            f"  background-color: {get_token('base')};"
            f"  border: 1px solid {get_token('surface_mid')};"
            f"  border-left: 4px solid {get_token('primary')};"
            f"  border-radius: {RADIUS_MD}px;"
            f"}}"
        )
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(8)
        shadow.setColor(QColor(0, 0, 0, 16))
        shadow.setOffset(0, 2)
        self.setGraphicsEffect(shadow)
        self.setMinimumHeight(104)
        
        self.main_layout = QGridLayout(self)
        self.main_layout.setContentsMargins(SP6, SP4, SP6, SP4)
        self.main_layout.setSpacing(SP5)

        # LEFT SIDE: Total
        self.left_widget = QWidget()
        left_v = QVBoxLayout(self.left_widget)
        left_v.setContentsMargins(0, 0, 0, 0)
        left_v.setSpacing(0)
        
        r1 = QHBoxLayout()
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(SP2)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setObjectName("kpiDot")  # main.qss
        dot.setProperty("accent", "primary")
        r1.addWidget(dot)
        title_lbl = QLabel("<b>Total Life Cycle Cost</b>")
        title_lbl.setFont(_f(FS_MD, FW_BOLD))
        title_lbl.setProperty("tone", "secondary")
        r1.addWidget(title_lbl)
        r1.addStretch()
        left_v.addLayout(r1)
        left_v.addSpacing(SP2)
        
        val_str = fmt_currency(total_value, currency, decimals=0, style="short")
        val_lbl = QLabel(val_str)
        val_lbl.setFont(_f(FS_DISP, FW_BOLD))
        left_v.addWidget(val_lbl)

        curr_lbl = QLabel(currency)
        curr_lbl.setFont(_f(FS_SM, FW_NORMAL))
        curr_lbl.setObjectName("kpiCurrency")  # main.qss
        left_v.addWidget(curr_lbl)
        left_v.addStretch()

        # RIGHT SIDE: About this analysis
        _ap_str = f"{analysis_period} years" if analysis_period else "-"
        _yoc_str = str(year_of_construction) if year_of_construction else "-"
        _LOREM = (
            f"Total life cycle cost (across the three pillars) evaluated over an "
            f"analysis period of {_ap_str} at the assessment year {_yoc_str}."
        )
        
        self.right_widget = QWidget()
        right_v = QVBoxLayout(self.right_widget)
        right_v.setContentsMargins(0, 0, 0, 0)
        right_v.setSpacing(0)
        
        lorem_title = QLabel("About This Analysis")
        lorem_title.setFont(_f(FS_SM, FW_MEDIUM))
        lorem_title.setObjectName("kpiAboutTitle")  # main.qss
        right_v.addWidget(lorem_title)
        right_v.addSpacing(SP1 + 2)
        
        lorem_lbl = QLabel(_LOREM)
        lorem_lbl.setWordWrap(True)
        lorem_lbl.setAlignment(Qt.AlignJustify)
        lorem_lbl.setFont(_f(FS_MD))
        lorem_lbl.setProperty("tone", "secondary")
        right_v.addWidget(lorem_lbl)

        # Cost per m² of bridge; left out when span or width is missing.
        # Text and cost on separate lines so the text can wrap when narrow.
        if area > 0:
            rate = fmt_currency(total_value / area, currency, decimals=0, style="comma")
            per_area_lbl = QLabel("Total life cycle cost per m² of bridge is")
            per_area_lbl.setWordWrap(True)
            per_area_lbl.setFont(_f(FS_MD))
            per_area_lbl.setProperty("tone", "secondary")
            per_area_val = QLabel(f"{currency} {rate}" if currency else rate)
            per_area_val.setFont(_f(FS_MD, FW_BOLD))
            per_area_val.setProperty("tone", "primary")
            right_v.addSpacing(SP1 + 2)
            right_v.addWidget(per_area_lbl)
            right_v.addWidget(per_area_val)
        right_v.addStretch()

        self.divider = QFrame()
        self.divider.setObjectName("kpiDivider")  # main.qss
        
        self.is_narrow = None
        self._setup_layout(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 600
        if narrow != self.is_narrow:
            self.is_narrow = narrow
            self._setup_layout(narrow)

    def _setup_layout(self, narrow: bool):
        self.main_layout.removeWidget(self.left_widget)
        self.main_layout.removeWidget(self.divider)
        self.main_layout.removeWidget(self.right_widget)
        
        if narrow:
            self.divider.setFrameShape(QFrame.HLine)
            self.divider.setMinimumSize(0, 1)
            self.divider.setMaximumSize(16777215, 1)
            
            self.main_layout.addWidget(self.left_widget, 0, 0)
            self.main_layout.addWidget(self.divider, 1, 0)
            self.main_layout.addWidget(self.right_widget, 2, 0)
            self.main_layout.setColumnStretch(0, 1)
            self.main_layout.setColumnStretch(1, 0)
            self.main_layout.setColumnStretch(2, 0)
        else:
            self.divider.setFrameShape(QFrame.VLine)
            self.divider.setMinimumSize(1, 0)
            self.divider.setMaximumSize(1, 16777215)
            
            self.main_layout.addWidget(self.left_widget, 0, 0)
            self.main_layout.addWidget(self.divider, 0, 1)
            self.main_layout.addWidget(self.right_widget, 0, 2)
            self.main_layout.setColumnStretch(0, 0)
            self.main_layout.setColumnStretch(1, 0)
            self.main_layout.setColumnStretch(2, 1)


class LCCSummaryCards(QWidget):
    """
    Three-row KPI layout:
      Row 1 - Grand Total (full width)
      Row 2 - Economic / Environmental / Social  (pillar totals)
      Row 3 - Initial / Use / End-of-Life        (stage totals)
    """

    def __init__(self, results: dict, currency: str,
                 analysis_period: int = 0, year_of_construction: int = 0,
                 area: float = 0.0, parent=None):
        super().__init__(parent)
        self._results = results
        self._currency = currency
        self._analysis_period = analysis_period
        self._year_of_construction = year_of_construction
        self._area = area
        self._setup_ui()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def _setup_ui(self):
        summary  = compute_all_summaries(self._results)
        stagewise = summary.get("stagewise", {})
        pt        = summary.get("pillar_totals", {})

        grand_total = sum(stagewise.values())

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, SP3, 0, SP6)
        outer.setSpacing(SP4)

        # ── Row 1: Grand Total + description ─────────────────────────────
        row1 = QHBoxLayout()
        row1.setSpacing(SP4)
        row1.addWidget(ResponsiveTotalCard(
            grand_total, self._results, self._currency,
            analysis_period=self._analysis_period,
            year_of_construction=self._year_of_construction,
            area=self._area,
        ))
        outer.addLayout(row1)

        # ── Row 2: Pillar totals ──────────────────────────────────────────
        row2 = QHBoxLayout()
        row2.setSpacing(SP4)
        for title, key, token in [
            ("Economic",      "eco",    "eco"),
            ("Environmental", "env",    "env"),
            ("Social",        "social", "soc"),
        ]:
            row2.addWidget(self._card(title, pt.get(key, 0), token, grand_total=grand_total))
        outer.addLayout(row2)

        # ── Row 3: Stage totals ───────────────────────────────────────────
        row3 = QHBoxLayout()
        row3.setSpacing(SP4)
        for title, key, token in [
            ("Initial",     "initial",     "init"),
            ("Use",         "use",         "use"),
            ("End-of-Life", "end_of_life", "end"),
        ]:
            row3.addWidget(self._card(title, stagewise.get(key, 0), token, grand_total=grand_total))
        outer.addLayout(row3)

    def _card(self, title: str, value: float, accent_token: str, grand_total: float = 0.0) -> QFrame:
        accent = get_token(accent_token)
        card = QFrame()
        card.setObjectName("kpiCard")
        card.setGraphicsEffect(None)
        card.setStyleSheet(
            f"#kpiCard {{"
            f"  background-color: {get_token('base')};"
            f"  border: 1px solid {get_token('surface_mid')};"
            f"  border-left: 3px solid {accent};"
            f"  border-radius: {RADIUS_SM}px;"
            f"}}"
        )

        v = QVBoxLayout(card)
        v.setContentsMargins(SP5, SP4, SP5, SP4)
        v.setSpacing(0)

        # Row 1: Dot + Title (left) | Share % (right)
        r1 = QHBoxLayout()
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(SP2)

        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setObjectName("kpiDot")  # main.qss
        dot.setProperty("accent", accent_token)
        r1.addWidget(dot)

        title_lbl = QLabel(title)
        title_lbl.setFont(_f(FS_MD, FW_MEDIUM))
        title_lbl.setProperty("tone", "secondary")
        r1.addWidget(title_lbl)
        r1.addStretch()

        if grand_total > 0 and value > 0:
            pct_val = (value / grand_total) * 100
            pct_lbl = QLabel(f"{pct_val:.1f}%")
            pct_lbl.setFont(_f(FS_SM, FW_MEDIUM))
            pct_lbl.setProperty("tone", "secondary")
            r1.addWidget(pct_lbl)

        v.addLayout(r1)
        v.addSpacing(SP2)

        # Row 2: Value formatted at balanced 14pt (regular weight)
        val_str = fmt_currency(value, self._currency, decimals=0, style="short")
        val_lbl = QLabel(val_str)
        val_lbl.setFont(_f(FS_SECTION, FW_NORMAL))
        v.addWidget(val_lbl)

        # Currency sub-label — small text below value
        curr_lbl = QLabel(self._currency)
        curr_lbl.setFont(_f(FS_SM, FW_NORMAL))
        curr_lbl.setObjectName("kpiCurrency")  # main.qss
        v.addWidget(curr_lbl)

        card.setMinimumHeight(84)
        return card


# ──────────────────────────────────────────────────────────────
# Report intro
# ──────────────────────────────────────────────────────────────


class LCCIntroWidget(QWidget):
    """One-paragraph context block shown at the top of every results report."""

    def __init__(self, results: dict, analysis_period: int, currency: str, parent=None):
        super().__init__(parent)
        self._build(results, analysis_period, currency)

    def _build(self, results: dict, analysis_period: int, currency: str):
        stages_present = []
        if results.get("initial_stage"):
            stages_present.append("Initial Construction")
        if results.get("use_stage"):
            stages_present.append("Use & Maintenance")
        if results.get("reconstruction"):
            stages_present.append("Reconstruction")
        if results.get("end_of_life"):
            stages_present.append("End-of-Life")
        stage_str = " → ".join(stages_present)

        ap_str = f"{analysis_period}-year" if analysis_period else "full"
        body = (
            f"This report presents a <b>{ap_str}</b> life cycle cost analysis "
            f"in <b>{currency}</b>, covering: {stage_str}."
        )

        frame = QFrame(self)
        frame.setObjectName("introFrame")
        frame.setStyleSheet(
            f"#introFrame {{"
            f"  background-color: {get_token('surface')};"
            f"  border-left: 3px solid {get_token('primary')};"
            f"  border-top: 1px solid {get_token('surface_mid')};"
            f"  border-right: 1px solid {get_token('surface_mid')};"
            f"  border-bottom: 1px solid {get_token('surface_mid')};"
            f"  border-radius: {RADIUS_LG}px;"
            f"}}"
        )
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(SP5, SP4, SP5, SP4)
        fl.setSpacing(SP2)

        title = QLabel("About This Report")
        title.setFont(_f(FS_MD, FW_SEMIBOLD))
        fl.addWidget(title)

        lbl = QLabel(body)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.RichText)
        lbl.setFont(_f(FS_MD))
        lbl.setProperty("tone", "secondary")
        fl.addWidget(lbl)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)


# ──────────────────────────────────────────────────────────────
# Key findings / smart insights
# ──────────────────────────────────────────────────────────────


class LCCInsightsWidget(QWidget):
    """Auto-generated key findings computed directly from LCCA results."""

    _TOKEN_COLORS = {
        "primary": "primary",
        "warning": "warning",
        "danger": "danger",
        "success": "success",
        "text": "text_secondary",
    }

    # Text prefix paired with each severity colour — secondary cue for colour-blind users
    _SEVERITY_PREFIX = {
        "primary": "",
        "warning": "⚠ ",
        "danger": "⚡ ",
        "success": "✓ ",
        "text": "",
    }

    def __init__(self, results: dict, currency: str, parent=None):
        super().__init__(parent)
        self._currency = currency
        self._build(results)

    def _build(self, results: dict):
        findings = self._compute(results)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        card = QFrame()
        card.setObjectName("insightsCard")
        card.setStyleSheet(
            f"#insightsCard {{"
            f"  background-color: {get_token('surface')};"
            f"  border: 1px solid {get_token('surface_mid')};"
            f"  border-radius: {RADIUS_LG}px;"
            f"}}"
        )
        card_v = QVBoxLayout(card)
        card_v.setContentsMargins(SP4, SP3, SP4, SP3)
        card_v.setSpacing(0)

        for i, (icon, color_token, html) in enumerate(findings):
            html = self._SEVERITY_PREFIX.get(color_token, "") + html

            if i > 0:
                sep = QFrame()
                sep.setFrameShape(QFrame.HLine)
                sep.setFixedHeight(1)
                sep.setObjectName("kpiDivider")  # main.qss
                card_v.addWidget(sep)

            row_frame = QFrame()
            row_h = QHBoxLayout(row_frame)
            row_h.setContentsMargins(0, SP3, 0, SP3)
            row_h.setSpacing(SP3)

            dot_wrapper = QWidget()
            dot_wrapper.setFixedWidth(10)
            dw_v = QVBoxLayout(dot_wrapper)
            dw_v.setContentsMargins(0, 0, 0, 0)
            dw_v.setSpacing(0)
            dw_v.addSpacing(5)
            dot = QFrame()
            dot.setFixedSize(8, 8)
            dot.setObjectName("kpiDot")  # main.qss
            dot.setProperty("accent", self._TOKEN_COLORS.get(color_token, "text_secondary"))
            dw_v.addWidget(dot)
            dw_v.addStretch()
            row_h.addWidget(dot_wrapper)

            lbl = QLabel(html)
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.RichText)
            lbl.setFont(_f(FS_MD))
            row_h.addWidget(lbl, 1)

            card_v.addWidget(row_frame)

        outer.addWidget(card)

    def _compute(self, r: dict) -> list:
        """Return list of (icon, color_token, html_text) tuples."""
        c = self._currency
        findings = []

        def _get(stage, pillar, key, default=0.0):
            return r.get(stage, {}).get(pillar, {}).get(key, default)

        def _stage_total(stage):
            return sum(
                sum(v.values()) if isinstance(v, dict) else 0
                for v in r.get(stage, {}).values()
                if isinstance(v, dict)
            )

        def _pillar_total(stage, pillar):
            return sum(r.get(stage, {}).get(pillar, {}).values())

        all_stages = ["initial_stage", "use_stage", "reconstruction", "end_of_life"]
        stage_totals_raw = {s: _stage_total(s) for s in all_stages}
        grand = sum(stage_totals_raw.values()) or 1.0

        eco_total = sum(_pillar_total(s, "economic") for s in all_stages)
        env_total = sum(_pillar_total(s, "environmental") for s in all_stages)
        soc_total = sum(_pillar_total(s, "social") for s in all_stages)

        stage_labels = {
            "initial_stage": "Initial Construction",
            "use_stage": "Use & Maintenance",
            "reconstruction": "Reconstruction",
            "end_of_life": "End-of-Life",
        }
        dominant = max(stage_totals_raw, key=stage_totals_raw.get)
        dom_pct = stage_totals_raw[dominant] / grand * 100
        dom_val = fmt_currency(stage_totals_raw[dominant], c, decimals=0, style="both")
        findings.append((
            "●", "primary",
            f"<b>{stage_labels[dominant]}</b> is the largest cost stage at "
            f"<b>{dom_pct:.0f}%</b> of total life cycle cost - {c} {dom_val}.",
        ))

        soc_pct = soc_total / grand * 100
        eco_pct = eco_total / grand * 100
        findings.append((
            "●", "warning",
            f"Road users carry <b>{soc_pct:.0f}%</b> of the total life cycle cost through traffic delays "
            f"and detours. This 'Social Cost' is often hidden from traditional budgets, which "
            f"primarily focus on the owner's direct spending (currently <b>{eco_pct:.0f}%</b>).",
        ))

        construction = _get("initial_stage", "economic", "initial_construction_cost")
        ruc_init = _get("initial_stage", "social", "initial_road_user_cost")
        if construction > 0 and ruc_init > 0:
            ratio = ruc_init / construction
            findings.append((
                "●", "danger",
                f"Building this bridge costs road users <b>{c} {fmt_currency(ruc_init, c, decimals=0, style='both')}</b> "
                f"in delays-that is <b>{ratio:.1f}× the construction contract value</b> "
                f"{c} {fmt_currency(construction, c, decimals=0, style='both')}. Faster construction directly reduces this social burden.",
            ))

        recon_soc = _pillar_total("reconstruction", "social")
        eol_soc = _pillar_total("end_of_life", "social")
        if recon_soc > 0 and eol_soc > 0:
            rd_ratio = recon_soc / eol_soc
            findings.append((
                "●", "warning",
                f"Mid-life reconstruction disrupts road users <b>{rd_ratio:.1f}× more</b> than "
                f"final end-of-life demolition - {c} {fmt_currency(recon_soc, c, decimals=0, style='both')} vs "
                f"{c} {fmt_currency(eol_soc, c, decimals=0, style='both')}. Minimising reconstruction frequency "
                f"has an outsized social benefit.",
            ))

        env_pct = env_total / grand * 100
        mat_c = _get("initial_stage", "environmental", "initial_material_carbon_emission_cost")
        veh_c = _get("initial_stage", "environmental", "initial_vehicular_emission_cost")
        carbon_note = ""
        if mat_c > 0 and veh_c > 0:
            mc_ratio = mat_c / veh_c
            carbon_note = (
                f" The environmental impact of construction materials is "
                f"<b>{mc_ratio:.1f}×</b> higher than the impact of vehicle detours during construction."
            )
        findings.append((
            "●", "success",
            f"Environmental (carbon) costs represent <b>{env_pct:.1f}%</b> of the total project "
            f"impact. While smaller than economic costs, they represent the project's direct "
            f"contribution to climate change.{carbon_note}",
        ))

        recovered = [_get(stage, "economic", key)
                     for stage in ("reconstruction", "end_of_life")
                     for key in ("reuse_cost", "scrap_cost")]
        if all(v == 0 for v in recovered):
            findings.append((
                "●", "text",
                "No reuse or scrap credit is earned at reconstruction or end-of-life. "
                "Designing for material recovery (steel, aggregate) could offset demolition costs.",
            ))

        loan_init = _get("initial_stage", "economic", "time_cost_of_loan")
        if loan_init > 0 and construction > 0:
            loan_pct = loan_init / construction * 100
            findings.append((
                "●", "text",
                f"Financing cost over the loan period is <b>{loan_pct:.1f}%</b> of construction value "
                f"{c} {fmt_currency(loan_init, c, decimals=0, style='both')} - a relatively small component of total cost.",
            ))

        return findings


# ──────────────────────────────────────────────────────────────
# Main outputs page
# ──────────────────────────────────────────────────────────────


class OutputsPage(ScrollableForm):
    navigate_requested = Signal(str)
    calculation_completed = Signal()
    validate_requested = Signal()
    compare_requested = Signal(str)

    CALC_TIMEOUT_MS = 30_000

    @property
    def _has_results(self) -> bool:
        return self.__has_results

    @_has_results.setter
    def _has_results(self, value: bool):
        self.__has_results = value
        if not value:
            # results cleared (unlock, new run, issues, error): the Dev menu's timeline
            # windows of this project would show stale data, so close them
            TimelineWindow.close_for(self.window())

    def __init__(self, controller=None):
        super().__init__(controller=controller, chunk_name=CHUNK)
        self._pages = {}
        self._has_results = False
        self._calc_thread = None
        self._calc_worker = None
        self._timeout_timer = None
        self._elapsed_timer = None
        self._elapsed_secs = 0
        self._currency = ""
        self._current_status = "idle"
        self._status_args: dict = {}
        self.setStyleSheet(f"{type(self).__name__} {{ background-color: {get_token('window')}; }}")
        self._build_ui()
        theme_manager().theme_changed.connect(self._refresh_styles)

    # ── Layout construction ───────────────────────────────────

    def _build_ui(self):
        f = self.form

        # ── Permanent header row: title + action buttons ──────
        self._hdr_row = QWidget()
        self._hdr_row.setObjectName("resultsHeader")
        self._hdr_row.setStyleSheet(
            f"#resultsHeader {{"
            f"  background-color: {get_token('window')};"
            f"  border: none;"
            f"}}"
        )
        _hdr_h = QHBoxLayout(self._hdr_row)
        _hdr_h.setContentsMargins(0, SP1, 0, SP2)
        _hdr_h.setSpacing(SP3)

        self._header = QLabel("Results")
        self._header.setFont(_f(FS_DISP, FW_BOLD))
        _hdr_h.addWidget(self._header)
        _hdr_h.addStretch()

        if COMPARISON_MODE:
            self._ctx_btn_compare = QPushButton("Add to Comparison ↗")
            self._ctx_btn_compare.setFixedHeight(BTN_MD)
            self._ctx_btn_compare.setFont(_f(FS_MD, FW_MEDIUM))
            self._ctx_btn_compare.setProperty("variant", "outline")  # see main.qss
            self._ctx_btn_compare.setToolTip("Close project and add to the comparison workspace")
            self._ctx_btn_compare.setCursor(Qt.PointingHandCursor)
            self._ctx_btn_compare.setEnabled(False)
            self._ctx_btn_compare.setVisible(False)
            self._ctx_btn_compare.clicked.connect(self._on_compare_clicked)
            _hdr_h.addWidget(self._ctx_btn_compare)

        self._ctx_btn_pdf = QPushButton("Generate PDF Report")
        self._ctx_btn_pdf.setFixedHeight(BTN_MD)
        self._ctx_btn_pdf.setFont(_f(FS_MD, FW_MEDIUM))
        self._ctx_btn_pdf.setProperty("variant", "primary")  # see main.qss
        self._ctx_btn_pdf.setCursor(Qt.PointingHandCursor)
        self._ctx_btn_pdf.setEnabled(False)
        self._ctx_btn_pdf.setVisible(False)
        self._ctx_btn_pdf.clicked.connect(self._generate_pdf_report)
        _hdr_h.addWidget(self._ctx_btn_pdf)

        f.addRow(self._hdr_row)

        self._context_bar = self._make_context_bar()
        self._context_bar.setVisible(False)
        f.addRow(self._context_bar)
        self._update_context_bar()

        self.required_keys = build_form(self, OUTPUTS_FIELDS)

        self._btn_row = QWidget()
        btn_layout = QHBoxLayout(self._btn_row)
        btn_layout.setContentsMargins(0, SP3, 0, SP5)

        self.btn_calculate = QPushButton("Validate inputs")
        self.btn_calculate.setFixedHeight(BTN_LG)
        self.btn_calculate.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.btn_calculate.setFont(_f(FS_MD, FW_MEDIUM))
        self.btn_calculate.setProperty("variant", "primary")  # see main.qss
        self.btn_calculate.clicked.connect(self.validate_requested.emit)
        btn_layout.addWidget(self.btn_calculate)
        btn_layout.addStretch()
        f.addRow(self._btn_row)

        self._status_widget = QWidget()
        self._status_layout = QVBoxLayout(self._status_widget)
        self._status_layout.setContentsMargins(0, 0, 0, 0)
        self._status_layout.setSpacing(SP4)
        f.addRow(self._status_widget)

        self._show_idle()


    # ── Context breadcrumb bar ────────────────────────────────

    def _make_context_bar(self) -> QWidget:
        """Muted single-line context tag shown below the page title after analysis."""
        bar = QWidget()
        v = QVBoxLayout(bar)
        v.setContentsMargins(0, SP2, 0, 0)
        v.setSpacing(0)

        def _hr() -> QFrame:
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            line.setFixedHeight(1)
            line.setObjectName("contextRule")  # main.qss
            return line

        v.addWidget(_hr())

        inner = QWidget()
        h = QHBoxLayout(inner)
        h.setContentsMargins(0, SP2, 0, SP2)
        h.setSpacing(0)

        self._context_label = QLabel()
        self._context_label.setFont(_f(FS_SM, FW_MEDIUM))
        self._context_label.setObjectName("resultsContext")  # main.qss
        h.addWidget(self._context_label)
        h.addStretch()
        v.addWidget(inner)
        return bar

    def _update_context_bar(self):
        """Show context label and action buttons only after analysis completes successfully."""
        has_results = (
            bool(getattr(self, "_has_results", False))
            and getattr(self, "_current_status", "") == "calc_success"
            and bool(self._currency)
        )

        # ── Show / hide and enable / disable header action buttons ────
        self._ctx_btn_pdf.setVisible(has_results)
        self._ctx_btn_pdf.setEnabled(has_results)
        if hasattr(self, "_ctx_btn_compare"):
            self._ctx_btn_compare.setVisible(has_results)
            self._ctx_btn_compare.setEnabled(has_results)

        if not has_results:
            self._context_bar.setVisible(False)
            return

        # ── Populate context label ────────────────────────────
        project_name = "—"
        if self.controller:
            project_name = (
                getattr(self.controller, "active_display_name", None)
                or getattr(self.controller, "active_project_id", None)
                or "—"
            )

        ap = int(
            getattr(self, "_last_all_data", {})
            .get("bridge_data", {})
            .get("analysis_period", 0)
        )
        ap_str = f"{ap}-year analysis" if ap else ""

        parts = [p for p in (project_name, ap_str, self._currency) if p]
        self._context_label.setText("  ·  ".join(parts))
        self._context_bar.setVisible(True)


    # ── Theme refresh ─────────────────────────────────────────

    def _refresh_styles(self):
        self.setStyleSheet(f"{type(self).__name__} {{ background-color: {get_token('window')}; }}")
        if hasattr(self, "_hdr_row"):
            self._hdr_row.setStyleSheet(
                f"#resultsHeader {{"
                f"  background-color: {get_token('window')};"
                f"  border: none;"
                f"}}"
            )
        self._header.setFont(_f(FS_DISP, FW_BOLD))
        self._update_context_bar()
        s = self._current_status
        if s == "idle":
            self._show_idle()
        elif s == "issues":
            self.show_results(
                self._status_args["errors"], self._status_args["warnings"]
            )
        elif s == "success":
            self.show_success()
        elif s == "calc_error":
            self._show_calculation_error(
                self._status_args["error"], self._status_args.get("tb", "")
            )
        elif s == "calc_success" and hasattr(self, "_last_results"):
            self._show_calculation_success(self._last_results)

    # ── Status area helpers ───────────────────────────────────

    def _clear_status(self):
        while self._status_layout.count():
            item = self._status_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _set_inputs_visible(self, visible: bool):
        f = self.form
        for row in range(1, f.rowCount() - 1):
            for role in (
                QFormLayout.FieldRole,
                QFormLayout.SpanningRole,
                QFormLayout.LabelRole,
            ):
                item = f.itemAt(row, role)
                if item and item.widget():
                    w = item.widget()
                    if w is self._context_bar:   # managed solely by _update_context_bar
                        continue
                    w.setVisible(visible)

    def _inline_banner(self, text: str, token: str) -> QWidget:
        """Status banner with a coloured left strip."""
        outer = QWidget()
        h = QHBoxLayout(outer)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        strip = QFrame()
        strip.setFixedWidth(3)
        strip.setObjectName("bannerStrip")  # main.qss
        strip.setProperty("tone", token)
        h.addWidget(strip)

        inner = QFrame()
        v = QVBoxLayout(inner)
        v.setContentsMargins(SP3, SP2, SP3, SP2)
        lbl = QLabel(text)
        lbl.setFont(_f(FS_MD, FW_MEDIUM))
        lbl.setProperty("tone", token)
        v.addWidget(lbl)
        h.addWidget(inner, 1)

        return outer

    # ── State: idle ───────────────────────────────────────────

    def _show_idle(self):
        self._current_status = "idle"
        self._has_results = False
        self._clear_status()
        self._set_inputs_visible(True)
        self._update_context_bar()

        card = QFrame()
        card.setObjectName("idleCard")
        card.setStyleSheet(
            f"#idleCard {{"
            f"  background-color: {get_token('surface')};"
            f"  border-left: 3px solid {get_token('primary')};"
            f"  border-top: 1px solid {get_token('surface_mid')};"
            f"  border-right: 1px solid {get_token('surface_mid')};"
            f"  border-bottom: 1px solid {get_token('surface_mid')};"
            f"  border-radius: {RADIUS_LG}px;"
            f"}}"
        )
        card_v = QVBoxLayout(card)
        card_v.setContentsMargins(SP4, SP3, SP4, SP3)

        hint = QLabel(
            "Press Validate to check all input pages before running the "
            "life cycle cost calculation."
        )
        hint.setFont(_f(FS_MD))
        hint.setWordWrap(True)
        hint.setProperty("tone", "secondary")
        card_v.addWidget(hint)

        self._status_layout.addWidget(card)

    # ── State: calculating ────────────────────────────────────

    def _show_calculating(self):
        self._current_status = "calculating"
        self._has_results = False
        self._clear_status()
        self.btn_calculate.setEnabled(False)
        self._update_context_bar()

        container = QWidget()
        v = QVBoxLayout(container)
        v.setContentsMargins(SP4, SP4, SP4, SP4)
        v.setSpacing(SP3)

        h_row = QWidget()
        h = QHBoxLayout(h_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(SP2)

        status_lbl = QLabel("Running life cycle cost analysis…")
        status_lbl.setFont(_f(FS_MD, FW_MEDIUM))
        h.addWidget(status_lbl)
        h.addStretch()

        self._elapsed_label = QLabel("0 s")
        self._elapsed_label.setFont(_f(FS_SM))
        self._elapsed_label.setProperty("tone", "secondary")
        h.addWidget(self._elapsed_label)
        v.addWidget(h_row)

        activity_bar = QProgressBar()
        activity_bar.setRange(0, 0)
        activity_bar.setTextVisible(False)
        activity_bar.setFixedHeight(6)
        v.addWidget(activity_bar)

        self._status_layout.addWidget(container)

        self._elapsed_secs = 0
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._tick_elapsed)
        self._elapsed_timer.start()

        self._timeout_timer = QTimer(self)
        self._timeout_timer.setSingleShot(True)
        self._timeout_timer.setInterval(self.CALC_TIMEOUT_MS)
        self._timeout_timer.timeout.connect(self._on_calc_timeout)
        self._timeout_timer.start()

    def _tick_elapsed(self):
        self._elapsed_secs += 1
        if hasattr(self, "_elapsed_label"):
            self._elapsed_label.setText(f"{self._elapsed_secs} s")

    def _stop_timers(self):
        if self._timeout_timer:
            self._timeout_timer.stop()
            self._timeout_timer.deleteLater()
            self._timeout_timer = None
        if self._elapsed_timer:
            self._elapsed_timer.stop()
            self._elapsed_timer.deleteLater()
            self._elapsed_timer = None

    def _on_calc_timeout(self):
        self._stop_timers()
        if self._calc_worker:
            self._calc_worker.cancel()
        self._calc_worker = None  # a result that still arrives after the timeout is ignored
        self.btn_calculate.setEnabled(True)
        self._calculation_failed(
            Exception(
                "Analysis timed out — the calculation took longer than 30 seconds. "
                "Check your input data for unusually large values."
            ), ""
        )

    # ── State: validation issues ──────────────────────────────

    def show_results(self, all_errors: dict, all_warnings: dict):
        self._current_status = "issues"
        self._has_results = False
        self._status_args = {"errors": all_errors, "warnings": all_warnings}
        self._clear_status()
        self._set_inputs_visible(True)
        self._update_context_bar()

        if all_errors:
            self._status_layout.addWidget(
                self._inline_banner("Insufficient or Incorrect information; Fix the errors below", "danger")
            )
            for page, issues in all_errors.items():
                self._status_layout.addWidget(
                    _make_issue_card(page, issues, "error", self.navigate_requested.emit)
                )

        if all_warnings:
            self._status_layout.addWidget(
                self._inline_banner("Warnings - Review before proceeding", "warning")
            )
            for page, issues in all_warnings.items():
                self._status_layout.addWidget(
                    _make_issue_card(page, issues, "warning", self.navigate_requested.emit)
                )

        if not all_errors:
            run_btn = QPushButton("Run the Life Cycle Cost (LCC) analysis")
            run_btn.setFixedHeight(BTN_LG)
            run_btn.setProperty("variant", "primary")  # see main.qss
            run_btn.clicked.connect(self._on_proceed)
            self._status_layout.addWidget(run_btn)

        self._status_layout.addStretch()

    # ── State: validation passed ──────────────────────────────

    def show_success(self):
        self._current_status = "success"
        self._has_results = False
        self._clear_status()
        self._set_inputs_visible(True)
        self._update_context_bar()
        self._status_layout.addWidget(
            self._inline_banner(
                "All checks passed - calculation will start automatically", "success"
            )
        )
        self._status_layout.addStretch()

    # ── State: calculation error ──────────────────────────────

    @staticmethod
    def _extract_relevant_frame(tb: str) -> str:
        """Return the last traceback frame that belongs to project code (not site-packages)."""
        if not tb:
            return ""
        frames = []
        lines = tb.splitlines()
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("File ") and i + 1 < len(lines):
                if "site-packages" not in line and "lib\\python" not in line.lower():
                    frames.append(f"{stripped}\n    {lines[i + 1].strip()}")
        return frames[-1] if frames else ""

    def _show_calculation_error(self, error: Exception, tb: str = ""):
        self._current_status = "calc_error"
        self._has_results = False
        self._status_args = {"error": error, "tb": tb}
        self.btn_calculate.setEnabled(True)
        self._set_inputs_visible(True)
        self._clear_status()
        self._update_context_bar()

        card = QFrame()
        card.setObjectName("calcErrorCard")
        card.setStyleSheet(
            f"#calcErrorCard {{"
            f"  background-color: {get_token('surface')};"
            f"  border: 1px solid {get_token('surface_mid')};"
            f"  border-left: 4px solid {get_token('danger')};"
            f"  border-radius: {RADIUS_LG}px;"
            f"}}"
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(SP4, SP4, SP4, SP4)
        v.setSpacing(SP2)

        title_lbl = QLabel(f"Analysis Failed: {type(error).__name__}")
        title_lbl.setFont(_f(FS_MD, FW_SEMIBOLD))
        title_lbl.setProperty("tone", "danger")
        v.addWidget(title_lbl)

        full_msg = str(error).strip() or "An unknown error occurred."
        msg_lbl = QLabel(full_msg)
        msg_lbl.setFont(_f(FS_MD))
        msg_lbl.setWordWrap(True)
        msg_lbl.setProperty("tone", "secondary")
        v.addWidget(msg_lbl)

        relevant_frame = self._extract_relevant_frame(tb)
        if relevant_frame:
            frame_box = QFrame()
            frame_box.setObjectName("calcErrorFrame")  # main.qss
            fb_v = QVBoxLayout(frame_box)
            fb_v.setContentsMargins(SP3, SP2, SP3, SP2)

            origin_lbl = QLabel("Origin")
            origin_lbl.setFont(_f(FS_SM, FW_MEDIUM))
            origin_lbl.setObjectName("calcErrorOrigin")  # main.qss
            fb_v.addWidget(origin_lbl)

            frame_lbl = QLabel(relevant_frame)
            frame_lbl.setFont(QFont("Courier New", FS_SM))
            frame_lbl.setWordWrap(True)
            frame_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            frame_lbl.setProperty("tone", "danger")
            fb_v.addWidget(frame_lbl)
            v.addWidget(frame_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SP3)
        btn_row.setContentsMargins(0, SP2, 0, 0)

        retry_btn = QPushButton("Re-validate & Run")
        retry_btn.setFixedHeight(BTN_MD)
        retry_btn.setFont(_f(FS_MD, FW_MEDIUM))
        retry_btn.setProperty("variant", "primary")  # see main.qss
        retry_btn.clicked.connect(self.validate_requested.emit)
        btn_row.addWidget(retry_btn)

        dl_btn = QPushButton("Download Error Log")
        dl_btn.setFixedHeight(BTN_MD)
        dl_btn.setFont(_f(FS_MD, FW_MEDIUM))
        dl_btn.setProperty("variant", "danger-outline")  # see main.qss
        dl_btn.clicked.connect(lambda: self._download_error_log(error, tb))
        btn_row.addWidget(dl_btn)

        btn_row.addStretch()
        v.addLayout(btn_row)

        self._status_layout.addWidget(card)
        self._status_layout.addStretch()

    def _download_error_log(self, error: Exception, tb: str):
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        def write(path, _filter):
            lines = [
                f"3psLCCA Error Log",
                f"Generated : {datetime.datetime.now().isoformat()}",
                f"{'='*60}",
                f"",
                f"Error Type : {type(error).__name__}",
                f"Error      : {error}",
                f"",
                f"{'='*60}",
                f"Traceback",
                f"{'='*60}",
                tb or _tb_mod.format_exc() or "(no traceback available)",
                f"",
                f"{'='*60}",
                f"Input Data Snapshot",
                f"{'='*60}",
            ]

            all_data = getattr(self, "_last_all_data", None)
            if all_data:
                try:
                    lines.append(json.dumps(all_data, indent=2, default=str))
                except Exception as e:
                    lines.append(f"(could not serialise input data: {e})")
            else:
                lines.append("(no input data captured — error occurred before calculation started)")

            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))

        export_file(self, "Save Error Log", f"lcca_error_{ts}.txt",
                    "Text Files (*.txt);;All Files (*)", write)

    # ── State: calculation success ────────────────────────────

    def _show_calculation_success(self, results):
        self._current_status = "calc_success"
        self._has_results = True
        self.btn_calculate.setEnabled(True)
        self._set_inputs_visible(False)
        self._last_results = results
        self._clear_status()
        self._update_context_bar()   # reveal context bar + action buttons

        _bd = getattr(self, "_last_all_data", {}).get("bridge_data", {})
        _ap = int(_bd.get("analysis_period", 0))
        _yoc = int(_bd.get("year_of_construction", 0))

        sections = [
            lambda r: LCCSummaryCards(r, currency=self._currency,
                                      analysis_period=_ap, year_of_construction=_yoc,
                                      area=deck_area(_bd)),
            lambda r: _divider(),
            lambda r: _section_heading("Distribution of LCC"),
            lambda r: _section_description(
                "These charts illustrate the distribution of the total life cycle cost. The Sustainability Matrix disaggregates costs across the Economic, Environmental, and Social Pillars. The aggregation chart compares the relative weight of three life cycle phases: Initial Construction, the combined Use/Maintenance/Reconstruction stage, and the final End-of-Life phase."
            ),
            lambda r: LCCPieWidget(r, currency=self._currency),
            lambda r: _divider(),
            lambda r: AggregateChartWidget(r, currency=self._currency),
            lambda r: _divider(),
            lambda r: LCCDetailsSection(r, currency=self._currency),
            lambda r: _divider(),
            lambda r: LCCBreakdownSection(r, currency=self._currency),
        ]
        QTimer.singleShot(0, lambda: self._build_result_widgets(results, sections))

    def _build_result_widgets(self, results, sections):
        for factory in sections:
            try:
                widget = factory(results)
                if widget:
                    self._status_layout.addWidget(widget)
            except Exception as e:
                err = QLabel(f"Render error: {e}")
                err.setFont(_f(FS_MD, FW_NORMAL))
                err.setObjectName("renderError")  # main.qss
                self._status_layout.addWidget(err)

        scroll = self.layout.itemAt(0).widget()
        if scroll and hasattr(scroll, "verticalScrollBar"):
            scroll.verticalScrollBar().setValue(0)

    # ── Page wiring ───────────────────────────────────────────

    def register_pages(self, widget_map: dict):
        self._pages = {
            n: p
            for n, p in widget_map.items()
            if n != "Results" and hasattr(p, "validate")
        }

    # ── Validation & calculation ──────────────────────────────

    def run_validation(self):
        all_errors = {}
        all_warnings = {}

        def _record(key: str, res):
            if isinstance(res, dict):
                if res.get("errors"):
                    all_errors[key] = res["errors"]
                if res.get("warnings"):
                    all_warnings[key] = res["warnings"]
            else:
                status, issues = res
                if status == ValidationStatus.ERROR:
                    all_errors[key] = issues
                elif status == ValidationStatus.WARNING:
                    all_warnings[key] = issues

        for name, page in self._pages.items():
            if hasattr(page, "validate_tabs"):
                for tab_name, res in page.validate_tabs().items():
                    _record(f"{name} — {tab_name}", res)
            else:
                _record(name, page.validate())

        if all_errors or all_warnings:
            self.show_results(all_errors, all_warnings)
            self._save_state("issues", {"errors": all_errors, "warnings": all_warnings})
            if COMPARISON_MODE:
                self._destroy_comparison_cache()  # the last results no longer match the inputs
        else:
            self.show_success()
            self._save_state("success", {})
            self.run_calculation()

    def run_calculation(self):
        # the fingerprint of the inputs this run uses, saved with its results;
        # every edit on disk first, so it matches what a closed read sees
        self._input_fingerprint = None
        if COMPARISON_MODE and self.controller and self.controller.engine:
            self.controller.engine.force_sync()
            self._input_fingerprint = input_fingerprint(self.controller.engine.project_path)
        all_data = {}
        for name, page in self._pages.items():
            if hasattr(page, "get_data"):
                res = page.get_data()
                all_data[res["chunk"]] = res["data"]


        self._last_all_data = all_data
        self._currency = get_currency(self.controller)
        self._show_calculating()

        self._calc_thread = QThread(self)
        self._calc_worker = _LCCAWorker(all_data)
        self._calc_worker.moveToThread(self._calc_thread)

        self._calc_thread.started.connect(self._calc_worker.run)
        self._calc_worker.finished.connect(self._on_calc_finished)
        self._calc_worker.errored.connect(self._on_calc_errored)
        self._calc_worker.finished.connect(self._calc_thread.quit)
        self._calc_worker.errored.connect(self._calc_thread.quit)
        self._calc_thread.finished.connect(self._calc_thread.deleteLater)

        QTimer.singleShot(0, self._calc_thread.start)

    def _on_calc_finished(self, results, all_data, lcc_breakdown):
        if self._calc_worker is None or self.sender() is not self._calc_worker:
            return  # an older run (cleared by an unlock or a timeout, or replaced by a newer one;
                    # its sender() is not the current worker): don't show or re-lock
        self._stop_timers()
        self._has_results = True
        self._last_all_data = all_data
        self._last_lcc_breakdown = lcc_breakdown
        
        if COMPARISON_MODE:
            self._write_comparison_cache(results, all_data, lcc_breakdown)

        self._show_calculation_success(results)
        self.calculation_completed.emit()

    def _on_calc_errored(self, exc, tb):
        if self._calc_worker is None or self.sender() is not self._calc_worker:
            return  # an older run (cleared by an unlock, or replaced by a newer one)
        self._stop_timers()
        self._calculation_failed(exc, tb)

    def _calculation_failed(self, error: Exception, tb: str):
        """Shows the error and saves it; the last results no longer match the inputs."""
        self._show_calculation_error(error, tb)
        self._save_state("calc_error", {"error": str(error)})
        if COMPARISON_MODE:
            self._destroy_comparison_cache()

    # ── Toolbar / public API ──────────────────────────────────

    def reset_for_edit(self):
        self._stop_timers()  # a running calculation's timeout must not fire after this
        self._calc_worker = None  # and its result is ignored when it arrives (see _on_calc_finished)
        self._has_results = False
        self._currency = ""
        self._update_context_bar()   # disable buttons + hide context bar
        self._show_idle()
        self._save_state("idle", {})
        if COMPARISON_MODE:
            self._destroy_comparison_cache()

    def freeze(self, frozen: bool):
        self.btn_calculate.setEnabled(not frozen)
        freeze_form(OUTPUTS_FIELDS, self, frozen)

    def clear_validation(self):
        clear_field_styles(OUTPUTS_FIELDS, self)

    def validate(self):
        return validate_form(OUTPUTS_FIELDS, self, warn_rules=OUTPUTS_WARN_RULES)

    def get_export_data(self) -> dict | None:
        """Return all computed data for export, or None if no results exist yet."""
        if not self._has_results:
            return None
        return {
            "all_data": getattr(self, "_last_all_data", {}),
            "results": getattr(self, "_last_results", {}),
            "lcc_breakdown": getattr(self, "_last_lcc_breakdown", {}),
            "analysis_period": int(getattr(self, "_last_all_data", {}).get("bridge_data", {}).get("analysis_period", 0)),
            "currency": self._currency,
        }

    def _build_export_dict(self) -> dict:
        d = DataPreparer.build_export_dict(
            getattr(self, "_last_all_data", {}),
            getattr(self, "_last_lcc_breakdown", {}),
            getattr(self, "_last_results", {}),
        )
        if self.controller:
            d["project_name"] = (
                self.controller.active_display_name or self.controller.active_project_id
            )
        return d
    
    def _generate_pdf_report(self):
        dlg = ReportSectionDialog(
            export_dict=self._build_export_dict(),
            mode="lcca_v3",
            controller=self.controller,
            parent=self,
        )
        dlg.exec()


    def _on_proceed(self):
        self.run_calculation()

    def _on_compare_clicked(self):
        if self.controller and self.controller.active_project_id:
            self.compare_requested.emit(self.controller.active_project_id)

    def _write_comparison_cache(self, results: dict, all_data: dict, lcc_breakdown: dict):
        if self.controller:
            self.controller.save_chunk_data(CHUNK_COMPARISON, {
                "is_valid": True,
                "input_fingerprint": self._input_fingerprint,
                "currency": self._currency,
                "all_data": all_data,
                "lcc_breakdown": lcc_breakdown,
                "results": results,
            })
            if self.controller.engine:
                self.controller.engine.force_sync()
                self.controller.engine.write_user_meta("fit_for_comparison", True)

    def _destroy_comparison_cache(self):
        if self.controller and self.controller.engine:
            self.controller.delete_chunk(CHUNK_COMPARISON)
            self.controller.engine.write_user_meta("fit_for_comparison", False)

    def _save_state(self, status: str, data: dict):
        if self.controller and self.controller.engine:
            self.controller.engine.stage_update(
                chunk_name=self.chunk_name, data={"status": status, "data": data}
            )

    def on_refresh(self):
        if self.controller and self.controller.engine:
            state = get_chunk(self.controller, CHUNK)
            s = state.get("status", "idle")
            d = state.get("data", {})
            if s == "issues":
                self.show_results(d.get("errors", {}), d.get("warnings", {}))
            elif s == "success":
                self.show_success()
            else:
                self._show_idle()
