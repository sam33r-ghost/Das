"""
================================================================
UI / COMMUNITY - plugins other people made, and sharing yours
================================================================
The catalogue lives on GitHub (community/__init__.py), so a new plugin is
listed by a pull request and appears here without anyone updating the app.
Installing one never runs it: it lands in Skills > Needs review, and the review
window opens straight away so you can read it.
"""
import os
import zlib

from PyQt6.QtCore import Qt, pyqtSignal, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QScrollArea,
                             QFrame, QLineEdit, QPlainTextEdit, QDialog, QLabel)

import community
import registry
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, IconButton, Badge, Card

_TILE_COLOURS = ["#7C6CFF", "#3DD68C", "#F2B544", "#FF6B6B", "#5AB0FF", "#E879F9",
                 "#2DD4BF", "#FB923C"]


def _tile(name, size=40):
    letter = (name or "?").strip()[:1].upper()
    colour = _TILE_COLOURS[zlib.crc32(name.encode("utf-8")) % len(_TILE_COLOURS)]
    tile = QLabel(letter)
    tile.setFixedSize(size, size)
    tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tile.setStyleSheet(f"background: {colour}; color: white; border-radius: {size // 4}px;"
                       f"font-family: '{theme.FONT_DISPLAY}'; font-size: {size // 2}px;"
                       f"font-weight: 700;")
    return tile


