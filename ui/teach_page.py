"""
================================================================
UI / TEACH - gaining a skill, four ways, always reviewed
================================================================
When the assistant cannot do something, this is where it learns:

    Describe it        the builder writes it from what you say it should do
    Show me once       you do it while it watches; the builder polishes that
    From a task        a multi-step task that worked, kept as one skill
    From a recording   a recording you already made, made robust

Each produces a draft that opens here, in the same step editor every skill
uses: read every step, try it, send it back with notes, or approve it. The
builder is whichever model you chose for that job -- a strong one is worth it
here, because what it writes runs forever on any brain, including a free local
one.
"""
import ast
import time

from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QPoint
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget, QLineEdit,
                             QPlainTextEdit, QFrame, QScrollArea, QDialog, QApplication)

import brains
import macros
import registry
import tasks
import toolsmith
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, IconButton, Badge, Card


# ================================================================
# THE FLOATING RECORDING BAR
# ================================================================
class RecordingBar(QWidget):
    """Stays on top while you work in other apps, so Stop is always in reach."""

    stop = pyqtSignal()
    cancel = pyqtSignal()

    def __init__(self, name):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setWindowTitle("Das Assistant - Recording")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        frame = QFrame(self)
        frame.setStyleSheet(f"background: {theme.color('raised')}; border: 1px solid "
                            f"{theme.color('border_strong')}; border-radius: 20px;")
        row = QHBoxLayout(frame)
        row.setContentsMargins(16, 8, 8, 8)
        row.setSpacing(10)
        dot = QWidget()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background: {theme.color('danger')}; border-radius: 5px; border: none;")
        row.addWidget(dot)
        self.text = label(f"Recording '{name}'")
        self.text.setStyleSheet("border: none; font-weight: 600;")
        row.addWidget(self.text)
        self.count = label("", "caption")
        self.count.setStyleSheet("border: none;")
        row.addWidget(self.count)
        stop = Button("Stop and keep", "primary", icon="stop", on_click=self.stop.emit)
        cancel = Button("Cancel", "ghost", on_click=self.cancel.emit)
        row.addWidget(stop)
        row.addWidget(cancel)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.started = time.time()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(500)
        self._drag = None

    def show_at_top(self):
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.top() + 14)
        self.show()

    def _tick(self):
        steps = len(macros.recorded_so_far())
        elapsed = int(time.time() - self.started)
        self.count.setText(f"{elapsed // 60}:{elapsed % 60:02d} · {steps} step"
                           f"{'s' if steps != 1 else ''}")

    def mousePressEvent(self, event):  # noqa: N802
        self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _event):  # noqa: N802
        self._drag = None


