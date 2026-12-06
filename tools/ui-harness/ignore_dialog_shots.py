"""Screenshots of the "Don't sync" confirm window (qtui/ignore_dialog.py) with FAKE data only.

Run from the repo root (any venv with PySide6):
    python tools/ui-harness/ignore_dialog_shots.py before
Writes tools/ui-harness/out/<prefix>_ignore_<case>_<theme>_<size>.png (out/ is git-ignored).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The offscreen platform finds no fonts by itself: use Windows' own (Segoe UI etc.).
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

import ignore_picker as ip  # noqa: E402
from qtui import style  # noqa: E402
from qtui.ignore_dialog import IgnoreDialog  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
RULES = Path(r"D:\Projects\Website\.driveignore")
LARGE = (900, 700)


def add(path: str, line: str) -> ip.Item:
    return ip.Item(path, RULES, line)


def mixed() -> list[ip.Item]:
    """3 addable, 2 with reasons (one long reason, one long path)."""
    return [
        add(r"D:\Projects\Website\node_modules", "/node_modules/"),
        add(r"D:\Projects\Website\build", "/build/"),
        add(r"D:\Projects\Website\Quarterly report draft (old copy) final v2.xlsx",
            "/Quarterly report draft (old copy) final v2.xlsx"),
        ip.Item(r"D:\Projects\Website", reason=ip.SYNCED_FOLDER),
        ip.Item(r"C:\Archive\Customers\2023\Invoices and receipts\Scanned paper copies from the old office"
                r"\Northwind Traders Ltd\March", reason=ip.NOT_SYNCED),
    ]


def nothing() -> list[ip.Item]:
    """Nothing addable: only reasons, so just OK."""
    return [ip.Item(r"C:\Archive\Photos", reason=ip.NOT_SYNCED),
            ip.Item(r"D:\Projects\Website\.driveignore", reason=ip.RULES_FILE)]


def many() -> list[ip.Item]:
    """40 items (scrolling), a few missing."""
    out = []
    for i in range(40):
        if i % 7 == 3:
            out.append(ip.Item(rf"D:\Projects\Website\gone-{i}.tmp", reason=ip.MISSING))
        else:
            out.append(add(rf"D:\Projects\Website\assets\image-{i:02d}.png", f"/image-{i:02d}.png"))
    return out


CASES = {"mixed": mixed, "nothing": nothing, "many": many}


def main(prefix: str) -> None:
    qapp = QApplication.instance() or QApplication([])
    OUT.mkdir(parents=True, exist_ok=True)
    for theme in ("Light", "Dark"):
        style.apply(qapp, theme)
        for case, make in CASES.items():
            for size in ("default", "min", "large"):
                d = IgnoreDialog(make())
                d.show()                                # "default": the size it opens at
                qapp.processEvents()
                if size == "min":
                    d.resize(d.minimumSizeHint().expandedTo(d.minimumSize()))
                elif size == "large":
                    d.resize(*LARGE)
                for _ in range(5):
                    qapp.processEvents()
                name = OUT / f"{prefix}_ignore_{case}_{theme.lower()}_{size}.png"
                d.grab().save(str(name))
                print(name.name, d.width(), "x", d.height())
                d.close()
                d.deleteLater()
                qapp.processEvents()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "shot")
