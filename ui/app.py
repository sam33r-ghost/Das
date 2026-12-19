"""
================================================================
UI / APP - the main window
================================================================
A sidebar in two groups, and the island:

    DAS        Chat, Skills, Community, Teach, Models -- one page each
    SETTINGS    General, Appearance, Island, Voice, Memory, Tasks, Privacy,
                About -- the sections of the Settings page; the search box
                above them hides every setting that does not match
    the island  a small bar at the top of the screen (ui/island.py) to ask
                from, watch the steps of the job running now, or open this
                window at a page

The window owns the Session (the conversation and the voice), the push-to-talk
key, and the background housekeeping: which window you were using before Das
took focus (so typed text goes back there), the idle unloader's notices, and
new drafts arriving from the builder. Whatever is said in the window or the
island goes through the same Session, so both always show the same state.
"""
import os

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QSize, QRectF
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QStackedWidget,
                             QButtonGroup, QFrame, QApplication, QScrollArea, QLineEdit)

import brains
import controls
import models
import prefs
import registry
import toolsmith
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, Badge, Avatar
from ui.session import Session, HotkeyWatcher

PAGES = [("chat", "Chat", "chat"), ("skills", "Skills", "skills"),
         ("community", "Community", "community"), ("teach", "Teach", "teach"),
         ("models", "Models", "chip"), ("settings", "Settings", "settings")]


class _NavButton(Button):
    """A sidebar entry: icon, name, a count when something waits, and a small
    square at the right edge when it is the page on screen."""

    def __init__(self, text, glyph):
        super().__init__(f"  {text}", "nav")
        self.setCheckable(True)
        self.glyph = glyph
        self.setIconSize(QSize(16, 16))
        self.restyle_icon()
        self.toggled.connect(lambda _on: self.restyle_icon())
        self.badge = Badge("", "warning")
        self.badge.hide()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 8, 0)
        row.addStretch(1)
        row.addWidget(self.badge)

    def restyle_icon(self):
        self.setIcon(icons.qicon(self.glyph, 32, "text" if self.isChecked() else "muted"))

    def set_count(self, count):
        self.badge.setText(str(count))
        self.badge.setVisible(bool(count))
        self.update()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.isChecked() and not self.badge.isVisible():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.qcolor("text"))
            painter.drawRoundedRect(QRectF(self.width() - 16, self.height() / 2 - 2.5, 5, 5),
                                    1.2, 1.2)
            painter.end()


class _Root(QWidget):
    """The window's background: flat, or the Glass theme's painted backdrop."""

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        if not theme.paint_backdrop(painter, self.rect()):
            painter.fillRect(self.rect(), theme.qcolor("bg"))
        painter.end()


