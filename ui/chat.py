"""
================================================================
UI / CHAT - the conversation, with every step it took in view
================================================================
A reply is not just text. Under each one is what the assistant actually did:
every skill it called, what it was given, what came back, and how long it
took -- and for skills made of steps, or tasks, the steps inside those too.
Collapsed to one line once the reply arrives, a click away from all of it.

A task gets a card of its own: the plan, each step lighting up as it runs, how
many attempts it took, whether the auditor could verify it, and a button to
keep the whole thing as a skill once it has worked.
"""
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QSize, QEvent
from PyQt6.QtGui import QTextOption, QKeyEvent
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea,
                             QFrame, QPlainTextEdit, QSizePolicy, QToolButton, QMenu,
                             QApplication)

from ui import theme, icons, widgets
from ui.text import clean_text_for_ui, args_summary, pretty_name, short_result
from ui.widgets import label, Button, IconButton, Badge, Spinner, Card, Avatar

COLUMN_WIDTH = 780


def _status_icon(ok):
    if ok is True:
        return "check", "success"
    if ok is False:
        return "close", "danger"
    return "check", "muted"


# ================================================================
# ONE STEP (a tool call), WITH EVERYTHING INSIDE IT
# ================================================================
class StepRow(QWidget):
    def __init__(self, name, args, depth=0, parent=None):
        super().__init__(parent)
        self.name = name
        self.args = dict(args or {})
        self.result = ""
        self.trace = None
        self._expanded = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(depth * 18, 0, 0, 0)
        outer.setSpacing(2)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.spinner = Spinner(14)
        self.icon = icons.Icon("pending", 13, "dim")
        self.icon.hide()
        self.title = QLabel(pretty_name(name))
        self.title.setStyleSheet("font-weight: 600;")
        self.detail = widgets.ElidedLabel(args_summary(self.args), "caption")
        self.time = label("", "caption")
        self.toggle = IconButton("down", "Show what happened", size=24)
        self.toggle.clicked.connect(self.flip)
        self.toggle.hide()
        head.addWidget(self.spinner)
        head.addWidget(self.icon)
        head.addWidget(self.title)
        head.addWidget(self.detail, 1)
        head.addWidget(self.time)
        head.addWidget(self.toggle)
        outer.addLayout(head)
        self.spinner.start()

        self.body = QFrame()
        self.body.setProperty("card", "flat")
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(10, 8, 10, 8)
        body_layout.setSpacing(6)
        self.result_label = label("", "mono", wrap=True, selectable=True)
        body_layout.addWidget(self.result_label)
        self.children_box = QVBoxLayout()
        self.children_box.setSpacing(4)
        body_layout.addLayout(self.children_box)
        self.body.hide()
        outer.addWidget(self.body)

    def finish(self, result, ok, seconds, trace=None):
        self.spinner.stop()
        glyph, tone = _status_icon(ok)
        self.icon.set_icon(glyph, tone)
        self.icon.show()
        self.result = str(result)
        self.time.setText(f"{seconds:.1f}s" if seconds >= 0.1 else "")
        self.result_label.setText(short_result(result, 1200))
        self.trace = trace
        if trace and trace.get("children"):
            self.title.setText(f"{pretty_name(self.name)}  ·  {_steps_inside(trace['children'])}")
            for child in trace["children"]:
                self.children_box.addWidget(_trace_row(child, 0))
        self.toggle.show()

    def flip(self):
        self._expanded = not self._expanded
        self.body.setVisible(self._expanded)
        self.toggle.set_glyph("right" if self._expanded else "down")


def _trace_row(node, depth):
    """A finished step from a trace, with its own children beneath it."""
    row = StepRow(node.get("name", "step"), node.get("args"), depth=depth)
    row.finish(node.get("result", ""), node.get("ok"), float(node.get("seconds") or 0),
               trace=None)
    for child in node.get("children") or []:
        row.children_box.addWidget(_trace_row(child, 0))
    if node.get("children"):
        row.title.setText(f"{pretty_name(node.get('name'))}  ·  {_steps_inside(node['children'])}")
    return row


