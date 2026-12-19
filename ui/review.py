"""
================================================================
UI / REVIEW - looking at a plugin before it is allowed to run
================================================================
This is the moment the whole trust model rests on. A plugin from the community
-- or one that changed since you approved it -- has not run at all yet, not
even its import. This window shows what it says it is, what it actually
reaches for, every function it would add, and every file it contains, and
approves exactly the version you were looking at: if the files change while
the window is open, the approval is refused.

Declared permissions are what the author wrote in the manifest. "Found in the
code" is what reading the source turned up. They are both shown because the
difference is the interesting part.
"""
import os
import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QHBoxLayout, QVBoxLayout, QListWidget, QSplitter, QWidget,
                             QDialog)

import registry
import trust
from ui import theme, icons, widgets
from ui.widgets import label, Button, Badge, Card

PERMISSIONS = {
    "filesystem": "reads or changes files",
    "network": "talks to the internet",
    "subprocess": "starts other programs",
    "shell": "runs commands",
    "input": "presses keys and clicks the mouse",
    "screen": "looks at your screen",
    "accessibility": "reads and drives app windows",
    "browser": "drives your web browser",
    "media": "controls what is playing",
    "notifications": "shows notifications",
    "skills": "uses other skills",
}


def _permission_chips(names, tone):
    row = QHBoxLayout()
    row.setSpacing(6)
    if not names:
        row.addWidget(label("none", "caption"))
    for name in names:
        chip = Badge(name, tone)
        chip.setToolTip(PERMISSIONS.get(name, name))
        row.addWidget(chip)
    row.addStretch(1)
    return row


class ReviewDialog(widgets.Dialog):
    def __init__(self, plugin_id, parent=None):
        info = registry.plugin_info(plugin_id)
        self.info = info
        name = info.name if info else plugin_id
        state = info.state if info else "missing"
        subtitle = {
            "new": "This plugin has not been approved yet. None of its code has run, and none "
                   "will until you approve it.",
            "changed": "This plugin changed since you approved it, so it is not running. Check "
                       "what is different before approving it again.",
        }.get(state, "What this plugin contains.")
        super().__init__(f"Review {name}", subtitle, parent, width=980)
        self.resize(1040, 720)
        self.fingerprint = trust.fingerprint_folder(info.folder) if info else ""
        if info is None or info.manifest is None:
            self.body.addWidget(label("This plugin could not be read.", wrap=True))
            self.add_button("Close", "primary", accept=True)
            return
        manifest = info.manifest

        # ---- what it says it is ----
        facts = Card(padding=14, spacing=8)
        top = QHBoxLayout()
        top.addWidget(label(f"{manifest.name}  {manifest.version}", "section"))
        top.addWidget(Badge({"new": "Needs review", "changed": "Changed", "active": "Approved",
                             "disabled": "Approved · off"}.get(state, state),
                            "warning" if state in ("new", "changed") else "success"))
        top.addStretch(1)
        facts.body.addLayout(top)
        facts.body.addWidget(label(manifest.description, "subtitle", wrap=True))
        source = self._source()
        facts.body.addWidget(label(
            f"By {manifest.author or 'an unnamed author'}"
            + (f" · {source}" if source else "")
            + f" · fingerprint {self.fingerprint[:12]}", "caption", wrap=True))
        self.body.addWidget(facts)

        # ---- what it reaches for ----
        reach = Card(padding=14, spacing=8)
        reach.body.addWidget(label("What it can do", "label"))
        declared = list(manifest.permissions)
        found = self._detected()
        reach.body.addLayout(widgets.hbox(label("Declared by the author", "caption"),
                                          spacing=8))
        reach.body.addLayout(_permission_chips(declared, "info"))
        reach.body.addLayout(widgets.hbox(label("Found in the code", "caption"), spacing=8))
        reach.body.addLayout(_permission_chips(found, "neutral"))
        undeclared = [p for p in found if p not in declared and p != "skills"]
        if undeclared:
            warning = label("The code reaches for " + ", ".join(
                f"{p} ({PERMISSIONS.get(p, p)})" for p in undeclared)
                + " without declaring it. That is not proof of anything, but it is worth "
                  "reading those parts.", wrap=True)
            warning.setStyleSheet(f"color: {theme.color('warning')};")
            reach.body.addWidget(warning)
        functions = ", ".join(f["name"] for f in info.functions) or "none it registers directly"
        reach.body.addWidget(label(f"Adds these skills: {functions}", "caption", wrap=True))
        self.body.addWidget(reach)

        # ---- every file ----
        files = trust.code_files(info.folder)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.file_list = QListWidget()
        self.file_list.addItems(files)
        self.file_list.setMaximumWidth(260)
        self.file_list.currentTextChanged.connect(self._show_file)
        splitter.addWidget(self.file_list)
        self.viewer = widgets.CodeView("")
        splitter.addWidget(self.viewer)
        splitter.setSizes([220, 760])
        self.body.addWidget(splitter, 1)
        if files:
            self.file_list.setCurrentRow(0)

        remove = self.add_button("Uninstall", "danger", on_click=self._uninstall)
        self.buttons.insertWidget(0, remove)
        if state in ("new", "changed"):
            self.add_button("Not now", "ghost", reject=True)
            self.add_button("Approve and turn on", "primary", on_click=self._approve)
        else:
            self.add_button("Close", "primary", accept=True)
        self.message = ""

    def _source(self):
        marker = os.path.join(self.info.folder, ".installed.json")
        try:
            with open(marker, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if data.get("from") == "community":
                return f"installed from the community ({data.get('repo', '')})"
            return f"installed from a {data.get('from')} on {data.get('installed', '')}"
        except Exception:
            return "in your plugins folder"

    def _detected(self):
        import toolsmith
        text = []
        for relative in trust.code_files(self.info.folder):
            if relative.lower().endswith((".py", ".json")):
                try:
                    with open(os.path.join(self.info.folder, relative), "r",
                              encoding="utf-8", errors="replace") as handle:
                        text.append(handle.read())
                except Exception:
                    continue
        return toolsmith.permissions_for("\n".join(text))

    def _show_file(self, relative):
        if not relative:
            return
        path = os.path.join(self.info.folder, relative)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except Exception as e:
            text = f"(could not read {relative}: {e})"
        if len(text) > 400_000:
            text = text[:400_000] + "\n\n... (file truncated for display)"
        self.viewer.setPlainText(text)

    def _approve(self):
        self.message = registry.approve_plugin(self.info.id, self.fingerprint)
        self.accept()

    def _uninstall(self):
        if widgets.confirm(self, f"Uninstall {self.info.name}?",
                           "Its folder goes to the Recycle Bin.", "Uninstall", danger=True):
            self.message = registry.remove_plugin(self.info.id)
            self.accept()
