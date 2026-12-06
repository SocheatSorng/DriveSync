""".driveignore files: what a synced folder skips, written like a .gitignore.

A `.driveignore` in any folder of a synced folder applies to that folder and everything in it, with
Git's rules: `#` comments, `!` brings back, `name/` = folders only, a `/` at the start or in the middle
ties the pattern to the file's own folder, `*` `?` `[...]` stay within one name, `**` crosses folders,
the last matching line wins, a deeper file wins over a shallower one, and nothing inside an ignored
folder can be brought back. Case is ignored (Windows paths ignore case).

The rules come from the files on this PC. Each file is read once per IgnoreRules (one per sync); call
forget() when one changes during a sync. These rules add to the skip patterns in Settings.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

IGNORE_FILE = ".driveignore"
MAX_BYTES = 1024 * 1024          # a bigger file is surely not a list of rules: read only this much

log = logging.getLogger("drive_sync")


class _Rule:
    __slots__ = ("regex", "negate", "dir_only")

    def __init__(self, regex: re.Pattern, negate: bool, dir_only: bool):
        self.regex, self.negate, self.dir_only = regex, negate, dir_only


def _bracket(p: str, i: int) -> tuple[str, int] | None:
    """Regex for the [...] starting at p[i], and the index after it; None = no closing ]."""
    j = i + 1
    negate = j < len(p) and p[j] in "!^"
    if negate:
        j += 1
    if j < len(p) and p[j] == "]":
        j += 1                       # a ] first is a literal ]
    while j < len(p) and p[j] != "]":
        j += 1
    if j >= len(p):
        return None
    body = p[i + 1 + negate:j].replace("\\", "\\\\").replace("[", "\\[")
    if body.startswith("^"):
        body = "\\" + body
    return ("[^/" + body + "]" if negate else "(?!/)[" + body + "]"), j + 1


def _translate(p: str) -> str:
    """Regex (for fullmatch) for one pattern, already without its !, trailing / and leading /."""
    out, i, n = [], 0, len(p)
    while i < n:
        c = p[i]
        if c == "*":
            j = i
            while j < n and p[j] == "*":
                j += 1
            if j - i >= 2 and (i == 0 or p[i - 1] == "/") and (j == n or p[j] == "/"):
                if j == n:
                    out.append(".*")                 # "x/**": everything inside x
                else:
                    out.append("(?:.*/)?")           # "**/x", "a/**/x": any folders, or none
                    j += 1
            else:
                out.append("[^/]*")
            i = j
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[" and (b := _bracket(p, i)):
            out.append(b[0])
            i = b[1]
        elif c == "\\" and i + 1 < n:
            out.append(re.escape(p[i + 1]))
            i += 2
        else:
            out.append(re.escape(c))
            i += 1
    return "".join(out)


def parse(text: str) -> list[_Rule]:
    rules = []
    for line in text.lstrip("﻿").splitlines():
        if not line or line.startswith("#"):
            continue
        while line.endswith(" ") and not line.endswith("\\ "):
            line = line[:-1]
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        if not line:
            continue
        anchored = "/" in line
        regex = _translate(line.lstrip("/") if anchored else line)
        if not anchored:
            regex = "(?:.*/)?" + regex                # a bare name matches at any depth
        try:
            rules.append(_Rule(re.compile(regex, re.IGNORECASE | re.DOTALL), negate, dir_only))
        except re.error as e:
            log.warning("Skipping a %s line that can't be used (%r): %s", IGNORE_FILE, line, e)
    return rules


def _parent(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


class IgnoreRules:
    """Answers "does a .driveignore skip this path?" for one synced folder."""

    def __init__(self, root):
        self.root = Path(root)
        self._files: dict[str, list[_Rule]] = {}   # folder (casefolded) -> its file's rules
        self._dirs: dict[str, bool] = {}           # folder (casefolded) -> ignored, or inside an ignored one

    def forget(self, folder: str | None = None) -> None:
        """A .driveignore changed: read `folder`'s again (None = every file)."""
        if folder is None:
            self._files.clear()
        else:
            self._files.pop(self._norm(folder).casefold(), None)
        self._dirs.clear()

    @staticmethod
    def _norm(rel: str) -> str:
        return rel.replace("\\", "/").strip("/")

    def _rules_in(self, folder: str) -> list[_Rule]:
        key = folder.casefold()
        rules = self._files.get(key)
        if rules is None:
            path = self.root / folder / IGNORE_FILE if folder else self.root / IGNORE_FILE
            try:
                with open(path, "rb") as f:
                    rules = parse(f.read(MAX_BYTES).decode("utf-8", errors="replace"))
            except OSError:
                rules = []                            # none here (or a folder named .driveignore)
            self._files[key] = rules
        return rules

    def _match(self, rel: str, is_dir: bool) -> bool:
        """Do the rules themselves skip this path (not looking at the folders it's in)?"""
        parts = rel.split("/")
        for depth in range(len(parts) - 1, -1, -1):  # the deepest file first
            sub = "/".join(parts[depth:])
            for rule in reversed(self._rules_in("/".join(parts[:depth]))):  # its last line first
                if (not rule.dir_only or is_dir) and rule.regex.fullmatch(sub):
                    return not rule.negate
        return False

    def _dir_ignored(self, folder: str) -> bool:
        key = folder.casefold()
        hit = self._dirs.get(key)
        if hit is None:
            parent = _parent(folder)
            hit = (bool(parent) and self._dir_ignored(parent)) or self._match(folder, True)
            self._dirs[key] = hit
        return hit

    def ignored(self, rel: str, is_dir: bool = False) -> bool:
        """rel: the path inside the synced folder ("a/b.txt"; \\ is fine too)."""
        rel = self._norm(rel)
        if not rel:
            return False
        if is_dir:
            return self._dir_ignored(rel)
        parent = _parent(rel)
        return (bool(parent) and self._dir_ignored(parent)) or self._match(rel, False)
