"""Tests for the security review of the step-aside / batched full check (findings 3-5, engine side).
Run:  python -m unittest test_review_fixes -v
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from drive_sync import DEFAULT_EXCLUDES, FOLDER_MIME, Drive, IncompleteListing, Syncer
from test_drive_sync import FakeDrive as OneWayFakeDrive
from test_fewer_requests import CountingDrive
from test_jump_queue import write
from twoway import TwoWaySyncer


class Md5Drive(CountingDrive):
    """CountingDrive that can also be asked for one file's current checksum (like files.get)."""

    def md5_of(self, fid):
        item = self.items.get(fid)
        return item.get("md5Checksum") if item and self._alive(item) else None


def after(n):
    seen = {"n": 0}

    def should_yield():
        seen["n"] += 1
        return seen["n"] > n
    return should_yield


class Base(unittest.TestCase):
    drive_class = Md5Drive

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pc = Path(self.tmp.name) / "pc"
        self.pc.mkdir()
        self.state = Path(self.tmp.name) / "state.2way.json"
        self.drive = self.drive_class()
        for d in ("A", "B", "C"):
            for i in range(3):
                write(self.pc, f"{d}/f{i}.txt", f"{d}{i}")
        self.sync()

    def sync(self, **kw):
        return TwoWaySyncer(self.drive, self.pc, "root", excludes=DEFAULT_EXCLUDES, state_path=self.state,
                            recycle=lambda p: shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)).run(**kw)


# ------------------------------------------------------------------ 3: errors aren't skipped later
class FailedFoldersAreLookedAtAgain(Base):
    def test_a_folder_with_a_failed_upload_is_not_finished(self):
        write(self.pc, "A/f1.txt", "edited")
        real = self.drive.update
        self.drive.update = lambda fid, path: (_ for _ in ()).throw(OSError("network")) \
            if Path(path).name == "f1.txt" else real(fid, path)
        first = self.sync(should_yield=after(5))
        self.assertTrue(first.get("partial"))
        self.assertNotIn("A", first["done_dirs"])        # carrying on looks at A again
        self.drive.update = real
        self.sync(resume=first["done_dirs"])
        self.assertEqual(self.drive.tree()["A/f1.txt"], "edited")

    def test_a_folder_with_a_failed_download_is_not_finished(self):
        self.drive.web_edit("A/f2.txt", "edited on Drive")
        real = self.drive.download

        def fail(fid, dest, **kw):
            raise OSError("connection reset")
        self.drive.download = fail
        first = self.sync(should_yield=after(5))
        self.assertNotIn("A", first["done_dirs"])
        self.drive.download = real
        self.sync(resume=first["done_dirs"])
        self.assertEqual((self.pc / "A/f2.txt").read_text(), "edited on Drive")


class OneWayFailedFolders(unittest.TestCase):
    def test_a_folder_with_a_failed_upload_is_not_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            for d in ("A", "B"):
                for i in range(3):
                    write(root, f"{d}/f{i}.txt", f"{d}{i}")
            drive = OneWayFakeDrive()
            real = drive.upload
            drive.upload = lambda path, parent: (_ for _ in ()).throw(OSError("network")) \
                if path.name == "f1.txt" and path.parent.name == "A" else real(path, parent)
            s = Syncer(drive, root, "root", excludes=DEFAULT_EXCLUDES, state_path=Path(tmp) / "s.json")
            first = s.run(should_yield=after(5))
            self.assertTrue(first.get("partial"))
            self.assertNotIn("A", first["done_dirs"])


# ------------------------------------------------------------------ 4: complete listings only
class SharedParentDrive(Md5Drive):
    """One old Drive file in two folders (multiple parents, allowed before 2020). Like Google, a
    listing of several folders returns it once, with all its parents."""

    shared, shared_parents = None, []

    def list_children_of(self, ids):
        self.requests += 1
        out = []
        for i in self.items.values():
            parents = self.shared_parents if i["id"] == self.shared else [i.get("parent")]
            if any(p in ids for p in parents) and self._alive(i):
                out.append({**{k: v for k, v in i.items() if k != "content"}, "parents": parents})
        return out


