"""Tests for .driveignore files (.gitignore rules).
Run:  python -m unittest test_ignore_rules -v
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ignore_rules import IGNORE_FILE, IgnoreRules


def make(root: Path, files: dict[str, str]) -> None:
    """Create files ({path: text}); a path ending in "/" is an empty folder."""
    for rel, text in files.items():
        p = root / rel
        if rel.endswith("/"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def rules(self, text: str, where: str = "") -> IgnoreRules:
        make(self.root, {f"{where}/{IGNORE_FILE}".lstrip("/"): text})
        return IgnoreRules(self.root)

    def test_no_file_ignores_nothing(self):
        r = IgnoreRules(self.root)
        self.assertFalse(r.ignored("a.txt", False))
        self.assertFalse(r.ignored("a/b", True))

    def test_comments_blank_lines_and_escapes(self):
        r = self.rules("# a comment\n\n\\#hash.txt\n\\!bang.txt\n")
        self.assertFalse(r.ignored("# a comment", False))
        self.assertTrue(r.ignored("#hash.txt", False))
        self.assertTrue(r.ignored("!bang.txt", False))

    def test_trailing_spaces_dropped_unless_escaped(self):
        r = self.rules("a.txt   \nb.txt\\ \n")
        self.assertTrue(r.ignored("a.txt", False))
        self.assertTrue(r.ignored("b.txt ", False))
        self.assertFalse(r.ignored("b.txt", False))

    def test_name_matches_at_any_depth(self):
        r = self.rules("*.log\nbuild\n")
        self.assertTrue(r.ignored("x.log", False))
        self.assertTrue(r.ignored("a/b/x.log", False))
        self.assertTrue(r.ignored("a/build", True))
        self.assertTrue(r.ignored("a/build", False))
        self.assertFalse(r.ignored("a/x.txt", False))

    def test_inside_an_ignored_folder_is_ignored(self):
        r = self.rules("build\n")
        self.assertTrue(r.ignored("build/out/x.txt", False))
        self.assertTrue(r.ignored("src/build/x.txt", False))

    def test_trailing_slash_matches_folders_only(self):
        r = self.rules("cache/\n")
        self.assertTrue(r.ignored("cache", True))
        self.assertTrue(r.ignored("a/cache", True))
        self.assertFalse(r.ignored("cache", False))
        self.assertTrue(r.ignored("cache/x.txt", False))

    def test_slash_anchors_to_the_files_folder(self):
        r = self.rules("/top.txt\ndocs/*.pdf\n")
        self.assertTrue(r.ignored("top.txt", False))
        self.assertFalse(r.ignored("a/top.txt", False))
        self.assertTrue(r.ignored("docs/x.pdf", False))
        self.assertFalse(r.ignored("a/docs/x.pdf", False))
        self.assertFalse(r.ignored("docs/sub/x.pdf", False))   # * doesn't cross /

    def test_wildcards(self):
        r = self.rules("file?.txt\n[ab]*.md\n[!x]y.bin\n")
        self.assertTrue(r.ignored("file1.txt", False))
        self.assertFalse(r.ignored("file10.txt", False))
        self.assertTrue(r.ignored("alpha.md", False))
        self.assertFalse(r.ignored("cat.md", False))
        self.assertTrue(r.ignored("ay.bin", False))
        self.assertFalse(r.ignored("xy.bin", False))

    def test_double_star(self):
        r = self.rules("**/logs\nout/**\na/**/b.txt\n")
        self.assertTrue(r.ignored("logs", True))
        self.assertTrue(r.ignored("x/y/logs", True))
        self.assertTrue(r.ignored("out/x", False))
        self.assertTrue(r.ignored("out/x/y", False))
        self.assertFalse(r.ignored("out", True))
        self.assertTrue(r.ignored("a/b.txt", False))
        self.assertTrue(r.ignored("a/x/y/b.txt", False))

    def test_negation_last_rule_wins(self):
        r = self.rules("*.tmp\n!keep.tmp\n")
        self.assertTrue(r.ignored("x.tmp", False))
        self.assertFalse(r.ignored("keep.tmp", False))
        self.assertFalse(r.ignored("a/keep.tmp", False))
        r2 = self.rules("!keep.tmp\n*.tmp\n")
        self.assertTrue(r2.ignored("keep.tmp", False))

    def test_cannot_bring_back_inside_an_ignored_folder(self):
        r = self.rules("build/\n!build/keep.txt\n")
        self.assertTrue(r.ignored("build/keep.txt", False))

    def test_folder_contents_pattern_allows_bring_back(self):
        r = self.rules("build/*\n!build/keep.txt\n")
        self.assertTrue(r.ignored("build/x.txt", False))
        self.assertFalse(r.ignored("build/keep.txt", False))
        self.assertFalse(r.ignored("build", True))

    def test_case_is_ignored(self):
        r = self.rules("*.LOG\nBuild/\n")
        self.assertTrue(r.ignored("x.log", False))
        self.assertTrue(r.ignored("build/x", False))

    def test_subfolder_file_applies_below_it_only(self):
        make(self.root, {f"app/{IGNORE_FILE}": "*.cache\n/local.txt\n"})
        r = IgnoreRules(self.root)
        self.assertTrue(r.ignored("app/x.cache", False))
        self.assertTrue(r.ignored("app/deep/x.cache", False))
        self.assertFalse(r.ignored("x.cache", False))
        self.assertTrue(r.ignored("app/local.txt", False))
        self.assertFalse(r.ignored("app/deep/local.txt", False))
        self.assertFalse(r.ignored("local.txt", False))

    def test_deeper_file_wins(self):
        make(self.root, {IGNORE_FILE: "*.tmp\n", f"app/{IGNORE_FILE}": "!*.tmp\n"})
        r = IgnoreRules(self.root)
        self.assertTrue(r.ignored("x.tmp", False))
        self.assertFalse(r.ignored("app/x.tmp", False))

    def test_file_inside_ignored_folder_is_not_read(self):
        make(self.root, {IGNORE_FILE: "vendor/\n", f"vendor/{IGNORE_FILE}": "!*\n"})
        self.assertTrue(IgnoreRules(self.root).ignored("vendor/x.txt", False))

    def test_windows_separators_and_bom(self):
        (self.root / IGNORE_FILE).write_bytes("﻿*.log\r\n".encode())
        r = IgnoreRules(self.root)
        self.assertTrue(r.ignored("a\\b\\x.log", False))
        self.assertTrue(r.ignored("x.log", False))

    def test_cached_until_forgotten(self):
        r = self.rules("*.log\n")
        self.assertTrue(r.ignored("x.log", False))
        (self.root / IGNORE_FILE).write_text("*.txt\n", encoding="utf-8")
        self.assertTrue(r.ignored("x.log", False))       # same sync: read once
        r.forget("")
        self.assertFalse(r.ignored("x.log", False))
        self.assertTrue(r.ignored("x.txt", False))

    def test_many_stars_cannot_hang(self):
        # A regex for this backtracked for minutes on a long name; a .driveignore can come from Drive.
        import time
        r = self.rules("*a*a*a*a*a*a*a*a*a*a*ab\n**/**/**/**/**/**/**/**/x\n")
        start = time.monotonic()
        self.assertFalse(r.ignored("a" * 200, False))
        self.assertFalse(r.ignored("/".join(["a"] * 60), False))
        self.assertTrue(r.ignored("a" * 50 + "b", False))
        self.assertLess(time.monotonic() - start, 1.0)

    def test_huge_files_are_capped(self):
        from ignore_rules import MAX_LINE, MAX_RULES
        lines = [f"r{i}.txt" for i in range(MAX_RULES + 10)] + ["late.txt", "x" * (MAX_LINE + 1)]
        r = self.rules("\n".join(lines) + "\n")
        self.assertTrue(r.ignored("r0.txt", False))
        self.assertFalse(r.ignored("late.txt", False))     # beyond the rule cap
        self.assertFalse(r.ignored("x" * (MAX_LINE + 1), False))

    def test_unreadable_or_missing_root(self):
        r = IgnoreRules(self.root / "gone")
        self.assertFalse(r.ignored("x", False))


# Paths and rule files checked against Git itself.
GIT_FILES = {
    IGNORE_FILE: "# top\n*.log\n!important.log\nbuild/\n/root-only.txt\ndocs/*.pdf\n"
                 "**/tmp\ncache/*\n!cache/keep\nout/**\nfile?.dat\n[ab]*.md\n\\#lit\n[a-c]x.cfg\n*.[!t]mp\n[]]q.z\nw[x-]y\n",
    "app/" + IGNORE_FILE: "*.cache\n!x.log\n/local.txt\nnested/**/deep.txt\n",
    "app/sub/" + IGNORE_FILE: "!*.cache\n",
}
GIT_PATHS = {
    "a.log": "", "important.log": "", "sub/a.log": "", "sub/important.log": "",
    "build/x.txt": "", "src/build/y.txt": "", "build.txt": "",
    "root-only.txt": "", "sub/root-only.txt": "",
    "docs/a.pdf": "", "docs/x/a.pdf": "", "sub/docs/a.pdf": "",
    "tmp/a": "", "deep/er/tmp/b": "", "cache/a": "", "cache/keep": "",
    "out/a": "", "out/b/c": "", "file1.dat": "", "file12.dat": "",
    "alpha.md": "", "beta.md": "", "cat.md": "", "#lit": "", "bx.cfg": "", "dx.cfg": "", "a.amp": "", "a.tmp": "",
    "]q.z": "", "w-y": "", "wxy": "", "wzy": "",
    "app/a.cache": "", "app/x.log": "", "app/y.log": "", "app/local.txt": "",
    "app/z/local.txt": "", "app/nested/deep.txt": "", "app/nested/q/r/deep.txt": "",
    "app/sub/a.cache": "", "app/sub/b/a.cache": "", "Readme.txt": "",
}


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class MatchesGitTests(unittest.TestCase):
    """Independent check: our answers match `git check-ignore` for the same rule files."""

    def test_same_answers_as_git(self):
        with tempfile.TemporaryDirectory() as ours, tempfile.TemporaryDirectory() as theirs:
            ours, theirs = Path(ours), Path(theirs)
            make(ours, {**GIT_FILES, **GIT_PATHS})
            make(theirs, {k.replace(IGNORE_FILE, ".gitignore"): v for k, v in GIT_FILES.items()} | GIT_PATHS)
            env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
            git = shutil.which("git")
            subprocess.run([git, "init", "-q", str(theirs)], check=True, env=env)
            subprocess.run([git, "-C", str(theirs), "config", "core.ignorecase", "true"], check=True, env=env)
            names = sorted(GIT_PATHS)
            out = subprocess.run([git, "-C", str(theirs), "check-ignore", "--no-index", "--stdin"],
                                 input=("\n".join(names) + "\n").encode(), capture_output=True, env=env)
            self.assertIn(out.returncode, (0, 1), out.stderr)    # bytes: no \r added on Windows
            git_ignored = set(out.stdout.decode().splitlines())
            self.assertIn("a.log", git_ignored)                    # git really read the rules
            rules = IgnoreRules(ours)
            for rel in names:
                with self.subTest(path=rel):
                    self.assertEqual(rules.ignored(rel, (ours / rel).is_dir()), rel in git_ignored)


class DocsTests(unittest.TestCase):
    """The README's .driveignore section must match the code."""

    def test_readme_examples_behave_as_described(self):
        readme = (Path(__file__).parent / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"`{IGNORE_FILE}`", readme)
        example = readme.split("```gitignore\n", 1)[1].split("```", 1)[0]
        with tempfile.TemporaryDirectory() as d:
            make(Path(d), {IGNORE_FILE: example, "build/keep.txt": ""})
            r = IgnoreRules(d)
            self.assertTrue(r.ignored("a/node_modules", True))
            self.assertFalse(r.ignored("node_modules", False))     # folders only
            self.assertTrue(r.ignored("x/y.log", False))
            self.assertFalse(r.ignored("x/keep.log", False))
            self.assertTrue(r.ignored("scratch.txt", False))
            self.assertFalse(r.ignored("a/scratch.txt", False))
            self.assertTrue(r.ignored("docs/a/b/drafts", True))
            self.assertTrue(r.ignored("build/keep.txt", False))   # can't bring back inside build/

    def test_engines_are_scanned_by_bandit(self):
        root = Path(__file__).parent
        for f in ("README.md", ".github/workflows/security.yml", ".pre-commit-config.yaml"):
            self.assertIn("ignore_rules", (root / f).read_text(encoding="utf-8"), f)


if __name__ == "__main__":
    unittest.main()
