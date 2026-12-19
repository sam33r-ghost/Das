"""
A small window for the recorder suite: a few ordinary controls, in a process of
its own (the recorder ignores clicks on its own process), always on top so a
point on it is really on it.

    python testbench/apps/pad.py STATE.json CONTROLS.json X Y

It writes where each control is (CONTROLS.json, in physical screen pixels, the
recorder's units) and, on every change, what has been done (STATE.json). "Save"
records the form as it stands -- that is what a replay is judged by.
"""
import json
import sys

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QLineEdit, QPushButton,
                             QToolButton, QVBoxLayout, QWidget, QHBoxLayout, QStyle)


def main():
    state_path, controls_path, x, y = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    app = QApplication(sys.argv)
    window = QWidget()
    window.setWindowTitle("Das Test Pad")
    window.setWindowFlags(window.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
    window.setFixedSize(420, 300)
    window.move(x, y)
    state = {"new": False, "name": "", "often": "Daily", "shared": False, "saved": None,
             "starred": False}

    def write():
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(state, f)

    layout = QVBoxLayout(window)
    new = QPushButton("New list")
    name = QLineEdit()
    name.setAccessibleName("List name")
    name.setPlaceholderText("List name")
    often = QComboBox()
    often.setAccessibleName("How often")
    often.addItems(["Daily", "Weekly", "Monthly"])
    shared = QCheckBox("Shared")
    row = QHBoxLayout()
    save = QPushButton("Save")
    star = QToolButton()                       # an icon and nothing else: no name at all
    star.setIcon(window.style().standardIcon(QStyle.StandardPixmap.SP_DialogYesButton))
    row.addWidget(save)
    row.addWidget(star)
    for widget in (new, name, often, shared):
        layout.addWidget(widget)
    layout.addLayout(row)

    def on_new():
        state.update(new=True)
        write()

    def on_save():
        state["saved"] = {"name": name.text(), "often": often.currentText(),
                          "shared": shared.isChecked()}
        write()

    new.clicked.connect(on_new)
    save.clicked.connect(on_save)
    name.returnPressed.connect(on_save)            # Enter in the name saves, as forms do
    name.textChanged.connect(lambda text: (state.update(name=text), write()))
    often.currentTextChanged.connect(lambda text: (state.update(often=text), write()))
    shared.toggled.connect(lambda on: (state.update(shared=on), write()))
    star.clicked.connect(lambda: (state.update(starred=True), write()))
    write()
    window.show()

    def report_controls():
        ratio = window.screen().devicePixelRatio()
        where = {}
        for key, widget in (("New list", new), ("List name", name), ("How often", often),
                            ("Shared", shared), ("Save", save), ("star", star)):
            centre = widget.mapToGlobal(widget.rect().center())
            where[key] = [int(centre.x() * ratio), int(centre.y() * ratio)]
        with open(controls_path, "w", encoding="utf-8") as f:
            json.dump(where, f)

    window.raise_()
    window.activateWindow()
    QTimer.singleShot(400, report_controls)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
