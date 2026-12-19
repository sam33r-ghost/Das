"""
================================================================
UI / THEME - one set of design tokens, every screen built from it
================================================================
Colours, type, spacing and radii are decided here and nowhere else. Every page
asks for roles -- "surface", "muted", "accent" -- never for hex values, so the
light and dark themes are the same layout with different tokens, and a change
to the accent is one line.

Four themes -- Black, Graphite, Glass and Light -- share one layout. The look:
near-black surfaces, big bold page titles over a small monospace eyebrow,
settings as rows (a bold title, a plain sentence about it, the control on the
right) between thin dividers, pill-shaped buttons and switches, and one accent
used sparingly -- for the thing you are most likely to want to press, and for
what is active. Glass paints a gradient behind translucent panels. Status
colours mean status and nothing else: green worked, amber needs you, red failed.
"""
import os
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QPalette, QPixmap, QPainter, QPen, QPainterPath
from PyQt6.QtWidgets import QApplication

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSET_DIR = os.path.join(PROJECT_DIR, "cache", "ui")

# Every theme names the same roles. Two of them matter only to Glass, where the
# window is a painted backdrop and the panels are translucent over it:
#   page      what a page paints behind its content ("transparent" over a backdrop)
#   backdrop  the gradient stops the window paints, or None for a flat window
# "bg" stays opaque in every theme: dialogs, popups and the title bar use it.
BLACK = {
    "bg": "#050506", "page": "#050506", "backdrop": None,
    "sidebar": "#0B0B0D", "surface": "#111114", "surface2": "#18181C",
    "raised": "#1E1E23", "border": "#202026", "border_strong": "#32323A",
    "text": "#F5F5F7", "muted": "#A1A1AA", "dim": "#6B6B75",
    "accent": "#5CC8FF", "accent_hover": "#7AD3FF", "accent_pressed": "#3BB8F5",
    "accent_soft": "rgba(92, 200, 255, 0.14)", "accent_text": "#00131F",
    "success": "#34D399", "warning": "#FBBF24", "danger": "#F87171", "info": "#A78BFA",
    "success_soft": "rgba(52, 211, 153, 0.13)", "warning_soft": "rgba(251, 191, 36, 0.13)",
    "danger_soft": "rgba(248, 113, 113, 0.13)", "info_soft": "rgba(167, 139, 250, 0.14)",
    "toggle_off": "#2E2E35", "knob_off": "#8A8A94",
    "user_bubble": "#1C1C21", "code_bg": "#0A0A0C", "scroll": "#2A2A31",
    "scroll_hover": "#3A3A43", "selection": "#1D4F69",
}

GRAPHITE = {
    "bg": "#1B1C20", "page": "#1B1C20", "backdrop": None,
    "sidebar": "#16171A", "surface": "#222328", "surface2": "#2A2B31",
    "raised": "#313239", "border": "#2E2F36", "border_strong": "#42434C",
    "text": "#EDEDF0", "muted": "#A7A8B1", "dim": "#75767F",
    "accent": "#8FB0FF", "accent_hover": "#A6C0FF", "accent_pressed": "#7699F2",
    "accent_soft": "rgba(143, 176, 255, 0.15)", "accent_text": "#0B1430",
    "success": "#4ADE80", "warning": "#FACC15", "danger": "#F87171", "info": "#C4B5FD",
    "success_soft": "rgba(74, 222, 128, 0.13)", "warning_soft": "rgba(250, 204, 21, 0.13)",
    "danger_soft": "rgba(248, 113, 113, 0.13)", "info_soft": "rgba(196, 181, 253, 0.14)",
    "toggle_off": "#3A3B43", "knob_off": "#9A9BA4",
    "user_bubble": "#2C2D34", "code_bg": "#17181B", "scroll": "#3A3B43",
    "scroll_hover": "#4A4B55", "selection": "#3A4C80",
}

