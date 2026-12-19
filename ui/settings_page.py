"""
================================================================
UI / SETTINGS - everything else, in words rather than constants
================================================================
Settings are split into sections, each listed in the window's sidebar:

    General      names, how replies are made, recording, freeing memory
    Appearance   the four themes
    Island       the small bar at the top of the screen
    Voice        push to talk and speaking replies
    Memory       what Das remembers about you
    Tasks        multi-step planning and the guidelines it follows
    Privacy      what leaves this PC, and where settings live
    About        the version and the self test

Each section is a page of groups; each group a run of rows -- a bold title, a
plain sentence about it, the control on the right -- so search(text) can hide
every row that does not match and say which sections still have one.

Every switch here writes config/settings.json -- either a structured setting
or an override of a controls.py constant (prefs.set_control) -- so it applies
at once and survives a restart, and controls.py itself is never edited by the
app.
"""
import os

from PyQt6.QtCore import Qt, pyqtSignal, QUrl, QRectF
from PyQt6.QtGui import QDesktopServices, QPainter, QColor, QPainterPath
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QSpinBox,
                             QStackedWidget, QFrame, QGridLayout)

import controls
import guard
import prefs
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, Card, Toggle, SettingsGroup

APP_VERSION = "2.0.0"

# key, sidebar label, icon, page title, the sentence under it
SECTIONS = [
    ("general", "General", "sliders", "General",
     "Who you are, how Das answers, and how it uses your PC's memory."),
    ("appearance", "Appearance", "palette", "Appearance",
     "How Das looks. The island at the top of the screen stays black in every theme."),
    ("island", "Island", "island", "Island",
     "A small bar at the top of your screen. Hover it to ask something, see what Das is "
     "doing, or open this window."),
    ("voice", "Voice and keys", "mic", "Voice and keys",
     "Talking to Das, and hearing it answer."),
    ("memory", "Memory", "brain", "Memory",
     "What Das remembers about you from one session to the next."),
    ("tasks", "Tasks", "steps", "Tasks",
     "How requests with several steps are planned, checked and recovered."),
    ("privacy", "Privacy", "shield", "Privacy and safety",
     "What leaves this PC, and where your settings are kept."),
    ("about", "About", "info", "About",
     "The version, the project, and a check that everything still works."),
]

THEME_CHOICES = [("system", "Match Windows"), ("black", "Black"), ("graphite", "Graphite"),
                 ("glass", "Glass"), ("light", "Light")]


def _narrow(widget, width=240):
    widget.setFixedWidth(width)
    return widget


def _spin(low, high, value, on_change):
    spin = QSpinBox()
    spin.setRange(low, high)
    spin.setValue(int(value))
    spin.setFixedWidth(96)
    spin.setAlignment(Qt.AlignmentFlag.AlignRight)
    spin.valueChanged.connect(on_change)
    return spin


def setting_text(text):
    holder = QWidget()
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 14, 0, 14)
    layout.addWidget(label(text, "rowtext", wrap=True))
    return holder


