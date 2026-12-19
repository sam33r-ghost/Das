"""
================================================================
UI / MODELS - which model does which job, and how Das hears and speaks
================================================================
Nothing here is fixed. Each job is a role, each role can be any provider, and
a change applies from the next message:

    This PC        what the machine can run, and four starting setups
    Roles          brain, planner, auditor, builder, vision
    Accounts       API keys, kept in Windows Credential Manager when possible
    Hearing        speech to text, from tiny Whisper on a CPU to the cloud
    Voice          text to speech, from the Windows voice to neural voices
    Usage          what each model has cost you
"""
import threading

from PyQt6.QtCore import Qt, pyqtSignal, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox,
                             QLineEdit, QSlider, QProgressBar, QFrame)

import brains
import hardware
import keystore
import prefs
from brains import presets
from ui import theme, icons, widgets, workers
from ui.widgets import label, Button, IconButton, Badge, Card, Toggle


_status_cache = {}


def _provider_status(provider):
    """available() for the provider list, remembered briefly.

    Five role cards each list a dozen providers, and asking Ollama whether it is
    running costs a network round trip -- two seconds each when it is not. Asked
    once and remembered, the page opens instantly either way.
    """
    import time
    cached = _status_cache.get(provider.id)
    if cached and time.time() - cached[0] < 15:
        return cached[1]
    result = provider.available()
    _status_cache[provider.id] = (time.time(), result)
    return result


def forget_statuses():
    _status_cache.clear()


