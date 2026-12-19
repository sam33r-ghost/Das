"""
================================================================
UI / ISLAND - a small black bar at the top of the screen
================================================================
Das without its window. At rest the island is a short black notch hanging
from the top edge of the main screen: Das's spark on the left and a dot on
the right that says what it is doing (green ready, cyan thinking, red
listening, violet speaking, amber needs you).

While a job runs it widens to show the step running now; when the answer comes
it shows its first line for a few seconds. Point at it (or click it, if
Settings > Island says so) and it opens into a card with two tabs, and it
reopens on the tab you used last:

    Ask        type or hold the mic to talk; the last question and answer
    Activity   every step of the job running now -- working, done, failed,
               or waiting for you -- with the time each took

and two buttons beside them: open Das's window, and open its settings.

The island is its own top-level window (frameless, always on top, never in
the taskbar, shown without taking focus). It is always black, whatever the
window's theme, so it reads as part of the screen's edge. It hides while a
full-screen app -- a game, a video, a slideshow -- is in front on its screen.

It owns nothing: what is typed or said goes to the window's Session through
signals, and the window tells it the state, the steps and the answer, so the
island and the chat always agree.
"""
import sys

from PyQt6.QtCore import (Qt, QTimer, QRect, QRectF, QVariantAnimation, QEasingCurve,
                          pyqtSignal, QSize)
from PyQt6.QtGui import QPainter, QPainterPath, QColor, QGuiApplication, QCursor, QPen
from PyQt6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QLineEdit,
                             QPushButton, QStackedWidget, QScrollArea, QFrame, QSizePolicy)

import prefs
from ui import theme, icons
from ui.text import pretty_name, args_summary, short_result, clean_text_for_ui

# The island's own colours: it is black in every theme.
INK = {
    "body": "#000000", "edge": "rgba(255, 255, 255, 0.07)", "field": "#16161A",
    "field_border": "#26262C", "tile": "#111114", "text": "#F5F5F7", "muted": "#9C9CA6",
    "dim": "#5E5E68", "accent": "#5CC8FF", "accent_text": "#00131F",
    "success": "#34D399", "warning": "#FBBF24", "danger": "#F87171", "info": "#A78BFA",
}
TONES = {"success": INK["success"], "accent": INK["accent"], "danger": INK["danger"],
         "info": INK["info"], "warning": INK["warning"], "neutral": INK["muted"]}

EAR = 10                  # the concave curve where the island meets the screen edge
BAR_H = 34                # height at rest
IDLE_W = 176              # width at rest with nothing to say
WIDE_W = 420              # width while saying what it is doing
OPEN_W, OPEN_H = 580, 320
FLASH_MS = 6000           # how long the first line of an answer stays on the bar

_STYLE = f"""
#Island QWidget {{ color: {INK['text']}; font-family: "{theme.FONT_TEXT}"; font-size: 13px;
    background: transparent; }}
#Island QLabel[ink="muted"] {{ color: {INK['muted']}; font-size: 12px; }}
#Island QLabel[ink="dim"] {{ color: {INK['dim']}; font-size: 12px; }}
#Island QLabel[ink="mono"] {{ color: {INK['muted']}; font-family: "{theme.FONT_MONO}";
    font-size: 11px; }}
#Island QLabel[ink="bar"] {{ color: {INK['text']}; font-size: 12px; font-weight: 600; }}
#Island QLabel[ink="title"] {{ font-size: 13px; font-weight: 600; }}
#Island QLabel[ink="big"] {{ font-size: 17px; font-weight: 700; }}
#Island QLineEdit {{ background: {INK['field']}; border: 1px solid {INK['field_border']};
    border-radius: 17px; padding: 7px 14px; color: {INK['text']};
    selection-background-color: #1D4F69; }}
#Island QLineEdit:focus {{ border-color: {INK['accent']}; }}
#Island QPushButton {{ background: transparent; border: none; color: {INK['muted']};
    font-family: "{theme.FONT_ICONS}"; font-size: 15px; border-radius: 15px; padding: 0; }}
#Island QPushButton:hover {{ color: {INK['text']}; background: {INK['field']}; }}
#Island QPushButton[ink="send"] {{ background: {INK['text']}; color: #000000; }}
#Island QPushButton[ink="send"]:hover {{ background: #FFFFFF; }}
#Island QPushButton[ink="live"] {{ background: {INK['danger']}; color: #000000; }}
#Island QPushButton[ink="text"] {{ font-family: "{theme.FONT_TEXT}"; font-size: 12px;
    font-weight: 600; padding: 2px 8px; }}
#Island QScrollArea, #Island QScrollArea > QWidget > QWidget {{ background: transparent;
    border: none; }}
#Island QScrollBar:vertical {{ background: transparent; width: 6px; }}
#Island QScrollBar::handle:vertical {{ background: #2A2A31; border-radius: 3px; min-height: 24px; }}
#Island QScrollBar::add-line, #Island QScrollBar::sub-line {{ height: 0; }}
"""