GLASS = {
    "bg": "#0C1824", "page": "transparent",
    "backdrop": ("#071521", "#0B2A35", "#123349", "#1B2557"),
    "sidebar": "rgba(255, 255, 255, 0.035)", "surface": "rgba(255, 255, 255, 0.06)",
    "surface2": "rgba(255, 255, 255, 0.085)", "raised": "#18283A",
    "border": "rgba(255, 255, 255, 0.09)", "border_strong": "rgba(255, 255, 255, 0.17)",
    "text": "#F2F6FA", "muted": "#B3C1CE", "dim": "#7E8E9D",
    "accent": "#6FE3D0", "accent_hover": "#8BEBDC", "accent_pressed": "#55D3BF",
    "accent_soft": "rgba(111, 227, 208, 0.15)", "accent_text": "#03241F",
    "success": "#5EEAA0", "warning": "#FCD34D", "danger": "#FB8A8A", "info": "#B9A6FF",
    "success_soft": "rgba(94, 234, 160, 0.14)", "warning_soft": "rgba(252, 211, 77, 0.14)",
    "danger_soft": "rgba(251, 138, 138, 0.14)", "info_soft": "rgba(185, 166, 255, 0.15)",
    "toggle_off": "#2A3B4C", "knob_off": "#93A3B2",
    "user_bubble": "rgba(255, 255, 255, 0.10)", "code_bg": "rgba(0, 0, 0, 0.28)",
    "scroll": "rgba(255, 255, 255, 0.14)", "scroll_hover": "rgba(255, 255, 255, 0.24)",
    "selection": "#1F5E62",
}

LIGHT = {
    "bg": "#F6F6F7", "page": "#F6F6F7", "backdrop": None,
    "sidebar": "#EEEEF0", "surface": "#FFFFFF", "surface2": "#F1F1F3",
    "raised": "#FFFFFF", "border": "#E3E3E7", "border_strong": "#D1D1D7",
    "text": "#0B0B0D", "muted": "#52525B", "dim": "#8C8C95",
    "accent": "#0A84D6", "accent_hover": "#1C93E2", "accent_pressed": "#0874BE",
    "accent_soft": "rgba(10, 132, 214, 0.10)", "accent_text": "#FFFFFF",
    "success": "#15935B", "warning": "#B7741A", "danger": "#D33F3F", "info": "#6D4FD8",
    "success_soft": "rgba(21, 147, 91, 0.10)", "warning_soft": "rgba(183, 116, 26, 0.12)",
    "danger_soft": "rgba(211, 63, 63, 0.10)", "info_soft": "rgba(109, 79, 216, 0.10)",
    "toggle_off": "#D9D9DE", "knob_off": "#FFFFFF",
    "user_bubble": "#EAEAEE", "code_bg": "#F2F2F4", "scroll": "#CFCFD6",
    "scroll_hover": "#B5B5BE", "selection": "#BFE0F7",
}

# name -> (label, tokens, is it dark). The order is the order Settings shows.
THEMES = {
    "black": ("Black", BLACK, True),
    "graphite": ("Graphite", GRAPHITE, True),
    "glass": ("Glass", GLASS, True),
    "light": ("Light", LIGHT, False),
}
DARK = BLACK                       # older code and plugins asked for these two by name

FONT_TEXT = "Segoe UI Variable Text"
FONT_DISPLAY = "Segoe UI Variable Display"
FONT_MONO = "Cascadia Mono"
FONT_ICONS = "Segoe Fluent Icons"

SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32}
RADIUS = {"sm": 6, "md": 10, "lg": 14, "xl": 18, "pill": 15}

_tokens = dict(BLACK)
_mode = "dark"
_name = "black"
_listeners = []


def tokens() -> dict:
    return _tokens


def color(name) -> str:
    return _tokens.get(name, name)


def qcolor(name) -> QColor:
    value = color(name)
    if value.startswith("rgba"):
        parts = [float(p) for p in value[value.index("(") + 1:value.index(")")].split(",")]
        c = QColor(int(parts[0]), int(parts[1]), int(parts[2]))
        c.setAlphaF(parts[3])
        return c
    return QColor(value)


def mode() -> str:
    """'dark' or 'light': what code that only cares about contrast asks."""
    return _mode


