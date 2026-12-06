"""Tests for .driveignore files in every sync engine: two-way (full and quick), upload-only,
the file count and the watcher. Fake Drive and temporary folders only.
Run:  python -m unittest test_driveignore_sync -v
"""
import os
import unittest

import test_twoway as tw
from drive_sync import DEFAULT_EXCLUDES, Syncer
from ignore_rules import IGNORE_FILE, IgnoreRules
from progress import count_files
from test_twoway import local_tree
from watcher import is_excluded


class Base(unittest.TestCase):
    """The two-way tests' helpers, without their tests (so those don't run twice)."""
    setUp, tearDown, recycle, write, start = (tw.TwoWayTests.setUp, tw.TwoWayTests.tearDown,
                                              tw.TwoWayTests.recycle, tw.TwoWayTests.write, tw.TwoWayTests.start)
    sync = tw.TwoWayTests.sync


class QuickBase(Base):
    sync, quick, big_tree = tw.QuickSyncTests.sync, tw.QuickSyncTests.quick, tw.QuickSyncTests.big_tree


class TwoWayIgnoreTests(Base):
    def test_ignored_items_stay_on_this_pc(self):
        self.write(IGNORE_FILE, "build/\n*.log\n!keep.log\n")
        self.write("build/out.bin", "b")
        self.write("src/debug.log", "l")
        self.write("src/keep.log", "k")
        self.write("src/main.py", "m")
        ev = self.sync()
        self.assertEqual(ev, [("folder", "src"), ("uploaded", IGNORE_FILE), ("uploaded", "src/keep.log"),
                              ("uploaded", "src/main.py")])
        self.assertNotIn("build/", self.drive.tree())

    def test_ignored_items_on_drive_are_not_downloaded(self):
        self.write(IGNORE_FILE, "cache/\n")
        self.drive.create_folder("cache", "root")
        self.drive.web_add("cache", "big.bin", "x")
        self.drive.web_add("", "doc.txt", "d")
        ev = self.sync()
        self.assertEqual(ev, [("downloaded", "doc.txt"), ("uploaded", IGNORE_FILE)])
        self.assertFalse((self.pc / "cache").exists())

    def test_new_pc_gets_rules_before_the_rest(self):
        # The rules are only on Drive (synced from another PC): they must arrive first.
        self.drive.web_add("", IGNORE_FILE, "node_modules/\n")
        self.drive.create_folder("node_modules", "root")
        self.drive.web_add("node_modules", "x.js", "x")
        app = self.drive.create_folder("app", "root")
        self.drive.web_add("app", IGNORE_FILE, "*.cache\n")
        self.drive.web_add("app", "a.cache", "c")
        self.drive.web_add("app", "a.txt", "t")
        self.assertEqual(app, self.drive.find("app"))
        ev = self.sync()
        self.assertEqual(ev, [("downloaded", IGNORE_FILE), ("downloaded", f"app/{IGNORE_FILE}"),
                              ("downloaded", "app/a.txt"), ("folder", "app")])
        self.assertEqual(sorted(local_tree(self.pc)), [IGNORE_FILE, "app/", f"app/{IGNORE_FILE}", "app/a.txt"])

    def test_newly_ignored_is_left_alone_on_both_sides(self):
        self.start()
        self.write(IGNORE_FILE, "Unit 1/\nnotes.txt\n")
        ev = self.sync()
        self.assertEqual(ev, [("uploaded", IGNORE_FILE)])
        self.assertTrue((self.pc / "Unit 1/plan.docx").exists())
        self.assertIn("Unit 1/plan.docx", self.drive.tree())
        self.assertIn("notes.txt", self.drive.tree())
        # Deleting an ignored file on this PC doesn't touch Drive's copy either.
        (self.pc / "notes.txt").unlink()
        self.assertEqual(self.sync(), [])
        self.assertIn("notes.txt", self.drive.tree())

    def test_settings_pattern_beats_a_bring_back(self):
        self.write(IGNORE_FILE, "!*.tmp\n")
        self.write("x.tmp", "t")                    # *.tmp is a built-in skip pattern
        self.assertEqual(self.sync(), [("uploaded", IGNORE_FILE)])


class ReviewFixTests(Base):
    """Data-safety findings from the security review."""

    def add_doc(self, folder, name):
        self.drive.web_add(folder, name, "")
        item = self.drive.items[self.drive.find(f"{folder}/{name}" if folder else name)]
        item.pop("md5Checksum")
        item["mimeType"] = "application/vnd.google-apps.document"

    def test_rule_matching_the_shortcut_name_never_trashes_the_doc(self):
        # Drive calls it "Lesson notes"; this PC calls it "Lesson notes.gdoc.url". A rule written for
        # the PC name must hide the Doc on both sides, not make it look deleted on this PC.
        self.start()
        self.add_doc("Unit 1", "Lesson notes")
        self.sync()
        self.write(IGNORE_FILE, "*.gdoc.url\n")
        self.sync()
        self.assertIn("Unit 1/Lesson notes", self.drive.tree())
        self.assertTrue((self.pc / "Unit 1/Lesson notes.gdoc.url").exists())

    def test_folder_deleted_on_drive_keeps_ignored_local_files(self):
        self.write(IGNORE_FILE, ".env\ndata/\n")
        self.write("proj/a.txt", "a")
        self.write("proj/.env", "secret")
        self.write("proj/data/big.bin", "b")
        self.sync()
        self.drive.trash(self.drive.find("proj"))
        self.sync()
        self.assertTrue((self.pc / "proj/.env").exists())
        self.assertTrue((self.pc / "proj/data/big.bin").exists())
        self.assertFalse((self.pc / "proj/a.txt").exists())   # what was synced follows Drive

    def test_folder_deleted_on_pc_keeps_ignored_drive_files(self):
        self.write(IGNORE_FILE, "*.bak\n")
        self.write("proj/a.txt", "a")
        self.sync()
        self.drive.web_add("proj", "x.bak", "only on Drive, never seen here")
        import shutil
        shutil.rmtree(self.pc / "proj")
        self.sync()
        self.assertIn("proj/x.bak", self.drive.tree())

    def test_self_ignored_rules_file_keeps_quick_syncs_quick(self):
        self.write(IGNORE_FILE, f"{IGNORE_FILE}\n")   # rules kept on this PC only
        for u in range(3):
            self.write(f"Unit {u}/f.txt", "x")
        QuickBase.sync(self)
        QuickBase.sync(self)                         # remembers the rules file's state
        self.drive.take_changes()
        self.write("new.txt", "n")
        targets, ev = QuickBase.quick(self, scan=True)
        self.assertEqual((targets, ev), ({""}, [("uploaded", "new.txt")]))
        self.assertEqual(self.drive.listed, ["root"])   # not every folder below


