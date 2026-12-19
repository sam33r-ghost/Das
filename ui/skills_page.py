"""
================================================================
UI / SKILLS - everything Das can do, and the switches for it
================================================================
Three views:

  Plugins        installed plugins: what each one adds, what it may reach for,
                 its own settings, on/off for the whole plugin or one function.
  Your skills    skills made in the app -- recorded, built, kept from a task --
                 each one opens in the step editor, step by step.
  Needs review   anything new or changed that is not allowed to run yet.
"""
import os
import subprocess

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
                             QListWidgetItem, QStackedWidget, QSplitter, QScrollArea,
                             QFrame, QLineEdit, QFileDialog, QDialog, QLabel)

import macros
import registry
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, IconButton, Badge, Card, Toggle

_STATE_BADGES = {"active": ("On", "success"), "disabled": ("Off", "neutral"),
                 "new": ("Needs review", "warning"), "changed": ("Changed · review", "warning"),
                 "broken": ("Did not load", "danger")}


def _open_folder(path):
    try:
        os.startfile(path)
    except Exception:
        subprocess.Popen(["explorer", path])


class SkillsPage(QWidget):
    toast = pyqtSignal(str, str)
    polish_requested = pyqtSignal(str)          # recording name -> Teach
    community_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 24, 32, 24)
        outer.setSpacing(14)
        header = widgets.PageHeader(
            "Skills", "Everything Das can do: plugins, skills you made, and anything "
                      "waiting for you to review it.", eyebrow="Das")
        header.add_action(Button("Install from file…", "secondary", icon="upload",
                                 on_click=self._install_from_file))
        header.add_action(Button("Browse Community", "secondary", icon="community",
                                 on_click=self.community_requested.emit))
        header.add_action(IconButton("refresh", "Rescan plugins and skills",
                                     on_click=self._rescan))
        outer.addWidget(header)
        self.view = widgets.Segmented([("plugins", "Plugins"), ("skills", "Your skills"),
                                       ("review", "Needs review")])
        self.view.changed.connect(self._switch)
        outer.addWidget(self.view)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self._build_plugins()
        self._build_skills()
        self._build_review()
        self.refresh()

    # ================================================================
    # PLUGINS
    # ================================================================
    def _build_plugins(self):
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 10, 0)
        self.plugin_search = widgets.SearchBox("Filter plugins")
        self.plugin_search.textChanged.connect(self._fill_plugins)
        left_layout.addWidget(self.plugin_search)
        self.plugin_list = QListWidget()
        # Each row is a widget with its own margins. Item padding would be
        # taken out of the row's height, not added around it (see theme.py).
        self.plugin_list.setProperty("rows", "widgets")
        self.plugin_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.plugin_list.currentItemChanged.connect(lambda *_: self._show_plugin())
        left_layout.addWidget(self.plugin_list, 1)
        splitter.addWidget(left)
        self.plugin_detail_scroll = QScrollArea()
        self.plugin_detail_scroll.setWidgetResizable(True)
        self.plugin_detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.plugin_detail = QWidget()
        self.plugin_detail_layout = QVBoxLayout(self.plugin_detail)
        self.plugin_detail_layout.setContentsMargins(10, 0, 4, 0)
        self.plugin_detail_layout.setSpacing(12)
        self.plugin_detail_scroll.setWidget(self.plugin_detail)
        splitter.addWidget(self.plugin_detail_scroll)
        splitter.setSizes([300, 700])
        self.stack.addWidget(splitter)

    def _fill_plugins(self):
        wanted = self.plugin_search.text().strip().lower()
        current = self._current_plugin_id()
        self.plugin_list.blockSignals(True)
        self.plugin_list.clear()
        from ui.community_page import _tile
        for info in registry.plugins_index():
            manifest = info.manifest
            caption = manifest.description if manifest else (info.error or "")
            if wanted and wanted not in (info.name + caption + info.id).lower():
                continue
            badge_text, tone = _STATE_BADGES.get(info.state, (info.state, "neutral"))
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(6, 6, 6, 6)
            row_layout.setSpacing(10)
            row_layout.addWidget(_tile(info.name, 30))
            text = QVBoxLayout()
            text.setSpacing(1)
            top = QHBoxLayout()
            top.setSpacing(6)
            name = QLabel(info.name)
            name.setStyleSheet("font-weight: 600;")
            top.addWidget(name)
            if info.state != "active":
                top.addWidget(Badge(badge_text, tone))
            top.addStretch(1)
            text.addLayout(top)
            text.addWidget(widgets.ElidedLabel(caption, "caption"))
            row_layout.addLayout(text, 1)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, info.id)
            self.plugin_list.addItem(item)
            self.plugin_list.setItemWidget(item, row)
            # Measured only once the row is in the list and styled: before that
            # its labels report Qt's default font, smaller than the theme's,
            # and the rows come out too short for their two lines.
            row.ensurePolished()
            item.setSizeHint(row.sizeHint())
            if info.id == current:
                self.plugin_list.setCurrentItem(item)
        self.plugin_list.blockSignals(False)
        if self.plugin_list.currentItem() is None and self.plugin_list.count():
            self.plugin_list.setCurrentRow(0)
        self._show_plugin()

    def _current_plugin_id(self):
        item = self.plugin_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
            elif item.layout() is not None:
                self._clear(item.layout())

    def _show_plugin(self):
        self._clear(self.plugin_detail_layout)
        plugin_id = self._current_plugin_id()
        info = registry.plugin_info(plugin_id) if plugin_id else None
        if info is None:
            self.plugin_detail_layout.addWidget(widgets.EmptyState(
                "skills", "No plugin selected", "Pick one on the left to see what it does."))
            self.plugin_detail_layout.addStretch(1)
            return
        manifest = info.manifest
        head = QHBoxLayout()
        head.addWidget(label(info.name, "title"))
        text, tone = _STATE_BADGES.get(info.state, (info.state, "neutral"))
        head.addWidget(Badge(text, tone))
        head.addStretch(1)
        if info.state in ("active", "disabled"):
            switch = Toggle(info.state == "active")
            switch.setToolTip("Turn the whole plugin on or off")
            switch.toggled.connect(lambda on, p=info.id: self._enable_plugin(p, on))
            head.addWidget(switch)
        self.plugin_detail_layout.addLayout(head)
        if manifest is not None:
            self.plugin_detail_layout.addWidget(label(
                f"Version {manifest.version} · by {manifest.author or 'unknown'}"
                f" · {info.id}", "caption"))
            self.plugin_detail_layout.addWidget(label(manifest.description, "subtitle", wrap=True))

        if info.state in ("new", "changed"):
            banner = Card("warning", padding=14)
            banner.body.addWidget(label(
                "This plugin is not running: " + ("it is new" if info.state == "new" else
                                                   "it changed since you approved it")
                + ". Read what it contains, then approve it.", wrap=True))
            banner.body.addWidget(Button("Review and approve", "primary", icon="review",
                                         on_click=lambda p=info.id: self._review(p)),
                                  0, Qt.AlignmentFlag.AlignLeft)
            self.plugin_detail_layout.addWidget(banner)
        if info.state == "broken":
            problem = Card("danger", padding=14)
            problem.body.addWidget(label("It did not load:", "label"))
            problem.body.addWidget(label(str(info.error or "")[-1200:], "mono", wrap=True,
                                         selectable=True))
            self.plugin_detail_layout.addWidget(problem)

        if manifest is not None and manifest.permissions:
            perms = Card(padding=14, spacing=8)
            perms.body.addWidget(label("It may", "label"))
            from ui.review import PERMISSIONS
            for permission in manifest.permissions:
                perms.body.addWidget(label(f"•  {PERMISSIONS.get(permission, permission)}"))
            self.plugin_detail_layout.addWidget(perms)

        functions = Card(padding=14, spacing=6)
        functions.body.addWidget(label("Skills it adds", "label"))
        tools = {t.name: t for t in registry.plugin_tools(info.id)}
        if not info.functions:
            functions.body.addWidget(label("None.", "caption"))
        for entry in info.functions:
            row = QHBoxLayout()
            text_column = QVBoxLayout()
            text_column.setSpacing(1)
            text_column.addWidget(label(entry["name"], "mono"))
            text_column.addWidget(label(entry.get("summary") or "", "caption", wrap=True))
            row.addLayout(text_column, 1)
            tool = tools.get(entry["name"])
            if tool is not None and not tool.shadowed:
                try_button = Button("Try", "ghost", icon="play")
                try_button.clicked.connect(lambda _c=False, t=tool: self._try_tool(t))
                row.addWidget(try_button)
                switch = Toggle(tool.enabled)
                switch.setToolTip("Offer this skill to the assistant")
                switch.toggled.connect(lambda on, n=tool.name: self._enable_tool(n, on))
                row.addWidget(switch)
            functions.body.addLayout(row)
        self.plugin_detail_layout.addWidget(functions)

        settings = registry.plugin_settings(info.id)
        if settings:
            box = Card(padding=14, spacing=10)
            box.body.addWidget(label("Settings", "label"))
            for setting in settings:
                box.body.addWidget(self._setting_widget(info.id, setting))
            self.plugin_detail_layout.addWidget(box)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addWidget(Button("View code", "secondary", icon="code",
                                 on_click=lambda p=info.id: self._review(p)))
        actions.addWidget(Button("Open folder", "secondary", icon="folder",
                                 on_click=lambda f=info.folder: _open_folder(f)))
        actions.addWidget(Button("Share…", "secondary", icon="upload",
                                 on_click=lambda p=info.id: self._share_plugin(p)))
        developing = Toggle(registry._developing(info.id))
        developing.setToolTip("I am writing this plugin myself: load my edits without asking "
                              "me to re-approve them")
        developing.toggled.connect(lambda on, p=info.id: registry.set_developing(p, on))
        actions.addStretch(1)
        actions.addWidget(label("I'm developing this", "caption"))
        actions.addWidget(developing)
        actions.addWidget(Button("Uninstall", "danger", icon="delete",
                                 on_click=lambda p=info.id: self._uninstall(p)))
        self.plugin_detail_layout.addLayout(actions)
        self.plugin_detail_layout.addStretch(1)

    def _setting_widget(self, plugin_id, setting):
        kind = setting.get("kind", "text")
        if kind == "bool":
            control = Toggle(bool(setting.get("value")))
            control.toggled.connect(lambda on, k=setting["key"]:
                                    registry.set_plugin_setting(plugin_id, k, on))
            return widgets.setting_row(setting["label"], setting.get("help", ""), control)
        if kind == "choice":
            control = widgets.combo(setting.get("choices") or [], setting.get("value"))
            control.currentIndexChanged.connect(
                lambda _i, c=control, k=setting["key"]:
                registry.set_plugin_setting(plugin_id, k, widgets.combo_value(c)))
            return widgets.field(setting["label"], control, setting.get("help", ""))
        edit = QLineEdit("" if kind == "secret" else str(setting.get("value") or ""))
        if kind == "secret":
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("saved" if setting.get("value") else "not set")
        edit.editingFinished.connect(
            lambda e=edit, k=setting["key"]: (registry.set_plugin_setting(plugin_id, k, e.text()),
                                              self.toast.emit("Saved.", "success")))
        return widgets.field(setting["label"], edit, setting.get("help", ""))

    def _enable_plugin(self, plugin_id, on):
        self.toast.emit(registry.enable_plugin(plugin_id, on), "info")
        self.refresh()

    def _enable_tool(self, name, on):
        message = registry.enable(name) if on else registry.disable(name)
        self.toast.emit(message, "info")

    def _try_tool(self, tool):
        dialog = widgets.Dialog(f"Try {tool.name}", tool.summary, self, width=520)
        form = widgets.ArgumentForm(func=tool.func)
        if form.empty:
            dialog.body.addWidget(label("It takes no values.", "caption"))
        dialog.body.addWidget(form)
        output = label("", "mono", wrap=True, selectable=True)
        dialog.body.addWidget(output)
        spinner = widgets.Spinner(16)
        spinner.hide()
        dialog.buttons.insertWidget(0, spinner)
        dialog.add_button("Close", "ghost", reject=True)

        def go():
            from agent import call_tool
            spinner.start()
            output.setText("Running…")
            workers.run(lambda: str(call_tool(tool.name, registry.FUNCTIONS.get(tool.name,
                                                                                tool.func),
                                              form.values())),
                        on_done=lambda text: (spinner.stop(), output.setText(text[:4000])),
                        on_failed=lambda error: (spinner.stop(), output.setText(error)))
        dialog.add_button("Run it", "primary", on_click=go)
        dialog.exec()

    def _review(self, plugin_id):
        from ui.review import ReviewDialog
        dialog = ReviewDialog(plugin_id, self)
        dialog.exec()
        if dialog.message:
            self.toast.emit(dialog.message, "success" if "approved" in dialog.message else "info")
        self.refresh()

    def _uninstall(self, plugin_id):
        info = registry.plugin_info(plugin_id)
        if widgets.confirm(self, f"Uninstall {info.name if info else plugin_id}?",
                           "Its folder goes to the Recycle Bin, so you can get it back.",
                           "Uninstall", danger=True):
            self.toast.emit(registry.remove_plugin(plugin_id), "info")
            self.refresh()

    def _share_plugin(self, plugin_id):
        import community
        path, entry = community.export_plugin(plugin_id)
        if path is None:
            self.toast.emit(entry, "danger")
            return
        self._show_share(path, entry)

    def _show_share(self, path, entry):
        import json
        dialog = widgets.Dialog("Share it", "The zip is ready. Send it to anyone -- they can "
                                "install it with 'Install from file'. To list it on the "
                                "Community page, put the folder in a GitHub repository and "
                                "add this entry to community/index.json in a pull request.",
                                self, width=640)
        dialog.body.addWidget(label(path, "mono", selectable=True, wrap=True))
        view = widgets.CodeView(json.dumps(entry, indent=2), language="json")
        view.setMinimumHeight(220)
        dialog.body.addWidget(view)
        dialog.add_button("Open folder", "secondary",
                          on_click=lambda: _open_folder(os.path.dirname(path)))
        dialog.add_button("Done", "primary", accept=True)
        dialog.exec()

    def _install_from_file(self):
        import community
        path, _filter = QFileDialog.getOpenFileName(self, "Install a plugin", "",
                                                    "Plugin zip (*.zip);;All files (*.*)")
        if not path:
            folder = QFileDialog.getExistingDirectory(self, "…or choose a plugin folder")
            if not folder:
                return
            path = folder
        plugin_id, message = community.install_from_path(path)
        self.toast.emit(message, "success" if plugin_id else "danger")
        self.refresh()
        if plugin_id:
            self.view.set_current("review")
            self._switch("review")
            self._review(plugin_id)

    def _rescan(self):
        def done(count):
            self.toast.emit(f"Rescanned: {registry.status()}.", "info")
            self.refresh()
        workers.run(registry.reload, on_done=done)

    # ================================================================
    # YOUR SKILLS (step lists)
    # ================================================================
    def _build_skills(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.skill_search = widgets.SearchBox("Filter your skills")
        self.skill_search.textChanged.connect(self._fill_skills)
        top.addWidget(self.skill_search)
        top.addStretch(1)
        top.addWidget(label("Recorded, built or kept from a task -- every one is a list of "
                            "steps you can open and change.", "caption"))
        layout.addLayout(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        self.skill_cards = QVBoxLayout(holder)
        self.skill_cards.setContentsMargins(0, 0, 6, 0)
        self.skill_cards.setSpacing(10)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)
        self.stack.addWidget(page)

    def _fill_skills(self):
        self._clear(self.skill_cards)
        wanted = self.skill_search.text().strip().lower()
        shown = 0
        for macro, path in macros.all_macros():
            name = macros.slug(macro.get("name", ""))
            if wanted and wanted not in (name + macro.get("description", "")).lower():
                continue
            self.skill_cards.addWidget(self._skill_card(macro, name, path))
            shown += 1
        if not shown:
            self.skill_cards.addWidget(widgets.EmptyState(
                "teach", "No skills of your own yet",
                "Teach Das something on the Teach page: describe it, show it once, or keep "
                "a task that worked."))
        self.skill_cards.addStretch(1)

    def _skill_card(self, macro, name, path):
        card = Card(padding=14, spacing=8)
        tool = registry.get(name)
        head = QHBoxLayout()
        head.addWidget(icons.Icon("flow", 16, "accent"))
        head.addWidget(label(name, "section"))
        made = macro.get("made_by") or {}
        origin = made.get("origin") or ("recorded" if any(
            s.get("source") == "you" for s in macro.get("steps", [])) else "recorded")
        head.addWidget(Badge({"described": "built", "recording": "built from a recording",
                              "task": "from a task", "script": "from a script"}.get(origin,
                                                                                    origin),
                             "info"))
        trusted = bool(tool and tool.trusted)
        head.addWidget(Badge("approved" if trusted else "needs approval",
                             "success" if trusted else "warning"))
        head.addStretch(1)
        if tool is not None and not tool.shadowed:
            switch = Toggle(tool.enabled)
            switch.toggled.connect(lambda on, n=name: self._enable_tool(n, on))
            head.addWidget(switch)
        card.body.addLayout(head)
        if macro.get("description"):
            card.body.addWidget(label(macro["description"], "subtitle", wrap=True))
        steps = [s for s in macro.get("steps", []) if not s.get("skip")]
        preview = " → ".join((s.get("note") or s.get("tool") or s.get("kind", "step"))[:40]
                             for s in steps[:5]) + (" → …" if len(steps) > 5 else "")
        card.body.addWidget(label(f"{len(steps)} steps: {preview}", "caption", wrap=True))
        slots = macro.get("slots") or []
        if slots:
            card.body.addWidget(label("Fill-ins: " + ", ".join(s["name"] for s in slots),
                                      "caption"))
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addWidget(Button("Open steps", "secondary", icon="steps",
                                 on_click=lambda m=macro: self._open_steps(m)))
        if not trusted:
            actions.addWidget(Button("Approve", "primary", icon="done",
                                     on_click=lambda n=name, m=macro: self._approve_skill(n, m)))
        actions.addWidget(Button("Polish with the builder", "ghost", icon="robot",
                                 on_click=lambda n=name: self.polish_requested.emit(n)))
        actions.addWidget(Button("Share", "ghost", icon="upload",
                                 on_click=lambda n=name: self._share_skill(n)))
        actions.addStretch(1)
        actions.addWidget(IconButton("delete", "Delete this skill",
                                     on_click=lambda n=name: self._delete_skill(n)))
        card.body.addLayout(actions)
        return card

    def _open_steps(self, macro):
        from ui.flow_editor import FlowEditorDialog
        dialog = FlowEditorDialog(macro, self, on_saved=lambda flow, path:
                                  self.toast.emit(f"Saved {flow['name']}.", "success"))
        dialog.exec()
        self.refresh()

    def _approve_skill(self, name, macro):
        steps = "\n".join(f"{n}. {s.get('note') or s.get('tool')}"
                          for n, s in enumerate(macro.get("steps", []), start=1)
                          if not s.get("skip"))
        if widgets.confirm(self, f"Approve {name}?",
                           f"It will be able to run these steps whenever the assistant "
                           f"decides to use it:\n\n{steps}", "Approve"):
            self.toast.emit(registry.trust_macro(name), "success")
            self.refresh()

    def _share_skill(self, name):
        import community
        path, entry = community.export_skill(name)
        if path is None:
            self.toast.emit(entry, "danger")
            return
        self._show_share(path, entry)

    def _delete_skill(self, name):
        if widgets.confirm(self, f"Delete {name}?", "It goes to the Recycle Bin.",
                           "Delete", danger=True):
            self.toast.emit(registry.remove(name), "info")
            self.refresh()

    # ================================================================
    # NEEDS REVIEW
    # ================================================================
    def _build_review(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        self.review_cards = QVBoxLayout(holder)
        self.review_cards.setContentsMargins(0, 0, 6, 0)
        self.review_cards.setSpacing(10)
        scroll.setWidget(holder)
        self.stack.addWidget(scroll)

    def _fill_review(self):
        self._clear(self.review_cards)
        count = 0
        for info in registry.pending_plugins():
            card = Card("warning", padding=14, spacing=6)
            row = QHBoxLayout()
            row.addWidget(icons.Icon("review", 16, "warning"))
            row.addWidget(label(f"{info.name} -- plugin, "
                                + ("new" if info.state == "new" else "changed"), "section"))
            row.addStretch(1)
            row.addWidget(Button("Review", "primary",
                                 on_click=lambda p=info.id: self._review(p)))
            card.body.addLayout(row)
            if info.manifest:
                card.body.addWidget(label(info.manifest.description, "caption", wrap=True))
            self.review_cards.addWidget(card)
            count += 1
        for tool in registry.pending_approval():
            card = Card("warning", padding=14, spacing=6)
            row = QHBoxLayout()
            row.addWidget(icons.Icon("flow" if tool.origin == "recorded" else "code", 16,
                                     "warning"))
            row.addWidget(label(f"{tool.name} -- {'skill made of steps' if tool.origin == 'recorded' else 'generated tool'}",
                                "section"))
            row.addStretch(1)
            if tool.origin == "recorded":
                try:
                    macro = macros.load(tool.source_path)
                except Exception:
                    macro = None
                if macro is not None:
                    row.addWidget(Button("Open steps", "secondary",
                                         on_click=lambda m=macro: self._open_steps(m)))
                    row.addWidget(Button("Approve", "primary",
                                         on_click=lambda n=tool.name, m=macro:
                                         self._approve_skill(n, m)))
            else:
                row.addWidget(Button("Approve", "primary",
                                     on_click=lambda n=tool.name: (
                                         self.toast.emit(registry.trust(n), "success"),
                                         self.refresh())))
            card.body.addLayout(row)
            self.review_cards.addWidget(card)
            count += 1
        if not count:
            self.review_cards.addWidget(widgets.EmptyState(
                "shield", "Nothing waiting", "Everything installed has been approved. New "
                "plugins and skills will appear here until you look at them."))
        self.review_cards.addStretch(1)
        self.view.set_count("review", count)

    # ================================================================
    def _switch(self, key):
        self.stack.setCurrentIndex({"plugins": 0, "skills": 1, "review": 2}.get(key, 0))

    def refresh(self):
        self._fill_plugins()
        self._fill_skills()
        self._fill_review()

    def show_review(self):
        self.view.set_current("review")
        self._switch("review")
