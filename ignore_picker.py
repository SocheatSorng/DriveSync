""""Don't sync" from File Explorer's right-click menu: turn picked files and folders into
.driveignore lines.

Windows starts `DriveSync.exe --ignore <path>` once per picked item. Each start drops its path in a
request file (add_request) and exits; the running app gathers them (take_requests) until none has
arrived for QUIET_SECONDS, checks them (plan), asks once, then writes the lines (apply).

A line goes in the .driveignore of the item's own folder: `/name` for a file, `/name/` for a folder,
with wildcards escaped so it matches exactly that item. Nothing is ever deleted: what's already on
Drive stays there (as with any .driveignore rule).
"""
from __future__ import annotations

import fnmatch
import math
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from ignore_rules import IGNORE_FILE, IgnoreRules

MENU_TEXT = "Don't sync (Drive Sync)"   # the menu entry (installer.iss writes it to the registry)
QUIET_SECONDS = 2.0      # a multi-select's starts (one app start each, ~1 s apart at worst) arrive within this
MAX_ITEMS = 500          # per window (a bigger selection: the rest are left out)
MAX_PATH_CHARS = 32767   # Windows' longest path

# Why an item gets no line (shown in the confirm window).
NOT_SYNCED = "Not in a synced folder"
SYNCED_FOLDER = "This is a synced folder itself - remove it on the Folders tab instead"
RULES_FILE = "This is a rules file (.driveignore)"
ALREADY = "Already not synced"
INSIDE_PICKED = "Inside a folder you picked"
MISSING = "Not found - it may have been moved or deleted"


MAX_REQUEST_AGE = 3600   # an unanswered request older than this (or dated in the future) is dropped
ODD_NAME = "Its name has a line break in it - add it to .driveignore by hand"
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


@dataclass
class Item:
    path: str                       # as picked
    rule_file: Path | None = None   # the .driveignore that gets the line
    line: str | None = None         # None: nothing is added (see reason)
    reason: str | None = None
    root: str | None = None         # the synced folder it's in
    is_dir: bool = False


def rule_line(name: str, is_dir: bool) -> str:
    """The .driveignore line that skips exactly this name, next to that .driveignore."""
    out = "".join("\\" + c if c in "*?[\\" else c for c in name)
    stripped = out.rstrip(" ")
    out = stripped + "\\ " * (len(out) - len(stripped))      # trailing spaces would be dropped
    return "/" + out + ("/" if is_dir else "")


def _synced_root(path: str, roots: list[tuple[str, str, list[str]]]):
    """(root, excludes) of the deepest synced folder holding `path` (or equal to it), or None."""
    p = os.path.normcase(path)
    best = None
    for norm, root, excludes in roots:
        if (p == norm or p.startswith(norm.rstrip(os.sep) + os.sep)) and (best is None or len(norm) > len(best[0])):
            best = (norm, root, excludes)
    return best


def _skipped_by_settings(rel: str, excludes: list[str]) -> bool:
    """The Settings patterns, as the file watcher applies them (name, path, or a folder above)."""
    parts = rel.split("/")
    return any(fnmatch.fnmatch(parts[-1], p) or fnmatch.fnmatch(rel, p) or any(fnmatch.fnmatch(x, p) for x in parts)
               for p in excludes)


def plan(paths: list[str], folders: list[tuple[str, list[str]]]) -> list[Item]:
    """Check each picked path. folders: (synced folder on this PC, its skip patterns incl. built-in)."""
    roots = [(os.path.normcase(os.path.abspath(r)), os.path.abspath(r), list(ex)) for r, ex in folders]
    rules: dict[str, IgnoreRules] = {}
    seen, items = set(), []
    for raw in paths:
        path = os.path.abspath(raw)
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        if len(items) >= MAX_ITEMS:
            break
        items.append(Item(path))
    picked_dirs = []
    for item in items:
        found = _synced_root(item.path, roots)
        if found is None:
            item.reason = NOT_SYNCED
            continue
        norm, root, excludes = found
        if os.path.normcase(item.path) == norm:
            item.reason = SYNCED_FOLDER
            continue
        if os.path.basename(item.path).casefold() == IGNORE_FILE:
            item.reason = RULES_FILE
            continue
        if "\n" in item.path or "\r" in item.path:
            item.reason = ODD_NAME
            continue
        if not os.path.lexists(item.path):
            item.reason = MISSING
            continue
        is_dir = os.path.isdir(item.path)
        rel = os.path.relpath(item.path, root).replace(os.sep, "/")
        r = rules.setdefault(norm, IgnoreRules(root))
        if _skipped_by_settings(rel, excludes) or r.ignored(rel, is_dir):
            item.reason = ALREADY
            continue
        item.rule_file = Path(os.path.dirname(item.path)) / IGNORE_FILE
        item.line = rule_line(os.path.basename(item.path), is_dir)
        item.root, item.is_dir = root, is_dir
        if is_dir:
            picked_dirs.append(os.path.normcase(item.path) + os.sep)
    for item in items:                      # picking a folder covers what's inside it
        if item.line and any(os.path.normcase(item.path).startswith(d) for d in picked_dirs):
            item.rule_file, item.line, item.reason = None, None, INSIDE_PICKED
    return items


DRIVE_NOTE = ("Copies already on Google Drive stay there - nothing is deleted. Edit or remove a "
              "line in the .driveignore file to sync it again.")