class PluginCard(QFrame):
    install = pyqtSignal(dict)
    details = pyqtSignal(dict)

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setProperty("card", "true")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(200)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(_tile(entry.get("name", "?")))
        names = QVBoxLayout()
        names.setSpacing(1)
        title = QLabel(entry.get("name", ""))
        title.setStyleSheet("font-weight: 600; font-size: 14px;")
        names.addWidget(title)
        names.addWidget(label(f"by {entry.get('author') or 'someone'}", "caption"))
        head.addLayout(names, 1)
        if entry.get("official"):
            head.addWidget(Badge("Official", "accent"), 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        text = entry.get("description", "")
        short = text if len(text) <= 150 else text[:147].rsplit(" ", 1)[0] + "…"
        description = label(short, "muted", wrap=True)
        description.setToolTip(text if short != text else "")
        description.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(description, 1)
        tags = QHBoxLayout()
        tags.setSpacing(4)
        for tag in (entry.get("tags") or [])[:3]:
            tags.addWidget(Badge(tag, "neutral"))
        tags.addStretch(1)
        layout.addLayout(tags)
        foot = QHBoxLayout()
        count = len(entry.get("permissions") or [])
        foot.addWidget(label(f"v{entry.get('version', '?')} · "
                             f"{count} permission{'s' if count != 1 else ''}", "caption"))
        foot.addStretch(1)
        self.button = Button("", "primary")
        self.button.clicked.connect(lambda: self.install.emit(self.entry))
        foot.addWidget(self.button)
        layout.addLayout(foot)
        self.refresh_status()

    def refresh_status(self):
        status = community.status_of(self.entry)
        text, variant, enabled = {
            "available": ("Install", "primary", True),
            "update": ("Update", "primary", True),
            "installed": ("Installed", "ghost", False),
            "incompatible": ("Needs a newer Das", "ghost", False),
        }[status]
        self.button.setText(text)
        self.button.set_variant(variant)
        self.button.setEnabled(enabled)
        if status == "installed":
            self.button.set_glyph("check")

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and \
                not self.button.geometry().contains(event.position().toPoint()):
            self.details.emit(self.entry)
        super().mousePressEvent(event)


class CommunityPage(QWidget):
    toast = pyqtSignal(str, str)
    installed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        self.entries = []
        self.cards = []
        self.tag = "all"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.page = widgets.ScrollPage(max_width=1120)
        outer.addWidget(self.page)

        header = widgets.PageHeader(
            "Community", "Plugins other people made. Each one is shown to you, file by file, "
                         "and does nothing until you approve it.", eyebrow="Das")
        header.add_action(Button("Create a plugin", "secondary", icon="add",
                                 on_click=self._create))
        header.add_action(Button("Share yours", "secondary", icon="upload",
                                 on_click=self._share))
        header.add_action(IconButton("refresh", "Fetch the latest catalogue",
                                     on_click=lambda: self.load(refresh=True)))
        self.page.add(header)

        trust_note = Card("flat", padding=12)
        row = QHBoxLayout()
        row.addWidget(icons.Icon("shield", 18, "accent"))
        row.addWidget(label("Plugins are code that runs on your PC. Das never runs one you have "
                            "not approved, shows you everything it contains first, and asks again "
                            "whenever it changes.", "muted", wrap=True), 1)
        trust_note.body.addLayout(row)
        self.page.add(trust_note)

        controls = QHBoxLayout()
        self.search = widgets.SearchBox("Search plugins")
        self.search.textChanged.connect(self._fill)
        controls.addWidget(self.search)
        controls.addStretch(1)
        self.source = label("", "caption")
        controls.addWidget(self.source)
        self.page.add(controls)
        self.tags = QHBoxLayout()
        self.tags.setSpacing(6)
        self.page.add(self.tags)

        self.grid_holder = QWidget()
        self.grid = QGridLayout(self.grid_holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.page.add(self.grid_holder)

        publish = Card(padding=18, spacing=10)
        publish.body.addWidget(label("Publish a plugin", "section"))
        for number, text in enumerate((
                "Make it: Create a plugin gives you a working folder to start from, or turn a "
                "skill you built into a plugin with Share.",
                "Put the folder in a public GitHub repository.",
                "Add an entry for it to community/index.json in the Das repository with a pull "
                "request. Share yours writes the entry for you.",
                "Once it is merged, everyone sees it here -- and reviews it before it runs."),
                start=1):
            publish.body.addWidget(label(f"{number}.  {text}", "muted", wrap=True))
        guide = Button("Read the plugin guidelines", "ghost", icon="document",
                       on_click=self._open_guide)
        publish.body.addWidget(guide, 0, Qt.AlignmentFlag.AlignLeft)
        self.page.add(publish)
        self.page.finish()
        self._columns = 3

    # ---- loading -----------------------------------------------------------
    def load(self, refresh=False):
        self.source.setText("Loading the catalogue…")
        workers.run(lambda: community.catalog(refresh=refresh), on_done=self._loaded,
                    on_failed=lambda e: self.source.setText(f"Could not load: {e}"))

    def _loaded(self, payload):
        self.entries, where = payload
        self.source.setText(f"{len(self.entries)} plugins · from {where}")
        self._fill_tags()
        self._fill()

    def _fill_tags(self):
        while self.tags.count():
            item = self.tags.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        options = [("all", "All"), ("official", "Official")] + [
            (t, t.capitalize()) for t in community.tags(self.entries)[:8]]
        chips = widgets.Segmented(options, self.tag)
        chips.changed.connect(self._set_tag)
        self.tags.addWidget(chips)

    def _set_tag(self, tag):
        self.tag = tag
        self._fill()

    def _fill(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.cards = []
        found = community.search(self.entries, self.search.text(), self.tag)
        if not found:
            self.grid.addWidget(widgets.EmptyState(
                "search", "Nothing matches", "Try another word, or create the plugin yourself."),
                0, 0, 1, self._columns)
            return
        for index, entry in enumerate(found):
            card = PluginCard(entry)
            card.install.connect(self._install)
            card.details.connect(self._details)
            self.cards.append(card)
            self.grid.addWidget(card, index // self._columns, index % self._columns)
        for column in range(self._columns):
            self.grid.setColumnStretch(column, 1)

    def resizeEvent(self, event):  # noqa: N802
        columns = 3 if self.width() > 1080 else 2 if self.width() > 700 else 1
        if columns != self._columns:
            self._columns = columns
            self._fill()
        super().resizeEvent(event)

    # ---- installing ------------------------------------------------------------
    def _install(self, entry):
        self.toast.emit(f"Downloading {entry.get('name')}…", "info")
        workers.run(lambda: community.install(entry),
                    on_done=lambda result, e=entry: self._installed(e, result),
                    on_failed=lambda error: self.toast.emit(error, "danger"))

    def _installed(self, entry, result):
        plugin_id, message = result
        self.toast.emit(message, "success" if plugin_id else "danger")
        for card in self.cards:
            card.refresh_status()
        if plugin_id:
            self.installed.emit(plugin_id)
            from ui.review import ReviewDialog
            dialog = ReviewDialog(plugin_id, self)
            dialog.exec()
            if dialog.message:
                self.toast.emit(dialog.message, "success")

    def _details(self, entry):
        dialog = widgets.Dialog(entry.get("name", ""), entry.get("description", ""), self,
                                width=560)
        facts = [f"By {entry.get('author') or 'unknown'}", f"Version {entry.get('version', '?')}",
                 f"Needs Das {entry.get('minAppVersion', '0.1.0')} or newer"]
        dialog.body.addWidget(label(" · ".join(facts), "caption"))
        if entry.get("permissions"):
            from ui.review import PERMISSIONS
            dialog.body.addWidget(label("It may:", "label"))
            for permission in entry["permissions"]:
                dialog.body.addWidget(label(f"•  {PERMISSIONS.get(permission, permission)}"))
        if entry.get("repo"):
            link = f"https://github.com/{entry['repo']}"
            if entry.get("path"):
                link += f"/tree/{entry.get('branch', 'main')}/{entry['path']}"
            dialog.body.addWidget(Button("View the source on GitHub", "ghost", icon="external",
                                         on_click=lambda: QDesktopServices.openUrl(QUrl(link))),
                                  0, Qt.AlignmentFlag.AlignLeft)
        dialog.add_button("Close", "ghost", reject=True)
        status = community.status_of(entry)
        if status in ("available", "update"):
            dialog.add_button("Install" if status == "available" else "Update", "primary",
                              accept=True)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._install(entry)
        else:
            dialog.exec()

    # ---- making and sharing ------------------------------------------------------
    def _create(self):
        dialog = widgets.Dialog("Create a plugin", "A working plugin folder to start from. It "
                                "is marked as yours, so your edits load without re-approval.",
                                self, width=520)
        name = QLineEdit()
        name.setPlaceholderText("e.g. Pomodoro timer")
        description = QLineEdit()
        description.setPlaceholderText("What it lets the assistant do")
        dialog.body.addWidget(widgets.field("Name", name))
        dialog.body.addWidget(widgets.field("Description", description))
        dialog.add_button("Cancel", "ghost", reject=True)
        dialog.add_button("Create", "primary", accept=True)
        if dialog.exec() != QDialog.DialogCode.Accepted or not name.text().strip():
            return
        plugin_id, folder, message = community.scaffold(name.text(), description.text())
        self.toast.emit(message, "success")
        try:
            os.startfile(folder)
        except Exception:
            pass

    def _share(self):
        options = [(info.id, info.name) for info in registry.plugins_index()
                   if info.manifest is not None]
        import macros
        options += [(f"skill:{macros.slug(m.get('name', ''))}",
                     f"{m.get('name')} (your skill)") for m, _p in macros.all_macros()]
        dialog = widgets.Dialog("Share a plugin or a skill", "Packs it as a zip anyone can "
                                "install, and writes the catalogue entry for publishing it.",
                                self, width=520)
        box = widgets.combo(options)
        dialog.body.addWidget(widgets.field("What to share", box))
        dialog.add_button("Cancel", "ghost", reject=True)
        dialog.add_button("Make the zip", "primary", accept=True)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        choice = box.currentData()
        if str(choice).startswith("skill:"):
            path, entry = community.export_skill(choice.split(":", 1)[1])
        else:
            path, entry = community.export_plugin(choice)
        if path is None:
            self.toast.emit(str(entry), "danger")
            return
        import json
        result = widgets.Dialog("Ready to share", "Send the zip to anyone, or publish it with "
                                "the entry below.", self, width=640)
        result.body.addWidget(label(path, "mono", wrap=True, selectable=True))
        view = widgets.CodeView(json.dumps(entry, indent=2), language="json")
        view.setMinimumHeight(220)
        result.body.addWidget(view)
        result.add_button("Open folder", "secondary",
                          on_click=lambda: os.startfile(os.path.dirname(path)))
        result.add_button("Done", "primary", accept=True)
        result.exec()

    def _open_guide(self):
        path = os.path.join(registry.PROJECT_DIR, "docs", "PLUGIN_GUIDELINES.md")
        if os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            QDesktopServices.openUrl(QUrl("https://github.com/sam33r-ghost/Das"))