class MultiParentItems(unittest.TestCase):
    def test_an_item_in_two_folders_of_one_batch_is_listed_in_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = SharedParentDrive()
            a = drive.create_folder("A", "root")
            b = drive.create_folder("B", "root")
            drive.shared = drive._new(name="shared.txt", mimeType="text/plain", parent=a, md5Checksum="x")
            drive.shared_parents = [a, b]
            s = TwoWaySyncer(drive, Path(tmp), "root", excludes=DEFAULT_EXCLUDES, state_path=Path(tmp) / "s.json",
                             recycle=lambda p: None)
            s._to_list = [b]
            got = s._list_remote(a)
            self.assertIn(drive.shared, [i["id"] for i in got])
            self.assertIn(drive.shared, [i["id"] for i in s._ahead[b][1]])

    def test_a_deleted_folders_check_sees_items_in_every_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = SharedParentDrive()
            a = drive.create_folder("A", "root")
            b = drive.create_folder("B", "root")
            drive.shared = drive._new(name="shared.txt", mimeType="text/plain", parent=a, md5Checksum="x")
            drive.shared_parents = [a, b]
            s = TwoWaySyncer(drive, Path(tmp), "root", excludes=DEFAULT_EXCLUDES, state_path=Path(tmp) / "s.json",
                             recycle=lambda p: None)
            parents = sorted(i["_parent"] for i in s._children_of([a, b]) if i["id"] == drive.shared)
            self.assertEqual(parents, sorted([a, b]))


class IncompleteListings(unittest.TestCase):
    def drive(self, response):
        service = mock.MagicMock()
        service.files.return_value.list.return_value.execute.return_value = response
        return Drive(service)

    def test_an_incomplete_listing_is_an_error_not_an_empty_folder(self):
        d = self.drive({"files": [], "incompleteSearch": True})
        with self.assertRaises(IncompleteListing):
            d.list_children("folder")
        with self.assertRaises(IncompleteListing):
            d.list_children_of(["a", "b"])

    def test_a_complete_listing_is_fine(self):
        d = self.drive({"files": [{"id": "1", "name": "x", "mimeType": FOLDER_MIME}]})
        self.assertEqual(len(d.list_children("folder")), 1)
        fields = d.s.files.return_value.list.call_args.kwargs["fields"]
        self.assertIn("incompleteSearch", fields)

    def test_the_folder_is_left_alone_when_its_listing_is_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            pc = Path(tmp) / "pc"
            write(pc, "A/keep.txt", "k")
            drive = Md5Drive()
            state = Path(tmp) / "s.json"
            TwoWaySyncer(drive, pc, "root", excludes=DEFAULT_EXCLUDES, state_path=state,
                         recycle=lambda p: None).run()
            drive.list_children_of = lambda ids: (_ for _ in ()).throw(IncompleteListing("incomplete"))
            drive.list_children = lambda fid: (_ for _ in ()).throw(IncompleteListing("incomplete"))
            recycled = []
            s = TwoWaySyncer(drive, pc, "root", excludes=DEFAULT_EXCLUDES, state_path=state,
                             recycle=recycled.append).run()
            self.assertEqual(recycled, [])
            self.assertTrue((pc / "A/keep.txt").exists())
            self.assertGreater(s["errors"], 0)


# ------------------------------------------------------------------ 5: a listing fetched ahead is rechecked
class ChangedOnDriveAfterItWasListed(Base):
    def setUp(self):
        super().setUp()
        self.real = self.drive.list_children_of

    def edit_on_drive_after_first_batch(self, rel, text=None, delete=False):
        def then_edit(ids):
            got = self.real(ids)
            if not getattr(self, "done", False):
                self.done = True
                if delete:
                    self.drive.trash(self.drive.find(rel))
                else:
                    self.drive.web_edit(rel, text)
            return got
        self.drive.list_children_of = then_edit

    def test_drive_edit_is_not_overwritten_by_the_pc_copy(self):
        write(self.pc, "C/f0.txt", "edited on PC")
        self.edit_on_drive_after_first_batch("C/f0.txt", "edited on Drive")
        s = self.sync()
        self.assertEqual(self.drive.tree()["C/f0.txt"], "edited on Drive")     # not overwritten
        self.assertEqual((self.pc / "C/f0.txt").read_text(), "edited on PC")  # and nothing lost here
        self.assertGreaterEqual(s["skipped"], 1)
        self.drive.list_children_of = self.real
        self.sync()                                                           # next sync: both kept
        texts = sorted(v for k, v in self.drive.tree().items() if k.startswith("C/f0"))
        self.assertEqual(texts, ["edited on Drive", "edited on PC"])

    def test_drive_edit_is_not_trashed_when_deleted_on_the_pc(self):
        (self.pc / "C/f1.txt").unlink()
        self.edit_on_drive_after_first_batch("C/f1.txt", "edited on Drive")
        self.sync()
        self.assertEqual(self.drive.tree().get("C/f1.txt"), "edited on Drive")

    def test_unchanged_files_need_no_extra_request(self):
        self.drive.requests = 0
        self.sync()
        self.assertLessEqual(self.drive.requests, 3)


if __name__ == "__main__":
    unittest.main()