class QuickIgnoreTests(QuickBase):
    def test_removing_a_rule_rechecks_folders_below(self):
        self.write(IGNORE_FILE, "*.log\n")
        self.write("a/b/c.log", "l")
        self.write("a/b/c.txt", "t")
        self.sync()
        self.assertNotIn("a/b/c.log", self.drive.tree())
        self.drive.take_changes()
        self.write(IGNORE_FILE, "# nothing ignored now\n")
        targets, ev = self.quick(scan=True)
        self.assertIn("", targets)
        self.assertEqual(ev, [("updated", IGNORE_FILE), ("uploaded", "a/b/c.log")])

    def test_removing_a_rule_found_by_the_watcher_rechecks_below(self):
        # Only the watcher's path (no quick scan): the rules file's folder is all that's listed.
        self.write(IGNORE_FILE, "*.log\n")
        self.write("a/b/c.log", "l")
        self.sync()
        self.drive.take_changes()
        self.write(IGNORE_FILE, "")
        targets, ev = self.quick(paths=[IGNORE_FILE])
        self.assertEqual(targets, {""})
        self.assertEqual(ev, [("updated", IGNORE_FILE), ("uploaded", "a/b/c.log")])

    def test_rule_removed_on_drive_downloads_what_it_hid(self):
        self.write(IGNORE_FILE, "*.log\n")
        self.write("a/b/c.txt", "t")
        self.sync()
        self.drive.web_add("a/b", "c.log", "from another PC")
        self.drive.web_edit(IGNORE_FILE, "")
        self.drive.take_changes()                     # only the rules change is reported
        self.drive.changes.add(self.drive.find(IGNORE_FILE))
        targets, ev = self.quick()
        self.assertEqual(ev, [("downloaded", IGNORE_FILE), ("downloaded", "a/b/c.log")])
        self.assertEqual((self.pc / "a/b/c.log").read_text(), "from another PC")

    def test_unchanged_rules_keep_a_quick_sync_quick(self):
        self.write(IGNORE_FILE, "*.log\n")
        self.big_tree()
        self.write("Unit 3/Week 1/file1.txt", "edited")
        targets, ev = self.quick(scan=True)
        self.assertEqual(targets, {"Unit 3/Week 1"})
        self.assertEqual(self.drive.listed, [self.drive.find("Unit 3/Week 1")])


class UploadOnlyIgnoreTests(Base):
    def upload(self, delete=False):
        self.events = []
        Syncer(self.drive, self.pc, "root", excludes=DEFAULT_EXCLUDES, delete=delete,
               on_event=lambda k, p, m: self.events.append((k, p.replace(os.sep, "/")))).run()
        return sorted(self.events)

    def test_ignored_items_are_not_uploaded_or_trashed(self):
        self.write(IGNORE_FILE, "build/\n*.log\n")
        self.write("build/out.bin", "b")
        self.write("a.log", "l")
        self.write("a.txt", "t")
        self.drive.web_add("", "old.log", "on Drive only")
        ev = self.upload(delete=True)
        self.assertEqual(ev, [("uploaded", IGNORE_FILE), ("uploaded", "a.txt")])
        self.assertIn("old.log", self.drive.tree())    # ignored: never trashed


class CountAndWatchTests(Base):
    def test_count_files_skips_ignored(self):
        self.write(IGNORE_FILE, "build/\n")
        self.write("build/a.bin", "12345")
        self.write("x.txt", "1")
        rules_size = (self.pc / IGNORE_FILE).stat().st_size
        self.assertEqual(count_files(str(self.pc), DEFAULT_EXCLUDES), (2, 1 + rules_size))

    def test_watcher_ignores_ignored_paths(self):
        self.write(IGNORE_FILE, "build/\n*.log\n")
        root = os.path.normpath(str(self.pc))
        rules = IgnoreRules(root)
        self.assertTrue(is_excluded(os.path.join(root, "build", "x.o"), root, [], rules))
        self.assertTrue(is_excluded(os.path.join(root, "a", "b.log"), root, [], rules))
        self.assertFalse(is_excluded(os.path.join(root, "a", "b.txt"), root, [], rules))
        self.assertFalse(is_excluded(os.path.join(root, IGNORE_FILE), root, [], rules))


if __name__ == "__main__":
    unittest.main()
