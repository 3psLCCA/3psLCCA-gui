"""
gui/components/outputs/plots_helper/timeline_chart.py

Life cycle timeline of the last LCC analysis (Dev menu, separate window):
  Top    - one bar per bridge: construction, in service, demolition & disposal
  Bottom - one lane per use-stage activity, a mark at each year it happens

Everything comes from core's results["cash_flow"] (the schedule
and the cost per event) and the inputs core was given (DataPreparer).
"""

import gc

import matplotlib
import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

matplotlib.use("QtAgg")

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
except ImportError:
    from matplotlib.backends.backend_qt import FigureCanvasQTAgg

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolTip, QVBoxLayout, QWidget

from three_ps_lcca_gui.gui.theme import FONT_FAMILY, FS_SM, FW_MEDIUM, SP2
from three_ps_lcca_gui.gui.themes import get_state, get_token
from three_ps_lcca_gui.gui.styles import font as _f
from three_ps_lcca_gui.gui.components.utils.display_format import fmt_currency
from ..data_preparer import DataPreparer
from .plot_utils import register_ubuntu_fonts, ChartToolbar

register_ubuntu_fonts()
matplotlib.rcParams["font.family"] = FONT_FAMILY

DAYS_IN_YEAR = 365.2425
X_MARGIN_YEARS = 5  # x axis runs from base year - this to final year + this
BAR_HEIGHT = 0.6  # bridge bars: construction / demolition
SERVICE_HEIGHT = 0.8 * BAR_HEIGHT  # in service, lower so the construction / demolition ends show

# Use-stage lanes, top to bottom: (core activity, label, colour token)
LANES = [
    ("routine_inspection",          "Routine inspection",          "text_secondary"),
    ("periodic_maintenance",        "Periodic maintenance",        "success"),
    ("major_inspection",            "Major inspection",            "info"),
    ("major_repair",                "Major repair",                "danger"),
    ("bearing_replacement",         "Bearing replacement",         "warning"),
    ("expansion_joint_replacement", "Expansion joint replacement", "primary"),
]
LABELS = {
    "initial_construction": "Construction",
    "demolition": "Demolition & disposal",
    "reconstruction": "Reconstruction",
    "final_demolition": "Final demolition & disposal",
    **{a: lbl for a, lbl, _ in LANES},
}


def _timeline_data(results: dict, all_data: dict) -> dict:
    """Event years, cost per event and closure durations, from core's output and inputs."""
    bridge = all_data["bridge_data"]
    _, inp = DataPreparer.prepare_input(all_data)
    general = inp["general_parameters"]
    ap = general["analysis_period_years"]
    use = inp["use_stage"]

    cons = general["construction_period_months"] / 12
    dem = inp["end_of_life"]["demolition"]["duration_in_months"] / 12
    # Years the bridge is closed per event (None: not closed)
    closure = {
        "initial_construction": cons, "reconstruction": cons,
        "demolition": dem, "final_demolition": dem,
        "major_repair": use["major"]["repair"]["duration_in_months"] / 12,
        "bearing_replacement": use["replacement_of_bearings"]["duration_in_days"] / DAYS_IN_YEAR,
        "expansion_joint_replacement": use["replacement_of_expansion_joints"]["duration_in_days"] / DAYS_IN_YEAR,
    }

    cash_flow = results["cash_flow"]
    # activity -> cost per event at base-year prices; core gives every value signed
    # (a credit such as reuse or scrap is negative), so they just add up
    cost = {a: sum(items.values()) for a, items in cash_flow["all_components"].items()}

    events = {}  # activity -> [(year, pwf)]
    for y, e in cash_flow["years"].items():
        for a in e["activities"]:
            events.setdefault(a, []).append((float(y), e["pwf"]))

    starts = [0.0] + [y for y, _ in events.get("reconstruction", [])]
    ends = [y for y, _ in events.get("demolition", [])] + [y for y, _ in events.get("final_demolition", [])]
    return {
        "ap": ap, "year0": int(bridge.get("year_of_construction", 0)),
        "life": general["service_life_years"], "cons": cons, "dem": dem,
        "closure": closure, "cost": cost, "events": events,
        "bridges": list(zip(starts, sorted(ends))),
    }