class MainWindow(QMainWindow):
    notice = pyqtSignal(str)           # from background threads, shown in the chat
    draft_ready = pyqtSignal(object)
    skills_changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Das Assistant")
        self.setWindowIcon(icons.app_icon())
        self.resize(1320, 860)
        self.setMinimumSize(980, 640)
        self.toasts = widgets.ToastHost(self)
        self.session = Session(self)
        self.hotkey = None
        self._community_loaded = False
        self.island = None

        root = _Root()
        root.setObjectName("Root")
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self._build_pages()
        self._wire()
        self.go("chat")
        self._start_island()
        self._refresh_brain()
        self._refresh_counts()

        self.focus_timer = QTimer(self)
        self.focus_timer.timeout.connect(self._note_focus)
        self.focus_timer.start(400)
        self._start_hotkey()
        if os.environ.get("DAS_NO_PRELOAD") != "1":
            models.on_unload(lambda message: self.notice.emit(message))
            if getattr(controls, "IDLE_UNLOAD_ENABLED", True):
                models.start_idle_watchdog()
            models.touch()
            models.preload_everything(notify=lambda text: self.notice.emit(text.strip("[]")))

    # ================================================================
    # LAYOUT
    # ================================================================
    def _sidebar(self):
        from ui.settings_page import SECTIONS
        bar = QFrame()
        bar.setObjectName("Sidebar")
        bar.setFixedWidth(244)
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(14, 18, 14, 14)
        layout.setSpacing(0)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.setContentsMargins(4, 0, 0, 0)
        brand.addWidget(Avatar(28))
        title = label("Das", "section")
        title.setStyleSheet("font-size: 17px; font-weight: 700;")
        brand.addWidget(title, 1)
        layout.addLayout(brand)
        layout.addSpacing(16)
        self.search = QLineEdit()
        self.search.setObjectName("SidebarSearch")
        self.search.setPlaceholderText("Search settings")
        self.search.addAction(icons.qicon("search", 32, "dim"),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search_settings)
        layout.addWidget(self.search)
        layout.addSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        nav = QVBoxLayout(holder)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(2)
        self.nav = {}
        self.nav_groups = {}
        group = QButtonGroup(self)
        group.setExclusive(True)

        def heading(text):
            holder_row = QHBoxLayout()
            holder_row.setContentsMargins(10, 12, 0, 6)
            caption = widgets.eyebrow_label(text)
            holder_row.addWidget(caption)
            nav.addLayout(holder_row)
            return caption

        def entry(key, text, glyph):
            button = _NavButton(text, glyph)
            button.clicked.connect(lambda _c=False, k=key: self.go(k))
            group.addButton(button)
            self.nav[key] = button
            nav.addWidget(button)

        self.nav_groups["das"] = heading("Das")
        for key, text, glyph in PAGES:
            if key != "settings":
                entry(key, text, glyph)
        self.nav_groups["settings"] = heading("Settings")
        for key, text, glyph, _title, _subtitle in SECTIONS:
            entry(f"settings/{key}", text, glyph)
        nav.addStretch(1)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)

        layout.addSpacing(8)
        status = QFrame()
        status.setProperty("card", "flat")
        status_layout = QVBoxLayout(status)
        status_layout.setContentsMargins(12, 10, 12, 10)
        status_layout.setSpacing(4)
        brain_row = QHBoxLayout()
        brain_row.setSpacing(8)
        self.brain_dot = widgets.Dot("success")
        brain_row.addWidget(self.brain_dot)
        self.brain_label = widgets.ElidedLabel("", "caption")
        brain_row.addWidget(self.brain_label, 1)
        status_layout.addLayout(brain_row)
        self.voice_label = widgets.ElidedLabel("", "caption")
        status_layout.addWidget(self.voice_label)
        self.talk_hint = label("", "eyebrow")
        status_layout.addWidget(self.talk_hint)
        from ui.alarms_card import AlarmsCard
        self.alarms_card = AlarmsCard()
        layout.addWidget(self.alarms_card)
        layout.addSpacing(8)
        layout.addWidget(status)
        return bar

    def _search_settings(self, text):
        """Shows only the settings sections with a matching row, and the first of them."""
        matching = self.settings.search(text)
        searching = bool(text.strip())
        for key, button in self.nav.items():
            if key.startswith("settings/"):
                button.setVisible(key.split("/", 1)[1] in matching)
            else:
                button.setVisible(not searching)
        self.nav_groups["das"].setVisible(not searching)
        if searching:
            self.stack.setCurrentWidget(self.settings)
            if matching:
                self.nav[f"settings/{self.settings.current}"].setChecked(True)

    def _build_pages(self):
        from ui.chat import ChatPage
        from ui.skills_page import SkillsPage
        from ui.community_page import CommunityPage
        from ui.teach_page import TeachPage
        from ui.models_page import ModelsPage
        from ui.settings_page import SettingsPage
        self.chat = ChatPage(prefs.get("ui.assistant_name") or "Das",
                             prefs.get("ui.user_name") or "",
                             str(getattr(controls, "HOLD_TO_TALK_KEY", "ctrl+b")))
        self.skills = SkillsPage()
        self.community = CommunityPage()
        self.teach = TeachPage()
        self.models_page = ModelsPage()
        self.settings = SettingsPage()
        self.pages = {"chat": self.chat, "skills": self.skills, "community": self.community,
                      "teach": self.teach, "models": self.models_page,
                      "settings": self.settings}
        for key, _text, _glyph in PAGES:
            self.stack.addWidget(self.pages[key])

    def go(self, key):
        """Shows a page: 'chat', 'skills', ..., 'settings' (the section last open) or
        'settings/<section>'."""
        if key.startswith("settings"):
            section = key.split("/", 1)[1] if "/" in key else self.settings.current
            if f"settings/{section}" not in self.nav:
                return
            self.settings.show_section(section)
            self.nav[f"settings/{section}"].setChecked(True)
            self.stack.setCurrentWidget(self.settings)
            return
        page = self.pages.get(key)
        if page is None:
            return
        if self.search.text():
            self.search.clear()
        self.nav[key].setChecked(True)
        self.stack.setCurrentWidget(page)
        if key == "community" and not self._community_loaded:
            self._community_loaded = True
            self.community.load()
        elif key == "skills":
            self.skills.refresh()
        elif key == "teach":
            self.teach.refresh()
        elif key == "models":
            self.models_page.refresh_usage()
        elif key == "chat":
            self.chat.composer.focus()

    # ================================================================
    # WIRING
    # ================================================================
    def _wire(self):
        chat = self.chat
        chat.submitted.connect(self.send)
        chat.stop_clicked.connect(self.session.cancel)
        chat.mic_held.connect(self.session.start_listening)
        chat.mic_released.connect(self.session.stop_listening)
        chat.typing.connect(models.preload_for_typing)
        chat.new_chat.connect(self._new_chat)
        chat.open_models.connect(lambda: self.go("models"))
        chat.teach_chosen.connect(self._teach_chosen)
        chat.save_task.connect(self._save_task)
        chat.brain_chosen.connect(self._switch_brain)
        chat.voice.setChecked(bool(prefs.get("speech.tts.enabled", True)))
        chat.voice.toggled.connect(self._toggle_voice)

        session = self.session
        session.busy_changed.connect(self._busy)
        session.speaking_changed.connect(self._speaking)
        session.listening_changed.connect(self._listening)
        session.heard.connect(lambda text: self.send(text, False))
        session.hearing_failed.connect(lambda why: self.toasts.show(why, "warning", 3))
        session.reply.connect(self._reply)
        # A turn may have set or cancelled one; so may the window's own cancel button.
        session.reply.connect(lambda _result: self.alarms_card.refresh())
        self.alarms_card.notice.connect(lambda text, tone: self.toasts.show(text, tone, 4))
        QTimer.singleShot(1500, self.alarms_card.refresh)

        for page in (self.skills, self.community, self.teach, self.models_page, self.settings):
            page.toast.connect(self.toasts.show)
        self.skills.polish_requested.connect(lambda name: (self.go("teach"),
                                                           self.teach.polish_recording(name)))
        self.skills.community_requested.connect(lambda: self.go("community"))
        self.community.installed.connect(lambda _id: self._refresh_counts())
        self.teach.open_models.connect(lambda: self.go("models"))
        self.teach.recording_started.connect(self.showMinimized)
        self.teach.recording_finished.connect(self._restore)
        self.models_page.brain_changed.connect(self._refresh_brain)
        self.settings.theme_changed.connect(self._theme)
        self.settings.names_changed.connect(self._names)
        self.settings.hotkey_changed.connect(self._start_hotkey)
        self.settings.island_changed.connect(self._island_changed)
        self.settings.open_page.connect(self.go)

        self.notice.connect(lambda text: self.chat.add_notice(text))
        self.draft_ready.connect(self._draft_ready)
        toolsmith.on_draft(lambda draft: self.draft_ready.emit(draft))
        self.skills_changed.connect(self._refresh_counts)
        registry.on_change(lambda: self.skills_changed.emit())

    # ================================================================
    # TALKING
    # ================================================================
    def send(self, text, look_at_screen=False):
        text = (text or "").strip()
        if not text:
            return
        self.go("chat")
        self.chat.add_user(text)
        if look_at_screen:
            self.chat.add_notice("Looking at your screen for this message")
        message = self.chat.begin_reply()
        worker = self.session.send(text, look_at_screen)
        worker.status.connect(message.set_status)
        worker.tool_started.connect(message.tool_started)
        worker.tool_finished.connect(message.tool_finished)
        worker.task_event.connect(message.task_event)
        worker.capability_missing.connect(
            lambda goal, name, m=message: m.capability_missing(goal, name,
                                                               brains.describe("builder")))
        if self.island is not None:
            island = self.island
            island.begin(text)
            worker.status.connect(island.set_status)
            worker.tool_started.connect(island.step_started)
            worker.tool_finished.connect(island.step_finished)
            worker.task_event.connect(island.task_event)
            worker.capability_missing.connect(lambda goal, _name: island.needs_you(
                "A skill is missing", goal))
        self._pending = message

    def _reply(self, result):
        message = getattr(self, "_pending", None)
        if message is None:
            return
        bits = []
        if result.route == "fastpath":
            bits.append("instant")
        elif result.model:
            bits.append(result.model)
        if result.route == "task":
            bits.append("multi-step task")
        elif result.route == "web":
            bits.append("done in the browser")
        tokens = (result.usage or {}).get("input", 0) + (result.usage or {}).get("output", 0)
        if tokens and result.provider not in ("ollama", "lmstudio", ""):
            bits.append(f"{tokens:,} tokens")
        if result.seconds:
            bits.append(f"{result.seconds:.1f}s")
        message.finish(result.reply, " · ".join(bits), result.notice)
        self._pending = None
        if self.island is not None:
            self.island.finish(result.reply, bool(result.error))

    def _state(self, text, tone):
        """What Das is doing now, said in the chat's badge and on the island."""
        self.chat.set_state(text, tone)
        if self.island is not None:
            self.island.set_state(text, tone)

    def _busy(self, busy):
        self.chat.set_busy(busy)
        if self.island is not None:
            self.island.set_busy(busy)
        if busy:
            self._state("Thinking", "accent")
        elif not (self.session.speaker and self.session.speaker.isRunning()):
            self._state("Ready", "success")

    def _speaking(self, speaking):
        if speaking:
            self._state("Speaking", "info")
        elif not self.session.busy:
            self._state("Ready", "success")

    def _listening(self, listening):
        self.chat.composer.set_listening(listening)
        if self.island is not None:
            self.island.set_listening(listening)
        if listening:
            self._state("Listening", "danger")
        elif not self.session.busy:
            self._state("Ready", "success")

    def _new_chat(self):
        self.session.new_conversation()
        self.chat.clear()

    def _toggle_voice(self, on):
        prefs.set("speech.tts.enabled", on)
        if not on:
            self.session.stop_speaking()
        self._refresh_brain()

    # ---- the push-to-talk key -----------------------------------------------
    def _start_hotkey(self):
        if self.hotkey is not None:
            self.hotkey.stop()
            self.hotkey.wait(500)
            self.hotkey = None
        key = str(getattr(controls, "HOLD_TO_TALK_KEY", "ctrl+b"))
        enabled = bool(getattr(controls, "HOLD_TO_TALK_ENABLED", True))
        self.talk_hint.setText(f"Hold {key.upper()} to talk" if enabled else "Push to talk is off")
        if self.island is not None:
            self.island.set_hotkey(key if enabled else "")
        if not enabled or os.environ.get("DAS_NO_HOTKEY") == "1":
            return
        self.hotkey = HotkeyWatcher(key)
        self.hotkey.pressed.connect(self.session.start_listening)
        self.hotkey.released.connect(self.session.stop_listening)
        self.hotkey.unavailable.connect(lambda why: self.toasts.show(why, "warning"))
        self.hotkey.start()

    # ================================================================
    # THE ISLAND
    # ================================================================
    def _start_island(self):
        if os.environ.get("DAS_NO_ISLAND") == "1":
            return
        from ui.island import Island
        island = Island(prefs.get("ui.assistant_name") or "Das",
                        str(getattr(controls, "HOLD_TO_TALK_KEY", "ctrl+b")))
        island.submitted.connect(lambda text: self.send(text, False))
        island.stop_clicked.connect(self.session.cancel)
        island.mic_held.connect(self.session.start_listening)
        island.mic_released.connect(self.session.stop_listening)
        island.open_window.connect(self.bring_forward)
        self.island = island
        island.apply_prefs()

    def _island_changed(self):
        if self.island is None:
            self._start_island()
        else:
            self.island.apply_prefs()

    def bring_forward(self, key=None):
        """Puts the window in front, at a page if one is named."""
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if key:
            self.go(key)

    # ================================================================
    # BRAINS
    # ================================================================
    def _refresh_brain(self):
        from ui.models_page import _provider_status
        description = brains.describe("brain")
        resolved = {}
        try:
            resolved = brains.resolve("brain")
            provider = brains.provider(resolved["provider"])
            local = provider.kind == "local"
        except Exception:
            local = True
        self.brain_label.setText(f"Brain: {description}")
        self.brain_dot.set_tone("success" if local else "info")
        from speech import tts, stt
        voice = tts.current()
        self.voice_label.setText(f"Voice: {voice.label if prefs.get('speech.tts.enabled', True) else 'off'}"
                                 f" · Ears: {stt.current().label.split(' (')[0]}")
        choices = []
        for candidate in brains.providers():
            if candidate.kind == "cloud" and not _provider_status(candidate)[0]:
                continue
            if candidate.id in ("custom", "lmstudio"):
                continue
            model = resolved.get("model") if candidate.id == resolved.get("provider") else (
                (candidate.suggested_models() or [""])[0])
            if candidate.id == "ollama":
                installed = []
                try:
                    if _provider_status(candidate)[0]:
                        installed = candidate.list_models()
                except Exception:
                    installed = []
                for name in installed[:6]:
                    choices.append(("ollama", name, f"Ollama · {name}"))
                continue
            if model:
                choices.append((candidate.id, model, f"{candidate.label} · {model}"))
        self.chat.set_brain(description, choices)

    def _switch_brain(self, provider_id, model):
        brains.set_role("brain", provider_id, model=model)
        self._refresh_brain()
        self.chat.add_notice(f"The brain is now {brains.describe('brain')} -- from the next message.")
        self.models_page.refresh()

    # ================================================================
    # LEARNING
    # ================================================================
    def _teach_chosen(self, method, goal):
        if method == "community":
            self.go("community")
            self.community.search.setText(" ".join(w for w in goal.split() if len(w) > 3)[:60])
            return
        self.go("teach")
        self.teach.start_from_chat(method, goal)

    def _save_task(self, run_id):
        self.go("teach")
        self.teach.save_task(run_id)

    def _draft_ready(self, draft):
        self.toasts.show(f"A new skill draft is ready: {draft.name}. Review it on the Teach "
                         f"page.", "accent", 6)
        self._refresh_counts()

    def _refresh_counts(self):
        waiting = len(registry.pending_plugins()) + len(registry.pending_approval())
        self.nav["skills"].set_count(waiting)
        self.nav["teach"].set_count(len(toolsmith.drafts()))

    # ================================================================
    # HOUSEKEEPING
    # ================================================================
    def _note_focus(self):
        try:
            import windowfocus
            windowfocus.note_foreground()
        except Exception:
            pass

    def _restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.go("teach")

    def _theme(self, preference):
        theme.apply(QApplication.instance(), preference)
        theme.dark_title_bar(self)
        for button in self.nav.values():
            button.restyle_icon()
        self.centralWidget().update()
        self.toasts.show("Theme changed. A few panels finish switching after a restart.",
                         "info")

    def _names(self):
        self.chat.assistant_name = prefs.get("ui.assistant_name") or "Das"
        self.chat.user_name = prefs.get("ui.user_name") or ""
        if self.island is not None:
            self.island.set_name(self.chat.assistant_name)
        self.toasts.show("Saved.", "success")

    def showEvent(self, event):  # noqa: N802
        theme.dark_title_bar(self)
        super().showEvent(event)

    def changeEvent(self, event):  # noqa: N802
        from PyQt6.QtCore import QEvent
        # Nobody focuses an assistant window without meaning to ask it something,
        # so this is the earliest honest moment to start loading the brain.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            models.preload_for_typing()
        super().changeEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.toasts.restack()

    def closeEvent(self, event):  # noqa: N802
        if self.island is not None:
            self.island.shutdown()
        if self.hotkey is not None:
            self.hotkey.stop()
        self.session.shutdown()
        workers.wait_all(2000)
        if self.hotkey is not None:
            self.hotkey.wait(1000)
        try:
            from brains import usage
            usage.flush()
        except Exception:
            pass
        event.accept()