def summary(items: list[Item]) -> str:
    n = sum(1 for i in items if i.line)
    if not n:
        return "Nothing to add."
    return f"Stop syncing {n} item{'s' if n != 1 else ''}? Each gets a line in the .driveignore file next to it."


def as_text(items: list[Item]) -> str:
    """The whole question as plain text (the classic Tk window's message box)."""
    rows = [f"{os.path.basename(i.path) or i.path}:  " + (f"adds {i.line}" if i.line else i.reason or "")
            for i in items[:30]]
    if len(items) > 30:
        rows.append(f"... and {len(items) - 30} more")
    text = summary(items) + "\n\n" + "\n".join(rows)
    return text + ("\n\n" + DRIVE_NOTE if any(i.line for i in items) else "")


def _reparse(path: str) -> bool:
    try:
        return bool(os.lstat(path).st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, AttributeError):
        return False


def _still_inside(item: Item) -> bool:
    """Is the item's folder still really inside its synced folder (checked again when writing: a
    folder on the way may have been swapped for a junction or link while the window was open)?"""
    if not item.root or not item.rule_file:
        return False
    folder = str(item.rule_file.parent)
    real_root = os.path.normcase(os.path.realpath(item.root))
    real = os.path.normcase(os.path.realpath(folder))
    if not (real == real_root or real.startswith(real_root.rstrip(os.sep) + os.sep)):
        return False
    cur = folder
    while os.path.normcase(cur) != os.path.normcase(item.root):   # no links between the root and it
        if _reparse(cur):
            return False
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent
    return True


def still_synced(items: list[Item]) -> list[Item]:
    """Items meant to get a line that the rules (read afresh) still don't skip: not written (see
    _still_inside), or beyond what a .driveignore may hold (ignore_rules.MAX_RULES)."""
    out, rules = [], {}
    for item in items:
        if not item.line:
            continue
        ok = False
        if item.root and _still_inside(item):
            r = rules.setdefault(item.root, IgnoreRules(item.root))
            ok = r.ignored(os.path.relpath(item.path, item.root).replace(os.sep, "/"), item.is_dir)
        if not ok:
            out.append(item)
    return out


def apply(items: list[Item]) -> int:
    """Add the lines to their .driveignore files (made if missing). Existing lines are kept as they
    are; each file is replaced in one step, so it's never half-written. Returns lines added."""
    by_file: dict[Path, list[str]] = {}
    for item in items:
        if item.line and item.rule_file and _still_inside(item):
            by_file.setdefault(item.rule_file, []).append(item.line)
    added = 0
    for path, lines in by_file.items():
        try:
            old = path.read_bytes()
        except FileNotFoundError:
            old = b""
        if old:
            text = old.decode("utf-8", errors="surrogateescape")
            nl = "\r\n" if "\r\n" in text else "\n"
        else:
            text, nl = "", "\r\n"
        have = {ln.strip() for ln in text.splitlines()}
        new = [ln for ln in dict.fromkeys(lines) if ln not in have]
        if not new:
            continue
        if text and not text.endswith(("\n", "\r")):
            text += nl
        text += nl.join(new) + nl
        tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_bytes(text.encode("utf-8", errors="surrogateescape"))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        added += len(new)
    return added


def add_request(box: Path, paths: list[str], now=time.time) -> None:
    """From a copy started by the right-click menu: leave the picked path(s) for the running app.
    Written under another name first, so the app never reads half a request."""
    box.mkdir(parents=True, exist_ok=True)
    made = math.floor(now() * 1000) / 1000      # rounded down: never later than now (":.3f" rounds up)
    name = f"{made:.3f}-{os.getpid()}-{secrets.token_hex(4)}.req"
    tmp = box / (name + ".tmp")
    tmp.write_text("\n".join(paths), encoding="utf-8")
    os.replace(tmp, box / name)


def take_requests(box: Path, quiet: float = QUIET_SECONDS, now=time.time) -> list[str] | None:
    """The picked paths once the newest request is `quiet` seconds old (removed once read), or None
    (none, or more may still be arriving). Unreadable or oversized requests are dropped."""
    try:
        files = [p for p in box.iterdir() if p.suffix == ".req"]
    except OSError:
        return None
    if not files:
        return None

    t = now()

    def made(p: Path) -> float:
        try:
            return float(p.name.split("-", 1)[0])
        except ValueError:
            return 0.0

    def usable(p: Path) -> bool:     # a clock set back (or a stray file) must not block every later pick
        return t - MAX_REQUEST_AGE <= made(p) <= t + 5

    fresh = [p for p in files if usable(p)]
    if fresh and t - max(made(p) for p in fresh) < quiet:
        return None
    paths: dict[str, str] = {}
    for p in sorted(files, key=made):
        try:
            if usable(p) and p.stat().st_size <= MAX_PATH_CHARS * 4:
                # \n only: a path may contain U+2028 and the like, and end in a no-break space.
                for line in p.read_text(encoding="utf-8").split("\n"):
                    line = line.removesuffix("\r")
                    if line and len(line) <= MAX_PATH_CHARS and "\0" not in line:
                        paths.setdefault(os.path.normcase(line), line)
        except (OSError, UnicodeDecodeError):
            pass
        finally:
            try:
                p.unlink()
            except OSError:
                pass
    return [paths[k] for k in sorted(paths)] or None     # by name: the order Windows starts them in means nothing