def name() -> str:
    """The theme in use: black, graphite, glass or light."""
    return _name


def resolve(preference) -> str:
    """A saved preference -> a theme name. 'system' follows Windows; 'dark' is
    what the app saved before there were four themes."""
    preference = (preference or "system").lower()
    if preference == "dark":
        return "black"
    if preference in THEMES:
        return preference
    return "light" if system_prefers_light() else "black"


def tokens_for(theme_name) -> dict:
    return dict(THEMES.get(theme_name, THEMES["black"])[1])


def paint_backdrop(painter, rect, theme_name=None):
    """Paints a theme's window backdrop into rect. Nothing for a flat theme."""
    from PyQt6.QtGui import QLinearGradient, QRadialGradient
    stops = (tokens_for(theme_name) if theme_name else _tokens).get("backdrop")
    if not stops:
        return False
    gradient = QLinearGradient(rect.topLeft().toPointF(), rect.bottomRight().toPointF())
    for index, stop in enumerate(stops):
        gradient.setColorAt(index / max(1, len(stops) - 1), QColor(stop))
    painter.fillRect(rect, gradient)
    # Two soft glows, so the glass has something to be glass over.
    for cx, cy, radius, colour in ((0.78, 0.18, 0.55, QColor(80, 210, 200, 46)),
                                   (0.12, 0.92, 0.60, QColor(120, 110, 255, 40))):
        glow = QRadialGradient(rect.left() + rect.width() * cx, rect.top() + rect.height() * cy,
                               max(rect.width(), rect.height()) * radius)
        glow.setColorAt(0.0, colour)
        clear = QColor(colour)
        clear.setAlpha(0)
        glow.setColorAt(1.0, clear)
        painter.fillRect(rect, glow)
    return True


def on_change(callback):
    _listeners.append(callback)


def system_prefers_light() -> bool:
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return bool(value)
    except Exception:
        return False


def _font_available(family) -> bool:
    from PyQt6.QtGui import QFontDatabase
    return family in QFontDatabase.families()


def _resolve_fonts():
    global FONT_TEXT, FONT_DISPLAY, FONT_MONO, FONT_ICONS
    if not _font_available(FONT_TEXT):
        FONT_TEXT = "Segoe UI"
    if not _font_available(FONT_DISPLAY):
        FONT_DISPLAY = FONT_TEXT
    if not _font_available(FONT_MONO):
        FONT_MONO = "Cascadia Code" if _font_available("Cascadia Code") else "Consolas"
    if not _font_available(FONT_ICONS):
        FONT_ICONS = "Segoe MDL2 Assets"


# ================================================================
# SMALL GENERATED ASSETS
# ================================================================
# Stylesheets can only draw a combo box arrow or a check mark from an image.
# They are drawn here, in the current theme's colours, rather than shipped.
def _asset(name):
    os.makedirs(ASSET_DIR, exist_ok=True)
    return os.path.join(ASSET_DIR, f"{_name}-{name}.png").replace("\\", "/")


def _draw_assets():
    size = 32
    for name, draw in (("chevron", _draw_chevron), ("check", _draw_check)):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw(painter, size)
        painter.end()
        pixmap.save(_asset(name))


