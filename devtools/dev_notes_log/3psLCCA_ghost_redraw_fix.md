# 3psLCCA — Shifted "ghost" copy of the page drawn over itself (Windows)

## Symptom

Windows only. Most visible at fractional display scaling (125%). It happened sometimes,
not always.

- **What appears:** a shifted, stale copy of the page is drawn over the live page, or a
  1px strip of old pixels is left at the edge of a scroll area.
- **When it appears:** after a theme switch, maximize/restore, or a move to another screen.
- **Where:** only pages that show a table card with a "•••" menu inside a scrollable form
  (Machinery/Equipment Emissions, Traffic Rerouting, Traffic Data). Pages without one, such
  as SCC Custom, were never affected.

### What it looked like (real app, before the fix)

Machinery/Equipment Emissions after a theme switch. A second, shifted copy of the page
(heading, dropdown and table) is drawn over the right half of the live page:

![Ghost copy on Machinery](ghost_redraw_fix/ghost_machinery_dark.png)

The same bug on each affected page, with the `PESTICIDE` debug overlay on. The overlay
outlines widget boxes; its orange "locked" rectangle is a leftover of the overlay and has
nothing to do with the bug.

| Page | Screenshot |
|---|---|
| Machinery/Equipment Emissions | ![](ghost_redraw_fix/ghost_machinery_outlined.png) |
| Traffic Rerouting Emissions | ![](ghost_redraw_fix/ghost_traffic_rerouting_outlined.png) |
| Traffic Data | ![](ghost_redraw_fix/ghost_traffic_data_outlined.png) |
| Social Cost of Carbon (no table card, not affected) | ![](ghost_redraw_fix/no_ghost_scc_outlined.png) |

## Root cause

`reapply()` (`gui/themes/__init__.py`) finishes by colouring the native title bar of
every entry in `app.topLevelWidgets()`. `apply_title_bar_color()` does this:

```python
hwnd = int(widget.winId())
```

**Hidden popups are in that list.** `topLevelWidgets()` also returns hidden popups that were
never shown: the table "•••" menus (`QMenu(card)` in `machinery_emissions.py` and
`traffic_emissions.py`), combo dropdowns, tooltips, and widgets detached with
`setParent(None)`.

**`winId()` makes the whole chain native.** Calling `winId()` forces Qt to create a real
Windows handle (HWND) for the widget. Once anything in a child chain is native, Qt makes its
parents and siblings native too. A live count in the real project window:

| Step | Native child widgets |
|---|---|
| Before the second theme switch | 0 |
| After it | 65 (stacked pages, top bar, menu bar, splitter, table cards and their children) |

**Native children leave stale pixels.** Normally Qt paints the whole window into one
back buffer and hands Windows a single surface. Native children are separate Windows
surfaces, and on maximize, resize or restyle Windows moves them on its own. It keeps their
old pixels until Qt repaints them. Two things here make those old pixels show:

- `ScrollableForm` (`components/base_widget.py`) marks the scroll area, its viewport and the
  content as `WA_TranslucentBackground`, which implies `WA_NoSystemBackground`. They are not
  cleared before painting.
- At 125% the edges round to fractional device pixels.

So an old copy of the page can stay visible at its old offset: the "ghost". It depends on
timing, which is why it is intermittent.

**Other reports of the same mechanism:**

- qwindowkit #256 / #258: Qt 6.11, Windows 11, 125%; stale strips from native child
  windows during maximize/resize.
- desktop-app/lib_ui #368: Windows preserves old client pixels on resize, so any area not
  repainted shows stale content.
- Qt docs: `WA_TranslucentBackground` implies `WA_NoSystemBackground`.

## Fix

At the top of `apply_title_bar_color()`, return unless the widget is a visible window or
dialog:

```python
if not widget.isVisible() or widget.windowType() not in (Qt.Window, Qt.Dialog):
    return
```

**Why it works:**

- Hidden popups are never given an HWND, so nothing in the window becomes native.
- Popups, menus and tooltips have no title bar, so skipping them loses nothing.
- Windows that are hidden during a theme switch are still coloured when they appear:
  `_TitleBarColorFilter` (`gui/main.py`) calls the same function on Show, after Qt has
  marked the window visible.

## Verification (Windows 11, DPR 1.25)

Each check compares the pixels on screen (`screen.grabWindow`) with a fresh render
(`widget.grab`).

| Check | Before the fix | After the fix |
|---|---|---|
| Real project window, Machinery page, 3 rounds of theme switch → maximize → restore: native child widgets | 65 from the 2nd theme switch on | 0 at every step |
| Stand-in window, Traffic page, 4 rounds of scroll / theme / maximize / restore | stale 1px strips | 0 differing pixels at all 25 steps |
| Stand-in window, Machinery page, same 4 rounds | stale 1px strips | 0 differing pixels, apart from the scrollbar handle end mid-resize |

The user confirmed that the ghost no longer appears in the real app.

### Screenshots

These come from the stand-in window: a sidebar, plus a tab holding the real `TrafficData`
page. They were taken after 3 rounds of theme switch, maximize and restore, then a scroll.

**Before the fix: stale strip.** Top: what Windows shows. The last text line is cut off
by a strip of old pixels left over from before the scroll. Bottom: a fresh render of the
same area.

![Stale strip before the fix](ghost_redraw_fix/before_stale_strip_zoom.png)

**Before the fix: diff map.** Red marks pixels where the screen differs from a fresh
render: the header and tab band, and a full-width stale line at the bottom of the scroll
area.

![Diff before the fix](ghost_redraw_fix/before_diff_traffic.png)

**After the fix:** the same steps give 0 differing pixels, so the diff map is all black.

![Diff after the fix](ghost_redraw_fix/after_diff_traffic.png)

Full captures of the same moment:
[before](ghost_redraw_fix/before_traffic_screen.png),
[after](ghost_redraw_fix/after_traffic_screen.png).

Ruled out along the way:

- `QT_NO_FAST_MOVE` / `QT_NO_FAST_SCROLL` (no effect).
- The `RoundPreferFloor` scale rounding policy (hid the 1px diffs in a test, but changed
  the app's scaling; not used).
- The progress bar `repaint()` in `busy_status.step()`: maximize does not call it.

## Keep in mind

- Never call `winId()` / `effectiveWinId()` on child widgets or hidden popups. That
  re-creates this bug.
- An audit found no other native-handle path in the app.
- Low-risk leftovers, not changed:
  - `_ComboItemStyle.drawComplexControl` (`gui/main.py`) changes dropdown window flags and
    calls `show()` during paint (once per combo).
  - `setParent(None)` orphans in `transport_emissions.py` and `manager.py` linger as hidden
    top-level widgets.