class _ThemePreview(QWidget):
    """A small drawing of the window in one theme: sidebar, a title, two rows."""

    def __init__(self, theme_name, parent=None):
        super().__init__(parent)
        self.theme_name = theme_name
        self.setFixedHeight(84)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 10, 10)
        painter.setClipPath(clip)
        if self.theme_name == "system":
            half = QRectF(rect)
            half.setWidth(rect.width() / 2)
            self._paint(painter, half, theme.tokens_for("black"), "black")
            half.moveLeft(rect.left() + rect.width() / 2)
            self._paint(painter, half, theme.tokens_for("light"), "light", sidebar=False)
        else:
            self._paint(painter, rect, theme.tokens_for(self.theme_name), self.theme_name)
        painter.end()

    def _paint(self, painter, rect, t, name, sidebar=True):
        def colour(token):
            value = t[token]
            if value.startswith("rgba"):
                r, g, b, a = [float(x) for x in value[5:-1].split(",")]
                c = QColor(int(r), int(g), int(b))
                c.setAlphaF(a)
                return c
            return QColor(value)

        if not theme.paint_backdrop(painter, rect.toRect(), name):
            painter.fillRect(rect, QColor(t["page"]))
        painter.setPen(Qt.PenStyle.NoPen)
        left = rect.left()
        if sidebar:
            bar = QRectF(rect.left(), rect.top(), rect.width() * 0.26, rect.height())
            painter.fillRect(bar, colour("sidebar"))
            painter.setBrush(colour("surface2"))
            painter.drawRoundedRect(QRectF(bar.left() + 6, bar.top() + 14, bar.width() - 12, 7), 3, 3)
            painter.setBrush(colour("dim"))
            for i in range(3):
                painter.drawRoundedRect(QRectF(bar.left() + 8, bar.top() + 30 + i * 12,
                                               bar.width() * 0.5, 4), 2, 2)
            left = bar.right()
        x = left + 10
        painter.setBrush(colour("text"))
        painter.drawRoundedRect(QRectF(x, rect.top() + 12, 46, 8), 3, 3)
        for i in range(2):
            y = rect.top() + 32 + i * 22
            painter.setBrush(colour("muted"))
            painter.drawRoundedRect(QRectF(x, y, 40, 5), 2, 2)
            painter.setBrush(colour("dim"))
            painter.drawRoundedRect(QRectF(x, y + 9, 58, 4), 2, 2)
            track = QRectF(rect.right() - 30, y + 1, 20, 11)
            painter.setBrush(colour("accent") if i == 0 else colour("toggle_off"))
            painter.drawRoundedRect(track, 5.5, 5.5)


