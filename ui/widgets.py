"""
================================================================
UI / WIDGETS - the parts every page is built from
================================================================
Cards, buttons, badges, a proper toggle switch, toasts, a code view with syntax
colouring, and a few layout helpers. Every page uses these instead of styling
Qt widgets itself, which is what keeps nine pages looking like one app.
"""
import re
import inspect

from PyQt6.QtCore import (Qt, QTimer, QPropertyAnimation, QEasingCurve, pyqtProperty,
                          pyqtSignal, QRectF, QSize, QPoint, QRect)
from PyQt6.QtGui import (QPainter, QColor, QPen, QSyntaxHighlighter, QTextCharFormat,
                         QFont, QFontMetrics, QPainterPath, QLinearGradient)
from PyQt6.QtWidgets import (QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
                             QWidget, QAbstractButton, QLineEdit, QPlainTextEdit,
                             QTextBrowser, QScrollArea, QSizePolicy, QDialog,
                             QButtonGroup, QGraphicsOpacityEffect, QComboBox,
                             QSpinBox, QDoubleSpinBox, QCheckBox, QGridLayout)

from ui import theme, icons


def refresh_style(widget):
    """Re-applies the stylesheet after a dynamic property changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


# ================================================================
# TEXT
# ================================================================
def label(text="", role=None, wrap=False, selectable=False, parent=None):
    widget = QLabel(text, parent)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                       | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        widget.setOpenExternalLinks(True)
    return widget


class NoteLabel(QLabel):
    """A status line that takes no room until there is something to say."""

    def __init__(self, role="caption", parent=None):
        super().__init__("", parent)
        if role:
            self.setProperty("role", role)
        self.setWordWrap(True)
        self.hide()

    def setText(self, text):  # noqa: N802 - Qt's name
        super().setText(text)
        self.setVisible(bool(text))


class ElidedLabel(QLabel):
    """A single line that ends in '...' instead of stretching its parent."""

    def __init__(self, text="", role=None, parent=None):
        super().__init__(parent)
        self._full = text
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text):  # noqa: N802 (Qt naming)
        self._full = text or ""
        self.setToolTip(self._full if len(self._full) > 40 else "")
        self._elide()

    def resizeEvent(self, event):  # noqa: N802
        self._elide()
        super().resizeEvent(event)

    def _elide(self):
        metrics = QFontMetrics(self.font())
        super().setText(metrics.elidedText(self._full, Qt.TextElideMode.ElideRight,
                                           max(20, self.width())))


# ================================================================
# CONTAINERS
# ================================================================
class Card(QFrame):
    """A rounded surface. variant: true (default), flat, accent, warning, danger."""

    def __init__(self, variant="true", padding=16, spacing=10, hover=False, parent=None):
        super().__init__(parent)
        self.setProperty("card", variant)
        if hover:
            self.setProperty("card", variant)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)

    def set_variant(self, variant):
        self.setProperty("card", variant)
        refresh_style(self)


def divider():
    line = QFrame()
    line.setProperty("divider", "true")
    return line


def hbox(*widgets, spacing=8, margins=(0, 0, 0, 0), stretch_after=None):
    row = QHBoxLayout()
    row.setSpacing(spacing)
    row.setContentsMargins(*margins)
    for index, widget in enumerate(widgets):
        if widget is None:
            row.addStretch(1)
        elif isinstance(widget, int):
            row.addSpacing(widget)
        elif hasattr(widget, "addWidget") and not isinstance(widget, QWidget):
            row.addLayout(widget)
        else:
            row.addWidget(widget)
        if stretch_after is not None and index == stretch_after:
            row.addStretch(1)
    return row


def vbox(*widgets, spacing=8, margins=(0, 0, 0, 0)):
    column = QVBoxLayout()
    column.setSpacing(spacing)
    column.setContentsMargins(*margins)
    for widget in widgets:
        if widget is None:
            column.addStretch(1)
        elif isinstance(widget, int):
            column.addSpacing(widget)
        elif hasattr(widget, "addWidget") and not isinstance(widget, QWidget):
            column.addLayout(widget)
        else:
            column.addWidget(widget)
    return column


class ScrollPage(QScrollArea):
    """A page whose content scrolls, centred, never wider than max_width."""

    def __init__(self, max_width=980, margins=(32, 24, 32, 32), parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer = QWidget()
        outer.setObjectName("Page")
        row = QHBoxLayout(outer)
        row.setContentsMargins(*margins)
        self.content = QWidget()
        self.content.setMaximumWidth(max_width)
        self.layout_ = QVBoxLayout(self.content)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(16)
        row.addStretch(1)
        row.addWidget(self.content, 100)
        row.addStretch(1)
        self.setWidget(outer)

    def add(self, widget_or_layout, stretch=0):
        if isinstance(widget_or_layout, QWidget):
            self.layout_.addWidget(widget_or_layout, stretch)
        else:
            self.layout_.addLayout(widget_or_layout, stretch)
        return widget_or_layout

    def finish(self):
        self.layout_.addStretch(1)


class PageHeader(QWidget):
    """A page's title: an optional small monospace eyebrow above a big bold title."""

    def __init__(self, title, subtitle="", eyebrow="", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 6)
        text = QVBoxLayout()
        text.setSpacing(2)
        if eyebrow:
            text.addWidget(eyebrow_label(eyebrow))
        self.title = label(title, "title")
        self.subtitle = label(subtitle, "subtitle", wrap=True)
        text.addWidget(self.title)
        if subtitle:
            text.addSpacing(4)
            text.addWidget(self.subtitle)
        layout.addLayout(text, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        layout.addLayout(self.actions)
        layout.setAlignment(self.actions, Qt.AlignmentFlag.AlignBottom)

    def add_action(self, widget):
        self.actions.addWidget(widget)
        return widget


def eyebrow_label(text):
    """Small uppercase monospace text, spaced out: the label over a group."""
    widget = label(str(text).upper(), "eyebrow")
    font = widget.font()
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
    widget.setFont(font)
    return widget


class SectionHeader(QWidget):
    """The label over a group of cards or rows: monospace caps, then a sentence."""

    def __init__(self, title, subtitle="", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 14, 0, 0)
        text = QVBoxLayout()
        text.setSpacing(4)
        text.addWidget(eyebrow_label(title))
        if subtitle:
            text.addWidget(label(subtitle, "rowtext", wrap=True))
        layout.addLayout(text, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        layout.addLayout(self.actions)

    def add_action(self, widget):
        self.actions.addWidget(widget)
        return widget


class SettingsGroup(QWidget):
    """
    A titled run of setting rows with a thin line between each -- no box around
    them. Every row is remembered with its words so a search can hide the rows
    that do not match (filter) and say whether any did.
    """

    def __init__(self, title, subtitle="", parent=None):
        super().__init__(parent)
        self._title = title
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 10, 0, 0)
        self.column.setSpacing(0)
        self.column.addWidget(eyebrow_label(title))
        if subtitle:
            self.column.addSpacing(4)
            self.column.addWidget(label(subtitle, "rowtext", wrap=True))
        self.column.addSpacing(8)
        self.column.addWidget(divider())
        self.rows = []                   # (widget, its words, the divider after it)

    def add(self, title, description, control, words=""):
        return self.add_widget(setting_row(title, description, control),
                               f"{title} {description} {words}")

    def add_widget(self, widget, words=""):
        line = divider()
        self.column.addWidget(widget)
        self.column.addWidget(line)
        self.rows.append((widget, f"{self._title} {words}".lower(), line))
        return widget

    def add_layout(self, layout, words=""):
        holder = QWidget()
        holder.setLayout(layout)
        return self.add_widget(holder, words)

    def filter(self, text):
        """Shows only the rows whose words contain text. Returns how many match."""
        text = (text or "").lower().strip()
        shown = 0
        for widget, words, line in self.rows:
            visible = not text or all(part in words for part in text.split())
            widget.setVisible(visible)
            line.setVisible(visible)
            shown += visible
        self.setVisible(shown > 0 or not text)
        return shown


# ================================================================
# BUTTONS
# ================================================================
class Button(QPushButton):
    """variant: secondary (default), primary, ghost, danger, chip, link."""

    def __init__(self, text="", variant="secondary", icon=None, on_click=None,
                 tooltip="", parent=None):
        super().__init__(text, parent)
        self.setProperty("variant", variant)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if icon:
            self.set_glyph(icon)
        if tooltip:
            self.setToolTip(tooltip)
        if on_click:
            self.clicked.connect(lambda _checked=False: on_click())

    def set_glyph(self, name):
        tone = "accent_text" if self.property("variant") == "primary" else (
            "danger" if self.property("variant") == "danger" else "text")
        self.setIcon(icons.qicon(name, 32, tone))
        self.setIconSize(QSize(15, 15))

    def set_variant(self, variant):
        self.setProperty("variant", variant)
        refresh_style(self)


class IconButton(QPushButton):
    def __init__(self, name, tooltip="", on_click=None, checkable=False, size=34, parent=None):
        super().__init__(icons.glyph(name), parent)
        self.setProperty("variant", "icon")
        self.setToolTip(tooltip)
        self.setCheckable(checkable)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if on_click:
            self.clicked.connect(lambda _checked=False: on_click())

    def set_glyph(self, name):
        self.setText(icons.glyph(name))


class Toggle(QAbstractButton):
    """A real on/off switch, animated, in the accent colour."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(44, 24)
        self._offset = 1.0 if checked else 0.0
        self._animation = QPropertyAnimation(self, b"offset", self)
        self._animation.setDuration(140)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on):
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if on else 0.0)
        self._animation.start()

    def get_offset(self):
        return self._offset

    def set_offset(self, value):
        self._offset = value
        self.update()

    offset = pyqtProperty(float, get_offset, set_offset)

    def sizeHint(self):  # noqa: N802
        return QSize(44, 24)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        on = theme.qcolor("accent")
        off = theme.qcolor("toggle_off")
        mixed = QColor(
            int(off.red() + (on.red() - off.red()) * self._offset),
            int(off.green() + (on.green() - off.green()) * self._offset),
            int(off.blue() + (on.blue() - off.blue()) * self._offset))
        if not self.isEnabled():
            mixed.setAlpha(110)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mixed)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        diameter = self.height() - 6
        x = 3 + (self.width() - diameter - 6) * self._offset
        knob_off, knob_on = theme.qcolor("knob_off"), theme.qcolor("accent_text")
        if theme.mode() == "light":
            knob_on = QColor("#FFFFFF")
        painter.setBrush(QColor(
            int(knob_off.red() + (knob_on.red() - knob_off.red()) * self._offset),
            int(knob_off.green() + (knob_on.green() - knob_off.green()) * self._offset),
            int(knob_off.blue() + (knob_on.blue() - knob_off.blue()) * self._offset)))
        painter.drawEllipse(QRectF(x, 3, diameter, diameter))
        painter.end()


class Segmented(QWidget):
    """Mutually exclusive choices in one pill; the chosen one is filled. changed(key)."""

    changed = pyqtSignal(str)

    def __init__(self, options, current=None, parent=None):
        super().__init__(parent)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        pill = QFrame()
        pill.setObjectName("Segmented")
        layout = QHBoxLayout(pill)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for key, text in options:
            button = Button(text, "segment")
            button.setCheckable(True)
            self._group.addButton(button)
            self._buttons[key] = button
            layout.addWidget(button)
            button.clicked.connect(lambda _c=False, k=key: self.changed.emit(k))
        outer.addWidget(pill)
        outer.addStretch(1)
        self.set_current(current or (options[0][0] if options else None))

    def set_current(self, key):
        if key in self._buttons:
            self._buttons[key].setChecked(True)

    def current(self):
        for key, button in self._buttons.items():
            if button.isChecked():
                return key
        return None

    def set_count(self, key, count):
        button = self._buttons.get(key)
        if button is not None:
            base = button.text().split("  ·")[0]
            button.setText(f"{base}  · {count}" if count else base)


# ================================================================
# STATUS
# ================================================================
_TONES = {"neutral": ("surface2", "muted"), "accent": ("accent_soft", "accent"),
          "success": ("success_soft", "success"), "warning": ("warning_soft", "warning"),
          "danger": ("danger_soft", "danger"), "info": ("info_soft", "info")}


class Badge(QLabel):
    def __init__(self, text="", tone="neutral", parent=None):
        super().__init__(text, parent)
        # A badge is as big as its text. Left to the layout it stretched to the
        # height of whatever row it sat in, and read as a button.
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_tone(tone)

    def set_tone(self, tone, text=None):
        if text is not None:
            self.setText(text)
        background, foreground = _TONES.get(tone, _TONES["neutral"])
        self.setStyleSheet(
            f"background: {theme.color(background)}; color: {theme.color(foreground)};"
            f"border-radius: 9px; padding: 2px 9px; font-size: 11px; font-weight: 600;")


class Dot(QWidget):
    def __init__(self, tone="success", size=8, parent=None):
        super().__init__(parent)
        self._tone = tone
        self.setFixedSize(size, size)

    def set_tone(self, tone):
        self._tone = tone
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.qcolor(_TONES.get(self._tone, _TONES["neutral"])[1]
                                      if self._tone in _TONES else self._tone))
        painter.drawEllipse(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


class Spinner(QWidget):
    """An indeterminate progress arc."""

    def __init__(self, size=16, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(16)

    def start(self):
        self._timer.start()
        self.show()

    def stop(self):
        self._timer.stop()
        self.hide()

    def _tick(self):
        self._angle = (self._angle + 8) % 360
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(theme.qcolor("accent"), max(2, self.width() // 8))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        margin = pen.width()
        painter.drawArc(QRectF(margin, margin, self.width() - 2 * margin,
                               self.height() - 2 * margin), -self._angle * 16, 270 * 16)
        painter.end()


class Avatar(QWidget):
    """Das's mark: a rounded tile in the accent with a four-pointed spark."""

    def __init__(self, size=28, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        icons.paint_mark(painter, self.width(), theme.qcolor("accent"),
                         theme.qcolor("accent_pressed"), theme.qcolor("accent_text"))
        painter.end()


class EmptyState(QWidget):
    def __init__(self, icon, title, text="", action=None, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 40, 24, 40)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph = icons.Icon(icon, 30, "dim")
        layout.addWidget(glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        heading = label(title, "section")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)
        if text:
            body = label(text, "subtitle", wrap=True)
            body.setAlignment(Qt.AlignmentFlag.AlignCenter)
            body.setMaximumWidth(420)
            layout.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
        if action is not None:
            layout.addSpacing(6)
            layout.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)


# ================================================================
# INPUTS
# ================================================================
class SearchBox(QLineEdit):
    def __init__(self, placeholder="Search", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.addAction(icons.qicon("search", 32, "dim"), QLineEdit.ActionPosition.LeadingPosition)
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(240)


class KeyField(QWidget):
    """A password field with a reveal button."""

    def __init__(self, placeholder="Paste your API key", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setPlaceholderText(placeholder)
        self.reveal = IconButton("view", "Show or hide", checkable=True, size=32)
        self.reveal.toggled.connect(lambda on: self.edit.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.reveal)

    def text(self):
        return self.edit.text().strip()

    def clear(self):
        self.edit.clear()


def combo(options, current=None, editable=False):
    """options: [(value, label)] or [value]."""
    box = QComboBox()
    box.setEditable(editable)
    for option in options:
        value, text = option if isinstance(option, (tuple, list)) else (option, option)
        box.addItem(str(text), value)
    if current is not None:
        index = box.findData(current)
        if index >= 0:
            box.setCurrentIndex(index)
        elif editable:
            box.setEditText(str(current))
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(14)
    return box


def combo_value(box):
    if box.isEditable():
        text = box.currentText().strip()
        index = box.findText(text)
        if index >= 0 and box.itemData(index) is not None:
            return box.itemData(index)
        return text
    return box.currentData()


def field(title, widget, help_text="", parent=None):
    """A labelled form field: small label above, widget, optional help below."""
    holder = QWidget(parent)
    layout = QVBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    layout.addWidget(label(title, "label"))
    if isinstance(widget, QWidget):
        layout.addWidget(widget)
    else:
        layout.addLayout(widget)
    if help_text:
        layout.addWidget(label(help_text, "caption", wrap=True))
    return holder


def setting_row(title, description, control):
    """A row for a setting: a bold title and a plain sentence on the left, its
    control on the right."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 14, 0, 14)
    layout.setSpacing(24)
    text = QVBoxLayout()
    text.setSpacing(3)
    text.addWidget(label(title, "rowtitle", wrap=True))
    if description:
        text.addWidget(label(description, "rowtext", wrap=True))
    layout.addLayout(text, 1)
    if control is not None:
        layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return row


# ================================================================
# CODE AND DOCUMENTS
# ================================================================
class PythonHighlighter(QSyntaxHighlighter):
    _KEYWORDS = r"\b(?:and|as|assert|break|class|continue|def|del|elif|else|except|False|" \
                r"finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|" \
                r"raise|return|True|try|while|with|yield)\b"

    def __init__(self, document):
        super().__init__(document)
        dark = theme.mode() == "dark"
        palette = {
            "keyword": "#C792EA" if dark else "#7C3AED",
            "string": "#C3E88D" if dark else "#15803D",
            "comment": "#6B7385" if dark else "#8A93A4",
            "number": "#F78C6C" if dark else "#C2410C",
            "function": "#82AAFF" if dark else "#1D4ED8",
            "decorator": "#FFCB6B" if dark else "#A16207",
        }
        self._rules = []

        def rule(pattern, name, bold=False, italic=False):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(palette[name]))
            if bold:
                fmt.setFontWeight(QFont.Weight.DemiBold)
            fmt.setFontItalic(italic)
            self._rules.append((re.compile(pattern), fmt))

        rule(self._KEYWORDS, "keyword", bold=True)
        rule(r"\bdef\s+(\w+)", "function")
        rule(r"@\w+", "decorator")
        rule(r"\b\d+(?:\.\d+)?\b", "number")
        rule(r"(?:'[^'\n]*'|\"[^\"\n]*\")", "string")
        rule(r"#[^\n]*", "comment", italic=True)

    def highlightBlock(self, text):  # noqa: N802
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                start, end = match.span(1) if match.groups() else match.span()
                self.setFormat(start, end - start, fmt)


class CodeView(QPlainTextEdit):
    def __init__(self, text="", read_only=True, language="python", parent=None):
        super().__init__(parent)
        self.setProperty("role", "code")
        self.setReadOnly(read_only)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        mono = QFont(theme.FONT_MONO)
        mono.setPixelSize(12)
        self.setFont(mono)
        self.setTabStopDistance(QFontMetrics(mono).horizontalAdvance(" ") * 4)
        self.setPlainText(text)
        if language == "python":
            self._highlighter = PythonHighlighter(self.document())


class MarkdownView(QTextBrowser):
    def __init__(self, markdown="", parent=None):
        super().__init__(parent)
        self.setOpenExternalLinks(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("background: transparent;")
        self.document().setDocumentMargin(0)
        if markdown:
            self.setMarkdown(markdown)


# ================================================================
# TOASTS
# ================================================================
class _Toast(QFrame):
    def __init__(self, text, tone, parent):
        super().__init__(parent)
        self.setProperty("card", "true")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(10)
        glyph = {"success": "done", "warning": "warning", "danger": "warning",
                 "info": "info", "accent": "idea"}.get(tone, "info")
        layout.addWidget(icons.Icon(glyph, 15, tone if tone in _TONES else "muted"))
        body = label(text, wrap=True)
        body.setMaximumWidth(360)
        layout.addWidget(body, 1)
        close = IconButton("close", "Dismiss", size=24)
        close.clicked.connect(self.dismiss)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.setStyleSheet(f"QFrame[card='true'] {{ background: {theme.color('raised')};"
                           f"border: 1px solid {theme.color('border_strong')};"
                           f"border-radius: 12px; }}")
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)

    def show_for(self, seconds):
        self._effect.setOpacity(0.0)
        self.show()
        self._fade.stop()
        self._fade.setDuration(160)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        QTimer.singleShot(int(seconds * 1000), self.dismiss)

    def dismiss(self):
        if not self.isVisible():
            return
        self._fade.stop()
        self._fade.setDuration(220)
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._remove)
        self._fade.start()

    def _remove(self):
        self.hide()
        host = getattr(self.parent(), "_toast_host", None)
        if host is not None:
            host.forget(self)
        self.deleteLater()


class ToastHost:
    """Toasts in the bottom-right corner of a window, stacked, self-dismissing."""

    def __init__(self, window):
        self.window = window
        window._toast_host = self
        self._toasts = []

    def show(self, text, tone="info", seconds=4.5):
        toast = _Toast(text, tone, self.window)
        self._toasts.append(toast)
        self._toasts = self._toasts[-4:]
        self.restack()
        toast.show_for(seconds)
        toast.raise_()

    def forget(self, toast):
        if toast in self._toasts:
            self._toasts.remove(toast)
        self.restack()

    def restack(self):
        y = self.window.height() - 20
        for toast in reversed(self._toasts):
            try:
                hint = toast.sizeHint()
                width = min(420, max(280, hint.width()))
                height = toast.heightForWidth(width) if toast.hasHeightForWidth() else hint.height()
                height = max(height, hint.height())
                y -= height
                toast.setGeometry(self.window.width() - width - 20, y, width, height)
                y -= 10
            except RuntimeError:
                continue


# ================================================================
# DIALOGS
# ================================================================
class Dialog(QDialog):
    """A themed dialog: title, optional subtitle, a body, and buttons at the bottom."""

    def __init__(self, title, subtitle="", parent=None, width=560):
        super().__init__(parent)
        self.setWindowTitle(f"{title} - Das Assistant")
        self.setMinimumWidth(width)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(14)
        outer.addWidget(label(title, "section"))
        if subtitle:
            outer.addWidget(label(subtitle, "subtitle", wrap=True))
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        outer.addLayout(self.body, 1)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.buttons.addStretch(1)
        outer.addLayout(self.buttons)

    def add_button(self, text, variant="secondary", on_click=None, accept=False, reject=False):
        button = Button(text, variant)
        if accept:
            button.clicked.connect(self.accept)
        elif reject:
            button.clicked.connect(self.reject)
        if on_click:
            button.clicked.connect(lambda _c=False: on_click())
        self.buttons.addWidget(button)
        return button

    def showEvent(self, event):  # noqa: N802
        theme.dark_title_bar(self)
        super().showEvent(event)


def confirm(parent, title, text, ok_text="Continue", danger=False) -> bool:
    dialog = Dialog(title, text, parent, width=440)
    dialog.add_button("Cancel", "ghost", reject=True)
    dialog.add_button(ok_text, "danger" if danger else "primary", accept=True)
    return dialog.exec() == QDialog.DialogCode.Accepted


def ask_text(parent, title, prompt, value="", ok_text="Save"):
    dialog = Dialog(title, prompt, parent, width=460)
    edit = QLineEdit(value)
    dialog.body.addWidget(edit)
    dialog.add_button("Cancel", "ghost", reject=True)
    dialog.add_button(ok_text, "primary", accept=True)
    edit.returnPressed.connect(dialog.accept)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return edit.text().strip()
    return None


class ArgumentForm(QWidget):
    """
    Inputs for a function's parameters, built from its signature.

    Used to try a skill by hand: what the assistant would fill in from what you
    said, you fill in yourself.
    """

    def __init__(self, func=None, slots=None, parent=None):
        super().__init__(parent)
        self._inputs = {}
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(8)
        rows = []
        if slots is not None:
            for slot in slots:
                rows.append((slot["name"], str, slot.get("default", ""),
                             slot.get("label") or slot["name"]))
        elif func is not None:
            try:
                for name, parameter in inspect.signature(func).parameters.items():
                    if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                        continue
                    annotation = parameter.annotation if parameter.annotation is not \
                        parameter.empty else str
                    default = "" if parameter.default is parameter.empty else parameter.default
                    rows.append((name, annotation, default, name.replace("_", " ")))
            except (TypeError, ValueError):
                pass
        for row, (name, kind, default, title) in enumerate(rows):
            layout.addWidget(label(title, "label"), row, 0)
            if kind is bool:
                widget = QCheckBox()
                widget.setChecked(bool(default))
            elif kind is int:
                widget = QSpinBox()
                widget.setRange(-1_000_000, 1_000_000)
                widget.setValue(int(default or 0))
            elif kind is float:
                widget = QDoubleSpinBox()
                widget.setRange(-1e9, 1e9)
                widget.setValue(float(default or 0))
            else:
                widget = QLineEdit("" if default is None else str(default))
            self._inputs[name] = widget
            layout.addWidget(widget, row, 1)
        layout.setColumnStretch(1, 1)
        self.empty = not rows

    def values(self):
        out = {}
        for name, widget in self._inputs.items():
            if isinstance(widget, QCheckBox):
                out[name] = widget.isChecked()
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                out[name] = widget.value()
            else:
                text = widget.text()
                if text != "":
                    out[name] = text
        return out