def _draw_chevron(painter, size):
    pen = QPen(qcolor("muted"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    path = QPainterPath()
    path.moveTo(size * 0.28, size * 0.40)
    path.lineTo(size * 0.50, size * 0.62)
    path.lineTo(size * 0.72, size * 0.40)
    painter.drawPath(path)


def _draw_check(painter, size):
    pen = QPen(qcolor("accent_text"), 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    path = QPainterPath()
    path.moveTo(size * 0.25, size * 0.52)
    path.lineTo(size * 0.43, size * 0.70)
    path.lineTo(size * 0.76, size * 0.32)
    painter.drawPath(path)


# ================================================================
# THE STYLESHEET
# ================================================================
def stylesheet() -> str:
    t = _tokens
    chevron, check = _asset("chevron"), _asset("check")
    mono = FONT_MONO
    return f"""
* {{ outline: none; }}
QWidget {{ color: {t['text']}; font-family: "{FONT_TEXT}"; font-size: 13px; }}
QMainWindow, QDialog {{ background: {t['bg']}; }}
#Root {{ background: {t['page']}; }}
#Page {{ background: {t['page']}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
#Sidebar {{ background: {t['sidebar']}; border-right: 1px solid {t['border']}; }}
#TopBar {{ background: {t['page']}; border-bottom: 1px solid {t['border']}; }}

QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-family: "{FONT_DISPLAY}"; font-size: 30px; font-weight: 700; }}
QLabel[role="hero"] {{ font-family: "{FONT_DISPLAY}"; font-size: 34px; font-weight: 700; }}
QLabel[role="subtitle"] {{ color: {t['muted']}; font-size: 13px; }}
QLabel[role="section"] {{ font-family: "{FONT_DISPLAY}"; font-size: 15px; font-weight: 600; }}
QLabel[role="eyebrow"] {{ font-family: "{mono}"; font-size: 11px; color: {t['dim']}; }}
QLabel[role="label"] {{ color: {t['muted']}; font-size: 12px; font-weight: 600; }}
QLabel[role="rowtitle"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="rowtext"] {{ color: {t['muted']}; font-size: 12px; }}
QLabel[role="caption"] {{ color: {t['dim']}; font-size: 12px; }}
QLabel[role="muted"] {{ color: {t['muted']}; }}
QLabel[role="mono"] {{ font-family: "{mono}"; font-size: 12px; color: {t['muted']}; }}
QLabel[role="value"] {{ font-family: "{mono}"; font-size: 12px; color: {t['text']}; }}
QLabel[role="link"] {{ color: {t['accent']}; }}

QFrame[card="true"] {{ background: {t['surface']}; border: 1px solid {t['border']};
    border-radius: {RADIUS['lg']}px; }}
QFrame[card="flat"] {{ background: {t['surface2']}; border: 1px solid transparent;
    border-radius: {RADIUS['md']}px; }}
QFrame[card="accent"] {{ background: {t['accent_soft']}; border: 1px solid {t['accent']};
    border-radius: {RADIUS['lg']}px; }}
QFrame[card="warning"] {{ background: {t['warning_soft']}; border: 1px solid {t['warning']};
    border-radius: {RADIUS['lg']}px; }}
QFrame[card="danger"] {{ background: {t['danger_soft']}; border: 1px solid {t['danger']};
    border-radius: {RADIUS['lg']}px; }}
QFrame[card="hover"]:hover {{ border-color: {t['border_strong']}; }}
QFrame[divider="true"] {{ background: {t['border']}; max-height: 1px; min-height: 1px; border: none; }}
QFrame#Segmented {{ background: {t['surface2']}; border: 1px solid {t['border']};
    border-radius: {RADIUS['pill']}px; }}
QFrame#ThemeTile {{ background: transparent; border: 1px solid {t['border']};
    border-radius: {RADIUS['lg']}px; }}
QFrame#ThemeTile:hover {{ border-color: {t['border_strong']}; }}
QFrame#ThemeTile[selected="true"] {{ border: 2px solid {t['accent']}; }}

QPushButton {{ background: transparent; border: 1px solid {t['border_strong']};
    border-radius: {RADIUS['pill']}px; padding: 6px 16px; color: {t['text']}; font-weight: 600; }}
QPushButton:hover {{ background: {t['surface2']}; }}
QPushButton:pressed {{ background: {t['surface']}; }}
QPushButton:disabled {{ color: {t['dim']}; border-color: {t['border']}; }}
QPushButton[variant="primary"] {{ background: {t['accent']}; border: 1px solid {t['accent']};
    color: {t['accent_text']}; }}
QPushButton[variant="primary"]:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton[variant="primary"]:pressed {{ background: {t['accent_pressed']}; }}
QPushButton[variant="primary"]:disabled {{ background: {t['surface2']}; color: {t['dim']};
    border-color: {t['border']}; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[variant="ghost"]:hover {{ background: {t['surface2']}; }}
QPushButton[variant="danger"] {{ color: {t['danger']}; border-color: {t['danger_soft']}; }}
QPushButton[variant="danger"]:hover {{ background: {t['danger_soft']}; border-color: {t['danger']}; }}
QPushButton[variant="icon"] {{ background: transparent; border: 1px solid transparent;
    border-radius: {RADIUS['md']}px; padding: 4px; font-family: "{FONT_ICONS}"; font-size: 15px;
    color: {t['muted']}; font-weight: 400; }}
QPushButton[variant="icon"]:hover {{ background: {t['surface2']}; color: {t['text']}; }}
QPushButton[variant="icon"]:checked {{ background: {t['accent_soft']}; color: {t['accent']}; }}
QPushButton[variant="nav"] {{ background: transparent; border: none; border-radius: {RADIUS['md']}px;
    padding: 8px 10px; text-align: left; color: {t['muted']}; font-size: 13px; font-weight: 500; }}
QPushButton[variant="nav"]:hover {{ background: {t['surface2']}; color: {t['text']}; }}
QPushButton[variant="nav"]:checked {{ background: {t['surface2']}; color: {t['text']};
    font-weight: 600; }}
QPushButton[variant="chip"] {{ background: {t['surface2']}; border: 1px solid {t['border']};
    border-radius: 14px; padding: 4px 12px; font-size: 12px; color: {t['muted']}; font-weight: 500; }}
QPushButton[variant="chip"]:hover {{ color: {t['text']}; border-color: {t['border_strong']}; }}
QPushButton[variant="chip"]:checked {{ background: {t['accent_soft']}; color: {t['text']};
    border-color: {t['accent']}; }}
QPushButton[variant="segment"] {{ background: transparent; border: none; border-radius: 12px;
    padding: 4px 14px; font-size: 12px; color: {t['muted']}; font-weight: 600; }}
QPushButton[variant="segment"]:hover {{ color: {t['text']}; }}
QPushButton[variant="segment"]:checked {{ background: {t['text']}; color: {t['bg']}; }}
QPushButton[variant="link"] {{ background: transparent; border: none; padding: 0; color: {t['accent']}; }}
QPushButton[variant="link"]:hover {{ text-decoration: underline; }}

QToolButton {{ background: {t['surface2']}; border: 1px solid {t['border']};
    border-radius: {RADIUS['pill']}px; padding: 5px 12px; color: {t['text']}; }}
QToolButton:hover {{ border-color: {t['border_strong']}; }}
QToolButton::menu-indicator {{ image: url({chevron}); width: 12px; height: 12px;
    subcontrol-position: right center; right: 8px; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background: {t['surface2']}; border: 1px solid {t['border']};
    border-radius: {RADIUS['md']}px; padding: 6px 10px;
    selection-background-color: {t['selection']}; }}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t['border_strong']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus {{ border: 1px solid {t['accent']}; }}
QLineEdit:disabled, QPlainTextEdit:disabled {{ color: {t['dim']}; }}
QLineEdit#SidebarSearch {{ border-radius: 17px; padding: 7px 12px; background: {t['surface']}; }}
QSpinBox, QDoubleSpinBox {{ font-family: "{mono}"; min-width: 64px; }}
QPlainTextEdit[role="code"], QTextEdit[role="code"] {{ background: {t['code_bg']};
    font-family: "{mono}"; font-size: 12px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button,
QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QComboBox {{ background: {t['surface2']}; border: 1px solid {t['border']};
    border-radius: {RADIUS['pill']}px; padding: 6px 30px 6px 14px; min-height: 18px; }}
QComboBox:hover {{ border-color: {t['border_strong']}; }}
QComboBox:focus {{ border-color: {t['accent']}; }}
QComboBox::drop-down {{ border: none; width: 28px; subcontrol-position: right center; }}
QComboBox::down-arrow {{ image: url({chevron}); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {t['raised']}; border: 1px solid {t['border_strong']};
    border-radius: {RADIUS['md']}px; padding: 4px; selection-background-color: {t['accent_soft']};
    selection-color: {t['text']}; outline: none; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 2px 10px; border-radius: 8px; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid {t['border_strong']}; background: {t['surface2']}; }}
QCheckBox::indicator:hover {{ border-color: {t['accent']}; }}
QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']};
    image: url({check}); }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px;
    border: 1px solid {t['border_strong']}; background: {t['surface2']}; }}
QRadioButton::indicator:checked {{ border: 4px solid {t['accent']}; background: {t['accent_text']}; }}

QListWidget, QTreeWidget, QTableWidget {{ background: transparent; border: none; }}
QListWidget::item {{ padding: 8px 10px; border-radius: {RADIUS['md']}px; margin: 1px 0; }}
QListWidget[rows="widgets"]::item {{ padding: 0px; }}
QListWidget::item:hover {{ background: {t['surface2']}; }}
QListWidget::item:selected {{ background: {t['accent_soft']}; color: {t['text']}; }}
QTreeWidget::item {{ padding: 4px; border-radius: 6px; }}
QTreeWidget::item:selected {{ background: {t['accent_soft']}; color: {t['text']}; }}
QHeaderView::section {{ background: transparent; color: {t['dim']}; border: none;
    padding: 6px; font-family: "{mono}"; font-size: 11px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 3px; min-height: 36px;
    margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {t['scroll_hover']}; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 3px; min-width: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QToolTip {{ background: {t['raised']}; color: {t['text']}; border: 1px solid {t['border_strong']};
    padding: 6px 8px; border-radius: 8px; }}
QMenu {{ background: {t['raised']}; border: 1px solid {t['border_strong']};
    border-radius: {RADIUS['lg']}px; padding: 6px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 8px; }}
QMenu::item:selected {{ background: {t['accent_soft']}; }}
QMenu::item:disabled {{ color: {t['dim']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 5px 8px; }}

QSlider::groove:horizontal {{ height: 4px; background: {t['toggle_off']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {t['text']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {t['text']}; border: none;
    width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QProgressBar {{ background: {t['toggle_off']}; border: none; border-radius: 2px; max-height: 4px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 2px; }}
QSplitter::handle {{ background: {t['border']}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 8px 14px;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {t['text']}; border-bottom: 2px solid {t['accent']}; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
"""


def apply(app: QApplication, preference: str = "system"):
    """Sets the theme for the whole app: 'system', 'black', 'graphite', 'glass' or
    'light' ('dark' still works, as black)."""
    global _tokens, _mode, _name
    _resolve_fonts()
    _name = resolve(preference)
    _tokens = tokens_for(_name)
    _mode = "dark" if THEMES[_name][2] else "light"
    _draw_assets()

    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: "bg", QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "raised", QPalette.ColorRole.AlternateBase: "surface",
        QPalette.ColorRole.Text: "text", QPalette.ColorRole.Button: "raised",
        QPalette.ColorRole.ButtonText: "text", QPalette.ColorRole.Highlight: "accent",
        QPalette.ColorRole.HighlightedText: "accent_text", QPalette.ColorRole.ToolTipBase: "raised",
        QPalette.ColorRole.ToolTipText: "text", QPalette.ColorRole.PlaceholderText: "dim",
        QPalette.ColorRole.Link: "accent",
    }
    for role, token in roles.items():
        palette.setColor(role, qcolor(token))
    app.setPalette(palette)
    font = QFont(FONT_TEXT)
    font.setPixelSize(13)
    app.setFont(font)
    app.setStyleSheet(stylesheet())
    for callback in list(_listeners):
        try:
            callback()
        except Exception:
            pass


def dark_title_bar(widget, dark=None):
    """Makes the Windows title bar match the theme (Windows 10 2004+ / 11)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        dark = (_mode == "dark") if dark is None else dark
        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
        # Windows 11: a caption colour that matches the window background.
        caption = qcolor("bg")
        colorref = ctypes.c_int(caption.red() | (caption.green() << 8) | (caption.blue() << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref),
                                                   ctypes.sizeof(colorref))
    except Exception:
        pass
