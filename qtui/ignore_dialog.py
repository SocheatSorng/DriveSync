"""The confirm window for "Don't sync" from File Explorer's right-click menu: what was picked, the
.driveignore line each one gets (or why it gets none), and Add / Cancel. See ignore_picker.py.

Names are shown as plain text only (labels from qtui.widgets): file names can come from Google Drive.
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from ignore_picker import DRIVE_NOTE, Item, summary
from qtui.widgets import button, frame, label, scroll

TITLE = "Don't sync"


class IgnoreDialog(QDialog):
    def __init__(self, items: list[Item], parent: QWidget | None = None):
        super().__init__(parent)
        self.items = items
        self.setWindowTitle(f"{TITLE} - Drive Sync")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)   # opened from Explorer: show in front
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(10)
        lay.addWidget(label(TITLE, "name"))
        lay.addWidget(label(summary(items), "muted", wrap=True))

        box = frame("panel")
        grid = QGridLayout(box)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        for row, item in enumerate(items):
            name = os.path.basename(item.path) or item.path
            where = os.path.dirname(item.path)
            left = label(name, "name" if item.line else "muted")
            left.setToolTip(item.path)
            grid.addWidget(left, row * 2, 0)
            if item.line:
                right = label(f"adds  {item.line}", "muted", selectable=True)
            else:
                right = label(item.reason or "", "error" if item.reason else "muted", wrap=True)
            grid.addWidget(right, row * 2, 1)
            grid.addWidget(label(where, "muted", selectable=True), row * 2 + 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        area = scroll(box)
        area.setMinimumHeight(min(360, 60 + 46 * len(items)))
        lay.addWidget(area, 1)

        addable = any(i.line for i in items)
        if addable:
            lay.addWidget(label(DRIVE_NOTE, "muted", wrap=True))
        btns = QHBoxLayout()
        btns.addStretch(1)
        if addable:
            self.add_btn = button("Add", self.accept, "primary")
            self.add_btn.setDefault(True)
            btns.addWidget(self.add_btn)
            btns.addWidget(button("Cancel", self.reject))
        else:
            self.add_btn = None
            ok = button("OK", self.reject, "primary")
            ok.setDefault(True)
            btns.addWidget(ok)
        lay.addLayout(btns)

    @classmethod
    def ask(cls, items: list[Item], parent: QWidget | None = None) -> bool:
        d = cls(items, parent)
        d.show()
        d.raise_()
        d.activateWindow()
        return d.exec() == QDialog.DialogCode.Accepted and d.add_btn is not None
