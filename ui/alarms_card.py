"""
================================================================
UI / ALARMS CARD - what is set to ring, where you can see it
================================================================
An alarm Das sets is rung by Windows' notification scheduler, not the Clock
app, so it never shows in the Clock app's list. "No alarms were set", said
about one that was, came from exactly that: there was nowhere to look. This
card, in the sidebar, lists the alarms, reminders and timers still to ring --
read from Windows' own schedule -- each with a button to cancel it, and hides
itself when there are none.

Reading the schedule runs PowerShell (about a second), so it happens on a
worker thread: after every turn, and once a minute so rung ones drop off.
"""
import datetime as dt

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ui import widgets, workers
from ui.widgets import label

MOST_SHOWN = 4


def when_text(at, now=None):
    """'4:00 PM today', '7:30 AM tomorrow', '9:00 AM Fri 25 Dec'."""
    now = now or dt.datetime.now()
    clock = at.strftime("%I:%M %p").lstrip("0")
    days = (at.date() - now.date()).days
    if days == 0:
        return f"{clock} today"
    if days == 1:
        return f"{clock} tomorrow"
    if 1 < days < 7:
        return f"{clock} {at:%A}"
    return f"{clock} {at:%a} {at.day} {at:%b}"


class AlarmsCard(QFrame):
    notice = pyqtSignal(str, str)            # text, tone -- for the window's toasts

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("card", "flat")
        self.setObjectName("AlarmsCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 8, 8)
        layout.setSpacing(4)
        layout.addWidget(widgets.eyebrow_label("Coming up"))
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        layout.addLayout(self.rows)
        self._busy = False
        self.hide()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(60_000)

    # ---- reading -----------------------------------------------------------------
    def refresh(self):
        import registry
        listing = registry.FUNCTIONS.get("list_alarms")
        if listing is None:                  # the alarms plugin is off or not approved yet
            self.hide()
            return
        if self._busy:
            return
        self._busy = True
        workers.run(listing, on_done=self._show, on_failed=self._failed)

    def _failed(self, _why):
        self._busy = False

    def _show(self, outcome):
        self._busy = False
        alarms = list((getattr(outcome, "data", None) or {}).get("alarms") or [])
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for alarm in alarms[:MOST_SHOWN]:
            self.rows.addWidget(self._row(alarm))
        if len(alarms) > MOST_SHOWN:
            self.rows.addWidget(label(f"and {len(alarms) - MOST_SHOWN} more -- ask "
                                      f"'what alarms do I have'", "caption"))
        self.setVisible(bool(alarms))

    def _row(self, alarm):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        try:
            at = dt.datetime.fromisoformat(alarm["at"])
            text = f"{alarm['kind'].title()} · {when_text(at)}"
        except Exception:
            text = str(alarm.get("kind", "alarm")).title()
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(widgets.ElidedLabel(text, "caption"))
        if alarm.get("label"):
            words.addWidget(widgets.ElidedLabel(str(alarm["label"]), "eyebrow"))
        line.addLayout(words, 1)
        cancel = widgets.IconButton("close", f"Cancel this {alarm.get('kind', 'alarm')}",
                                    size=24, on_click=lambda a=alarm: self._cancel(a))
        line.addWidget(cancel, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    # ---- cancelling ----------------------------------------------------------------
    def _cancel(self, alarm):
        import registry
        cancel = registry.FUNCTIONS.get("cancel_alarm")
        if cancel is None:
            return

        def done(outcome):
            ok = getattr(outcome, "ok", True)
            self.notice.emit(str(outcome), "success" if ok else "warning")
            self.refresh()

        workers.run(lambda: cancel(which=alarm["id"]), on_done=done,
                    on_failed=lambda why: self.notice.emit(why, "warning"))