class RoleCard(Card):
    changed = pyqtSignal(str)

    def __init__(self, role, parent=None):
        super().__init__(padding=16, spacing=10, parent=parent)
        self.role = role
        meta = brains.ROLES[role]
        head = QHBoxLayout()
        glyph = {"brain": "brain", "planner": "flow", "auditor": "shield", "builder": "robot",
                 "vision": "view"}[role]
        head.addWidget(icons.Icon(glyph, 18, "accent"))
        head.addWidget(label(meta["label"], "section"))
        self.current = label("", "caption")
        head.addWidget(self.current, 1)
        self.test_button = Button("Test", "ghost", icon="play", on_click=self._test)
        head.addWidget(self.test_button)
        self.body.addLayout(head)
        self.body.addWidget(label(meta["summary"], "muted", wrap=True))

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.provider = QComboBox()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.refresh_models = IconButton("refresh", "Fetch the models this provider offers you")
        self.refresh_models.clicked.connect(self._fetch_models)
        self.download = Button("Download", "secondary", icon="download", on_click=self._pull)
        self.download.hide()
        self.effort = widgets.combo([("", "Default")] + [(e, e.capitalize())
                                                         for e in brains.EFFORT_LEVELS])
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.refresh_models)
        model_row.addWidget(self.download)
        self.effort.setToolTip("How hard the model thinks, where it supports a setting for it. "
                               "Lower is faster and cheaper.")
        top = Qt.AlignmentFlag.AlignTop
        grid.addWidget(widgets.field("Provider", self.provider), 0, 0, top)
        grid.addWidget(widgets.field("Model", model_row), 0, 1, top)
        grid.addWidget(widgets.field("Effort", self.effort), 0, 2, top)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(0, 1)
        self._installed = None
        self.body.addLayout(grid)
        self.mode = None
        if role == "vision":
            self.mode = widgets.combo([
                ("auto", "Automatic -- the brain looks if it can, otherwise this model"),
                ("brain", "Always send the screenshot to the brain"),
                ("model", "Use this model to describe the screen"),
                ("ocr", "Text only -- no model looks at the picture")])
            self.body.addWidget(widgets.field("How screenshots are read", self.mode))
            self.mode.currentIndexChanged.connect(self._mode_changed)
        self.fallbacks = None
        if role == "builder":
            self.fallbacks = QLineEdit()
            self.fallbacks.setPlaceholderText("e.g. gemini-flash-latest, gemini-flash-lite-latest")
            self.fallbacks.editingFinished.connect(self._save)
            self.body.addWidget(widgets.field(
                "If it is busy or out of quota, try", self.fallbacks,
                "Other models from the same provider, in order. Free tiers run out; this keeps "
                "the builder working."))
        self.progress = QProgressBar()
        self.progress.hide()
        self.body.addWidget(self.progress)
        self.result = widgets.NoteLabel()
        self.body.addWidget(self.result)

        self._loading = False
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.model.activated.connect(lambda _i: self._save())
        self.model.lineEdit().editingFinished.connect(self._save)
        self.model.currentTextChanged.connect(lambda _t: self._update_download())
        self.effort.currentIndexChanged.connect(lambda _i: self._save())
        self.load()

    # ---- filling in ---------------------------------------------------------
    def load(self):
        self._loading = True
        config = brains.role_config(self.role)
        self.provider.clear()
        if self.role in ("planner", "auditor", "vision"):
            source = {"planner": "brain", "auditor": "planner", "vision": "brain"}[self.role]
            self.provider.addItem(f"Same as the {source}", f"same:{source}")
        for provider in brains.providers():
            ok, _why = _provider_status(provider)
            where = "on this PC" if provider.kind == "local" else "cloud"
            self.provider.addItem(icons.qicon("check" if ok else "warning", 32,
                                              "success" if ok else "warning"),
                                  f"{provider.label}  ·  {where}", provider.id)
        index = self.provider.findData(config.get("provider") or "")
        self.provider.setCurrentIndex(max(0, index))
        self._fill_models(config.get("model") or "")
        index = self.effort.findData(config.get("effort") or "")
        self.effort.setCurrentIndex(max(0, index))
        if self.mode is not None:
            index = self.mode.findData(prefs.get("roles.vision.mode", "auto"))
            self.mode.setCurrentIndex(max(0, index))
        if self.fallbacks is not None:
            self.fallbacks.setText(", ".join(config.get("fallbacks") or []))
        self._loading = False
        self._show_current()

    def _fill_models(self, current="", extra=None):
        provider_id = self.provider.currentData() or ""
        inherited = provider_id.startswith("same:")
        # Effort stays open when following another role: a planner on the
        # brain's model can still be asked to think harder than the brain.
        for widget in (self.model, self.refresh_models):
            widget.setEnabled(not inherited)
        self.effort.setEnabled(True)
        self.model.clear()
        if inherited:
            self.download.hide()
            source = provider_id.split(":", 1)[1]
            self.model.lineEdit().setPlaceholderText(
                f"{brains.describe(source)}  (the {source}'s model)")
            return
        self.model.lineEdit().setPlaceholderText("Type or pick a model")
        try:
            provider = brains.provider(provider_id)
        except Exception:
            return
        names = list(dict.fromkeys((extra or []) + provider.suggested_models()))
        self.model.addItems(names)
        self.model.setEditText(current or (names[0] if names else ""))
        self.effort.setEnabled(provider.supports_effort)
        self._update_download(provider)

    def _update_download(self, provider=None):
        """Download only appears for an Ollama model that is not on this PC yet."""
        try:
            provider = provider or brains.provider(self.provider.currentData())
        except Exception:
            self.download.hide()
            return
        if provider.id != "ollama":
            self.download.hide()
            return
        if self._installed is None:
            self._installed = []
            self.download.hide()

            def done(names):
                self._installed = list(names or [])
                self._update_download()
            workers.run(provider.list_models, on_done=done)
            return
        wanted = self.model.currentText().strip()
        present = wanted in self._installed or f"{wanted}:latest" in self._installed
        self.download.setVisible(bool(wanted) and not present)

    def _show_current(self):
        resolved = brains.describe(self.role)
        self.current.setText(f"  ·  now: {resolved}")
        provider_id = self.provider.currentData() or ""
        if provider_id.startswith("same:"):
            # The role this one follows may just have changed model.
            source = provider_id.split(":", 1)[1]
            self.model.lineEdit().setPlaceholderText(
                f"{brains.describe(source)}  (the {source}'s model)")

    # ---- changes -----------------------------------------------------------
    def _provider_changed(self, _index):
        if self._loading:
            return
        self._fill_models()
        provider_id = self.provider.currentData() or ""
        if not provider_id.startswith("same:"):
            try:
                provider = brains.provider(provider_id)
                ok, why = provider.available()
                if not ok:
                    self.result.setText(why)
            except Exception:
                pass
        self._save()

    def _mode_changed(self, _index):
        if self._loading or self.mode is None:
            return
        prefs.set("roles.vision.mode", self.mode.currentData())
        self.changed.emit(f"Screenshots: {self.mode.currentText().split(' -- ')[0].lower()}.")

    def _save(self):
        if self._loading:
            return
        provider_id = self.provider.currentData() or ""
        model = self.model.currentText().strip()
        fallbacks = None
        if self.fallbacks is not None:
            fallbacks = [m.strip() for m in self.fallbacks.text().split(",") if m.strip()]
        if provider_id.startswith("same:"):
            brains.set_role(self.role, provider_id, effort=self.effort.currentData() or "")
        else:
            brains.set_role(self.role, provider_id, model=model,
                            effort=self.effort.currentData() or "", fallbacks=fallbacks)
        if self.role == "vision" and self.mode is not None:
            prefs.set("roles.vision.mode", self.mode.currentData())
        self._show_current()
        self.changed.emit(f"{brains.ROLES[self.role]['label']} is now {brains.describe(self.role)}.")

    # ---- actions -------------------------------------------------------------
    def _test(self):
        self.result.setStyleSheet("")
        self.result.setText("Testing…")
        self.test_button.setEnabled(False)
        workers.run(lambda: brains.test(self.role),
                    on_done=self._tested, on_failed=self._test_failed)

    def _tested(self, outcome):
        ok, message, _seconds = outcome
        self.test_button.setEnabled(True)
        self.result.setText(("Works: " if ok else "Problem: ") + message)
        self.result.setStyleSheet(f"color: {theme.color('success' if ok else 'danger')};")

    def _test_failed(self, error):
        self.test_button.setEnabled(True)
        self.result.setText(error)

    def _fetch_models(self):
        provider_id = self.provider.currentData() or ""
        if provider_id.startswith("same:"):
            return
        self.result.setStyleSheet("")
        self.result.setText("Fetching the models you can use…")
        current = self.model.currentText()

        def work():
            return brains.provider(provider_id).list_models()

        def done(names):
            if not names:
                self.result.setText("Could not fetch the list -- check the key or that the "
                                    "server is running. You can still type a model name.")
                return
            self._loading = True
            self.model.clear()
            self.model.addItems(names)
            self.model.setEditText(current)
            self._loading = False
            self.result.setText(f"{len(names)} models available.")
        workers.run(work, on_done=done, on_failed=self.result.setText)

    def _pull(self):
        model = self.model.currentText().strip()
        if not model:
            return
        from brains.ollama_provider import OllamaProvider
        self.progress.setValue(0)
        self.progress.show()
        self.result.setStyleSheet("")
        self.result.setText(f"Downloading {model}…")
        self.download.setEnabled(False)

        def work(report):
            return OllamaProvider().pull(model, progress=lambda f, s: report((f, s)))

        def progress(payload):
            fraction, status = payload
            self.progress.setValue(int(fraction * 100))
            self.result.setText(f"{status} {fraction * 100:.0f}%" if fraction else status)

        def done(message):
            self.download.setEnabled(True)
            self.progress.hide()
            self.result.setText(message)
            self._installed = None          # look again: it may be there now
            self._update_download()

        workers.run(work, on_done=done, on_failed=done, on_progress=progress)


