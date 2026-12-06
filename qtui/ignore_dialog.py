"""The confirm window for "Don't sync" from File Explorer's right-click menu: what was picked, the
.driveignore line each one gets (or why it gets none), and Add / Cancel. See ignore_picker.py.

Names are shown as plain text only (labels from qtui.widgets): file names can come from Google Drive.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ignore_picker import DRIVE_NOTE, Item, summary
from qtui.widgets import button, frame, label, safe, scroll

TITLE = "Don't sync"
MIN_WIDTH = 560
ITEM_GAP = 12        # between two picked items
LINE_GAP = 2         # between an item's name and its folder
COLUMN_GAP = 16      # between the name and what happens to it
NAME_STRETCH, RESULT_STRETCH = 3, 2
LIST_MIN_HEIGHT = 200   # a long list scrolls inside at least this much
LIST_OPEN_HEIGHT = 360  # ... and opens this tall
SCROLLBAR = 10          # the list's scroll bar (qtui/style.py)


class _Shortened(QLabel):
    """A one-line plain-text label that shortens itself in the middle ("D:\\Pro…\\assets") when it
    doesn't fit, instead of pushing the window wider. text() stays the whole text."""

    def __init__(self, text: str, role: str | None = None):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)   # never HTML (see qtui/widgets.py)
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt's name
        return QSize(40, super().minimumSizeHint().height())

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        r = self.contentsRect()
        shown = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, r.width())
        p.drawText(r, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), shown)


class IgnoreDialog(QDialog):
    def __init__(self, items: list[Item], parent: QWidget | None = None):
        super().__init__(parent)
        self.items = items
        self.setWindowTitle(f"{TITLE} - Drive Sync")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)   # opened from Explorer: show in front
        self.setMinimumWidth(MIN_WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(0)
        lay.addWidget(label(TITLE, "heading"))
        lay.addSpacing(4)
        lay.addWidget(label(summary(items), wrap=True))
        lay.addSpacing(16)

        self.box = frame("panel")
        rows = QVBoxLayout(self.box)
        rows.setContentsMargins(16, 12, 16, 12)
        rows.setSpacing(ITEM_GAP)
        for item in items:
            rows.addLayout(self._row(item))
        rows.addStretch(1)                              # rows stay at the top
        self.area = scroll(self.box)
        lay.addWidget(self.area, 1)

        addable = any(i.line for i in items)
        if addable:
            lay.addSpacing(12)
            lay.addWidget(label(DRIVE_NOTE, "muted", wrap=True))
        lay.addSpacing(16)
        lay.addStretch(0)
        btns = QHBoxLayout()
        btns.setSpacing(8)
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
        self._opened = False
        self.resize(MIN_WIDTH, self.height())
        self._open_size()

    def _open_size(self) -> None:
        """Open showing the whole list, or a long list's first part."""
        self.ensurePolished()       # the stylesheet's fonts first: they decide how tall the texts are
        need = self._fit()
        self.resize(self.width(), self.minimumHeight() - self.area.minimumHeight() + min(need, LIST_OPEN_HEIGHT))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        if not self._opened:        # wrapped texts' heights are only exact once laid out
            self._opened = True
            self._open_size()

    @staticmethod
    def _row(item: Item) -> QHBoxLayout:
        """One picked item: its name with its folder below on the left, what happens to it on the right."""
        row = QHBoxLayout()
        row.setSpacing(COLUMN_GAP)
        left = QVBoxLayout()
        left.setSpacing(LINE_GAP)
        name = _Shortened(os.path.basename(item.path) or item.path, "name" if item.line else "muted")
        folder = _Shortened(os.path.dirname(item.path), "muted")
        for w in (name, folder):
            w.setToolTip(safe(item.path))
            left.addWidget(w)
        left.addStretch(1)        # name and folder stay together when the right side wraps
        if item.line:
            right = label(f"adds  {item.line}", "muted", wrap=True, selectable=True)
        else:
            right = label(item.reason or "", "error" if item.reason else "muted", wrap=True)
        right.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        right.setMinimumWidth(40)
        right.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        name.ensurePolished()     # the stylesheet's fonts, so both first lines share a baseline
        right.ensurePolished()
        right.setContentsMargins(0, max(0, name.fontMetrics().ascent() - right.fontMetrics().ascent()), 0, 0)
        row.addLayout(left, NAME_STRETCH)
        row.addWidget(right, RESULT_STRETCH)
        return row

    def _fit(self) -> int:
        """The list is only as tall as what's in it (spare room goes above the buttons), and the
        window can't get so short that wrapped texts overlap. Returns how tall the list wants to be."""
        lay = self.layout()
        m = lay.contentsMargins()
        inner = max(self.width(), MIN_WIDTH) - m.left() - m.right()
        need = self.box.heightForWidth(inner - SCROLLBAR) if self.box.hasHeightForWidth() else -1
        need = need if need > 0 else self.box.sizeHint().height()
        self.area.setMinimumHeight(min(need, LIST_MIN_HEIGHT))
        self.area.setMaximumHeight(need)
        least = m.top() + m.bottom()
        for i in range(lay.count()):
            it = lay.itemAt(i)
            w = it.widget()
            if w is self.area:
                least += self.area.minimumHeight()
            elif w is not None and w.hasHeightForWidth():
                least += w.heightForWidth(inner)
            else:
                least += it.sizeHint().height()       # spacings, the buttons (a stretch's hint is 0)
        self.setMinimumHeight(least)
        return need

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().resizeEvent(event)
        self._fit()

    @classmethod
    def ask(cls, items: list[Item], parent: QWidget | None = None) -> bool:
        d = cls(items, parent)
        d.show()
        d.raise_()
        d.activateWindow()
        return d.exec() == QDialog.DialogCode.Accepted and d.add_btn is not None