class ThemeTile(QFrame):
    """One theme to pick: its preview and its name. clicked(key)."""

    clicked = pyqtSignal(str)

    def __init__(self, key, text, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("ThemeTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 8)
        layout.setSpacing(6)
        layout.addWidget(_ThemePreview(key))
        layout.addWidget(label(text, "rowtitle"), 0, Qt.AlignmentFlag.AlignHCenter)

    def set_selected(self, on):
        self.setProperty("selected", "true" if on else "false")
        widgets.refresh_style(self)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)


class SettingsPage(QWidget):
    toast = pyqtSignal(str, str)
    theme_changed = pyqtSignal(str)
    names_changed = pyqtSignal()
    hotkey_changed = pyqtSignal()
    island_changed = pyqtSignal()
    open_page = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self.pages = {}
        self.groups = {}                 # section -> [SettingsGroup]
        self.current = "general"
        for key, _nav, _glyph, title, subtitle in SECTIONS:
            page = widgets.ScrollPage(max_width=820, margins=(40, 28, 40, 40))
            page.add(widgets.PageHeader(title, subtitle, eyebrow="Settings"))
            self.pages[key] = page
            self.groups[key] = []
            self.stack.addWidget(page)
            getattr(self, f"_build_{key}")(page)
            page.finish()
        self.no_match = widgets.EmptyState("search", "No setting matches",
                                           "Try another word, or clear the search.")
        self.stack.addWidget(self.no_match)

    def _group(self, section, title, subtitle=""):
        group = SettingsGroup(title, subtitle)
        self.pages[section].add(group)
        self.groups[section].append(group)
        return group

    # ================================================================
    # SECTIONS
    # ================================================================
    def _build_general(self, page):
        group = self._group("general", "You and Das")
        self.user_name = _narrow(QLineEdit(prefs.get("ui.user_name") or ""))
        self.user_name.setPlaceholderText("What should I call you?")
        self.user_name.editingFinished.connect(self._save_names)
        group.add("Your name", "Used in greetings and when the assistant talks about you.",
                  self.user_name)
        self.assistant_name = _narrow(QLineEdit(prefs.get("ui.assistant_name") or ""))
        self.assistant_name.setPlaceholderText("Das")
        self.assistant_name.editingFinished.connect(self._save_names)
        group.add("The assistant's name", "What it calls itself.", self.assistant_name)

        group = self._group("general", "Answering")
        for name, title, description in (
                ("FASTPATH_ENABLED", "Instant commands",
                 "Common commands ('volume up', 'open notepad') skip the model entirely."),
                ("AUTO_RUN_CODE_BLOCKS", "Run scripts a local model only printed",
                 "Small models sometimes write the script instead of running it.")):
            group.add(title, description, self._switch(name))
        for name, title, description, low, high in (
                ("MAX_TOOL_HOPS", "Most skill calls per reply",
                 "How many skills one answer may use before Das stops and reports.", 2, 40),
                ("MAX_HISTORY_MESSAGES", "Conversation memory",
                 "How many recent messages the brain sees with each new one.", 6, 200)):
            group.add(title, description, _spin(low, high, getattr(controls, name, low),
                                                lambda v, n=name: self._control(n, v, quiet=True)))

        group = self._group("general", "Recording")
        for name, title, description in (
                ("RECORD_YOUR_INPUT", "Watch my clicks and typing while recording",
                 "Off: recordings capture only what the assistant does."),
                ("MACRO_CLICK_BY_POSITION", "Click by position as a last resort",
                 "When a recorded control cannot be found by name, click where it was.")):
            group.add(title, description, self._switch(name))

        group = self._group("general", "Performance")
        group.add("Free memory when idle", "Unload local models after a while of not being "
                  "used, so games and other apps get the graphics memory back.",
                  self._switch("IDLE_UNLOAD_ENABLED"))
        group.add("Idle time before freeing memory", "In seconds.",
                  _spin(60, 7200, getattr(controls, "IDLE_UNLOAD_SECONDS", 600),
                        lambda v: self._control("IDLE_UNLOAD_SECONDS", v, quiet=True)))

    def _build_appearance(self, page):
        group = self._group("appearance", "Theme")
        grid_holder = QWidget()
        grid = QGridLayout(grid_holder)
        grid.setContentsMargins(0, 16, 0, 16)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.theme_tiles = {}
        current = prefs.get("ui.theme", "system")
        current = "black" if current == "dark" else current
        for index, (key, text) in enumerate(THEME_CHOICES):
            tile = ThemeTile(key, text)
            tile.set_selected(key == current)
            tile.clicked.connect(self._pick_theme)
            self.theme_tiles[key] = tile
            grid.addWidget(tile, index // 3, index % 3)
        group.add_widget(grid_holder, "theme dark light black graphite glass windows colour "
                                      "color appearance look")
        group.add_widget(setting_text(
            "Match Windows follows the light or dark setting in Windows, as Black or Light. "
            "Glass draws a soft gradient behind see-through panels."), "theme glass windows")

    def _pick_theme(self, key):
        for tile_key, tile in self.theme_tiles.items():
            tile.set_selected(tile_key == key)
        prefs.set("ui.theme", key)
        self.theme_changed.emit(key)

    def _build_island(self, page):
        group = self._group("island", "Island")
        shown = Toggle(bool(prefs.get("island.enabled", True)))
        shown.toggled.connect(lambda on: self._island("island.enabled", on))
        group.add("Show the island", "A small black bar at the top of the screen. It stays "
                  "out of the way until you point at it.", shown)
        opens = widgets.Segmented([("hover", "Hover"), ("click", "Click")],
                                  prefs.get("island.open", "hover"))
        opens.changed.connect(lambda key: self._island("island.open", key))
        group.add("Open it with", "Hover opens it as soon as the pointer rests on it; Click "
                  "waits for a click.", opens)
        where = widgets.Segmented([("left", "Left"), ("centre", "Centre"), ("right", "Right")],
                                  prefs.get("island.position", "centre"))
        where.changed.connect(lambda key: self._island("island.position", key))
        group.add("Position", "Where along the top of the main screen it sits.", where)

        group = self._group("island", "While Das works")
        activity = Toggle(bool(prefs.get("island.activity", True)))
        activity.toggled.connect(lambda on: self._island("island.activity", on))
        group.add("Show what Das is doing", "The island widens to show the step running now, "
                  "and the first line of the answer when it is done.", activity)
        fullscreen = Toggle(bool(prefs.get("island.hide_fullscreen", True)))
        fullscreen.toggled.connect(lambda on: self._island("island.hide_fullscreen", on))
        group.add("Hide over full-screen apps", "Games, videos and presentations keep the whole "
                  "screen.", fullscreen)

    def _island(self, key, value):
        prefs.set(key, value)
        self.island_changed.emit()

    def _build_voice(self, page):
        group = self._group("voice", "Push to talk")
        self.ptt = Toggle(bool(getattr(controls, "HOLD_TO_TALK_ENABLED", True)))
        self.ptt.toggled.connect(lambda on: self._control("HOLD_TO_TALK_ENABLED", on,
                                                          hotkey=True))
        group.add("Push to talk", "Hold a key anywhere in Windows to speak to Das.", self.ptt)
        self.hotkey = _narrow(QLineEdit(str(getattr(controls, "HOLD_TO_TALK_KEY", "ctrl+b"))), 160)
        self.hotkey.editingFinished.connect(
            lambda: self._control("HOLD_TO_TALK_KEY", self.hotkey.text().strip().lower() or
                                  "ctrl+b", hotkey=True))
        group.add("Talk key", "For example ctrl+b, f8 or alt+v.", self.hotkey, "hotkey shortcut")

        group = self._group("voice", "Speaking")
        speak = Toggle(bool(prefs.get("speech.tts.enabled", True)))
        speak.toggled.connect(lambda on: prefs.set("speech.tts.enabled", on))
        group.add("Speak replies aloud", "Read each answer out with the chosen voice.", speak,
                  "tts voice")
        group.add("Voices and hearing", "Which voice speaks and which model listens are chosen "
                  "on the Models page.",
                  Button("Open Models", on_click=lambda: self.open_page.emit("models")),
                  "tts stt whisper voice")

    def _build_memory(self, page):
        group = self._group("memory", "Memory", "Say \"remember that…\" to add to it; delete "
                                                "anything here.")
        remembering = Toggle(bool(prefs.get("memory.enabled", True)))
        remembering.toggled.connect(lambda on: (prefs.set("memory.enabled", on),
                                                self._fill_memory()))
        group.add("Remember things about me", "Off: nothing new is kept, and what is already "
                  "kept is not used.", remembering)
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 12, 0, 12)
        column.setSpacing(6)
        self.memory_rows = QVBoxLayout()
        self.memory_rows.setSpacing(2)
        column.addLayout(self.memory_rows)
        row = QHBoxLayout()
        self.forget_all = Button("Forget everything", "danger", icon="delete",
                                 on_click=self._forget_everything)
        row.addWidget(self.forget_all)
        row.addStretch(1)
        column.addLayout(row)
        column.addWidget(label(
            "Kept on this PC in config/memory.json. With a cloud model as the brain, the facts "
            "that go with a message are sent to that provider along with it.", "rowtext",
            wrap=True))
        group.add_widget(holder, "memory remembered facts forget")
        self._fill_memory()

    def _build_tasks(self, page):
        group = self._group("tasks", "Multi-step tasks")
        auto = Toggle(bool(prefs.get("tasks.auto_plan", True)))
        auto.toggled.connect(lambda on: prefs.set("tasks.auto_plan", on))
        group.add("Plan multi-step requests automatically",
                  "'Open Spotify and play X, then turn it down' goes straight to the planner, "
                  "instead of waiting for the brain to notice it is several jobs.", auto)
        audit = widgets.Segmented([("fast", "Fast"), ("balanced", "Balanced"),
                                   ("strict", "Strict")], prefs.get("tasks.audit", "balanced"))
        audit.changed.connect(lambda key: prefs.set("tasks.audit", key))
        group.add("Checking each step",
                  "Fast trusts each skill's own answer; Balanced checks when a result is "
                  "unclear or a step fails; Strict checks every step and the whole task, using "
                  "more model calls.", audit, "audit auditor")
        trying = Toggle(bool(prefs.get("teach.try_new_skills", True)))
        trying.toggled.connect(lambda on: prefs.set("teach.try_new_skills", on))
        group.add("Try new skills straight away",
                  "When Das has the builder make a skill made of steps, it runs it once on "
                  "the request that needed it and mends what fails. Its steps only use skills "
                  "you already approved; keeping it still needs your approval in Teach.",
                  trying, "create tool builder new skill try")
        for key, title, description, low, high in (
                ("tasks.max_attempts", "Attempts per step",
                 "Try, retry, fix the call, try another skill -- before re-planning.", 1, 6),
                ("tasks.max_steps", "Most steps in a plan", "", 2, 20),
                ("tasks.max_replans", "Re-plans when a step fails", "", 0, 5)):
            group.add(title, description, _spin(low, high, prefs.get(key, low),
                                                lambda v, k=key: prefs.set(k, v)))

        from brains import meter
        group = self._group("tasks", "What one request may spend",
                            "Every model call one request makes, counted together. Past a "
                            "limit Das stops and says what it got done. 0 means no limit.")
        for kind, cloud in (("local", False), ("cloud", True)):
            current = meter.limits(cloud)
            where = "a cloud model" if cloud else "a local model"
            for name, title, high, step in (
                    ("calls", "Model calls", 500, 1),
                    ("tokens", "Tokens", 2_000_000, 5000),
                    ("seconds", "Seconds", 3600, 10)):
                setting = meter.LIMITS[name][0] + "." + kind
                spin = _spin(0, high, current[name],
                             lambda v, k=setting: prefs.set(k, int(v)))
                spin.setSingleStep(step)
                group.add(f"{title}, with {where}",
                          ("Calls and tokens come out of the provider's quota."
                           if cloud and name == "calls" else ""),
                          spin, f"budget limit quota {kind} {name}")

        group = self._group("tasks", "Guidelines",
                            "How Das goes about each kind of job, and what it tries next "
                            "when something fails.")
        recover = Toggle(bool(prefs.get("tasks.auto_recover", True)))
        recover.toggled.connect(lambda on: prefs.set("tasks.auto_recover", on))
        group.add("Work around failures",
                  "When a skill fails and the brain is about to give up, the planner takes the "
                  "guidelines' next route -- the website when an app is not installed, YouTube "
                  "when Spotify is missing.", recover)
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 12, 0, 12)
        column.setSpacing(8)
        self.guideline_rows = QVBoxLayout()
        self.guideline_rows.setSpacing(2)
        column.addLayout(self.guideline_rows)
        row = QHBoxLayout()
        row.addWidget(Button("Open the guidelines folder", icon="folder",
                             on_click=self._open_guidelines))
        row.addWidget(Button("Add your own", "ghost", icon="add",
                             on_click=self._open_user_guidelines))
        row.addStretch(1)
        column.addLayout(row)
        column.addWidget(label(
            "Each is a short Markdown file, and an edit applies from the next message. Yours "
            "go in config/guidelines/; one with the same id as a built-in guideline replaces "
            "it. The README in the guidelines folder explains the format.", "rowtext",
            wrap=True))
        group.add_widget(holder, "guidelines markdown playbook")
        self._fill_guidelines()

    def _build_privacy(self, page):
        group = self._group("privacy", "What leaves this PC")
        group.add_widget(setting_text(guard.status()), "guard safety privacy")
        group.add_widget(setting_text(
            "With a cloud model as the brain, what you type and the text of any screen you ask "
            "about is sent to that provider. Local models send nothing anywhere."),
            "cloud local privacy")

        group = self._group("privacy", "Where things live")
        url = _narrow(QLineEdit(prefs.get("community.index_url") or
                                getattr(controls, "COMMUNITY_INDEX_URL", "")), 300)
        url.editingFinished.connect(lambda: (prefs.set("community.index_url", url.text().strip()),
                                             self.toast.emit("Saved.", "success")))
        group.add("Community catalogue address", "Where the Community page reads its list of "
                  "plugins.", url, "url plugins")
        group.add("Settings folder", "Your settings, trust approvals, memory and turn logs. "
                  "Never part of the project's code.",
                  Button("Open", icon="folder",
                         on_click=lambda: os.startfile(prefs.CONFIG_DIR)
                         if os.path.isdir(prefs.CONFIG_DIR) else None), "config")

    def _build_about(self, page):
        group = self._group("about", "Das")
        group.add("Version", "", label(APP_VERSION, "value"))
        group.add("Plugin API", "Plugins say which version they were written for.",
                  label(str(__import__('pluginapi').API_VERSION), "value"))
        group.add("Source", "", Button("Project on GitHub", icon="external",
                                       on_click=lambda: QDesktopServices.openUrl(
                                           QUrl("https://github.com/sam33r-ghost/Das"))),
                  "github")

        group = self._group("about", "Health")
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        self.test_spinner = widgets.Spinner(16)
        self.test_spinner.hide()
        row.addWidget(self.test_spinner)
        self.test_button = Button("Run the self test", icon="health", on_click=self._self_test)
        row.addWidget(self.test_button)
        group.add("Self test", "Runs every check the app has -- the registry, the fast path, "
                  "the guard, speech, every plugin's own tests. It changes nothing.", holder,
                  "selftest tests health")
        self.test_summary = widgets.NoteLabel("rowtext")
        page.add(self.test_summary)

    def _switch(self, name):
        switch = Toggle(bool(getattr(controls, name, True)))
        switch.toggled.connect(lambda on, n=name: self._control(n, on))
        return switch

    # ================================================================
    # NAVIGATING AND SEARCHING
    # ================================================================
    def show_section(self, key):
        if key in self.pages:
            self.current = key
            self.stack.setCurrentWidget(self.pages[key])

    def search(self, text):
        """Hides every row that does not match text, in every section. Returns the
        sections that still have a row, in sidebar order; an empty search shows all."""
        matching = []
        for key, *_rest in SECTIONS:
            found = sum(group.filter(text) for group in self.groups[key])
            if found or not text.strip():
                matching.append(key)
        if not matching:
            self.stack.setCurrentWidget(self.no_match)
        elif self.current not in matching:
            self.show_section(matching[0])
        else:
            self.show_section(self.current)
        return matching


    # ---- memory ----------------------------------------------------------------
    def showEvent(self, event):  # noqa: N802
        # Facts arrive from the conversation while the app runs, and guidelines
        # come and go with plugins and with edits to their files.
        self._fill_memory()
        self._fill_guidelines()
        super().showEvent(event)

    # ---- guidelines -------------------------------------------------------------
    def _fill_guidelines(self):
        import guidelines
        while self.guideline_rows.count():
            item = self.guideline_rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        try:
            found = guidelines.catalogue()
        except Exception as e:
            self.guideline_rows.addWidget(label(f"The guidelines could not be read: {e}",
                                                "muted", wrap=True))
            return
        where = {"core": "built in", "yours": "yours"}
        for entry in found:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 2, 0, 2)
            words = ", ".join(entry["when"][:6]) or "every request"
            if entry["id"] in guidelines.ALWAYS:
                words = {"core": "every request", "planning": "every plan",
                         "auditing": "every check"}[entry["id"]]
            text = QVBoxLayout()
            text.setSpacing(0)
            text.addWidget(label(entry["title"], "rowtitle"))
            text.addWidget(label(f"For: {words}", "rowtext", wrap=True))
            row.addLayout(text, 1)
            source = entry["source"]
            row.addWidget(label(where.get(source, source.replace("plugin:", "from ")
                                          .replace("playbook:", "from ")), "caption"))
            if entry.get("path"):
                row.addWidget(widgets.IconButton(
                    "edit", "Open this guideline",
                    on_click=lambda _c=False, p=entry["path"]: os.startfile(p)))
            self.guideline_rows.addWidget(holder)

    def _open_guidelines(self):
        import guidelines
        if os.path.isdir(guidelines.CORE_DIR):
            os.startfile(guidelines.CORE_DIR)

    def _open_user_guidelines(self):
        import guidelines
        os.makedirs(guidelines.USER_DIR, exist_ok=True)
        os.startfile(guidelines.USER_DIR)
        self.toast.emit("Add a .md file here in the same format as the built-in ones.", "info")

    def _fill_memory(self):
        import memory
        while self.memory_rows.count():
            item = self.memory_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            elif item.layout() is not None:
                while item.layout().count():
                    inner = item.layout().takeAt(0)
                    if inner.widget() is not None:
                        inner.widget().deleteLater()
        known = memory.facts()
        self.forget_all.setVisible(bool(known))
        if not known:
            self.memory_rows.addWidget(label(
                "Nothing yet. Tell Das \"remember that my sister's name is Priya\" and it "
                "appears here.", "muted", wrap=True))
            return
        for fact in reversed(known):              # newest first
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 2, 0, 2)
            text = label(fact["text"], wrap=True, selectable=True)
            row.addWidget(text, 1)
            row.addWidget(label(fact.get("added", "")[:10], "mono"))
            row.addWidget(widgets.IconButton(
                "delete", "Forget this",
                on_click=lambda _c=False, fid=fact["id"]: (memory.remove(fid),
                                                           self._fill_memory())))
            self.memory_rows.addWidget(holder)

    def _forget_everything(self):
        import memory
        from PyQt6.QtWidgets import QDialog
        dialog = widgets.Dialog("Forget everything?", f"Das will forget all "
                                f"{len(memory.facts())} things it remembers about you. This "
                                "cannot be undone.", self, width=460)
        dialog.add_button("Cancel", "ghost", reject=True)
        dialog.add_button("Forget everything", "danger", accept=True)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            memory.clear()
            self._fill_memory()
            self.toast.emit("Forgotten.", "success")

    def _control(self, name, value, hotkey=False, quiet=False):
        try:
            prefs.set_control(name, value)
        except KeyError:
            setattr(controls, name, value)
            prefs.set(f"controls.{name}", value)
        if hotkey:
            self.hotkey_changed.emit()
        if not quiet:
            self.toast.emit("Saved.", "success")

    def _save_names(self):
        prefs.set("ui.user_name", self.user_name.text().strip(), save_now=False)
        prefs.set("ui.assistant_name", self.assistant_name.text().strip() or "Das",
                  save_now=False)
        prefs.save()
        self.names_changed.emit()

    def _self_test(self):
        import selftest
        self.test_button.setEnabled(False)
        self.test_spinner.start()
        self.test_summary.setText("Running…")

        def done(payload):
            results, summary = payload
            self.test_button.setEnabled(True)
            self.test_spinner.stop()
            self.test_summary.setText(summary)
            dialog = widgets.Dialog("Self test", summary, self, width=760)
            view = widgets.CodeView("\n".join(str(r) for r in results), language="text")
            view.setMinimumHeight(460)
            dialog.body.addWidget(view)
            dialog.add_button("Close", "primary", accept=True)
            dialog.exec()

        workers.run(selftest.run_all, on_done=done,
                    on_failed=lambda e: (self.test_button.setEnabled(True),
                                         self.test_spinner.stop(), self.test_summary.setText(e)))