class TimelinePlotter:
    """Two panels sharing the year axis. Pan/zoom come from the toolbar; hovering a bar or
    mark shows what happens, when and what it costs (artist.contains() hit-testing)."""

    def __init__(self, data: dict, currency: str):
        self.d = data
        self.currency = currency
        self.x0 = data["year0"]  # x axis is the calendar year (analysis year when unknown)
        self.fig = Figure(figsize=(11, 5.6), layout="constrained")
        self.fig.patch.set_alpha(0.0)
        self.ax_life, self.ax_act = self.fig.subplots(
            2, 1, sharex=True, gridspec_kw={"height_ratios": [1.1, 3]})
        self._targets = []  # (axes, artist, [tooltip text per element]) in hover priority order

    # ── text ──────────────────────────────────────────────────────────────

    def _year(self, t: float) -> str:
        return f"{self.x0 + t:g} (analysis year {t:g})" if self.x0 else f"year {t:g}"

    def _money(self, v: float) -> str:
        return fmt_currency(v, self.currency, decimals=2, style="short", use_short_suffix=False)

    def _event_text(self, activity: str, year: float, pwf: float) -> str:
        lines = [LABELS[activity], self._year(year)]
        c = self.d["cost"].get(activity)
        if c is not None:
            lines.append(f"{self._money(c)} per event (base-year prices)")
            lines.append(f"Present value {self._money(c * pwf)}")
        closed = self.d["closure"].get(activity)
        if closed:
            lines.append(f"Bridge closed {closed * DAYS_IN_YEAR:,.0f} days")
        return "\n".join(lines)

    # ── drawing ───────────────────────────────────────────────────────────

    def _hoverable(self, ax, artist, texts):
        self._targets.append((ax, artist, texts))

    def _style(self, ax, gc, tc, tc2):
        ax.set_facecolor("none")
        ax.spines[["top", "right"]].set_visible(False)
        ax.spines[["left", "bottom"]].set_edgecolor(gc)
        ax.tick_params(colors=tc2, labelsize=FS_SM)
        ax.grid(axis="x", color=gc, lw=0.6, alpha=0.6)
        ax.set_axisbelow(True)
        ax.axvline(self.x0 + self.d["ap"], color=tc, lw=1, ls="--")

    def setup_plot(self):
        d, x0 = self.d, self.x0
        tc, tc2, gc = get_token("text"), get_token("text_secondary"), get_token("surface_mid")
        c_init, c_use, c_end, c_bad = get_token("init-strong"), get_token("use"), get_token("end-strong"), get_token("danger")
        c_use_faint = to_rgba(c_use, get_state("pressed"))  # theme's faint-tint opacity
        ev = d["events"]
        for ax in (self.ax_life, self.ax_act):
            self._style(ax, gc, tc, tc2)

        # Top: one bar per bridge
        n = len(d["bridges"])
        names = ["Bridge 1"] + [f"Bridge {i + 1} (rebuilt)" for i in range(1, n)]
        for i, (start, end) in enumerate(d["bridges"]):
            y = n - 1 - i
            used = end - start - d["cons"]
            first, last = i == 0, i == n - 1
            act_s = "initial_construction" if first else "reconstruction"
            act_e = "final_demolition" if last else "demolition"
            pwf_s = 1.0 if first else dict(ev["reconstruction"])[start]
            pwf_e = dict(ev[act_e])[end]
            in_service = (f"{names[i]} in service\n{self._year(start + d['cons'])} to {self._year(end)}\n"
                          f"{used:g} of {d['life']:g} years of Design Life")
            # Short bars first: where bars touch, the one hit-tested first wins
            # In service is only a very faint fill, so the short construction / demolition stand out
            # (a 2 px edge widens the short bars; on the see-through fill it would show as a border)
            for left, width, color, lw, h, tip in (
                    (start, d["cons"], c_init, 2, BAR_HEIGHT, self._event_text(act_s, start, pwf_s)),
                    (end, d["dem"], c_end, 2, BAR_HEIGHT, self._event_text(act_e, end, pwf_e)),
                    (start + d["cons"], used, c_use_faint, 0, SERVICE_HEIGHT, in_service)):
                bar = self.ax_life.barh(y, width, left=x0 + left, height=h, color=color,
                                        edgecolor=color, linewidth=lw, zorder=3).patches[0]
                self._hoverable(self.ax_life, bar, [tip])
            if used < d["life"]:  # design life the bridge does not reach
                self.ax_life.barh(y, d["life"] - used, left=x0 + end, height=BAR_HEIGHT, fill=False,
                                  edgecolor=c_bad, lw=1, ls=(0, (3, 2)))
            self.ax_life.text(x0 + start + d["cons"] + used / 2, y,
                              f"in service {used:g} of {d['life']:g} yr design life" if used < d["life"]
                              else f"in service {used:g} yr",
                              ha="center", va="center", fontsize=FS_SM, color=tc, clip_on=True, zorder=4)
        self.ax_life.set_yticks(range(n), labels=names[::-1], color=tc, fontsize=FS_SM)
        self.ax_life.set_ylim(-0.6, n - 0.4)

        # Bottom: closures by construction and demolition, behind the lanes
        for start, end in d["bridges"]:
            self.ax_act.axvspan(x0 + start, x0 + start + d["cons"], color=c_init, lw=0)
            self.ax_act.axvspan(x0 + end, x0 + end + d["dem"], color=c_end, lw=0)

        # Bottom: one lane per use-stage activity
        m = len(LANES)
        for i, (a, _, token) in enumerate(LANES):
            y, color, pts = m - 1 - i, get_token(token), ev.get(a, [])
            if not pts:
                continue
            xs = [x0 + t for t, _ in pts]
            texts = [self._event_text(a, t, pwf) for t, pwf in pts]
            if d["closure"].get(a):  # drawn as long as the bridge is closed
                bars = self.ax_act.barh([y] * len(xs), [d["closure"][a]] * len(xs), left=xs, height=0.55,
                                        color=color, edgecolor=color, linewidth=2, zorder=3)
                for bar, text in zip(bars.patches, texts):
                    self._hoverable(self.ax_act, bar, [text])
            else:
                art = self.ax_act.scatter(xs, [y] * len(xs), s=18 if a != "routine_inspection" else 40,
                                          marker="o" if a != "routine_inspection" else "|",
                                          color=color, zorder=3)
                self._hoverable(self.ax_act, art, texts)
        self.ax_act.set_yticks(range(m), labels=[lbl for _, lbl, _ in LANES][::-1], color=tc, fontsize=FS_SM)
        self.ax_act.set_ylim(-0.7, m - 0.3)

        # Shared year axis: whole years only, ticks follow the zoom
        self.ax_act.set_xlim(x0 - X_MARGIN_YEARS, x0 + d["ap"] + X_MARGIN_YEARS)
        self.ax_act.xaxis.set_major_locator(MaxNLocator(integer=True))
        self.ax_act.ticklabel_format(axis="x", useOffset=False)
        self.ax_act.set_xlabel("Year" if x0 else "Analysis year", color=tc2, fontsize=FS_SM)

        self.fig.legend(
            handles=[Patch(fc=c_init, ec=c_init, label="Construction"),
                     Patch(fc=c_use_faint, lw=0, label="In service"),
                     Patch(fc=c_end, ec=c_end, label="Demolition & disposal"),
                     Patch(fill=False, ec=c_bad, ls="--", label="Design life not reached"),
                     Line2D([], [], color=tc, ls="--", label=f"End of analysis period ({d['ap']} yr)")],
            loc="outside upper center", ncol=5, frameon=False, fontsize=FS_SM, labelcolor=tc)
        return self.fig

    # ── hover ─────────────────────────────────────────────────────────────

    def enable_hover(self):
        """Hover shows the app's own QToolTip (styled in main.qss): sharp text, and the
        chart is never redrawn on mouse move."""
        self._tip = None  # text shown now
        self.fig.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.fig.canvas.mpl_connect("figure_leave_event", lambda _e: self._show(None, None))

    def _hit(self, event):
        """Tooltip text of the element under the mouse, else None."""
        for ax, artist, texts in self._targets:
            if event.inaxes is not ax:
                continue
            hit, info = artist.contains(event)
            if not hit:
                continue
            ind = info.get("ind")
            if ind is None or len(ind) == 0:  # a bar: one element
                return texts[0]
            if len(ind) > 1:  # scatter with several marks in range: the closest one
                xy = artist.get_offset_transform().transform(artist.get_offsets()[ind])
                ind = [ind[int(np.hypot(*(xy - (event.x, event.y)).T).argmin())]]
            return texts[ind[0]]
        return None

    def _on_move(self, event):
        self._show(event, self._hit(event) if event.inaxes else None)

    def _show(self, event, text):
        if text is None:
            if self._tip is not None:
                QToolTip.hideText()
                self._tip = None
            return
        if text == self._tip:
            return  # same element: leave the tooltip where it is
        self._tip = text
        QToolTip.showText(event.guiEvent.globalPosition().toPoint(), text, self.fig.canvas)