def _label(text="", ink=None, wrap=False):
    widget = QLabel(text)
    if ink:
        widget.setProperty("ink", ink)
    widget.setWordWrap(wrap)
    return widget


def _icon_button(name, tooltip, size=30, ink=None):
    button = QPushButton(icons.glyph(name))
    button.setToolTip(tooltip)
    button.setFixedSize(size, size)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if ink:
        button.setProperty("ink", ink)
    return button


def _restyle(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class _Pulse(QWidget):
    """The state dot. It breathes while Das is working."""

    def __init__(self, size=8, parent=None):
        super().__init__(parent)
        self.setFixedSize(size + 6, size + 6)
        self._size = size
        self._colour = QColor(INK["success"])
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)

    def set_tone(self, tone, breathing=False):
        self._colour = QColor(TONES.get(tone, tone))
        if breathing and not self._timer.isActive():
            self._timer.start()
        elif not breathing:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.06) % 2.0
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        centre = QRectF(self.rect()).center()
        if self._timer.isActive():
            glow = QColor(self._colour)
            wave = self._phase if self._phase < 1 else 2 - self._phase
            glow.setAlphaF(0.15 + 0.35 * wave)
            radius = self._size / 2 + 3 * wave
            painter.setBrush(glow)
            painter.drawEllipse(centre, radius, radius)
        painter.setBrush(self._colour)
        painter.drawEllipse(centre, self._size / 2, self._size / 2)
        painter.end()


class _Spark(QWidget):
    """Das's spark on its own, small, for the bar."""

    def __init__(self, size=16, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        icons.paint_mark(painter, self.width(), "#1C1C22", "#0B0B0E", INK["accent"], radius=0.3)
        painter.end()


class _Tab(QPushButton):
    """An icon in the tab row; the chosen one is white with a small dot under it."""

    def __init__(self, glyph, tooltip):
        super().__init__(icons.glyph(glyph))
        self.setCheckable(True)
        self.setToolTip(tooltip)
        self.setFixedSize(36, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.isChecked():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(INK["accent"]))
            painter.drawEllipse(QRectF(self.width() / 2 - 2, self.height() - 5, 4, 4))
            painter.end()


class _Count(QLabel):
    """A pill: a coloured dot and 'n working'."""

    def __init__(self, tone, words):
        super().__init__()
        self.tone, self.words = tone, words
        colour = QColor(TONES[tone])
        self.setStyleSheet(
            f"background: rgba({colour.red()}, {colour.green()}, {colour.blue()}, 0.16);"
            f"color: {TONES[tone]}; border-radius: 11px; padding: 3px 10px;"
            f"font-size: 12px; font-weight: 600;")
        self.set(0)

    def set(self, count):
        self.setText(f"●  {count} {self.words}")
        self.setVisible(count > 0)


# status -> (glyph, tone, words)
_STEP_LOOK = {
    "working": ("bolt", "accent", "Working"),
    "pending": ("pending", "neutral", "Waiting"),
    "done": ("check", "success", "Done"),
    "failed": ("close", "danger", "Did not work"),
    "needs": ("warning", "warning", "Needs you"),
    "skipped": ("right", "neutral", "Skipped"),
}
_TASK_STATUS = {"running": "working", "pending": "pending", "done": "done",
                "failed": "failed", "skipped": "skipped", "replaced": "skipped"}


class _StepRow(QFrame):
    """One step: a tile with its state, what it is, a detail line, the time taken."""

    def __init__(self, title, detail=""):
        super().__init__()
        self.status = "working"
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(10)
        self.tile = QLabel()
        self.tile.setFixedSize(30, 30)
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.tile)
        text = QVBoxLayout()
        text.setSpacing(1)
        self.title = _label(title, "title")
        self.detail = _label("", "muted")
        text.addWidget(self.title)
        text.addWidget(self.detail)
        row.addLayout(text, 1)
        self.time = _label("", "mono")
        row.addWidget(self.time)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set(self.status, detail)

    def set(self, status, detail=None, seconds=None):
        self.status = status
        glyph, tone, words = _STEP_LOOK.get(status, _STEP_LOOK["working"])
        colour = TONES[tone]
        self.tile.setText(icons.glyph(glyph))
        self.tile.setStyleSheet(
            f"background: {INK['tile']}; border: 1.5px solid {colour}; border-radius: 9px;"
            f"color: {colour}; font-family: '{theme.FONT_ICONS}'; font-size: 13px;")
        if detail is not None:
            self.detail.setText(short_result(detail, 90) or words)
        if seconds is not None:
            self.time.setText(f"{seconds:.1f}s")
        live = status in ("working", "needs")
        self.setStyleSheet(
            "_StepRow { background: %s; border-radius: 12px; border: 1px solid %s; }"
            % (INK["field"] if live else "transparent",
               TONES[tone] if status == "needs" else "transparent"))


