""".driveignore files: what a synced folder skips, written like a .gitignore.

A `.driveignore` in any folder of a synced folder applies to that folder and everything in it, with
Git's rules: `#` comments, `!` brings back, `name/` = folders only, a `/` at the start or in the middle
ties the pattern to the file's own folder, `*` `?` `[...]` stay within one name, `**` crosses folders,
the last matching line wins, a deeper file wins over a shallower one, and nothing inside an ignored
folder can be brought back. Case is ignored (Windows paths ignore case).

The rules come from the files on this PC. Each file is read once per IgnoreRules (one per sync); call
forget() when one changes during a sync. These rules add to the skip patterns in Settings.

A .driveignore can arrive from Drive (another PC, or someone the folder is shared with), so matching
never backtracks (no regex: a rule like *a*a*a*a*b took minutes on a long name), and each file is
capped at MAX_RULES rules of up to MAX_LINE characters.
"""
from __future__ import annotations

import logging
from pathlib import Path

IGNORE_FILE = ".driveignore"
MAX_BYTES = 1024 * 1024          # read at most this much of a file
MAX_RULES = 1000                 # rules used per file (the rest are left out, with a warning)
MAX_LINE = 1024                  # longer lines are left out

log = logging.getLogger("drive_sync")

STAR, ANY, CLASS, LIT = "*", "?", "[", "="


def _parse_class(p: str, i: int):
    """The [...] starting at p[i]: ((CLASS, negate, chars, ranges), index after it), or None."""
    j = i + 1
    negate = j < len(p) and p[j] in "!^"
    if negate:
        j += 1
    chars, ranges, first = set(), [], True
    while j < len(p) and (p[j] != "]" or first):
        first = False
        c = p[j]
        if c == "\\" and j + 1 < len(p):
            j += 1
            c = p[j]
        if j + 2 < len(p) and p[j + 1] == "-" and p[j + 2] != "]":
            hi = p[j + 2]
            ranges.append((c, hi))
            j += 3
        else:
            chars.add(c)
            j += 1
    if j >= len(p):
        return None
    return (CLASS, negate, frozenset(chars), tuple(ranges)), j + 1


def _parse_segment(s: str) -> tuple:
    """Tokens for one name's pattern (no "/" in it)."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "*":
            while i < len(s) and s[i] == "*":
                i += 1
            out.append((STAR,))
            continue
        if c == "?":
            out.append((ANY,))
        elif c == "[" and (b := _parse_class(s, i)):
            out.append(b[0])
            i = b[1]
            continue
        elif c == "\\" and i + 1 < len(s):
            i += 1
            out.append((LIT, s[i].casefold()))
        else:
            out.append((LIT, c.casefold()))
        i += 1
    return tuple(out)


def _one(tok: tuple, ch: str) -> bool:
    """Does one non-star token match one character?"""
    kind = tok[0]
    if kind == LIT:
        return tok[1] == ch.casefold()
    if kind == ANY:
        return True
    _, negate, chars, ranges = tok
    hit = False
    for c in {ch, ch.lower(), ch.upper()}:
        if c in chars or any(lo <= c <= hi for lo, hi in ranges):
            hit = True
            break
    return hit != negate


def _match_segment(toks: tuple, name: str) -> bool:
    """Wildcard match of one name, in O(len(toks) * len(name)) at worst (no exponential backtracking:
    on a mismatch only the most recent * is moved on)."""
    t = n = 0
    star_t, star_n = -1, 0
    while n < len(name):
        if t < len(toks) and toks[t][0] != STAR and _one(toks[t], name[n]):
            t += 1
            n += 1
        elif t < len(toks) and toks[t][0] == STAR:
            star_t, star_n = t, n
            t += 1
        elif star_t >= 0:
            star_n += 1
            t, n = star_t + 1, star_n
        else:
            return False
    while t < len(toks) and toks[t][0] == STAR:
        t += 1
    return t == len(toks)


DSTAR = None    # a whole "**" segment: any number of folders


class _Rule:
    __slots__ = ("segs", "negate", "dir_only")

    def __init__(self, segs: tuple, negate: bool, dir_only: bool):
        self.segs, self.negate, self.dir_only = segs, negate, dir_only

    def matches(self, parts: list[str]) -> bool:
        """Do these path parts (relative to the rule's folder) match? Dynamic programming over
        (pattern segment, path part), so ** segments cost at most len(segs) * len(parts) steps."""
        segs, np = self.segs, len(parts)
        # ok[j] = the segments matched so far can end right before parts[j]
        ok = [True] + [False] * np
        for k, seg in enumerate(segs):
            new = [False] * (np + 1)
            if seg is DSTAR:
                trailing = k == len(segs) - 1 and k > 0      # "x/**": at least one name inside x
                seen = False
                for j in range(np + 1):
                    if trailing:
                        new[j] = seen                        # some ok[i] with i < j
                    else:
                        seen = seen or ok[j]
                        new[j] = seen                        # zero or more names
                    seen = seen or ok[j]
            else:
                for j in range(np):
                    if ok[j] and _match_segment(seg, parts[j]):
                        new[j + 1] = True
            ok = new
            if not any(ok):
                return False
        return ok[np]


def parse(text: str, where: str = IGNORE_FILE) -> list[_Rule]:
    rules, dropped = [], 0
    # Lines end at \n only (as in Git): splitlines() also breaks at U+2028, U+0085..., which file names
    # may contain - a picked name like "a<U+2028>!.env" would have become the rules "/a" and "!.env".
    for line in text.lstrip("﻿").split("\n"):
        line = line.removesuffix("\r")
        if not line or line.startswith("#"):
            continue
        if len(line) > MAX_LINE or len(rules) >= MAX_RULES:
            dropped += 1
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
        segs = [DSTAR if s and set(s) == {"*"} and len(s) >= 2 else _parse_segment(s)
                for s in line.lstrip("/").split("/") if s]
        if not anchored:
            segs.insert(0, DSTAR)                     # a bare name matches at any depth
        # Runs of ** are the same as one.
        segs = [s for i, s in enumerate(segs) if not (s is DSTAR and i and segs[i - 1] is DSTAR)]
        rules.append(_Rule(tuple(segs), negate, dir_only))
    if dropped:
        log.warning("%s: left out %d line(s) - at most %d rules of up to %d characters are used",
                    where, dropped, MAX_RULES, MAX_LINE)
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
                    rules = parse(f.read(MAX_BYTES).decode("utf-8", errors="replace"),
                                  f"{folder}/{IGNORE_FILE}" if folder else IGNORE_FILE)
            except OSError:
                rules = []                            # none here (or a folder named .driveignore)
            self._files[key] = rules
        return rules

    def _match(self, rel: str, is_dir: bool) -> bool:
        """Do the rules themselves skip this path (not looking at the folders it's in)?"""
        parts = rel.split("/")
        for depth in range(len(parts) - 1, -1, -1):  # the deepest file first
            rules = self._rules_in("/".join(parts[:depth]))
            if not rules:
                continue
            sub = parts[depth:]
            for rule in reversed(rules):              # its last line first
                if (not rule.dir_only or is_dir) and rule.matches(sub):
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