class ModelsPage(QWidget):
    toast = pyqtSignal(str, str)
    brain_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.page = widgets.ScrollPage(max_width=1040)
        outer.addWidget(self.page)
        self.page.add(widgets.PageHeader(
            "Models", "Which model does which job, and how Das hears and speaks. Change "
                      "anything at any time -- it applies from the next message.", eyebrow="Das"))
        self._build_hardware()
        self.page.add(widgets.SectionHeader(
            "Roles", "Every job can be any model: a free local one, ChatGPT, Claude, Gemini, "
                     "or anything behind OpenRouter, Groq and the rest."))
        self.role_cards = {}
        for role in brains.ROLES:
            card = RoleCard(role)
            card.changed.connect(self._role_changed)
            self.role_cards[role] = card
            self.page.add(card)
        self._build_accounts()
        self._build_hearing()
        self._build_voice()
        self._build_usage()
        self.page.finish()

    # ================================================================
    # THIS PC
    # ================================================================
    def _build_hardware(self):
        card = Card(padding=18, spacing=12)
        info = hardware.detect()
        recommended = presets.recommend(info)
        head = QHBoxLayout()
        head.addWidget(icons.Icon("laptop", 18, "accent"))
        head.addWidget(label("This PC", "section"))
        head.addWidget(label(f"  ·  {hardware.describe(info)}", "caption"), 1)
        card.body.addLayout(head)
        card.body.addWidget(label(
            "Pick a starting point for this machine. It sets the brain, the eyes, the ears and "
            "the voice together; every one can still be changed on its own below.",
            "muted", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(10)
        current = prefs.get("ui.preset")
        for preset in presets.PRESETS:
            tile = QFrame()
            tile.setProperty("card", "accent" if preset["id"] == (current or recommended)
                             else "flat")
            layout = QVBoxLayout(tile)
            layout.setContentsMargins(14, 12, 14, 12)
            layout.setSpacing(5)
            title = QHBoxLayout()
            name = label(preset["label"])
            name.setStyleSheet("font-weight: 600; font-size: 14px;")
            title.addWidget(name)
            if preset["id"] == recommended:
                title.addWidget(Badge("Recommended", "success"))
            title.addStretch(1)
            layout.addLayout(title)
            layout.addWidget(label(preset["fits"], "caption"))
            layout.addWidget(label(preset["summary"], "muted", wrap=True), 1)
            use = Button("Use this", "primary" if preset["id"] == recommended else "secondary",
                         on_click=lambda p=preset["id"]: self._apply_preset(p))
            layout.addWidget(use, 0, Qt.AlignmentFlag.AlignLeft)
            row.addWidget(tile, 1)
        card.body.addLayout(row)
        self.preset_note = label("", "caption", wrap=True)
        card.body.addWidget(self.preset_note)
        # Whether the brain's model fits on the graphics card -- the largest single
        # factor in how fast replies come, and one Ollama never mentions.
        fit = QHBoxLayout()
        self.fit_note = widgets.NoteLabel("caption")
        self.fit_note.setStyleSheet(f"color: {theme.color('warning')};")
        fit.addWidget(self.fit_note, 1)
        self.fit_button = Button("", "secondary", on_click=self._use_fitting_model)
        self.fit_button.hide()
        fit.addWidget(self.fit_button, 0, Qt.AlignmentFlag.AlignTop)
        card.body.addLayout(fit)
        self._fitting_model = None
        self.page.add(card)

    def _check_fit(self):
        """Says so when the brain's local model spills off the graphics card."""
        try:
            resolved = brains.resolve("brain")
        except Exception:
            resolved = {}
        sentence, better = "", None
        if resolved.get("provider") == "ollama":
            from brains import ollama_provider
            sentence, better = ollama_provider.fit_advice(resolved.get("model"))
        self.fit_note.setText(sentence)
        self._fitting_model = better
        self.fit_button.setText(f"Use {better} for the brain" if better else "")
        self.fit_button.setVisible(bool(better))

    def _use_fitting_model(self):
        if not self._fitting_model:
            return
        role = dict(prefs.get("roles.brain") or {})
        role.update(provider="ollama", model=self._fitting_model)
        prefs.set("roles.brain", role)
        for card in self.role_cards.values():
            card.load()
        self.toast.emit(f"The brain is now {self._fitting_model}. It loads with the next "
                        f"message.", "success")
        self.brain_changed.emit()
        self.fit_note.setText("")
        self.fit_button.hide()

    def _apply_preset(self, preset_id):
        summary, todo = presets.apply(preset_id)
        for card in self.role_cards.values():
            card.load()
        self._load_hearing()
        self._load_voice()
        self.preset_note.setText(summary + ("  To finish: " + "; ".join(todo) if todo else ""))
        self.toast.emit(summary, "success")
        self.brain_changed.emit()

    def _role_changed(self, message):
        self.toast.emit(message, "info")
        for card in self.role_cards.values():
            card._show_current()
        self.brain_changed.emit()

    # ================================================================
    # ACCOUNTS
    # ================================================================
    def _build_accounts(self):
        self.page.add(widgets.SectionHeader(
            "Accounts", "API keys for the cloud providers. Saved in Windows Credential Manager "
                        + ("" if keystore.credential_manager_available() else
                           "(install 'keyring' for that; until then, in keys.txt) ")
                        + "and never shown to any model."))
        card = Card(padding=16, spacing=4)
        self.key_rows = {}
        for name in ("anthropic", "openai", "gemini", "openrouter", "groq", "deepseek",
                     "mistral", "xai", "together", "custom"):
            row = QHBoxLayout()
            row.setSpacing(10)
            title = label(keystore.label(name))
            title.setMinimumWidth(150)
            row.addWidget(title)
            status = Badge("", "neutral")
            row.addWidget(status)
            field = widgets.KeyField()
            row.addWidget(field, 1)
            save = Button("Save", "secondary", on_click=lambda n=name: self._save_key(n))
            row.addWidget(save)
            clear = IconButton("delete", "Forget this key", on_click=lambda n=name: self._clear_key(n))
            row.addWidget(clear)
            if keystore.signup_url(name):
                link = IconButton("external", "Get a key",
                                  on_click=lambda u=keystore.signup_url(name):
                                  QDesktopServices.openUrl(QUrl(u)))
                row.addWidget(link)
            card.body.addLayout(row)
            self.key_rows[name] = (status, field)
        card.body.addWidget(widgets.divider())
        addresses = QGridLayout()
        addresses.setHorizontalSpacing(12)
        self.address_edits = {}
        for column, (key, title, hint) in enumerate((
                ("providers.ollama.host", "Ollama address", "http://127.0.0.1:11434"),
                ("providers.lmstudio.base_url", "LM Studio address", "http://localhost:1234/v1"),
                ("providers.custom.base_url", "Custom server address", "http://localhost:8000/v1"))):
            edit = QLineEdit(prefs.get(key) or "")
            edit.setPlaceholderText(hint)
            edit.editingFinished.connect(lambda k=key, e=edit: (prefs.set(k, e.text().strip()),
                                                                 self.toast.emit("Saved.", "success")))
            addresses.addWidget(widgets.field(title, edit), 0, column)
            self.address_edits[key] = edit
        card.body.addLayout(addresses)
        self.page.add(card)
        self._load_keys()

    def _load_keys(self):
        for name, (status, field) in self.key_rows.items():
            where = keystore.where(name)
            if where:
                status.set_tone("success", "saved" if "environment" not in where else "from env")
                status.setToolTip(f"Key found in {where}: {keystore.mask(keystore.get(name))}")
                field.edit.setPlaceholderText(f"{keystore.mask(keystore.get(name))} -- paste to replace")
            else:
                status.set_tone("neutral", "not set")
                field.edit.setPlaceholderText("Paste your API key")

    def _save_key(self, name):
        _status, field = self.key_rows[name]
        value = field.text()
        if not value:
            return
        where = keystore.set(name, value)
        field.clear()
        forget_statuses()
        self._load_keys()
        for card in self.role_cards.values():
            card.load()
        self.toast.emit(f"{keystore.label(name)} key saved in {where}.", "success")

    def _clear_key(self, name):
        if keystore.where(name) and "environment" in keystore.where(name):
            self.toast.emit("That key comes from an environment variable; remove it there.",
                            "warning")
            return
        keystore.delete(name)
        self._load_keys()
        self.toast.emit(f"{keystore.label(name)} key forgotten.", "info")

    # ================================================================
    # HEARING
    # ================================================================
    def _build_hearing(self):
        from speech import stt
        self.page.add(widgets.SectionHeader("Hearing", "How what you say becomes text."))
        card = Card(padding=16, spacing=10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.stt_engine = QComboBox()
        for engine in stt.engines():
            ok, why = engine.available()
            self.stt_engine.addItem(icons.qicon("check" if ok else "warning", 32,
                                                "success" if ok else "warning"),
                                    f"{engine.label}" + ("" if ok else "  (not ready)"), engine.id)
        self.stt_size = widgets.combo(stt.WHISPER_SIZES)
        self.stt_device = widgets.combo(stt.DEVICES)
        self.stt_cloud_model = QLineEdit()
        self.stt_cloud_model.setPlaceholderText("default")
        grid.addWidget(widgets.field("Engine", self.stt_engine), 0, 0)
        grid.addWidget(widgets.field("Whisper size", self.stt_size), 0, 1)
        grid.addWidget(widgets.field("Runs on", self.stt_device), 0, 2)
        grid.addWidget(widgets.field("Cloud model", self.stt_cloud_model), 0, 3)
        grid.setColumnStretch(1, 2)
        card.body.addLayout(grid)
        self.stt_note = label("", "caption", wrap=True)
        card.body.addWidget(self.stt_note)
        row = QHBoxLayout()
        self.mic_test = Button("Test the microphone", "secondary", icon="mic",
                               on_click=self._test_mic)
        row.addWidget(self.mic_test)
        self.mic_level = QProgressBar()
        self.mic_level.setRange(0, 100)
        self.mic_level.setMaximumWidth(160)
        self.mic_level.hide()
        row.addWidget(self.mic_level)
        self.mic_result = label("", "muted", wrap=True)
        row.addWidget(self.mic_result, 1)
        card.body.addLayout(row)
        self.page.add(card)
        self._loading_hearing = False
        self.stt_engine.currentIndexChanged.connect(self._save_hearing)
        self.stt_size.currentIndexChanged.connect(self._save_hearing)
        self.stt_device.currentIndexChanged.connect(self._save_hearing)
        self.stt_cloud_model.editingFinished.connect(self._save_hearing)
        self._load_hearing()

    def _load_hearing(self):
        self._loading_hearing = True
        index = self.stt_engine.findData(prefs.get("speech.stt.engine", "whisper"))
        self.stt_engine.setCurrentIndex(max(0, index))
        index = self.stt_size.findData(prefs.get("speech.stt.whisper_model", "base.en"))
        self.stt_size.setCurrentIndex(max(0, index))
        index = self.stt_device.findData(prefs.get("speech.stt.device", "auto"))
        self.stt_device.setCurrentIndex(max(0, index))
        self.stt_cloud_model.setText(prefs.get("speech.stt.cloud_model") or "")
        self._loading_hearing = False
        self._hearing_note()

    def _hearing_note(self):
        from speech import stt
        engine = stt.engine(self.stt_engine.currentData())
        whisper = self.stt_engine.currentData() == "whisper"
        self.stt_size.setEnabled(whisper)
        self.stt_device.setEnabled(whisper)
        self.stt_cloud_model.setEnabled(not whisper)
        if engine is None:
            return
        ok, why = engine.available()
        note = engine.note() if hasattr(engine, "note") else ""
        self.stt_note.setText(engine.description + ("" if ok else f"  Not ready: {why}")
                              + (f"  {note}" if ok and note else ""))

    def _save_hearing(self):
        if self._loading_hearing:
            return
        import models
        before = (prefs.get("speech.stt.whisper_model"), prefs.get("speech.stt.device"))
        prefs.set("speech.stt.engine", self.stt_engine.currentData(), save_now=False)
        prefs.set("speech.stt.whisper_model", self.stt_size.currentData(), save_now=False)
        prefs.set("speech.stt.device", self.stt_device.currentData(), save_now=False)
        prefs.set("speech.stt.cloud_model", self.stt_cloud_model.text().strip(), save_now=False)
        prefs.save()
        if before != (prefs.get("speech.stt.whisper_model"), prefs.get("speech.stt.device")):
            models.whisper.unload(force=True)     # the next recording loads the new size
        self._hearing_note()
        self.toast.emit("Hearing settings saved.", "success")

    def _test_mic(self):
        from speech import stt
        from speech.audio import Microphone
        self.mic_test.setEnabled(False)
        self.mic_level.show()
        self.mic_result.setText("Say something -- listening for 4 seconds…")

        def work(report):
            audio = Microphone().record_seconds(4, level=lambda v: report(v))
            return stt.transcribe(audio)

        def done(text):
            self.mic_test.setEnabled(True)
            self.mic_level.hide()
            self.mic_result.setText(f"Heard: “{text}”" if text else "Heard nothing -- is the "
                                    "right microphone selected in Windows?")

        workers.run(work, on_done=done, on_failed=done,
                    on_progress=lambda v: self.mic_level.setValue(int(min(1.0, v * 3) * 100)))

    # ================================================================
    # VOICE
    # ================================================================
    def _build_voice(self):
        from speech import tts
        self.page.add(widgets.SectionHeader("Voice", "How replies are spoken."))
        card = Card(padding=16, spacing=10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.tts_engine = QComboBox()
        self.tts_engine.addItem("Automatic -- the best voice that works here", "auto")
        for engine in tts.engines():
            ok, _why = engine.available()
            self.tts_engine.addItem(icons.qicon("check" if ok else "warning", 32,
                                                "success" if ok else "warning"),
                                    engine.label + ("" if ok else "  (not ready)"), engine.id)
        self.tts_voice = QComboBox()
        self.tts_speed = QSlider(Qt.Orientation.Horizontal)
        self.tts_speed.setRange(60, 160)
        self.speed_label = label("", "caption")
        speed_row = QHBoxLayout()
        speed_row.addWidget(self.tts_speed, 1)
        speed_row.addWidget(self.speed_label)
        grid.addWidget(widgets.field("Engine", self.tts_engine), 0, 0)
        grid.addWidget(widgets.field("Voice", self.tts_voice), 0, 1)
        grid.addWidget(widgets.field("Speed", speed_row), 0, 2)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 2)
        card.body.addLayout(grid)
        self.tts_note = label("", "caption", wrap=True)
        card.body.addWidget(self.tts_note)
        row = QHBoxLayout()
        row.addWidget(Button("Preview", "secondary", icon="play", on_click=self._preview))
        self.piper_download = Button("Download this voice", "secondary", icon="download",
                                     on_click=self._download_piper)
        self.piper_download.hide()
        row.addWidget(self.piper_download)
        row.addStretch(1)
        row.addWidget(label("Speak replies", "muted"))
        self.speak_replies = Toggle(bool(prefs.get("speech.tts.enabled", True)))
        self.speak_replies.toggled.connect(lambda on: prefs.set("speech.tts.enabled", on))
        row.addWidget(self.speak_replies)
        card.body.addLayout(row)
        self.page.add(card)
        self._loading_voice = False
        self.tts_engine.currentIndexChanged.connect(self._engine_changed)
        self.tts_voice.currentIndexChanged.connect(self._save_voice)
        self.tts_speed.valueChanged.connect(self._speed_changed)
        self.tts_speed.sliderReleased.connect(self._save_voice)
        self._load_voice()

    def _load_voice(self):
        self._loading_voice = True
        index = self.tts_engine.findData(prefs.get("speech.tts.engine", "auto"))
        self.tts_engine.setCurrentIndex(max(0, index))
        self.tts_speed.setValue(int(float(prefs.get("speech.tts.speed", 1.0)) * 100))
        self.speed_label.setText(f"{self.tts_speed.value() / 100:.1f}×")
        self._fill_voices()
        self._loading_voice = False

    def _resolved_engine(self):
        from speech import tts
        engine_id = self.tts_engine.currentData()
        if engine_id == "auto":
            return tts.current()
        return tts.engine(engine_id)

    def _fill_voices(self):
        engine = self._resolved_engine()
        self.tts_voice.blockSignals(True)
        self.tts_voice.clear()
        if engine is not None:
            voices = engine.voices() or []
            if engine.id == "windows":
                self.tts_voice.addItem("Windows default", "")
            for value, text in voices:
                self.tts_voice.addItem(text, value)
            index = self.tts_voice.findData(prefs.get(f"speech.tts.voices.{engine.id}") or "")
            self.tts_voice.setCurrentIndex(max(0, index))
            ok, why = engine.available()
            prefix = "Using: " if self.tts_engine.currentData() == "auto" else ""
            self.tts_note.setText(f"{prefix}{engine.label}. {engine.description}"
                                  + ("" if ok else f"  Not ready: {why}"))
            self.piper_download.setVisible(engine.id == "piper" and "Download" in (why or ""))
        self.tts_voice.blockSignals(False)

    def _engine_changed(self, _index):
        if self._loading_voice:
            return
        prefs.set("speech.tts.engine", self.tts_engine.currentData())
        self._fill_voices()
        self.toast.emit("Voice engine changed.", "success")

    def _speed_changed(self, value):
        self.speed_label.setText(f"{value / 100:.1f}×")

    def _save_voice(self):
        if self._loading_voice:
            return
        engine = self._resolved_engine()
        if engine is not None:
            prefs.set(f"speech.tts.voices.{engine.id}", self.tts_voice.currentData() or "",
                      save_now=False)
        prefs.set("speech.tts.speed", round(self.tts_speed.value() / 100, 2), save_now=False)
        prefs.save()

    def _preview(self):
        from speech import tts
        self._save_voice()
        text = "Hi! This is how I will sound. You can change my voice at any time."
        workers.run(lambda: tts.speak(text, threading.Event()),
                    on_failed=lambda e: self.toast.emit(f"The voice failed: {e}", "danger"))

    def _download_piper(self):
        from speech import tts
        engine = tts.engine("piper")
        name = self.tts_voice.currentData() or "en_US-lessac-medium"
        prefs.set("speech.tts.voices.piper", name)
        self.toast.emit(f"Downloading the {name} voice (about 60 MB)…", "info")
        workers.run(lambda: engine.download(name),
                    on_done=lambda m: (self.toast.emit(m, "success"), self._fill_voices()),
                    on_failed=lambda e: self.toast.emit(f"Download failed: {e}", "danger"))

    # ================================================================
    # USAGE
    # ================================================================
    def _build_usage(self):
        self.page.add(widgets.SectionHeader("Usage", "Tokens each model used in the last seven "
                                                     "days. Local models cost nothing."))
        self.usage_card = Card(padding=16, spacing=6)
        self.page.add(self.usage_card)
        self.refresh_usage()

    def refresh_usage(self):
        # Shown whenever the page is opened, so it reflects the model Ollama
        # actually has loaded right now.
        self._check_fit()
        from brains import usage
        while self.usage_card.body.count():
            item = self.usage_card.body.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
            elif item.layout() is not None:
                while item.layout().count():
                    child = item.layout().takeAt(0)
                    if child.widget() is not None:
                        child.widget().deleteLater()
        totals = usage.summary(7)
        if not totals:
            self.usage_card.body.addWidget(label("Nothing yet.", "caption"))
            return
        header = QHBoxLayout()
        for text, stretch in (("Model", 3), ("Calls", 1), ("Tokens in", 1), ("Tokens out", 1)):
            header.addWidget(label(text, "label"), stretch)
        self.usage_card.body.addLayout(header)
        for key, total in sorted(totals.items(), key=lambda kv: -(kv[1]["input"] + kv[1]["output"])):
            row = QHBoxLayout()
            row.addWidget(label(key, "mono"), 3)
            row.addWidget(label(f"{total['calls']:,}"), 1)
            row.addWidget(label(f"{total['input']:,}"), 1)
            row.addWidget(label(f"{total['output']:,}"), 1)
            self.usage_card.body.addLayout(row)

    def refresh(self):
        for card in self.role_cards.values():
            card.load()
        self._load_keys()
        self.refresh_usage()