class Island(QWidget):
    submitted = pyqtSignal(str)
    stop_clicked = pyqtSignal()
    mic_held = pyqtSignal()
    mic_released = pyqtSignal()
    open_window = pyqtSignal(str)          # a page key for MainWindow.go, or ""

    def __init__(self, name="Das", hotkey="ctrl+b", parent=None):
        super().__init__(parent, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setObjectName("Island")
        self.setStyleSheet(_STYLE)
        self.setWindowTitle(f"{name} island")
        self.name = name
        self.hotkey = hotkey
        self.expanded = False
        self.busy = False
        self.listening = False
        self.state = ("Ready", "success")
        self.status_text = ""
        self.flash_text = ""
        self.flash_tone = "success"
        self.steps = {}                    # key -> _StepRow
        self._suppressed = False           # a full-screen app is in front
        self._enabled = True

        self.bar = self._build_bar()
        self.panel = self._build_panel()
        self.bar.setParent(self)
        self.panel.setParent(self)
        self.panel.hide()

        self.animation = QVariantAnimation(self)
        self.animation.setDuration(220)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.setGeometry)
        self.animation.finished.connect(self._settled)

        self.hover_timer = QTimer(self, singleShot=True, interval=140)
        self.hover_timer.timeout.connect(self.expand)
        self.leave_timer = QTimer(self, singleShot=True, interval=450)
        self.leave_timer.timeout.connect(self._maybe_collapse)
        self.flash_timer = QTimer(self, singleShot=True, interval=FLASH_MS)
        self.flash_timer.timeout.connect(self._end_flash)
        self.fullscreen_timer = QTimer(self, interval=1500)
        self.fullscreen_timer.timeout.connect(self._check_fullscreen)
        self._show_tab(prefs.get("island.tab", "ask"))
        self._refresh_bar()

    # ================================================================
    # BUILDING
    # ================================================================
    def _build_bar(self):
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(_Spark(16))
        self.bar_text = _label("", "bar")
        self.bar_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.bar_text, 1)
        self.dot = _Pulse(8)
        row.addWidget(self.dot)
        return bar

    def _build_panel(self):
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(18, 6, 18, 16)
        column.setSpacing(10)

        tabs = QHBoxLayout()
        tabs.setSpacing(2)
        tabs.addStretch(1)
        self.tabs = {"ask": _Tab("chat", "Ask"), "activity": _Tab("steps", "What Das is doing")}
        for key, tab in self.tabs.items():
            tab.clicked.connect(lambda _c=False, k=key: self._show_tab(k, remember=True))
            tabs.addWidget(tab)
        line = QFrame()
        line.setFixedSize(1, 16)
        line.setStyleSheet("background: #2A2A31;")
        tabs.addSpacing(6)
        tabs.addWidget(line)
        tabs.addSpacing(6)
        window = _icon_button("external", "Open Das's window", 34)
        window.clicked.connect(lambda: self._open(""))
        tabs.addWidget(window)
        settings = _icon_button("settings", "Island settings", 34)
        settings.clicked.connect(lambda: self._open("settings/island"))
        tabs.addWidget(settings)
        tabs.addStretch(1)
        column.addLayout(tabs)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_ask())
        self.pages.addWidget(self._build_activity())
        column.addWidget(self.pages, 1)
        return panel

    def _build_ask(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)

        self.exchange = QScrollArea()
        self.exchange.setWidgetResizable(True)
        self.exchange.setFrameShape(QFrame.Shape.NoFrame)
        self.exchange.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        words = QVBoxLayout(holder)
        words.setContentsMargins(4, 0, 4, 0)
        words.setSpacing(6)
        self.welcome = _label(f"Ask {self.name} anything", "big")
        self.hint = _label("", "muted", wrap=True)
        self.you = _label("", "muted", wrap=True)
        self.reply = _label("", wrap=True)
        self.reply.setTextFormat(Qt.TextFormat.MarkdownText)
        self.reply.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.reply.setOpenExternalLinks(True)
        for widget in (self.welcome, self.hint, self.you, self.reply):
            words.addWidget(widget)
        words.addStretch(1)
        self.you.hide()
        self.reply.hide()
        self.exchange.setWidget(holder)
        column.addWidget(self.exchange, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.input = QLineEdit()
        self.input.setPlaceholderText(f"Ask {self.name}…")
        self.input.returnPressed.connect(self._submit)
        row.addWidget(self.input, 1)
        self.mic = _icon_button("mic", "Hold to talk", 34)
        self.mic.pressed.connect(self.mic_held.emit)
        self.mic.released.connect(self.mic_released.emit)
        row.addWidget(self.mic)
        self.send = _icon_button("send", "Send", 34, ink="send")
        self.send.clicked.connect(self._send_or_stop)
        row.addWidget(self.send)
        column.addLayout(row)
        self._refresh_hint()
        return page

    def _build_activity(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        counts = QHBoxLayout()
        counts.setSpacing(6)
        self.counts = {"needs": _Count("warning", "needs you"),
                       "working": _Count("accent", "working"),
                       "done": _Count("success", "done"),
                       "failed": _Count("danger", "did not work")}
        for pill in self.counts.values():
            counts.addWidget(pill)
        counts.addStretch(1)
        clear = QPushButton("Clear")
        clear.setProperty("ink", "text")
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        clear.clicked.connect(self.clear_activity)
        counts.addWidget(clear)
        column.addLayout(counts)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.step_list = QVBoxLayout(holder)
        self.step_list.setContentsMargins(0, 0, 0, 0)
        self.step_list.setSpacing(4)
        self.nothing = _label("Nothing running. The steps of the next job show up here.",
                              "muted", wrap=True)
        self.step_list.addWidget(self.nothing)
        self.step_list.addStretch(1)
        scroll.setWidget(holder)
        column.addWidget(scroll, 1)
        return page

    # ================================================================
    # WHAT THE WINDOW TELLS IT
    # ================================================================
    def set_name(self, name):
        self.name = name or "Das"
        self.welcome.setText(f"Ask {self.name} anything")
        self.input.setPlaceholderText(f"Ask {self.name}…")

    def set_hotkey(self, hotkey):
        self.hotkey = hotkey
        self._refresh_hint()

    def set_state(self, text, tone):
        self.state = (text, tone)
        self._refresh_bar()

    def set_busy(self, busy):
        self.busy = busy
        self.send.setText(icons.glyph("stop" if busy else "send"))
        self.send.setToolTip("Stop" if busy else "Send")
        if not busy:
            self.status_text = ""
        self._refresh_bar()

    def set_listening(self, listening):
        self.listening = listening
        self.mic.setProperty("ink", "live" if listening else None)
        _restyle(self.mic)
        self._refresh_bar()

    def set_status(self, text):
        self.status_text = str(text or "")
        self._refresh_bar()

    def begin(self, text):
        """A new question, from the window or from here."""
        self._end_flash()
        self.clear_activity()
        self.welcome.hide()
        self.hint.hide()
        self.you.setText(f"You · {text}")
        self.you.show()
        self.reply.setText("Thinking…")
        self.reply.setProperty("ink", "dim")
        _restyle(self.reply)
        self.reply.show()

    def finish(self, reply, error=False):
        text = clean_text_for_ui(reply or "") or "Done."
        self.reply.setText(text.replace("\n", "  \n"))       # Markdown: keep each line break
        self.reply.setProperty("ink", None)
        _restyle(self.reply)
        first = next((line.strip() for line in text.splitlines() if line.strip()), "Done.")
        first = first.replace("**", "").replace("__", "").replace("`", "").lstrip("#>-* ")
        self._flash(first, "danger" if error else "success")

    def needs_you(self, title, detail=""):
        row = self._row(f"needs-{len(self.steps)}", title, detail)
        row.set("needs", detail)
        self._recount()
        self._flash(f"Needs you · {title}", "warning")

    def step_started(self, call_id, name, args):
        self._row(f"tool-{call_id}", pretty_name(name), args_summary(args, 40))
        self.status_text = f"Using {pretty_name(name).lower()}…"
        self._recount()
        self._refresh_bar()

    def step_finished(self, call_id, name, result, seconds, ok, _trace=None):
        row = self._row(f"tool-{call_id}", pretty_name(name))
        row.set("done" if ok else "failed", result, seconds)
        self._recount()

    def task_event(self, kind, payload):
        payload = payload or {}
        if kind in ("step", "attempt") and payload.get("number"):
            key = f"task-{payload.get('number')}"
            row = self._row(key, payload.get("goal") or f"Step {payload.get('number')}")
            attempts = payload.get("attempts") or []
            detail = attempts[-1].get("tool", "") if attempts else ""
            row.set(_TASK_STATUS.get(payload.get("status"), "working"),
                    pretty_name(detail) if detail else None)
            self._recount()
        elif payload.get("question") and payload.get("status") == "needs_input":
            self.needs_you("Das has a question", payload["question"])

    def clear_activity(self):
        for row in self.steps.values():
            row.deleteLater()
        self.steps = {}
        self.nothing.show()
        self._recount()

    # ================================================================
    # SHOWING, OPENING AND CLOSING
    # ================================================================
    def apply_prefs(self):
        self._enabled = bool(prefs.get("island.enabled", True))
        if prefs.get("island.hide_fullscreen", True) and sys.platform == "win32":
            self.fullscreen_timer.start()
        else:
            self.fullscreen_timer.stop()
            self._suppressed = False
        self._refresh_bar()
        self._place(animate=False)
        self.setVisible(self._enabled and not self._suppressed)

    def expand(self):
        if self.expanded:
            return
        self.expanded = True
        self.hover_timer.stop()
        self.bar.hide()
        self._place()

    def collapse(self):
        if not self.expanded:
            return
        was_active = self.isActiveWindow()
        self.expanded = False
        self.panel.hide()
        self.input.clearFocus()
        self._place()
        if was_active:
            # Whatever the user types next belongs to the window they were in.
            try:
                import windowfocus
                windowfocus.ensure_external_focus(settle=0)
            except Exception:
                pass

    def shutdown(self):
        self.fullscreen_timer.stop()
        self.close()

    def _pinned(self):
        return self.listening or (self.input.hasFocus() and bool(self.input.text().strip()))

    def _maybe_collapse(self):
        if self.geometry().contains(QCursor.pos()) or self._pinned():
            return
        self.collapse()

    def _open(self, key):
        self.collapse()
        self.open_window.emit(key)

    def _show_tab(self, key, remember=False):
        key = key if key in self.tabs else "ask"
        for name, tab in self.tabs.items():
            tab.setChecked(name == key)
        self.pages.setCurrentIndex(0 if key == "ask" else 1)
        if remember:
            prefs.set("island.tab", key)
        if key == "ask" and self.expanded:
            self.input.setFocus()

    # ---- geometry ----------------------------------------------------------------
    def _target(self):
        screen = QGuiApplication.primaryScreen()
        area = screen.geometry() if screen else QRect(0, 0, 1920, 1080)
        if self.expanded:
            width, height = OPEN_W, OPEN_H
        else:
            width, height = (WIDE_W if self._has_words() else IDLE_W), BAR_H
        width += 2 * EAR
        where = prefs.get("island.position", "centre")
        if where == "left":
            x = area.left() + 32
        elif where == "right":
            x = area.right() - width - 32
        else:
            x = area.left() + (area.width() - width) // 2
        return QRect(x, area.top(), width, height)

    def _place(self, animate=True):
        target = self._target()
        self.animation.stop()
        if not animate or not self.isVisible() or self.geometry() == target:
            self.setGeometry(target)
            self._settled()
            return
        self.animation.setStartValue(self.geometry())
        self.animation.setEndValue(target)
        self.animation.start()

    def _settled(self):
        if self.expanded:
            self.panel.show()
            self.bar.hide()
            if self.pages.currentIndex() == 0 and self.isActiveWindow():
                self.input.setFocus()
        else:
            self.panel.hide()
            self.bar.show()
        self._lay_out()

    def _lay_out(self):
        inner = self.rect().adjusted(EAR, 0, -EAR, 0)
        self.panel.setGeometry(inner)
        self.bar.setGeometry(inner.adjusted(12, 0, -10, 0))

    def resizeEvent(self, event):  # noqa: N802
        self._lay_out()
        super().resizeEvent(event)

    # ---- the bar -------------------------------------------------------------------
    def _has_words(self):
        if not prefs.get("island.activity", True):
            return bool(self.flash_text) and self.flash_tone == "warning"
        return bool(self.busy or self.listening or self.flash_text
                    or self.state[0] in ("Speaking", "Listening"))

    def _refresh_bar(self):
        text, tone = self.state
        if self.flash_text and not self.busy:
            words, tone = self.flash_text, self.flash_tone
        elif self.listening:
            words, tone = "Listening…", "danger"
        elif self.busy:
            words = self.status_text or "Thinking…"
        elif text == "Speaking":
            words = "Speaking"
        else:
            words = ""
        metrics = self.bar_text.fontMetrics()
        room = max(40, WIDE_W - 70)
        self.bar_text.setText(metrics.elidedText(words, Qt.TextElideMode.ElideRight, room))
        self.bar_text.setVisible(self._has_words())
        self.dot.set_tone(tone, breathing=self.busy or self.listening)
        if not self.expanded:
            self._place()

    def _flash(self, text, tone):
        self.flash_text, self.flash_tone = text, tone
        self.flash_timer.start()
        self._refresh_bar()

    def _end_flash(self):
        self.flash_timer.stop()
        if self.flash_text:
            self.flash_text = ""
            self._refresh_bar()

    def _refresh_hint(self):
        self.hint.setText(f"Type below, or hold {self.hotkey.upper()} anywhere and talk."
                          if self.hotkey else "Type below, or hold the mic and talk.")

    # ---- steps ---------------------------------------------------------------------
    def _row(self, key, title, detail=""):
        row = self.steps.get(key)
        if row is None:
            row = _StepRow(title, detail)
            self.steps[key] = row
            self.nothing.hide()
            self.step_list.insertWidget(0, row)          # newest first
        elif title:
            row.title.setText(title)
        return row

    def _recount(self):
        tally = {key: 0 for key in self.counts}
        for row in self.steps.values():
            if row.status in tally:
                tally[row.status] += 1
        for key, pill in self.counts.items():
            pill.set(tally[key])

    # ---- typing and talking -----------------------------------------------------------
    def _submit(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.submitted.emit(text)

    def _send_or_stop(self):
        if self.busy:
            self.stop_clicked.emit()
        else:
            self._submit()

    # ================================================================
    # EVENTS
    # ================================================================
    def enterEvent(self, event):  # noqa: N802
        self.leave_timer.stop()
        if not self.expanded and prefs.get("island.open", "hover") == "hover":
            self.hover_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self.hover_timer.stop()
        if self.expanded:
            self.leave_timer.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if not self.expanded and event.button() == Qt.MouseButton.LeftButton:
            self.expand()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.collapse()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        radius = min(22.0, h / 2) if self.expanded or h > BAR_H + 2 else h / 2
        left, right = EAR, w - EAR
        path = QPainterPath()
        path.moveTo(0, 0)
        path.quadTo(left, 0, left, EAR)                     # the ear: curves into the edge
        path.lineTo(left, h - radius)
        path.quadTo(left, h, left + radius, h)
        path.lineTo(right - radius, h)
        path.quadTo(right, h, right, h - radius)
        path.lineTo(right, EAR)
        path.quadTo(right, 0, w, 0)
        path.closeSubpath()
        painter.fillPath(path, QColor(INK["body"]))
        edge = QColor(255, 255, 255, 18)
        painter.setPen(QPen(edge, 1))
        painter.drawPath(path)
        painter.end()

    # ================================================================
    # FULL-SCREEN APPS
    # ================================================================
    def _check_fullscreen(self):
        suppressed = _fullscreen_app_in_front()
        if suppressed == self._suppressed:
            return
        self._suppressed = suppressed
        if suppressed:
            self.collapse()
        self.setVisible(self._enabled and not suppressed)


def _fullscreen_app_in_front() -> bool:
    """True when the window in front is not ours, is not the desktop, and covers
    the whole of the main screen -- a game, a video, a slideshow."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False
        try:
            import windowfocus
            if windowfocus.is_ours(hwnd):
                return False
        except Exception:
            pass

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.MonitorFromWindow.restype = wintypes.HANDLE
        monitor = user32.MonitorFromWindow(hwnd, 2)
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(MonitorInfo)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        if not info.dwFlags & 1:                     # not the main screen: not in the way
            return False
        screen = info.rcMonitor
        return (rect.left <= screen.left and rect.top <= screen.top
                and rect.right >= screen.right and rect.bottom >= screen.bottom)
    except Exception:
        return False
