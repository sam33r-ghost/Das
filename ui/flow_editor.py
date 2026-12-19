"""
================================================================
UI / FLOW EDITOR - every step of a skill, readable and changeable
================================================================
Every skill made in the app -- recorded, built by the builder, kept from a
task that worked -- is a list of steps, and this is where you read it. Each
step is a plain sentence ("Click 'Add alarm'", "Wait for 'Search'") and
everything you can do to it is a control, not JSON:

    reorder, duplicate, skip, delete               the list itself
    do exactly this  /  let the assistant work it out
    "this changes each time"                       a value becomes a fill-in
    retries, what to do if it fails, save its result for later steps,
    a pause after it                               how sure each step is
    Use a skill, Pause, Wait for, Look and choose,
    Check that it worked, Run Python code          the kinds of step

Run it from here -- all of it, from a step, or one step -- and each step lights
up as it goes: running, worked, failed, skipped, with what it said.

Nothing is written to disk until Save, so experimenting costs nothing. The
first version of this file (stepeditor.py) had the reorder, skip, mode and
fill-in controls; they are all still here.
"""
import os
import re
import copy
import json

from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
                             QListWidgetItem, QLineEdit, QComboBox, QCheckBox,
                             QSplitter, QStackedWidget, QSpinBox, QDoubleSpinBox,
                             QPlainTextEdit, QMenu, QScrollArea, QFrame, QGridLayout,
                             QLabel, QDialog)

import macros
import registry
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, IconButton, Badge, Card

KIND_ICONS = {"act": "bolt", "wait": "pending", "wait_for": "view", "choose": "list",
              "check": "done", "code": "code"}
STATUS_ICONS = {"running": ("pending", "accent"), "done": ("check", "success"),
                "failed": ("close", "danger"), "skipped": ("right", "dim")}
_SLOT_ONLY = re.compile(r"^\{\{(\w+)\}\}$")


def _skill_choices():
    """Every skill a step may call, for the picker, best known first."""
    names = sorted(n for n in registry.FUNCTIONS if n not in ("start_recording",
                                                              "stop_recording",
                                                              "cancel_recording"))
    return names


def _read_only_choices():
    return [n for n in _skill_choices() if registry.is_read_only(n)]


