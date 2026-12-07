"""Tests for "Don't sync" from Explorer's right-click menu: the rule lines, the checks, writing
.driveignore files and gathering a multi-select into one request. Temporary folders only.
Run:  python -m unittest test_ignore_picker -v
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import ignore_picker as ip
from ignore_rules import IGNORE_FILE, IgnoreRules


class RuleLineTests(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(ip.rule_line("build", True), "/build/")
        self.assertEqual(ip.rule_line("a.log", False), "/a.log")
        self.assertEqual(ip.rule_line("x*[1]?.txt", False), "/x\\*\\[1]\\?.txt")
        self.assertEqual(ip.rule_line("!#odd", False), "/!#odd")
        self.assertEqual(ip.rule_line("sp  ", False), "/sp\\ \\ ")

    def test_lines_match_exactly_that_item(self):
        names = ["build", "a.log", "x*[1]?.txt", "!#odd", "Ünïcödé 文件", "a b", "[ab]", "q?"]
        for name in names:
            for is_dir in (False, True):
                with self.subTest(name=name, is_dir=is_dir), tempfile.TemporaryDirectory() as d:
                    Path(d, IGNORE_FILE).write_text(ip.rule_line(name, is_dir) + "\n", encoding="utf-8")
                    r = IgnoreRules(d)
                    self.assertTrue(r.ignored(name, is_dir))
                    self.assertFalse(r.ignored(f"sub/{name}", is_dir))       # only next to the file
                    self.assertFalse(r.ignored(name + "x", is_dir))
                    if name == "[ab]":
                        self.assertFalse(r.ignored("a", is_dir))              # not a wildcard any more

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_git_agrees(self):
        names = ["x*[1]?.txt", "!#odd", "a b", "[ab]", "q?", "plain"]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git = shutil.which("git")
            env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
            subprocess.run([git, "init", "-q", str(root)], check=True, env=env)
            (root / ".gitignore").write_text("".join(ip.rule_line(n, False) + "\n" for n in names), encoding="utf-8")
            paths = names + ["a", "x1.txt", "sub/plain"]
            out = subprocess.run([git, "-C", str(root), "check-ignore", "--no-index", "--stdin"],
                                 input=("\n".join(paths) + "\n").encode(), capture_output=True, env=env)
            self.assertEqual(set(out.stdout.decode().splitlines()), set(names))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Synced"
        self.root.mkdir()
        self.folders = [(str(self.root), ["*.tmp"])]

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, rel, text="x"):
        p = self.root / rel
        if rel.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return str(p)


class PlanTests(Base):
    def test_items_get_a_line_in_their_own_folder(self):
        a = self.make("proj/build/")
        b = self.make("proj/notes.log")
        items = ip.plan([a, b], self.folders)
        self.assertEqual([(i.line, i.rule_file, i.reason) for i in items],
                         [("/build/", self.root / "proj" / IGNORE_FILE, None),
                          ("/notes.log", self.root / "proj" / IGNORE_FILE, None)])

    def test_reasons(self):
        outside = Path(self.tmp.name) / "elsewhere.txt"
        outside.write_text("x")
        self.make(IGNORE_FILE, "old/\n")
        cases = {
            str(outside): ip.NOT_SYNCED,
            str(self.root): ip.SYNCED_FOLDER,
            self.make(f"a/{IGNORE_FILE}", ""): ip.RULES_FILE,
            self.make("x.tmp"): ip.ALREADY,                 # Settings pattern
            self.make("old/"): ip.ALREADY,                   # .driveignore
            self.make("old/inside.txt"): ip.ALREADY,         # inside an ignored folder
            str(self.root / "gone.txt"): ip.MISSING,
        }
        items = ip.plan(list(cases), self.folders)
        self.assertEqual({i.path: i.reason for i in items}, cases)
        self.assertTrue(all(i.line is None for i in items))

    def test_inside_another_picked_folder(self):
        top = self.make("big/")
        inner = self.make("big/a.txt")
        items = ip.plan([inner, top], self.folders)
        by = {i.path: i for i in items}
        self.assertEqual(by[top].line, "/big/")
        self.assertEqual(by[inner].reason, ip.INSIDE_PICKED)

    def test_duplicates_and_case(self):
        a = self.make("A.txt")
        items = ip.plan([a, a.upper().replace("A.TXT", "a.txt"), a], self.folders)
        self.assertEqual(len(items), 1)

    def test_deepest_synced_folder_wins(self):
        inner_root = self.make("nested/")
        f = self.make("nested/x.txt")
        items = ip.plan([f], self.folders + [(inner_root, [])])
        self.assertEqual(items[0].rule_file, Path(inner_root) / IGNORE_FILE)

    def test_too_many_is_capped(self):
        paths = [self.make(f"f{i}.txt") for i in range(ip.MAX_ITEMS + 5)]
        self.assertEqual(len(ip.plan(paths, self.folders)), ip.MAX_ITEMS)


class ApplyTests(Base):
    def apply(self, *rels):
        return ip.apply(ip.plan([self.make(r) for r in rels], self.folders))

    def test_new_file(self):
        self.assertEqual(self.apply("a.txt", "b/"), 2)
        self.assertEqual((self.root / IGNORE_FILE).read_bytes(), b"/a.txt\r\n/b/\r\n")

    def test_keeps_existing_lines_and_adds_missing_newline(self):
        (self.root / IGNORE_FILE).write_bytes(b"# mine\nkeep/")
        self.apply("a.txt")
        self.assertEqual((self.root / IGNORE_FILE).read_bytes(), b"# mine\nkeep/\n/a.txt\n")

    def test_keeps_bom_and_crlf(self):
        (self.root / IGNORE_FILE).write_bytes("\ufeff# mine\r\n".encode())
        self.apply("a.txt")
        self.assertEqual((self.root / IGNORE_FILE).read_bytes(), "\ufeff# mine\r\n/a.txt\r\n".encode())

    def test_rules_take_effect_and_nothing_else_changes(self):
        self.apply("proj/build/", "proj/x.log")
        r = IgnoreRules(self.root)
        self.assertTrue(r.ignored("proj/build/out.o"))
        self.assertTrue(r.ignored("proj/x.log"))
        self.assertTrue((self.root / "proj/x.log").exists())     # never deleted
        self.assertEqual(sorted(p.name for p in self.root.rglob("*")),
                         sorted(["proj", "build", "x.log", IGNORE_FILE]))

    def test_skipped_items_write_nothing(self):
        self.assertEqual(self.apply("x.tmp"), 0)
        self.assertFalse((self.root / IGNORE_FILE).exists())


class ReviewFixTests(Base):
    """Security review findings."""

    def test_unicode_line_breaks_in_names_stay_one_rule(self):
        # NTFS allows U+2028 / U+2029 / U+0085 in names; splitting on them made "/a" + "!b" (re-include).
        for sep in ("\u2028", "\u2029", "\x85"):
            with self.subTest(sep=repr(sep)):
                name = f"a{sep}!b"
                victim = self.make("a")
                odd = self.make(name)
                ip.apply(ip.plan([odd], self.folders))
                r = IgnoreRules(self.root)
                self.assertTrue(r.ignored(name))
                self.assertFalse(r.ignored("a"), "a sibling must not be ignored")
                self.assertFalse(r.ignored("x/b"))
                os.remove(odd)
                os.remove(victim)
                (self.root / IGNORE_FILE).unlink()

    def test_request_paths_keep_odd_characters(self):
        box = Path(self.tmp.name) / "box"
        p = "D:\\x\u2028y\u00a0"
        ip.add_request(box, [p], now=lambda: 1.0)
        self.assertEqual(ip.take_requests(box, now=lambda: 100.0), [p])

    def test_a_request_is_never_dated_after_it_was_made(self):
        # The name's time was rounded to the millisecond, so a request made at .0006 s looked like
        # it came from .001 s - "still arriving" when read at once (failed CI on a fast runner).
        box = Path(self.tmp.name) / "box"
        for t in (1000.0006, 1000.0009, 1000.9996):
            ip.add_request(box, ["D:\\a.txt"], now=lambda t=t: t)
            self.assertEqual(ip.take_requests(box, quiet=0, now=lambda t=t: t), ["D:\\a.txt"], t)

    def test_future_or_stale_requests_never_block(self):
        box = Path(self.tmp.name) / "box"
        box.mkdir()
        (box / "9999999999.000-1-x.req").write_text("D:\\future", encoding="utf-8")
        ip.add_request(box, ["D:\\now"], now=lambda: 1000.0)
        got = ip.take_requests(box, now=lambda: 1000.0 + ip.QUIET_SECONDS + 1)
        self.assertEqual(got, ["D:\\now"])
        self.assertEqual(list(box.iterdir()), [])
        ip.add_request(box, ["D:\\old"], now=lambda: 1000.0)
        self.assertIsNone(ip.take_requests(box, now=lambda: 1000.0 + ip.MAX_REQUEST_AGE + 1))
        self.assertEqual(list(box.iterdir()), [])

    def test_line_beyond_the_rule_cap_is_reported(self):
        from ignore_rules import MAX_RULES
        (self.root / IGNORE_FILE).write_text("".join(f"r{i}\n" for i in range(MAX_RULES)), encoding="utf-8")
        items = ip.plan([self.make("secret.txt")], self.folders)
        ip.apply(items)
        self.assertEqual([i.path for i in ip.still_synced(items)], [items[0].path])

    def test_folder_swapped_for_a_junction_is_not_written(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        items = ip.plan([self.make("proj/a.txt")], self.folders)
        import shutil as sh
        sh.rmtree(self.root / "proj")
        if subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "proj"), str(outside)],
                          capture_output=True).returncode != 0:
            self.skipTest("can't make a junction here")
        self.assertEqual(ip.apply(items), 0)
        self.assertFalse((outside / IGNORE_FILE).exists())
        self.assertEqual(ip.still_synced(items), items)

    def test_app_tells_the_user_what_still_syncs(self):
        from unittest import mock

        import tray_app
        from ignore_rules import MAX_RULES
        (self.root / IGNORE_FILE).write_text("".join(f"r{i}\n" for i in range(MAX_RULES)), encoding="utf-8")
        items = ip.plan([self.make("secret.txt"), self.make("sub/ok.txt")], self.folders)
        app = tray_app.App.__new__(tray_app.App)
        app.ui = mock.Mock()
        self.assertEqual(app.add_ignore_rules(items), 2)
        kind, msg = app.ui.put.call_args.args[0]
        self.assertEqual(kind, "error")
        self.assertIn("1 item(s) will still sync", msg)
        self.assertIn("secret.txt", msg)
        self.assertNotIn("ok.txt", msg)


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.box = Path(self.tmp.name) / "requests"
        self.now = 1000.0

    def tearDown(self):
        self.tmp.cleanup()

    def take(self):
        return ip.take_requests(self.box, now=lambda: self.now)

    def test_empty(self):
        self.assertIsNone(self.take())

    def test_waits_for_the_last_one_then_gives_all_at_once(self):
        for p in ("C:\\a", "C:\\b", "C:\\a"):
            ip.add_request(self.box, [p], now=lambda: self.now)
        self.assertIsNone(self.take())                  # still arriving
        self.now += ip.QUIET_SECONDS + 0.1
        self.assertEqual(self.take(), ["C:\\a", "C:\\b"])
        self.assertIsNone(self.take())                  # handled: removed
        self.assertEqual(list(self.box.iterdir()), [])

    def test_a_later_pick_is_a_new_batch(self):
        ip.add_request(self.box, ["C:\\a"], now=lambda: self.now)
        self.now += 5
        self.assertEqual(self.take(), ["C:\\a"])
        ip.add_request(self.box, ["C:\\b"], now=lambda: self.now)
        self.now += 5
        self.assertEqual(self.take(), ["C:\\b"])

    def test_bad_or_huge_requests_are_dropped(self):
        self.box.mkdir()
        (self.box / "x.req").write_bytes(b"\xff\xfe\x00junk")
        (self.box / "y.req").write_text("C:\\" + "a" * 40000, encoding="utf-8")
        (self.box / "z.req.tmp").write_text("C:\\half-written", encoding="utf-8")
        self.now += 100
        self.assertIsNone(self.take())
        self.assertEqual([p.name for p in self.box.iterdir()], ["z.req.tmp"])


class InstallerAndDocsTests(unittest.TestCase):
    """Setup adds the menu entry for files and folders, removes it on uninstall, and the README
    quotes the same text."""
    root = Path(__file__).parent

    def test_installer_registry(self):
        iss = (self.root / "installer.iss").read_text(encoding="utf-8")
        for kind in ("*", "Directory"):
            key = f'Root: HKCU; Subkey: "Software\\Classes\\{kind}\\shell\\DriveSyncIgnore'
            with self.subTest(kind=kind):
                self.assertIn(f'{key}"; ValueType: string; ValueName: ""; ValueData: "{ip.MENU_TEXT}"; '
                              f'Flags: uninsdeletekey', iss)
                self.assertIn(f'{key}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"', iss)
                self.assertIn(f'{key}\\command"; ValueType: string; ValueName: ""; '
                              f'ValueData: """{{app}}\\DriveSync.exe"" --ignore ""%1"""', iss)
        self.assertNotIn("HKLM", iss)

    def test_readme(self):
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"**{ip.MENU_TEXT}**", readme)


if __name__ == "__main__":
    unittest.main()