def _steps_inside(children):
    count = len(children)
    return f"{count} step{'s' if count != 1 else ''} inside"


class StepsPanel(QWidget):
    """The skills one reply used, live while it runs, one line once it is done."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = {}
        self.started = time.time()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.header = Button("", "ghost")
        self.header.setStyleSheet("text-align: left; padding: 4px 6px; font-size: 12px;")
        self.header.clicked.connect(self.flip)
        layout.addWidget(self.header, 0, Qt.AlignmentFlag.AlignLeft)
        self.box = QFrame()
        self.box.setProperty("card", "true")
        self.list = QVBoxLayout(self.box)
        self.list.setContentsMargins(12, 10, 12, 10)
        self.list.setSpacing(8)
        layout.addWidget(self.box)
        self._open = True
        self._refresh_header(running=True)

    def add(self, call_id, name, args):
        row = StepRow(name, args)
        self.rows[call_id or f"{name}-{len(self.rows)}"] = row
        self.list.addWidget(row)
        self._refresh_header(running=True)
        return row

    def finish(self, call_id, name, result, ok, seconds, trace):
        row = self.rows.get(call_id)
        if row is None:
            row = self.add(call_id, name, {})
        row.finish(result, ok, seconds, trace)
        self._refresh_header(running=True)

    def done(self):
        for row in self.rows.values():
            if row.spinner.isVisible():
                row.finish("(stopped)", None, 0)
        self._open = False
        self.box.setVisible(False)
        self._refresh_header(running=False)

    def flip(self):
        self._open = not self._open
        self.box.setVisible(self._open)
        self._refresh_header(running=False)

    def _refresh_header(self, running):
        count = len(self.rows)
        failed = sum(1 for r in self.rows.values() if r.icon.isVisible()
                     and r.icon.text() == icons.glyph("close"))
        if running:
            text = f"Working · {count} skill{'s' if count != 1 else ''} so far"
        else:
            spent = time.time() - self.started
            text = f"Used {count} skill{'s' if count != 1 else ''}"
            if failed:
                text += f" · {failed} did not work"
            text += f" · {spent:.1f}s"
        self.header.setText(f"{text}   ")
        self.header.setIcon(icons.qicon("steps", 32, "muted"))
        self.header.setToolTip("Every skill this reply used, with what it was given and what "
                               "came back")


# ================================================================
# A TASK, STEP BY STEP
# ================================================================
_STEP_ICONS = {"pending": ("pending", "dim"), "running": ("pending", "accent"),
               "done": ("check", "success"), "failed": ("close", "danger"),
               "skipped": ("right", "dim"), "replaced": ("right", "warning")}
_TASK_TONES = {"planning": ("Planning", "accent"), "running": ("Running", "accent"),
               "done": ("Done", "success"), "partial": ("Partly done", "warning"),
               "failed": ("Did not work", "danger"), "needs_input": ("Needs you", "warning"),
               "cancelled": ("Stopped", "neutral")}


class TaskCard(QFrame):
    save_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("card", "true")
        self.run_id = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(icons.Icon("flow", 15, "accent"))
        self.title = label("Multi-step task", "section")
        head.addWidget(self.title)
        head.addStretch(1)
        self.badge = Badge("Planning", "accent")
        head.addWidget(self.badge)
        layout.addLayout(head)
        self.goal = label("", "subtitle", wrap=True)
        layout.addWidget(self.goal)
        self.planner = label("", "caption")
        layout.addWidget(self.planner)
        self.steps = QVBoxLayout()
        self.steps.setSpacing(6)
        layout.addLayout(self.steps)
        self.question = label("", wrap=True)
        self.question.setStyleSheet(f"color: {theme.color('warning')};")
        self.question.hide()
        layout.addWidget(self.question)
        footer = QHBoxLayout()
        self.summary = label("", "caption", wrap=True)
        footer.addWidget(self.summary, 1)
        self.save = Button("Save as a skill", "secondary", icon="save")
        self.save.setToolTip("Keep what worked as one skill, so next time it is a single "
                             "step instead of a plan")
        self.save.clicked.connect(lambda: self.save_requested.emit(self.run_id))
        self.save.hide()
        footer.addWidget(self.save)
        layout.addLayout(footer)
        self._rows = []

    def update_run(self, run):
        self.run_id = run.get("id", self.run_id)
        self.goal.setText(run.get("goal", ""))
        if run.get("planner"):
            self.planner.setText(f"Planned by {run['planner']}"
                                 + (f" · following {', '.join(run['guidelines'])}"
                                    if run.get("guidelines") else "")
                                 + (f" · re-planned {run['replans']}×" if run.get("replans") else ""))
        text, tone = _TASK_TONES.get(run.get("status"), (run.get("status", ""), "neutral"))
        self.badge.set_tone(tone, text)
        steps = run.get("steps") or []
        while len(self._rows) < len(steps):
            row = _TaskStepRow()
            self._rows.append(row)
            self.steps.addWidget(row)
        for row, step in zip(self._rows, steps):
            row.update_step(step)
        for row in self._rows[len(steps):]:
            row.hide()
        if run.get("question"):
            self.question.setText(f"Question for you: {run['question']}")
            self.question.show()
        if run.get("summary"):
            self.summary.setText(run["summary"])
        self.save.setVisible(run.get("status") in ("done", "partial")
                             and any(s.get("status") == "done" for s in steps))

    def update_step(self, step):
        number = int(step.get("number") or 0)
        if 1 <= number <= len(self._rows):
            self._rows[number - 1].update_step(step)


class _TaskStepRow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.spinner = Spinner(14)
        self.spinner.hide()
        self.icon = icons.Icon("pending", 13, "dim")
        self.number = label("", "caption")
        self.number.setFixedWidth(18)
        self.goal = QLabel("")
        self.goal.setWordWrap(True)
        self.meta = label("", "caption")
        self.toggle = IconButton("down", "Show the attempts", size=22)
        self.toggle.clicked.connect(self.flip)
        head.addWidget(self.spinner)
        head.addWidget(self.icon)
        head.addWidget(self.number)
        head.addWidget(self.goal, 1)
        head.addWidget(self.meta)
        head.addWidget(self.toggle)
        layout.addLayout(head)
        self.detail = label("", "mono", wrap=True, selectable=True)
        self.detail.setContentsMargins(46, 0, 0, 4)
        self.detail.hide()
        layout.addWidget(self.detail)

    def update_step(self, step):
        self.show()
        status = step.get("status", "pending")
        running = status == "running"
        self.spinner.setVisible(running)
        if running:
            self.spinner.start()
        else:
            self.spinner.stop()
        self.icon.setVisible(not running)
        glyph, tone = _STEP_ICONS.get(status, ("pending", "dim"))
        self.icon.set_icon(glyph, tone)
        self.number.setText(str(step.get("number", "")))
        self.goal.setText(step.get("goal", ""))
        attempts = step.get("attempts") or []
        bits = []
        if attempts:
            bits.append(attempts[-1].get("tool", ""))
        if len(attempts) > 1:
            bits.append(f"{len(attempts)} tries")
        if status == "done":
            bits.append("verified" if step.get("verified") else "unverified")
        self.meta.setText(" · ".join(b for b in bits if b))
        lines = []
        for number, attempt in enumerate(attempts, start=1):
            lines.append(f"Try {number} ({attempt.get('strategy')}): {attempt.get('tool')}"
                         f"({args_summary(attempt.get('args'), 40)})")
            if attempt.get("result"):
                lines.append(f"   -> {short_result(attempt['result'], 300)}")
            if attempt.get("evidence"):
                lines.append(f"   checked: {short_result(attempt['evidence'], 200)}")
            if attempt.get("verdict") and attempt.get("verdict") != "pending":
                lines.append(f"   verdict: {attempt['verdict']}"
                             + (f" -- {attempt['reason']}" if attempt.get("reason") else ""))
        if step.get("note") and status in ("failed", "skipped", "replaced"):
            lines.append(f"Note: {step['note']}")
        self.detail.setText("\n".join(lines))
        self.toggle.setVisible(bool(lines))

    def flip(self):
        self.detail.setVisible(not self.detail.isVisible())


# ================================================================
# "I CAN'T DO THAT YET"
# ================================================================
class TeachCard(QFrame):
    chosen = pyqtSignal(str, str)          # (method, goal)

    def __init__(self, goal, missing, builder_label, parent=None):
        super().__init__(parent)
        self.setProperty("card", "warning")
        self.goal = goal
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(icons.Icon("idea", 16, "warning"))
        head.addWidget(label("I don't have a skill for that yet", "section"))
        head.addStretch(1)
        layout.addLayout(head)
        layout.addWidget(label(
            f"You asked: “{short_result(goal, 160)}”. Three ways to add it. Nothing new runs "
            f"until you have looked at it and approved it.", "subtitle", wrap=True))
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        build = Button(f"Build it with {builder_label}", "primary", icon="robot")
        build.clicked.connect(lambda: self.chosen.emit("generate", self.goal))
        record = Button("Show me how", "secondary", icon="record")
        record.clicked.connect(lambda: self.chosen.emit("record", self.goal))
        find = Button("Find in Community", "secondary", icon="community")
        find.clicked.connect(lambda: self.chosen.emit("community", self.goal))
        for button in (build, record, find):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)


# ================================================================
# MESSAGES
# ================================================================
class UserMessage(QWidget):
    MAX_WIDTH = 560

    def __init__(self, text, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(80, 4, 0, 4)
        row.addStretch(1)
        self.bubble = QLabel(text)
        self.bubble.setWordWrap(True)
        self.bubble.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bubble.setStyleSheet(
            f"background: {theme.color('user_bubble')}; border-radius: 16px;"
            f"padding: 10px 14px; font-size: 14px;")
        # A wrapping label asks for the narrowest width it can get away with, so
        # a one-line message became a three-line column. Size it to its text,
        # up to the maximum, and let only genuinely long messages wrap.
        from PyQt6.QtGui import QFontMetrics
        font = self.bubble.font()
        font.setPixelSize(14)
        widest = max(QFontMetrics(font).horizontalAdvance(line) for line in
                     (text or " ").splitlines() or [" "])
        self.bubble.setFixedWidth(min(self.MAX_WIDTH, widest + 34))
        row.addWidget(self.bubble)


class AssistantMessage(QWidget):
    teach_chosen = pyqtSignal(str, str)
    save_task = pyqtSignal(str)

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.steps = None
        self.task = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 40, 6)
        row.setSpacing(12)
        avatar_column = QVBoxLayout()
        avatar_column.addWidget(Avatar(28))
        avatar_column.addStretch(1)
        row.addLayout(avatar_column)
        self.column = QVBoxLayout()
        self.column.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(name)
        title.setStyleSheet("font-weight: 600;")
        head.addWidget(title)
        self.meta = label("", "caption")
        head.addWidget(self.meta)
        head.addStretch(1)
        self.copy = IconButton("copy", "Copy the reply", size=26)
        self.copy.clicked.connect(self._copy)
        self.copy.hide()
        head.addWidget(self.copy)
        self.column.addLayout(head)
        self.thinking = QWidget()
        thinking_row = QHBoxLayout(self.thinking)
        thinking_row.setContentsMargins(0, 0, 0, 0)
        thinking_row.setSpacing(8)
        self.spinner = Spinner(14)
        self.spinner.start()
        thinking_row.addWidget(self.spinner)
        self.status = label("Thinking…", "muted")
        thinking_row.addWidget(self.status, 1)
        self.column.addWidget(self.thinking)
        self.text = QLabel("")
        self.text.setTextFormat(Qt.TextFormat.MarkdownText)
        self.text.setWordWrap(True)
        self.text.setOpenExternalLinks(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.text.setStyleSheet("font-size: 14px; line-height: 150%;")
        self.text.hide()
        self.column.addWidget(self.text)
        self.notice = label("", "caption", wrap=True)
        self.notice.hide()
        self.column.addWidget(self.notice)
        row.addLayout(self.column, 1)
        self._raw = ""

    # ---- while the turn runs -------------------------------------------------
    def set_status(self, text):
        self.status.setText(text)

    def tool_started(self, call_id, name, args):
        if self.steps is None:
            self.steps = StepsPanel()
            self.column.insertWidget(self.column.indexOf(self.thinking), self.steps)
        self.steps.add(call_id, name, args)
        self.status.setText(f"Using {pretty_name(name).lower()}…")

    def tool_finished(self, call_id, name, result, seconds, ok, trace):
        if self.steps is None:
            self.tool_started(call_id, name, {})
        self.steps.finish(call_id, name, result, ok, seconds, trace)

    def task_event(self, kind, payload):
        if self.task is None:
            self.task = TaskCard()
            self.task.save_requested.connect(self.save_task.emit)
            self.column.insertWidget(self.column.indexOf(self.thinking), self.task)
        if kind == "step":
            self.task.update_step(payload)
        elif kind == "attempt":
            self.task.update_step(payload)
        else:
            self.task.update_run(payload)

    def capability_missing(self, goal, missing, builder_label):
        card = TeachCard(goal, missing, builder_label)
        card.chosen.connect(self.teach_chosen.emit)
        self.column.insertWidget(self.column.indexOf(self.text), card)

    # ---- when it is done ------------------------------------------------------
    def finish(self, text, meta="", notice=""):
        self.spinner.stop()
        self.thinking.hide()
        self._raw = text or ""
        self.text.setText(clean_text_for_ui(text) or "Done.")
        self.text.show()
        self.copy.show()
        if meta:
            self.meta.setText(meta)
        if notice:
            self.notice.setText(notice)
            self.notice.show()
        if self.steps is not None:
            self.steps.done()

    def _copy(self):
        QApplication.clipboard().setText(self._raw)


class Notice(QWidget):
    """A small centred line: a model finished loading, the history was cleared."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        line = label(text, "caption")
        line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(line)