class TimelineWindow(QWidget):
    """Separate window (Dev menu) with the life cycle timeline of the last analysis."""

    _open: list["TimelineWindow"] = []  # every open timeline window, of every project window

    @classmethod
    def open(cls, results: dict, all_data: dict, currency: str, project: str, parent=None):
        """Open a timeline for this project window, replacing its previous one."""
        cls.close_for(parent)
        win = cls(results, all_data, currency, project, parent)
        cls._open.append(win)
        win.show()
        win.raise_()
        win.activateWindow()

    @classmethod
    def close_for(cls, parent):
        """Close every timeline window of this project window (e.g. when it is unlocked)."""
        # a project window that closes deletes its timelines without a closeEvent: drop those
        cls._open[:] = [w for w in cls._open if shiboken6.isValid(w)]
        for win in [w for w in cls._open if w.parent() is parent]:
            win.close()  # closeEvent removes it from _open

    @classmethod
    def rename_for(cls, parent, project: str):
        """Name the project anew in the title of this project window's timelines."""
        cls._open[:] = [w for w in cls._open if shiboken6.isValid(w)]
        for win in [w for w in cls._open if w.parent() is parent]:
            win.setWindowTitle(f"Life Cycle Timeline - {project}")

    @classmethod
    def _release(cls):
        """After a timeline window is deleted (closed, or with its project window): drop it and
        collect its matplotlib figure and canvas, which refer to each other."""
        cls._open[:] = [w for w in cls._open if shiboken6.isValid(w)]
        gc.collect()

    def __init__(self, results: dict, all_data: dict, currency: str, project: str, parent=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setObjectName("timelineWindow")  # main.qss
        # destroyed is sent before the C++ object is gone: release on the next loop pass
        # (the lambda holds no reference to this window)
        self.destroyed.connect(lambda: QTimer.singleShot(0, TimelineWindow._release))
        self.setWindowTitle(f"Life Cycle Timeline - {project}")  # several can be open: name the project
        self.resize(1200, 720)

        # the chart fills the whole window, with no card border, only a small inset;
        # the title bar names the project
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP2, SP2, SP2, SP2)
        lay.setSpacing(0)

        top_bar = QHBoxLayout()
        top_bar.addStretch()
        unit_lbl = QLabel(f"All values in {currency}")
        unit_lbl.setFont(_f(FS_SM, FW_MEDIUM))
        unit_lbl.setProperty("tone", "secondary")
        top_bar.addWidget(unit_lbl)
        lay.addLayout(top_bar)

        self.plotter = TimelinePlotter(_timeline_data(results, all_data), currency)
        canvas = FigureCanvasQTAgg(self.plotter.setup_plot())
        self.plotter.enable_hover()
        canvas.setObjectName("chartCanvas")  # main.qss
        lay.addWidget(canvas, 1)

        footer = QFrame()
        footer.setObjectName("chartFooter")  # main.qss
        footer_l = QHBoxLayout(footer)
        footer_l.setContentsMargins(0, 4, 0, 0)
        hint = QLabel("Hover on bars and marks to inspect each event")
        hint.setFont(_f(FS_SM))
        hint.setProperty("tone", "secondary")
        footer_l.addWidget(hint)
        footer_l.addStretch()
        footer_l.addWidget(ChartToolbar(canvas, self, "Life Cycle Timeline"))
        lay.addWidget(footer)

    def closeEvent(self, event):
        # WA_DeleteOnClose frees the C++ object; drop our reference so nothing touches it again
        if self in TimelineWindow._open:
            TimelineWindow._open.remove(self)
        QToolTip.hideText()
        super().closeEvent(event)