# ================================================================
# THE PAGE
# ================================================================
class TeachPage(QWidget):
    toast = pyqtSignal(str, str)
    recording_started = pyqtSignal()
    recording_finished = pyqtSignal()
    open_models = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.draft = None
        self.bar = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.page = widgets.ScrollPage(max_width=1100)
        outer.addWidget(self.page)

        header = widgets.PageHeader(
            "Teach Das a new skill",
            "Describe it, show it once, or keep something that worked. The builder writes it "
            "once; any brain can run it from then on.", eyebrow="Das")
        self.builder_chip = Button("", "ghost", icon="robot", on_click=self.open_models.emit)
        self.builder_chip.setToolTip("The model that writes skills. Change it on the Models page.")
        header.add_action(self.builder_chip)
        self.page.add(header)

        methods = QHBoxLayout()
        methods.setSpacing(12)
        self.method_cards = {}
        for key, glyph, title, text in (
                ("describe", "robot", "Describe it", "The builder writes it from what you "
                                                      "say it should do."),
                ("record", "record", "Show me once", "Do it yourself while Das watches; the "
                                                     "builder makes it robust."),
                ("task", "flow", "From a task", "Keep a multi-step task that worked as one "
                                                "skill."),
                ("recording", "history", "From a recording", "Polish a recording you already "
                                                             "made.")):
            card = QFrame()
            card.setProperty("card", "true")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            layout = QVBoxLayout(card)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(6)
            layout.addWidget(icons.Icon(glyph, 18, "danger" if key == "record" else "accent"))
            title_label = label(title)
            title_label.setStyleSheet("font-weight: 600; font-size: 14px;")
            layout.addWidget(title_label)
            layout.addWidget(label(text, "caption", wrap=True))
            layout.addStretch(1)
            card.mousePressEvent = lambda _e, k=key: self.show_method(k)
            self.method_cards[key] = card
            methods.addWidget(card, 1)
        self.page.add(methods)

        self.panels = QStackedWidget()
        self.panels.addWidget(self._describe_panel())     # 0
        self.panels.addWidget(self._record_panel())       # 1
        self.panels.addWidget(self._task_panel())         # 2
        self.panels.addWidget(self._recordings_panel())   # 3
        self.panels.addWidget(self._review_panel())       # 4
        self.page.add(self.panels)

        self.page.add(widgets.SectionHeader("Drafts waiting for you",
                                            "Skills the builder wrote that have not been "
                                            "approved yet."))
        self.drafts_box = QVBoxLayout()
        self.drafts_box.setSpacing(8)
        self.page.add(self.drafts_box)
        self.page.finish()
        self.show_method("describe")
        self.refresh()

    # ================================================================
    # METHOD PANELS
    # ================================================================
    def _describe_panel(self):
        card = Card(padding=18, spacing=12)
        card.body.addWidget(label("Describe the skill", "section"))
        self.describe_name = QLineEdit()
        self.describe_name.setPlaceholderText("e.g. rename_screenshots (optional)")
        self.describe_text = QPlainTextEdit()
        self.describe_text.setPlaceholderText(
            "What should it do? Be specific: what goes in, what should happen, how you would "
            "know it worked.\n\ne.g. 'Rename every screenshot in my Pictures\\Screenshots "
            "folder to the date it was taken, like 2026-10-11 14.32.png'")
        self.describe_text.setMinimumHeight(110)
        self.describe_format = widgets.Segmented(
            [("steps", "As steps (recommended)"), ("code", "As Python code")],
            toolsmith.default_format())
        card.body.addWidget(widgets.field("Name", self.describe_name))
        card.body.addWidget(widgets.field("What it should do", self.describe_text))
        card.body.addWidget(widgets.field(
            "Build it", self.describe_format,
            "Steps are readable and editable one by one, and use the skills you already have. "
            "Python is for logic steps cannot express; its calls are still shown as steps "
            "when it runs."))
        row = QHBoxLayout()
        self.describe_spinner = widgets.Spinner(16)
        self.describe_spinner.hide()
        row.addWidget(self.describe_spinner)
        self.describe_status = label("", "caption")
        row.addWidget(self.describe_status, 1)
        self.describe_go = Button("Build it", "primary", icon="robot", on_click=self._build)
        row.addWidget(self.describe_go)
        card.body.addLayout(row)
        return card

    def _record_panel(self):
        card = Card(padding=18, spacing=12)
        card.body.addWidget(label("Show me once", "section"))
        card.body.addWidget(label(
            "Press Start, then do the job yourself in the apps you normally use. Das keeps "
            "each click and each thing you type -- not your mouse movements -- and works out "
            "which control you clicked, so it can find it again even if the window moves.",
            "muted", wrap=True))
        self.record_name = QLineEdit()
        self.record_name.setPlaceholderText("e.g. add_alarm")
        self.record_goal = QLineEdit()
        self.record_goal.setPlaceholderText("What is the job? e.g. 'Set an alarm in the Clock app'")
        card.body.addWidget(widgets.field("Name", self.record_name))
        card.body.addWidget(widgets.field("The job", self.record_goal))
        row = QHBoxLayout()
        row.addStretch(1)
        self.record_go = Button("Start recording", "primary", icon="record",
                                on_click=self._start_recording)
        row.addWidget(self.record_go)
        card.body.addLayout(row)
        self.after_record = Card("accent", padding=14, spacing=8)
        self.after_record.body.addWidget(label("Recorded. What next?", "section"))
        self.after_record_text = label("", "muted", wrap=True)
        self.after_record.body.addWidget(self.after_record_text)
        buttons = QHBoxLayout()
        buttons.addWidget(Button("Polish it with the builder", "primary", icon="robot",
                                 on_click=self._polish_last))
        buttons.addWidget(Button("Open the steps", "secondary", icon="steps",
                                 on_click=self._open_last))
        buttons.addWidget(Button("Keep it as recorded", "secondary", icon="done",
                                 on_click=self._keep_last))
        buttons.addStretch(1)
        self.after_record.body.addLayout(buttons)
        self.after_record.hide()
        card.body.addWidget(self.after_record)
        self._last_recording = None
        return card

    def _task_panel(self):
        card = Card(padding=18, spacing=10)
        card.body.addWidget(label("Keep a task that worked", "section"))
        card.body.addWidget(label("Multi-step tasks the assistant carried out recently. Making "
                                  "one a skill turns its plan into steps, so next time it is "
                                  "one call. No model is needed for the conversion itself.",
                                  "muted", wrap=True))
        self.task_list = QVBoxLayout()
        self.task_list.setSpacing(6)
        card.body.addLayout(self.task_list)
        return card

    def _recordings_panel(self):
        card = Card(padding=18, spacing=10)
        card.body.addWidget(label("Polish a recording", "section"))
        card.body.addWidget(label("The builder reads the recording -- and the pictures taken at "
                                  "each step, if it can see -- and turns it into a skill that "
                                  "survives the app changing.", "muted", wrap=True))
        self.recording_list = QVBoxLayout()
        self.recording_list.setSpacing(6)
        card.body.addLayout(self.recording_list)
        return card

    def _review_panel(self):
        card = Card(padding=18, spacing=12)
        head = QHBoxLayout()
        self.review_title = label("", "section")
        head.addWidget(self.review_title)
        self.review_badge = Badge("", "accent")
        head.addWidget(self.review_badge)
        head.addStretch(1)
        self.review_usage = label("", "caption")
        head.addWidget(self.review_usage)
        card.body.addLayout(head)
        self.review_problems = Card("warning", padding=12)
        self.review_problems_text = label("", wrap=True)
        self.review_problems.body.addWidget(self.review_problems_text)
        card.body.addWidget(self.review_problems)
        self.review_area = QVBoxLayout()
        card.body.addLayout(self.review_area)
        feedback = QHBoxLayout()
        self.feedback = QLineEdit()
        self.feedback.setPlaceholderText("Tell the builder what to change, e.g. 'ask which "
                                         "folder instead of always using Downloads'")
        feedback.addWidget(self.feedback, 1)
        self.revise_spinner = widgets.Spinner(16)
        self.revise_spinner.hide()
        feedback.addWidget(self.revise_spinner)
        feedback.addWidget(Button("Send back", "secondary", icon="swap", on_click=self._revise))
        card.body.addLayout(feedback)
        bottom = QHBoxLayout()
        bottom.addWidget(Button("Discard this draft", "danger", icon="delete",
                                on_click=self._discard))
        bottom.addStretch(1)
        self.code_try = Button("Try it", "secondary", icon="play", on_click=self._try_code)
        bottom.addWidget(self.code_try)
        self.code_install = Button("Approve and install", "primary", icon="done",
                                   on_click=self._install_code)
        bottom.addWidget(self.code_install)
        card.body.addLayout(bottom)
        self.code_view = None
        self.flow_editor = None
        return card

    # ================================================================
    # SWITCHING
    # ================================================================
    def show_method(self, key):
        index = {"describe": 0, "record": 1, "task": 2, "recording": 3}.get(key, 0)
        for name, card in self.method_cards.items():
            card.setProperty("card", "accent" if name == key else "true")
            widgets.refresh_style(card)
        if key == "task":
            self._fill_tasks()
        elif key == "recording":
            self._fill_recordings()
        self.panels.setCurrentIndex(index)

    def start_from_chat(self, method, goal):
        """The chat's 'I can't do that yet' card sends you here, already filled in."""
        if method == "record":
            self.show_method("record")
            self.record_goal.setText(goal)
            self.record_name.setText(toolsmith.suggest_name(goal))
        else:
            self.show_method("describe")
            self.describe_text.setPlainText(goal)
            self.describe_name.setText(toolsmith.suggest_name(goal))

    def polish_recording(self, name):
        self.show_method("recording")
        self._polish(name)

    def refresh(self):
        self.builder_chip.setText(f"Builder: {brains.describe('builder')}")
        self._fill_drafts()

    # ================================================================
    # BUILDING
    # ================================================================
    def _busy(self, spinner, status_label, text):
        spinner.start()
        status_label.setText(text)

    def _build(self):
        description = self.describe_text.toPlainText().strip()
        if not description:
            self.toast.emit("Describe what the skill should do first.", "warning")
            return
        name = self.describe_name.text().strip()
        fmt = self.describe_format.current() or "steps"
        self.describe_go.setEnabled(False)
        self._busy(self.describe_spinner, self.describe_status,
                   f"{brains.describe('builder')} is writing it…")
        workers.run(lambda: toolsmith.generate(description, name, fmt=fmt),
                    on_done=self._built, on_failed=self._build_failed)

    def _built(self, draft):
        self.describe_go.setEnabled(True)
        self.describe_spinner.stop()
        self.describe_status.setText("")
        self.open_draft(draft)
        self._fill_drafts()

    def _build_failed(self, error):
        self.describe_go.setEnabled(True)
        self.describe_spinner.stop()
        self.describe_status.setText("")
        self.toast.emit(f"The builder failed: {error}", "danger")

    # ---- recording ----------------------------------------------------------
    def _start_recording(self):
        name = toolsmith.clean_name(self.record_name.text() or self.record_goal.text()) \
            or "new_recording"
        message = macros.start_recording(name)
        if message.startswith("Already"):
            self.toast.emit(message, "warning")
            return
        self._recording_name = name
        self.bar = RecordingBar(name)
        self.bar.stop.connect(self._stop_recording)
        self.bar.cancel.connect(self._cancel_recording)
        self.bar.show_at_top()
        self.recording_started.emit()
        self.toast.emit("Recording -- do the job now. Press Stop on the bar when it is done.",
                        "info")

    def _stop_recording(self):
        name = getattr(self, "_recording_name", None)
        goal = self.record_goal.text().strip()
        self._close_bar()
        result = macros.stop_recording(name)
        self.recording_finished.emit()
        if not result.startswith("Saved"):
            self.toast.emit(result, "warning")
            return
        path = macros.path_for(name)
        try:
            macro = macros.load(path)
            if goal:
                # What you said the job is beats the generic "Does the 'x' job",
                # and it is what the brain reads to decide when to use it.
                macro["description"] = goal
                macros.save(macro)
                registry.reload_macros()
        except Exception:
            macro = None
        self._last_recording = name
        steps = len([s for s in (macro or {}).get("steps", []) if not s.get("observer")])
        self.after_record_text.setText(
            f"'{name}' has {steps} steps. Polish it to make it robust -- the builder turns "
            f"clicks into named controls and fixed values into fill-ins -- or open the steps "
            f"to adjust them yourself.")
        self.after_record.show()
        self.show_method("record")

    def _cancel_recording(self):
        self._close_bar()
        self.toast.emit(macros.cancel_recording(), "info")
        self.recording_finished.emit()

    def _close_bar(self):
        if self.bar is not None:
            self.bar.close()
            self.bar.deleteLater()
            self.bar = None

    def _polish_last(self):
        if self._last_recording:
            self._polish(self._last_recording)

    def _open_last(self):
        if self._last_recording:
            from ui.flow_editor import FlowEditorDialog
            FlowEditorDialog(macros.load(macros.path_for(self._last_recording)), self).exec()

    def _keep_last(self):
        if self._last_recording:
            self.toast.emit(registry.trust_macro(self._last_recording), "success")
            self.after_record.hide()

    def _polish(self, name):
        self.toast.emit(f"{brains.describe('builder')} is polishing '{name}'…", "info")
        workers.run(lambda: toolsmith.draft_from_recording(name),
                    on_done=lambda draft: (self.open_draft(draft), self._fill_drafts()),
                    on_failed=lambda e: self.toast.emit(f"The builder failed: {e}", "danger"))

    # ---- tasks and recordings lists ----------------------------------------------
    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
            elif item.layout() is not None:
                self._clear(item.layout())

    def _fill_tasks(self):
        self._clear(self.task_list)
        traces = [t for t in tasks.recent_traces(30) if t.get("status") in ("done", "partial")]
        if not traces:
            self.task_list.addWidget(label("No finished multi-step tasks yet. Ask for something "
                                           "that takes several steps, then come back.",
                                           "caption", wrap=True))
            return
        for trace in traces[:12]:
            row = QHBoxLayout()
            text = QVBoxLayout()
            text.setSpacing(1)
            text.addWidget(label(trace.get("goal", ""), wrap=True))
            done = sum(1 for s in trace.get("steps", []) if s.get("status") == "done")
            when = time.strftime("%d %b %H:%M", time.localtime(trace.get("started") or 0))
            text.addWidget(label(f"{done} of {len(trace.get('steps', []))} steps worked · {when}",
                                 "caption"))
            row.addLayout(text, 1)
            row.addWidget(Button("Make a skill", "secondary", icon="save",
                                 on_click=lambda t=trace: self._from_task(t, False)))
            row.addWidget(Button("Make and polish", "ghost", icon="robot",
                                 on_click=lambda t=trace: self._from_task(t, True)))
            self.task_list.addLayout(row)

    def _from_task(self, trace, polish):
        workers.run(lambda: toolsmith.draft_from_task(trace, polish=polish),
                    on_done=lambda draft: (self.open_draft(draft), self._fill_drafts()),
                    on_failed=lambda e: self.toast.emit(str(e), "danger"))

    def _fill_recordings(self):
        self._clear(self.recording_list)
        found = macros.all_macros()
        if not found:
            self.recording_list.addWidget(label("No recordings yet.", "caption"))
            return
        for macro, _path in found:
            name = macros.slug(macro.get("name", ""))
            row = QHBoxLayout()
            row.addWidget(label(name), 1)
            row.addWidget(label(f"{len(macro.get('steps', []))} steps", "caption"))
            row.addWidget(Button("Polish", "secondary", icon="robot",
                                 on_click=lambda n=name: self._polish(n)))
            self.recording_list.addLayout(row)

    # ================================================================
    # REVIEWING A DRAFT
    # ================================================================
    def save_task(self, run_id):
        """From the chat's task card: keep that run as a skill."""
        self._from_task(run_id, False)

    def open_draft(self, draft):
        self.draft = draft
        self.panels.setCurrentIndex(4)
        for card in self.method_cards.values():
            card.setProperty("card", "true")
            widgets.refresh_style(card)
        self.review_title.setText(f"Review: {draft.name}")
        self.review_badge.set_tone("accent", "steps" if draft.format == "steps" else "Python")
        by = f"built by {draft.builder}" if draft.builder else "converted without a model"
        used = draft.usage or {}
        tokens = f" · {used.get('input', 0) + used.get('output', 0):,} tokens" if used.get("input") else ""
        self.review_usage.setText(f"{by}{tokens}")
        self.review_problems.setVisible(bool(draft.problems))
        self.review_problems_text.setText("Not ready yet: " + "; ".join(draft.problems[:3])
                                          + ". Send it back with a note, or fix it below.")
        self._clear(self.review_area)
        self.flow_editor = None
        self.code_view = None
        is_steps = draft.format == "steps"
        self.code_try.setVisible(not is_steps)
        self.code_install.setVisible(not is_steps)
        if is_steps:
            from ui.flow_editor import FlowEditor
            flow = draft.flow or {"name": draft.name, "description": draft.description,
                                  "slots": [], "steps": []}
            self.flow_editor = FlowEditor(flow, save_text="Approve and install")
            self.flow_editor.setMinimumHeight(620)
            self.flow_editor.saved.connect(self._install_flow)
            self.review_area.addWidget(self.flow_editor)
        else:
            self.review_area.addWidget(label(
                "Read it before approving: this is exactly the code that will run. You can edit "
                "it here.", "caption", wrap=True))
            self.code_view = widgets.CodeView(draft.code or "", read_only=False)
            self.code_view.setMinimumHeight(420)
            self.review_area.addWidget(self.code_view)

    def _install_flow(self, flow):
        if self.draft is None:
            return
        name, message = toolsmith.install(self.draft, flow=flow)
        self.toast.emit(message, "success" if name else "danger")
        if name:
            self.draft = None
            self.show_method("describe")
            self._fill_drafts()

    def _install_code(self):
        if self.draft is None or self.code_view is None:
            return
        plugin_id, message = toolsmith.install(self.draft, code=self.code_view.toPlainText())
        self.toast.emit(message, "success" if plugin_id else "danger")
        if plugin_id:
            self.draft = None
            self.show_method("describe")
            self._fill_drafts()

    def _try_code(self):
        if self.draft is None or self.code_view is None:
            return
        code = self.code_view.toPlainText()
        names = []
        try:
            tree = ast.parse(code)
            target = next((n for n in tree.body if isinstance(n, ast.FunctionDef)
                           and n.name == self.draft.name), None)
            if target is not None:
                names = [a.arg for a in target.args.args]
        except SyntaxError:
            pass
        dialog = widgets.Dialog(f"Try {self.draft.name}", "This runs the draft once, on your "
                                "PC, with these values.", self, width=520)
        form = widgets.ArgumentForm(slots=[{"name": n, "label": n} for n in names])
        dialog.body.addWidget(form)
        output = label("", "mono", wrap=True, selectable=True)
        dialog.body.addWidget(output)
        dialog.add_button("Close", "ghost", reject=True)
        draft = self.draft

        def go():
            output.setText("Running…")
            workers.run(lambda: toolsmith.try_out(draft, form.values(), code=code),
                        on_done=lambda text: (output.setText(str(text)[:4000]),
                                              setattr(self, "_last_try", str(text))),
                        on_failed=output.setText)
        dialog.add_button("Run it", "primary", on_click=go)
        dialog.exec()

    def _revise(self):
        if self.draft is None:
            return
        notes = self.feedback.text().strip()
        if not notes:
            self.toast.emit("Write what should change first.", "warning")
            return
        draft = self.draft
        if draft.format == "steps" and self.flow_editor is not None:
            draft.flow = self.flow_editor.current_flow()
        elif self.code_view is not None:
            draft.code = self.code_view.toPlainText()
        tried = getattr(self, "_last_try", "")
        self.revise_spinner.start()
        workers.run(lambda: toolsmith.revise(draft, notes, tried),
                    on_done=lambda d: (self.revise_spinner.stop(), self.feedback.clear(),
                                       self.open_draft(d), self._fill_drafts()),
                    on_failed=lambda e: (self.revise_spinner.stop(),
                                         self.toast.emit(str(e), "danger")))

    def _discard(self):
        if self.draft is None:
            return
        if widgets.confirm(self, "Discard this draft?", "It will be deleted.", "Discard",
                           danger=True):
            toolsmith.discard(self.draft.id)
            self.draft = None
            self.show_method("describe")
            self._fill_drafts()

    def _fill_drafts(self):
        self._clear(self.drafts_box)
        found = toolsmith.drafts()
        if not found:
            self.drafts_box.addWidget(label("None. Drafts appear here when the builder writes a "
                                            "skill, including ones the assistant asked for.",
                                            "caption", wrap=True))
            return
        for draft in found[:12]:
            card = Card(padding=12, spacing=4)
            row = QHBoxLayout()
            row.addWidget(icons.Icon("flow" if draft.format == "steps" else "code", 15, "accent"))
            row.addWidget(label(draft.name))
            row.addWidget(Badge(draft.origin, "info"))
            if draft.problems:
                row.addWidget(Badge("needs fixing", "warning"))
            row.addStretch(1)
            row.addWidget(label(time.strftime("%d %b %H:%M", time.localtime(draft.created)),
                                "caption"))
            row.addWidget(Button("Review", "primary", on_click=lambda d=draft: self.open_draft(d)))
            card.body.addLayout(row)
            if draft.description:
                card.body.addWidget(label(draft.description[:200], "caption", wrap=True))
            self.drafts_box.addWidget(card)