# ================================================================
# THE COMPOSER
# ================================================================
class _Input(QPlainTextEdit):
    submit = pyqtSignal()
    typed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText("Ask me to do something…")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("background: transparent; border: none; font-size: 14px; padding: 0;")
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.document().contentsChanged.connect(self._grow)
        self._grow()

    def keyPressEvent(self, event: QKeyEvent):  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and \
                not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.submit.emit()
            return
        super().keyPressEvent(event)
        self.typed.emit()

    def _grow(self):
        lines = max(1, min(6, int(self.document().size().height())))
        height = int(self.fontMetrics().lineSpacing() * lines + 10)
        self.setFixedHeight(max(28, height))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if lines >= 6
                                        else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


class _HoldButton(IconButton):
    """The mic: hold to talk, release to send."""

    held = pyqtSignal()
    let_go = pyqtSignal()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(True)
            self.held.emit()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(False)
            self.let_go.emit()
        super().mouseReleaseEvent(event)


class Composer(QFrame):
    submitted = pyqtSignal(str, bool)
    stop_clicked = pyqtSignal()
    mic_held = pyqtSignal()
    mic_released = pyqtSignal()
    typing = pyqtSignal()

    def __init__(self, hotkey="ctrl+b", parent=None):
        super().__init__(parent)
        self.setProperty("card", "true")
        self.setStyleSheet(f"QFrame[card='true'] {{ background: {theme.color('surface')};"
                           f"border: 1px solid {theme.color('border_strong')};"
                           f"border-radius: 18px; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 10, 10)
        layout.setSpacing(6)
        self.input = _Input()
        self.input.submit.connect(self._submit)
        self.input.typed.connect(self.typing.emit)
        layout.addWidget(self.input)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.screen = IconButton("screen", "Let me look at your screen for this message",
                                 checkable=True)
        row.addWidget(self.screen)
        self.hint = label(f"Enter to send · Shift+Enter for a new line · hold "
                          f"{hotkey.upper()} to talk", "caption")
        row.addWidget(self.hint, 1)
        self.mic = _HoldButton("mic", "Hold to talk")
        self.mic.setCheckable(True)
        self.mic.held.connect(self.mic_held.emit)
        self.mic.let_go.connect(self.mic_released.emit)
        row.addWidget(self.mic)
        self.send = IconButton("send", "Send", size=36)
        self.send.setStyleSheet(
            f"QPushButton {{ background: {theme.color('accent')}; color: {theme.color('accent_text')};"
            f"border-radius: 18px; font-family: '{theme.FONT_ICONS}'; font-size: 14px; }}"
            f"QPushButton:hover {{ background: {theme.color('accent_hover')}; }}")
        self.send.clicked.connect(self._send_or_stop)
        row.addWidget(self.send)
        layout.addLayout(row)
        self._busy = False

    def _submit(self):
        if self._busy:
            return
        text = self.input.toPlainText().strip()
        if not text:
            return
        self.input.clear()
        look = self.screen.isChecked()
        self.screen.setChecked(False)
        self.submitted.emit(text, look)

    def _send_or_stop(self):
        if self._busy:
            self.stop_clicked.emit()
        else:
            self._submit()

    def set_busy(self, busy):
        self._busy = busy
        self.send.set_glyph("stop" if busy else "send")
        self.send.setToolTip("Stop" if busy else "Send")

    def set_listening(self, listening):
        self.mic.setChecked(listening)
        self.input.setPlaceholderText("Listening…" if listening else "Ask me to do something…")

    def focus(self):
        self.input.setFocus()


# ================================================================
# THE PAGE
# ================================================================
class ChatPage(QWidget):
    submitted = pyqtSignal(str, bool)
    stop_clicked = pyqtSignal()
    mic_held = pyqtSignal()
    mic_released = pyqtSignal()
    typing = pyqtSignal()
    new_chat = pyqtSignal()
    open_models = pyqtSignal()
    teach_chosen = pyqtSignal(str, str)
    save_task = pyqtSignal(str)
    brain_chosen = pyqtSignal(str, str)

    def __init__(self, assistant_name="Das", user_name="", hotkey="ctrl+b", parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.assistant_name = assistant_name
        self.user_name = user_name
        self.current = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- top bar ----
        bar = QFrame()
        bar.setObjectName("TopBar")
        top = QHBoxLayout(bar)
        top.setContentsMargins(24, 12, 16, 12)
        top.setSpacing(10)
        top.addWidget(label("Chat", "section"))
        self.brain = QToolButton()
        self.brain.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.brain.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.brain.setIcon(icons.qicon("brain", 32, "accent"))
        self.brain.setToolTip("The brain answering this conversation. Change it here or on "
                              "the Models page -- it takes effect from the next message.")
        self.brain_menu = QMenu(self.brain)
        self.brain.setMenu(self.brain_menu)
        top.addWidget(self.brain)
        top.addStretch(1)
        self.state = Badge("Ready", "success")
        top.addWidget(self.state)
        self.voice = IconButton("volume", "Speak replies aloud", checkable=True)
        top.addWidget(self.voice)
        new = IconButton("add", "New conversation", on_click=self.new_chat.emit)
        top.addWidget(new)
        outer.addWidget(bar)

        # ---- messages ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("Page")
        holder_row = QHBoxLayout(holder)
        holder_row.setContentsMargins(24, 20, 24, 20)
        self.column = QWidget()
        self.column.setMaximumWidth(COLUMN_WIDTH)
        self.messages = QVBoxLayout(self.column)
        self.messages.setContentsMargins(0, 0, 0, 0)
        self.messages.setSpacing(10)
        self.messages.addStretch(1)
        holder_row.addStretch(1)
        holder_row.addWidget(self.column, 100)
        holder_row.addStretch(1)
        self.scroll.setWidget(holder)
        self.scroll.verticalScrollBar().rangeChanged.connect(self._follow)
        outer.addWidget(self.scroll, 1)

        # ---- composer ----
        bottom = QWidget()
        bottom.setObjectName("Page")
        bottom_row = QHBoxLayout(bottom)
        bottom_row.setContentsMargins(24, 4, 24, 18)
        self.composer = Composer(hotkey)
        self.composer.setMaximumWidth(COLUMN_WIDTH)
        self.composer.submitted.connect(self.submitted.emit)
        self.composer.stop_clicked.connect(self.stop_clicked.emit)
        self.composer.mic_held.connect(self.mic_held.emit)
        self.composer.mic_released.connect(self.mic_released.emit)
        self.composer.typing.connect(self.typing.emit)
        bottom_row.addStretch(1)
        bottom_row.addWidget(self.composer, 100)
        bottom_row.addStretch(1)
        outer.addWidget(bottom)

        self._stick = True
        self.scroll.verticalScrollBar().valueChanged.connect(self._remember_position)
        self.empty = None
        self.show_welcome()

    # ---- the brain switcher ------------------------------------------------
    def set_brain(self, text, choices=()):
        self.brain.setText(f"  {text}")
        self.brain_menu.clear()
        heading = self.brain_menu.addAction("Brain for this conversation")
        heading.setEnabled(False)
        for provider_id, model, description in choices:
            action = self.brain_menu.addAction(description)
            action.triggered.connect(lambda _c=False, p=provider_id, m=model:
                                     self.brain_chosen.emit(p, m))
        self.brain_menu.addSeparator()
        more = self.brain_menu.addAction("Choose any model…")
        more.triggered.connect(self.open_models.emit)

    # ---- the welcome screen --------------------------------------------------
    def show_welcome(self):
        if self.empty is not None:
            return
        hour = time.localtime().tm_hour
        part = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
        who = f", {self.user_name}" if self.user_name else ""
        self.empty = QWidget()
        layout = QVBoxLayout(self.empty)
        layout.setContentsMargins(0, 40, 0, 20)
        layout.setSpacing(6)
        mark = Avatar(44)
        layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(10)
        hello = label(f"Good {part}{who}", "hero")
        hello.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hello)
        sub = label("Ask me to do something on your PC, or to learn something new.",
                    "subtitle")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(sub)
        layout.addSpacing(22)
        grid = QHBoxLayout()
        grid.setSpacing(10)
        for glyph, title, example in (
                ("bolt", "Open and control apps", "Open Notepad and type a shopping list"),
                ("screen", "Look at my screen", "What does this error mean?"),
                ("voice", "Play something", "Play Loser by Tame Impala"),
                ("teach", "Learn a new skill", "Teach yourself to rename my screenshots")):
            card = QFrame()
            card.setProperty("card", "true")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 12, 14, 12)
            card_layout.setSpacing(6)
            card_layout.addWidget(icons.Icon(glyph, 16, "accent"))
            card_layout.addWidget(label(title))
            card_layout.addWidget(label(example, "caption", wrap=True))
            card_layout.addStretch(1)
            card.mousePressEvent = (lambda _e, text=example, look=(glyph == "screen"):
                                    self.submitted.emit(text, look))
            grid.addWidget(card, 1)
        layout.addLayout(grid)
        self.messages.insertWidget(self.messages.count() - 1, self.empty)

    def _hide_welcome(self):
        if self.empty is not None:
            self.empty.hide()
            self.empty.deleteLater()
            self.empty = None

    # ---- adding things -------------------------------------------------------
    def _add(self, widget):
        self._hide_welcome()
        self.messages.insertWidget(self.messages.count() - 1, widget)
        self._stick = True
        return widget

    def add_user(self, text):
        return self._add(UserMessage(text))

    def add_notice(self, text):
        return self._add(Notice(text))

    def begin_reply(self):
        message = AssistantMessage(self.assistant_name)
        message.teach_chosen.connect(self.teach_chosen.emit)
        message.save_task.connect(self.save_task.emit)
        self.current = message
        return self._add(message)

    def clear(self):
        while self.messages.count() > 1:
            item = self.messages.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.current = None
        self.empty = None
        self.show_welcome()

    # ---- state ------------------------------------------------------------------
    def set_state(self, text, tone):
        self.state.set_tone(tone, text)

    def set_busy(self, busy):
        self.composer.set_busy(busy)

    # ---- scrolling ----------------------------------------------------------------
    def _remember_position(self, value):
        bar = self.scroll.verticalScrollBar()
        self._stick = value >= bar.maximum() - 40

    def _follow(self, _low, high):
        if self._stick:
            self.scroll.verticalScrollBar().setValue(high)