class FlowEditor(QWidget):
    """The editor itself, embeddable. changed() fires on any edit."""

    changed = pyqtSignal()
    saved = pyqtSignal(dict)

    def __init__(self, flow, editable_name=True, save_text="Save", parent=None):
        super().__init__(parent)
        self.flow = copy.deepcopy(flow or {"name": "new_skill", "steps": [], "slots": []})
        self.flow.setdefault("steps", [])
        self.flow.setdefault("slots", [])
        self._loading = False
        self._run_task = None
        self._statuses = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)

        # ---- name and description --------------------------------------------
        head = QHBoxLayout()
        head.setSpacing(10)
        self.name_edit = QLineEdit(self.flow.get("name", ""))
        self.name_edit.setPlaceholderText("skill_name")
        self.name_edit.setReadOnly(not editable_name)
        self.name_edit.setMaximumWidth(260)
        self.name_edit.setStyleSheet("font-weight: 600; font-size: 15px;")
        head.addWidget(self.name_edit)
        made_by = self.flow.get("made_by") or {}
        if made_by.get("builder"):
            head.addWidget(Badge(f"built by {made_by['builder']}", "accent"))
        elif made_by.get("origin") or self.flow.get("steps") and any(
                s.get("source") == "you" for s in self.flow["steps"]):
            head.addWidget(Badge("recorded", "info"))
        head.addStretch(1)
        self.run_button = Button("Run", "secondary", icon="play", on_click=self._run_or_stop)
        head.addWidget(self.run_button)
        json_button = IconButton("code", "Show the raw steps (JSON)", on_click=self.show_json)
        head.addWidget(json_button)
        self.save_button = Button(save_text, "primary", icon="save", on_click=self._save)
        head.addWidget(self.save_button)
        outer.addLayout(head)
        self.description = QLineEdit(self.flow.get("description", ""))
        self.description.setPlaceholderText(
            "What does this skill do, and when should the assistant use it?")
        self.description.textEdited.connect(lambda _t: self.changed.emit())
        outer.addWidget(self.description)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # ---- left: the steps ----------------------------------------------------
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)
        left_layout.addWidget(label("Steps, in the order they run", "label"))
        self.steps_list = QListWidget()
        self.steps_list.setWordWrap(True)
        self.steps_list.setSpacing(2)
        self.steps_list.currentRowChanged.connect(self._show_step)
        self.steps_list.setStyleSheet(
            f"QListWidget {{ background: {theme.color('surface')}; border: 1px solid "
            f"{theme.color('border')}; border-radius: 12px; padding: 6px; }}")
        left_layout.addWidget(self.steps_list, 1)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.up_button = IconButton("upload", "Move up", on_click=lambda: self._move(-1))
        self.down_button = IconButton("download", "Move down", on_click=lambda: self._move(1))
        self.copy_button = IconButton("copy", "Duplicate this step", on_click=self._duplicate)
        self.skip_button = IconButton("view", "Skip this step (keep it, but do not run it)",
                                      on_click=self._toggle_skip)
        self.delete_button = IconButton("delete", "Delete this step", on_click=self._delete)
        self.step_run = IconButton("play", "Run just this step", on_click=self.run_one)
        self.from_here = IconButton("right", "Run from this step on", on_click=self.run_from)
        for button in (self.up_button, self.down_button, self.copy_button, self.skip_button,
                       self.delete_button, self.step_run, self.from_here):
            row.addWidget(button)
        row.addStretch(1)
        add = Button("Add step", "secondary", icon="add")
        menu = QMenu(add)
        for kind, text in macros.STEP_KINDS.items():
            action = menu.addAction(icons.qicon(KIND_ICONS.get(kind, "bolt"), 32, "muted"), text)
            action.triggered.connect(lambda _c=False, k=kind: self._insert(k))
        add.setMenu(menu)
        row.addWidget(add)
        left_layout.addLayout(row)
        splitter.addWidget(left)

        # ---- right: the selected step -----------------------------------------
        right = QScrollArea()
        right.setWidgetResizable(True)
        right.setFrameShape(QFrame.Shape.NoFrame)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail = QWidget()
        self.detail = QVBoxLayout(detail)
        self.detail.setContentsMargins(8, 0, 4, 0)
        self.detail.setSpacing(12)
        right.setWidget(detail)
        self._build_detail()
        splitter.addWidget(right)
        splitter.setSizes([420, 520])
        outer.addWidget(splitter, 1)

        # ---- fill-ins and the run report ----------------------------------------
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        slots_card = Card(padding=12, spacing=8)
        slots_head = QHBoxLayout()
        slots_head.addWidget(label("Fill-ins", "section"))
        slots_head.addWidget(label("values that change each time, asked for when it runs",
                                   "caption"), 1)
        slots_head.addWidget(IconButton("add", "Add a fill-in", on_click=self._add_slot))
        slots_card.body.addLayout(slots_head)
        self.slots_box = QVBoxLayout()
        self.slots_box.setSpacing(6)
        slots_card.body.addLayout(self.slots_box)
        bottom.addWidget(slots_card, 3)
        run_card = Card(padding=12, spacing=6)
        run_head = QHBoxLayout()
        run_head.addWidget(label("Last run", "section"))
        run_head.addStretch(1)
        self.run_state = Badge("not run yet", "neutral")
        run_head.addWidget(self.run_state)
        run_card.body.addLayout(run_head)
        self.run_report = label("Press Run to try every step, or select a step and run it "
                                "on its own.", "caption", wrap=True, selectable=True)
        run_card.body.addWidget(self.run_report)
        bottom.addWidget(run_card, 2)
        outer.addLayout(bottom)

        self.name_edit.textEdited.connect(lambda _t: self.changed.emit())
        self._rebuild_list()
        self._rebuild_slots()
        if self.flow["steps"]:
            self.steps_list.setCurrentRow(0)
        else:
            self._show_step(-1)

    # ================================================================
    # THE DETAIL PANEL
    # ================================================================
    def _build_detail(self):
        self.detail_title = label("", "section")
        self.detail.addWidget(self.detail_title)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("What this step does, in plain words")
        self.note_edit.textEdited.connect(self._edit_note)
        self.detail.addWidget(widgets.field("Description", self.note_edit))

        self.mode_box = widgets.combo([("fixed", "Do exactly this"),
                                       ("ai", "Let the assistant work it out")])
        self.mode_box.currentIndexChanged.connect(self._edit_mode)
        self.goal_edit = QLineEdit()
        self.goal_edit.setPlaceholderText("What the assistant should achieve here")
        self.goal_edit.textEdited.connect(lambda t: self._set("goal", t))
        self.mode_field = widgets.field(
            "How", self.mode_box,
            "'Work it out' survives the app having changed: the assistant plans this step "
            "fresh each time instead of repeating it exactly.")
        self.detail.addWidget(self.mode_field)
        self.goal_field = widgets.field("Goal for the assistant", self.goal_edit)
        self.detail.addWidget(self.goal_field)

        self.pages = QStackedWidget()
        self.page_for = {}
        self.page_for["act"] = self._act_page()
        self.page_for["wait"] = self._wait_page()
        self.page_for["wait_for"] = self._wait_for_page()
        self.page_for["choose"] = self._choose_page()
        self.page_for["check"] = self._check_page()
        self.page_for["code"] = self._code_page()
        for page in self.page_for.values():
            self.pages.addWidget(page)
        self.detail.addWidget(self.pages)

        options = Card(variant="flat", padding=12, spacing=10)
        options.body.addWidget(label("When it runs", "label"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.retries = QSpinBox()
        self.retries.setRange(-1, 5)
        self.retries.setSpecialValueText("Automatic")
        self.retries.valueChanged.connect(
            lambda v: self._set("retries", None if v < 0 else v))
        self.failure = widgets.combo([("", "Default")] + list(macros.ON_FAILURE))
        self.failure.currentIndexChanged.connect(
            lambda _i: self._set("on_failure", self.failure.currentData() or None))
        self.save_as = QLineEdit()
        self.save_as.setPlaceholderText("e.g. found_file")
        self.save_as.textEdited.connect(lambda t: self._set("save_as", t.strip() or None))
        self.wait_after = QDoubleSpinBox()
        self.wait_after.setRange(-1, 60)
        self.wait_after.setSingleStep(0.5)
        self.wait_after.setSpecialValueText("Automatic")
        self.wait_after.valueChanged.connect(
            lambda v: self._set("wait_after", None if v < 0 else v))
        grid.addWidget(label("Retries if it fails", "caption"), 0, 0)
        grid.addWidget(self.retries, 0, 1)
        grid.addWidget(label("If it still fails", "caption"), 0, 2)
        grid.addWidget(self.failure, 0, 3)
        grid.addWidget(label("Save its result as", "caption"), 1, 0)
        grid.addWidget(self.save_as, 1, 1)
        grid.addWidget(label("Pause afterwards (s)", "caption"), 1, 2)
        grid.addWidget(self.wait_after, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        options.body.addLayout(grid)
        options.body.addWidget(label("A saved result can be used by later steps as "
                                     "{{name}}; every step's result is also {{stepN}}.",
                                     "caption", wrap=True))
        self.options_card = options
        self.detail.addWidget(options)

        self.picture = QLabel()
        self.picture.setStyleSheet(f"border: 1px solid {theme.color('border')};"
                                   f"border-radius: 10px;")
        self.picture.hide()
        self.detail.addWidget(self.picture)
        self.result_label = label("", "mono", wrap=True, selectable=True)
        self.result_label.hide()
        self.detail.addWidget(self.result_label)
        self.detail.addStretch(1)

    def _act_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.skill_box = QComboBox()
        self.skill_box.setEditable(True)
        self.skill_box.addItems(_skill_choices())
        self.skill_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.skill_box.currentTextChanged.connect(self._edit_skill)
        layout.addWidget(widgets.field("Skill", self.skill_box))
        self.skill_doc = label("", "caption", wrap=True)
        layout.addWidget(self.skill_doc)
        layout.addWidget(label("Values", "label"))
        self.args_grid = QGridLayout()
        self.args_grid.setHorizontalSpacing(10)
        self.args_grid.setVerticalSpacing(6)
        layout.addLayout(self.args_grid)
        self.target_label = label("", "caption", wrap=True)
        layout.addWidget(self.target_label)
        return page

    def _wait_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.wait_seconds = QDoubleSpinBox()
        self.wait_seconds.setRange(0.1, 120)
        self.wait_seconds.setSingleStep(0.5)
        self.wait_seconds.valueChanged.connect(lambda v: self._set("seconds", v))
        layout.addWidget(widgets.field(
            "Seconds", self.wait_seconds,
            "Prefer 'Wait for something to appear': a fixed pause is a guess about how slow "
            "the app was on the day it was recorded."))
        return page

    def _wait_for_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.wait_text = QLineEdit()
        self.wait_text.setPlaceholderText("Text that will be on screen when it is ready")
        self.wait_text.textEdited.connect(lambda t: self._set("text", t))
        layout.addWidget(widgets.field("Wait until this appears", self.wait_text))
        self.wait_timeout = QDoubleSpinBox()
        self.wait_timeout.setRange(1, 120)
        self.wait_timeout.valueChanged.connect(lambda v: self._set("timeout", v))
        layout.addWidget(widgets.field("Give up after (seconds)", self.wait_timeout))
        return page

    def _choose_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.choose_text = QLineEdit()
        self.choose_text.setPlaceholderText("e.g. {{song}}, or 'the newest file'")
        self.choose_text.textEdited.connect(lambda t: self._set("looking_for", t))
        layout.addWidget(widgets.field(
            "Look for", self.choose_text,
            "Reads what is on screen and picks the item that best matches -- the song you "
            "asked for, whichever row it is in today."))
        self.choose_then = widgets.combo([("click", "Then click it"), ("find", "Only find it")])
        self.choose_then.currentIndexChanged.connect(
            lambda _i: self._set("then", self.choose_then.currentData()))
        layout.addWidget(widgets.field("And", self.choose_then))
        return page

    def _check_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.check_skill = QComboBox()
        self.check_skill.addItem("Read the screen", "")
        for name in _read_only_choices():
            self.check_skill.addItem(name, name)
        self.check_skill.currentIndexChanged.connect(
            lambda _i: self._set("tool", self.check_skill.currentData() or None))
        layout.addWidget(widgets.field("Look with", self.check_skill))
        self.check_expect = QLineEdit()
        self.check_expect.setPlaceholderText("e.g. {{song}} or 'Saved'")
        self.check_expect.textEdited.connect(lambda t: self._set("expect", t))
        layout.addWidget(widgets.field("It worked if this appears", self.check_expect))
        self.check_absent = QLineEdit()
        self.check_absent.setPlaceholderText("optional, e.g. 'Error'")
        self.check_absent.textEdited.connect(lambda t: self._set("expect_absent", t))
        layout.addWidget(widgets.field("And this does not", self.check_absent))
        return page

    def _code_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.code_view = widgets.CodeView("", read_only=False)
        self.code_view.setMinimumHeight(240)
        self.code_view.textChanged.connect(
            lambda: None if self._loading else self._set("code", self.code_view.toPlainText()))
        layout.addWidget(widgets.field(
            "Python", self.code_view,
            "Runs with DESKTOP, DOWNLOADS, DOCUMENTS and HOME defined, and every fill-in as a "
            "variable of the same name. print() what it did -- that is the step's result."))
        return page

    # ================================================================
    # SHOWING A STEP
    # ================================================================
    def _show_page(self, page):
        """
        Shows one kind's fields, sized to that page alone.

        A stacked widget is as tall as its tallest page, so a one-field Pause
        step sat in the space the code editor needs. Only the page in view gets
        to ask for room.
        """
        from PyQt6.QtWidgets import QSizePolicy
        for candidate in self.page_for.values():
            policy = QSizePolicy.Policy.Preferred if candidate is page else QSizePolicy.Policy.Ignored
            candidate.setSizePolicy(policy, policy)
        self.pages.setCurrentWidget(page)
        page.adjustSize()
        self.pages.adjustSize()

    def _step(self):
        row = self.steps_list.currentRow()
        steps = self.flow["steps"]
        return steps[row] if 0 <= row < len(steps) else None

    def _show_step(self, row):
        step = self._step()
        has = step is not None
        for widget in (self.note_edit, self.mode_field, self.pages, self.options_card):
            widget.setVisible(has)
        self.goal_field.setVisible(False)
        self.picture.hide()
        self.result_label.hide()
        for button in (self.up_button, self.down_button, self.copy_button, self.skip_button,
                       self.delete_button, self.step_run, self.from_here):
            button.setEnabled(has)
        if not has:
            self.detail_title.setText("No step selected" if self.flow["steps"]
                                      else "This skill has no steps yet -- add one below.")
            return
        self._loading = True
        kind = step.get("kind", "act")
        self.detail_title.setText(f"Step {row + 1} · {macros.STEP_KINDS.get(kind, kind)}")
        self.note_edit.setText(step.get("note", ""))
        is_act = kind == "act"
        self.mode_field.setVisible(is_act)
        ai = step.get("mode") == "ai"
        self.mode_box.setCurrentIndex(1 if ai else 0)
        self.goal_field.setVisible(is_act and ai)
        self.goal_edit.setText(step.get("goal") or step.get("note", ""))
        self._show_page(self.page_for.get(kind, self.page_for["act"]))
        self.retries.setValue(-1 if step.get("retries") in (None, "") else int(step["retries"]))
        index = self.failure.findData(step.get("on_failure") or "")
        self.failure.setCurrentIndex(max(0, index))
        self.save_as.setText(step.get("save_as") or "")
        wait = step.get("wait_after")
        self.wait_after.setValue(-1 if wait in (None, "") else float(wait))

        if is_act:
            self.skill_box.setCurrentText(step.get("tool", ""))
            self._fill_args(step)
            target = step.get("target") or {}
            if target:
                self.target_label.setText(
                    f"Clicks the {target.get('type') or 'control'} named "
                    f"'{target.get('name') or target.get('real_name') or '?'}'"
                    + (f" in '{target['window']}'" if target.get("window") else "")
                    + " -- found again by name each time, by its old position only as a "
                      "last resort.")
                self.target_label.show()
            else:
                self.target_label.hide()
        elif kind == "wait":
            self.wait_seconds.setValue(float(step.get("seconds", 1.0)))
        elif kind == "wait_for":
            self.wait_text.setText(step.get("text", ""))
            self.wait_timeout.setValue(float(step.get("timeout", 15)))
        elif kind == "choose":
            self.choose_text.setText(step.get("looking_for", ""))
            self.choose_then.setCurrentIndex(0 if step.get("then", "click") == "click" else 1)
        elif kind == "check":
            index = self.check_skill.findData(step.get("tool") or "")
            if index < 0 and step.get("tool"):
                self.check_skill.addItem(step["tool"], step["tool"])
                index = self.check_skill.count() - 1
            self.check_skill.setCurrentIndex(max(0, index))
            self.check_expect.setText(step.get("expect", ""))
            self.check_absent.setText(step.get("expect_absent", ""))
        elif kind == "code":
            self.code_view.setPlainText(step.get("code", ""))

        picture = step.get("picture")
        if picture:
            path = os.path.join(macros.shots_dir(self.flow.get("name", "")), picture)
            if os.path.isfile(path):
                pixmap = QPixmap(path)
                if not pixmap.isNull():
                    self.picture.setPixmap(pixmap.scaledToWidth(
                        min(480, pixmap.width()), Qt.TransformationMode.SmoothTransformation))
                    self.picture.show()
        status = self._statuses.get(row)
        if status is not None:
            self.result_label.setText(f"Last run: {status.status}"
                                      + (f" ({status.how})" if status.how else "")
                                      + f"\n{status.result[:1500]}")
            self.result_label.show()
        self._loading = False

    def _fill_args(self, step):
        while self.args_grid.count():
            item = self.args_grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        tool = step.get("tool")
        func = registry.FUNCTIONS.get(tool)
        doc = ((func.__doc__ or "").strip().split("\n")[0] if func else
               "This skill is not installed (or is switched off), so this step cannot run.")
        self.skill_doc.setText(doc)
        names = []
        if func is not None:
            import inspect
            try:
                names = [n for n, p in inspect.signature(func).parameters.items()
                         if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
            except (TypeError, ValueError):
                names = []
        args = step.get("args") or {}
        for extra in args:
            if extra not in names:
                names.append(extra)
        if step.get("target"):
            names = [n for n in names if n != "index"]
        if not names:
            self.args_grid.addWidget(label("This skill takes no values.", "caption"), 0, 0)
            return
        for row, name in enumerate(names):
            value = args.get(name, "")
            slot = _SLOT_ONLY.match(str(value)) if isinstance(value, str) else None
            self.args_grid.addWidget(label(name.replace("_", " "), "caption"), row, 0)
            edit = QLineEdit(self._slot_default(slot.group(1)) if slot else
                             ("" if value is None else str(value)))
            edit.setEnabled(not slot)
            edit.textEdited.connect(lambda t, n=name: self._edit_arg(n, t))
            self.args_grid.addWidget(edit, row, 1)
            varies = QCheckBox("changes each time")
            varies.setChecked(bool(slot))
            varies.setToolTip("Turn this value into a fill-in that is asked for (or worked "
                              "out from what you said) every time the skill runs")
            varies.toggled.connect(lambda on, n=name, e=edit: self._toggle_slot(n, on, e))
            self.args_grid.addWidget(varies, row, 2)
        self.args_grid.setColumnStretch(1, 1)

    def _slot_default(self, slot_name):
        for slot in self.flow.get("slots", []):
            if slot["name"] == slot_name:
                return f"{{{{{slot_name}}}}} (e.g. {slot.get('example') or slot.get('default', '')})"
        return f"{{{{{slot_name}}}}}"

    # ================================================================
    # EDITING
    # ================================================================
    def _set(self, key, value):
        if self._loading:
            return
        step = self._step()
        if step is None:
            return
        if value is None or value == "":
            step.pop(key, None)
        else:
            step[key] = value
        self._refresh_item(self.steps_list.currentRow())
        self.changed.emit()

    def _edit_note(self, text):
        self._set("note", text)

    def _edit_mode(self, _index):
        if self._loading:
            return
        ai = self.mode_box.currentData() == "ai"
        self._set("mode", "ai" if ai else "fixed")
        self.goal_field.setVisible(ai)

    def _edit_skill(self, name):
        if self._loading:
            return
        step = self._step()
        if step is None or name == step.get("tool"):
            return
        step["tool"] = name
        step.pop("target", None)
        self._fill_args(step)
        self._refresh_item(self.steps_list.currentRow())
        self.changed.emit()

    def _edit_arg(self, name, text):
        step = self._step()
        if step is None:
            return
        step.setdefault("args", {})[name] = text
        self._refresh_item(self.steps_list.currentRow())
        self.changed.emit()

    def _toggle_slot(self, arg_name, on, edit):
        step = self._step()
        if step is None:
            return
        args = step.setdefault("args", {})
        current = str(args.get(arg_name, ""))
        if on:
            slot_name = macros._unique_slot(arg_name, {s["name"] for s in self.flow["slots"]})
            self.flow["slots"].append({"name": slot_name,
                                       "label": f"{arg_name.replace('_', ' ').capitalize()}?",
                                       "default": current, "example": current})
            args[arg_name] = "{{" + slot_name + "}}"
            edit.setText(self._slot_default(slot_name))
            edit.setEnabled(False)
        else:
            match = _SLOT_ONLY.match(current)
            if match:
                slot = next((s for s in self.flow["slots"] if s["name"] == match.group(1)), None)
                args[arg_name] = (slot or {}).get("default", "")
                edit.setText(args[arg_name])
            edit.setEnabled(True)
            self._prune_slots()
        self._rebuild_slots()
        self._refresh_item(self.steps_list.currentRow())
        self.changed.emit()

    def _move(self, delta):
        row = self.steps_list.currentRow()
        target = row + delta
        steps = self.flow["steps"]
        if 0 <= row < len(steps) and 0 <= target < len(steps):
            steps[row], steps[target] = steps[target], steps[row]
            self._statuses.clear()
            self._rebuild_list()
            self.steps_list.setCurrentRow(target)
            self.changed.emit()

    def _duplicate(self):
        row = self.steps_list.currentRow()
        if 0 <= row < len(self.flow["steps"]):
            self.flow["steps"].insert(row + 1, copy.deepcopy(self.flow["steps"][row]))
            self._rebuild_list()
            self.steps_list.setCurrentRow(row + 1)
            self.changed.emit()

    def _toggle_skip(self):
        step = self._step()
        if step is not None:
            step["skip"] = not step.get("skip")
            if not step["skip"]:
                step.pop("skip")
            self._refresh_item(self.steps_list.currentRow())
            self.changed.emit()

    def _delete(self):
        row = self.steps_list.currentRow()
        if 0 <= row < len(self.flow["steps"]):
            del self.flow["steps"][row]
            self._prune_slots()
            self._statuses.clear()
            self._rebuild_list()
            self._rebuild_slots()
            self.steps_list.setCurrentRow(min(row, len(self.flow["steps"]) - 1))
            self.changed.emit()

    def _insert(self, kind):
        """Below the selected step: what 'add a pause after this' means to everyone."""
        templates = {
            "act": {"kind": "act", "tool": "open_app", "args": {}, "mode": "fixed",
                    "note": "Use a skill"},
            "wait": {"kind": "wait", "seconds": 1.0, "note": "Pause"},
            "wait_for": {"kind": "wait_for", "text": "", "timeout": 15,
                         "note": "Wait for something to appear"},
            "choose": {"kind": "choose", "looking_for": "", "then": "click",
                       "note": "Look and choose"},
            "check": {"kind": "check", "tool": None, "expect": "", "note": "Check that it worked"},
            "code": {"kind": "code", "code": "print('done')", "note": "Run some Python"},
        }
        row = self.steps_list.currentRow()
        position = row + 1 if row >= 0 else len(self.flow["steps"])
        self.flow["steps"].insert(position, dict(templates[kind]))
        self._statuses.clear()
        self._rebuild_list()
        self.steps_list.setCurrentRow(position)
        self.changed.emit()

    # ---- fill-ins ---------------------------------------------------------
    def _prune_slots(self):
        used = set()
        blob = json.dumps([{k: v for k, v in s.items() if k != "picture"}
                           for s in self.flow["steps"]])
        used.update(re.findall(r"\{\{(\w+)(?:\|\w+)?\}\}", blob))
        self.flow["slots"] = [s for s in self.flow.get("slots", []) if s["name"] in used]

    def _add_slot(self):
        name = widgets.ask_text(self, "Add a fill-in",
                                "A name for a value that changes each time, then use it in "
                                "any step as {{name}}.", "value")
        if not name:
            return
        name = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_") or "value"
        if any(s["name"] == name for s in self.flow["slots"]):
            return
        self.flow["slots"].append({"name": name, "label": f"{name.replace('_', ' ').capitalize()}?",
                                   "default": "", "example": ""})
        self._rebuild_slots()
        self.changed.emit()

    def _rebuild_slots(self):
        while self.slots_box.count():
            item = self.slots_box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if not self.flow.get("slots"):
            self.slots_box.addWidget(label("None yet. Tick 'changes each time' next to a value, "
                                           "or add one here.", "caption", wrap=True))
            return
        for slot in self.flow["slots"]:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            name = label("{{" + slot["name"] + "}}", "mono")
            name.setMinimumWidth(110)
            question = QLineEdit(slot.get("label", ""))
            question.setPlaceholderText("The question to ask")
            question.textEdited.connect(lambda t, s=slot: (s.__setitem__("label", t),
                                                           self.changed.emit()))
            default = QLineEdit(str(slot.get("default", "")))
            default.setPlaceholderText("default")
            default.textEdited.connect(lambda t, s=slot: (s.__setitem__("default", t),
                                                          self.changed.emit()))
            layout.addWidget(name)
            layout.addWidget(question, 2)
            layout.addWidget(default, 1)
            self.slots_box.addWidget(row)

    # ---- the list ---------------------------------------------------------
    def _describe(self, number, step):
        kind = step.get("kind", "act")
        note = step.get("note") or step.get("tool") or macros.STEP_KINDS.get(kind, kind)
        tags = []
        if kind == "act":
            tags.append(step.get("tool", "?"))
            if step.get("mode") == "ai":
                tags.append("worked out live")
        if step.get("retries") not in (None, ""):
            tags.append(f"retries {step['retries']}")
        if step.get("on_failure"):
            tags.append(dict(macros.ON_FAILURE).get(step["on_failure"], step["on_failure"]).lower())
        if step.get("save_as"):
            tags.append(f"saves {{{{{step['save_as']}}}}}")
        slots = sorted(set(re.findall(r"\{\{(\w+)", json.dumps(step.get("args") or {}))))
        if slots:
            tags.append("fill-ins: " + ", ".join(slots))
        if step.get("skip"):
            tags.insert(0, "SKIPPED")
        return f"{number}.  {note}" + (f"\n      {'  ·  '.join(tags)}" if tags else "")

    def _rebuild_list(self):
        current = self.steps_list.currentRow()
        self.steps_list.blockSignals(True)
        self.steps_list.clear()
        for number, step in enumerate(self.flow["steps"], start=1):
            item = QListWidgetItem(self._describe(number, step))
            self._decorate(item, number - 1, step)
            self.steps_list.addItem(item)
        self.steps_list.blockSignals(False)
        if 0 <= current < self.steps_list.count():
            self.steps_list.setCurrentRow(current)

    def _decorate(self, item, row, step):
        status = self._statuses.get(row)
        if status is not None and status.status in STATUS_ICONS:
            glyph, tone = STATUS_ICONS[status.status]
        else:
            glyph, tone = KIND_ICONS.get(step.get("kind", "act"), "bolt"), (
                "dim" if step.get("skip") else "accent")
        item.setIcon(icons.qicon(glyph, 32, tone))
        if step.get("skip"):
            item.setForeground(theme.qcolor("dim"))

    def _refresh_item(self, row):
        if 0 <= row < len(self.flow["steps"]):
            item = self.steps_list.item(row)
            if item is not None:
                item.setText(self._describe(row + 1, self.flow["steps"][row]))
                self._decorate(item, row, self.flow["steps"][row])

    # ================================================================
    # RUNNING
    # ================================================================
    def current_flow(self):
        flow = copy.deepcopy(self.flow)
        flow["name"] = macros.slug(self.name_edit.text().strip() or flow.get("name", "skill"))
        flow["description"] = self.description.text().strip()
        flow["version"] = max(2, int(flow.get("version", 2)))
        return flow

    def _ask_values(self):
        flow = self.current_flow()
        if not flow.get("slots"):
            return {}
        dialog = widgets.Dialog("Fill in the values", "What this run should use. The "
                                "assistant fills these in from what you say when it runs "
                                "the skill itself.", self, width=480)
        form = widgets.ArgumentForm(slots=flow["slots"])
        dialog.body.addWidget(form)
        dialog.add_button("Cancel", "ghost", reject=True)
        dialog.add_button("Run", "primary", accept=True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return form.values()

    def run_all(self):
        self._run(start_at=1, only=None)

    def running(self) -> bool:
        return self._run_task is not None and self._run_task.isRunning()

    def hideEvent(self, event):  # noqa: N802 - Qt's name
        # Leaving the page, closing its window or replacing the draft hides the
        # editor; what it started stops with it. Minimising is not leaving.
        window = self.window()
        if window is None or not window.isMinimized():
            self.stop_run("the step editor was closed")
        super().hideEvent(event)

    def _run_or_stop(self):
        if self.running():
            self.stop_run("stopped from the step editor")
        else:
            self.run_all()

    def stop_run(self, why="stopped from the step editor"):
        """Stops a run at once: the step in progress is the last one."""
        import stopper
        if self.running():
            stopper.request(why)
            self.run_report.setText("Stopping…")
            self.run_button.setEnabled(False)

    def _show_running(self, running):
        if running:
            self.run_button.setText("Stop")
            self.run_button.set_variant("danger")
            self.run_button.set_glyph("stop")
            self.run_button.setToolTip("Stop the run (or press Esc)")
        else:
            self.run_button.setText("Run")
            self.run_button.set_variant("secondary")
            self.run_button.set_glyph("play")
            self.run_button.setToolTip("")
        self.run_button.setEnabled(True)
        self.step_run.setEnabled(not running)
        self.from_here.setEnabled(not running)

    def run_one(self):
        row = self.steps_list.currentRow()
        if row >= 0:
            self._run(only=row + 1)

    def run_from(self):
        row = self.steps_list.currentRow()
        if row >= 0:
            self._run(start_at=row + 1)

    def _run(self, start_at=1, only=None):
        if self._run_task is not None and self._run_task.isRunning():
            return
        values = self._ask_values()
        if values is None:
            return
        flow = self.current_flow()
        self._statuses = {}
        self._rebuild_list()
        self.run_state.set_tone("accent", "running")
        self.run_report.setText("Running… press Esc or Stop to stop it.")
        self._show_running(True)

        def work(report):
            results, _filled = macros.run_flow(flow, values, start_at=start_at, only=only,
                                               progress=lambda index, result: report((index, result)))
            return results

        self._run_task = workers.run(work, on_done=self._run_done, on_failed=self._run_failed,
                                     on_progress=self._run_progress)

    def _run_progress(self, payload):
        index, result = payload
        self._statuses[index] = result
        self._refresh_item(index)
        if index == self.steps_list.currentRow():
            self._show_step(index)

    def _run_done(self, results):
        import stopper
        self._show_running(False)
        failed = sum(1 for r in results if r.status == "failed")
        if stopper.requested():
            self.run_state.set_tone("warning", "stopped")
            self.run_report.setText(f"Stopped: {stopper.reason()}.\n"
                                    + "\n".join(r.line() for r in results))
            return
        self.run_state.set_tone("success" if not failed else "danger",
                                "worked" if not failed else f"{failed} failed")
        self.run_report.setText("\n".join(r.line() for r in results) or "Nothing ran.")

    def _run_failed(self, error):
        self._show_running(False)
        self.run_state.set_tone("danger", "crashed")
        self.run_report.setText(error)

    # ================================================================
    # SAVING
    # ================================================================
    def show_json(self):
        dialog = widgets.Dialog("The raw steps", "Exactly what is saved. Read-only here -- "
                                "use the editor to change it.", self, width=760)
        view = widgets.CodeView(json.dumps(self.current_flow(), indent=2), language="json")
        view.setMinimumHeight(460)
        dialog.body.addWidget(view)
        dialog.add_button("Close", "primary", accept=True)
        dialog.exec()

    def _save(self):
        flow = self.current_flow()
        self._prune_slots()
        flow["slots"] = list(self.flow.get("slots", []))
        if not [s for s in flow.get("steps", []) if not s.get("skip")]:
            widgets.confirm(self, "Nothing to run", "Every step is skipped or deleted, so this "
                            "skill would do nothing. Restore a step before saving.", "OK")
            return
        self.saved.emit(flow)


class FlowEditorDialog(widgets.Dialog):
    """The editor in its own window, saving a recording or skill in recordings/."""

    def __init__(self, flow, parent=None, on_saved=None):
        super().__init__(f"Steps · {flow.get('name', 'skill')}",
                         "Every step of this skill. Change anything; nothing is written until "
                         "you save.", parent, width=1080)
        self.resize(1160, 780)
        self.editor = FlowEditor(flow)
        self.editor.saved.connect(self._saved)
        self.body.addWidget(self.editor, 1)
        self._on_saved = on_saved
        self.add_button("Close", "ghost", reject=True)

    def done(self, result):  # noqa: D401 - Qt's name; every way of closing ends here
        # Closing the editor stops what it started. A replay left running with
        # its window gone kept clicking, with nothing on screen to stop it.
        self.editor.stop_run("the step editor was closed")
        super().done(result)

    def _saved(self, flow):
        old_name = macros.slug(self.editor.flow.get("name", ""))
        path = macros.save(flow)
        if old_name and old_name != flow["name"] and os.path.isfile(macros.path_for(old_name)):
            # Renamed: the old file goes, so the skill is not listed twice.
            try:
                os.remove(macros.path_for(old_name))
            except Exception:
                pass
        registry.macro_saved(flow["name"], previous=old_name)
        if self._on_saved:
            self._on_saved(flow, path)
        self.accept()
