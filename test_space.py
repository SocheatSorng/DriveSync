"""Tests for the "what's using my space" scans.
Run:  python -m unittest test_space -v
"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import space

KB = 1024


class PcScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "EBC"
        self.put("Term 1/lesson.wav", b"a" * (300 * KB))
        self.put("Backup/lesson copy.wav", b"a" * (300 * KB))      # duplicate
        self.put("Term 1/other.wav", b"b" * (300 * KB))            # same size, different content
        self.put("Term 2/big.mp4", b"c" * (900 * KB))
        self.put("__MACOSX/Term 1/._lesson.wav", b"x" * 4096)      # junk folder
        self.put("Term 2/._notes.txt", b"x" * 100)                 # junk file
        self.put("Term 2/small1.txt", b"same")                     # too small to count as duplicates
        self.put("Term 2/small2.txt", b"same")
        old = time.time() - 3600
        os.utime(self.root / "Term 1/lesson.wav", (old, old))      # the original

    def put(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def test_finds_duplicates_and_keeps_the_original(self):
        r = space.scan_pc([str(self.root)])
        self.assertEqual(len(r.duplicates), 1)
        g = r.duplicates[0]
        self.assertTrue(g.items[0].path.endswith(os.path.join("Term 1", "lesson.wav")))
        self.assertEqual(g.wasted, 300 * KB)

    def test_junk_and_safe_list(self):
        r = space.scan_pc([str(self.root)])
        junk = sorted(os.path.basename(j.path) for j in r.junk)
        self.assertEqual(junk, ["._notes.txt", "__MACOSX"])
        safe = {os.path.basename(i.path) for i in r.safe()}
        self.assertEqual(safe, {"._notes.txt", "__MACOSX", "lesson copy.wav"})
        self.assertEqual(r.safe_bytes(), 100 + 4096 + 300 * KB)

    def test_biggest(self):
        r = space.scan_pc([str(self.root)])
        self.assertTrue(r.biggest_files[0].path.endswith("big.mp4"))
        self.assertEqual(r.biggest_folders[0].path, str(self.root))     # the whole folder first
        self.assertEqual(r.biggest_folders[0].size, r.total)
        self.assertEqual(r.biggest_folders[1].size, 900 * KB + 100 + 8)  # Term 2

    def test_stop_returns_early(self):
        r = space.scan_pc([str(self.root)], should_stop=lambda: True)
        self.assertEqual(r.duplicates, [])


class DriveTimeTests(unittest.TestCase):
    def test_converts_the_utc_instant_regardless_of_the_hosts_timezone(self):
        """modifiedTime is UTC; the result must be that same instant everywhere, including on a
        host whose local timezone is in daylight saving on that date (not just its standard offset)."""
        import calendar
        self.assertEqual(space._drive_time("2026-07-15T12:00:00.000Z"),
                         calendar.timegm((2026, 7, 15, 12, 0, 0, 0, 0, 0)))
        self.assertEqual(space._drive_time("2026-01-15T12:00:00.000Z"),
                         calendar.timegm((2026, 1, 15, 12, 0, 0, 0, 0, 0)))

    def test_bad_or_missing_time_is_zero(self):
        self.assertEqual(space._drive_time(None), 0.0)
        self.assertEqual(space._drive_time("not a time"), 0.0)


class DriveReportTests(unittest.TestCase):
    def test_drive_report(self):
        def f(i, name, parent, size, md5=None, used=None, mime="audio/wav"):
            return {"id": i, "name": name, "parents": [parent], "mimeType": mime, "size": str(size),
                    "quotaBytesUsed": str(used if used is not None else size), "md5Checksum": md5,
                    "modifiedTime": f"2026-11-0{int(i[-1]) % 9 + 1}T10:00:00.000Z"}
        items = [
            {"id": "d1", "name": "EBC", "parents": ["root"], "mimeType": space.FOLDER_MIME},
            {"id": "d2", "name": "__MACOSX", "parents": ["d1"], "mimeType": space.FOLDER_MIME},
            f("f1", "a.wav", "d1", 200 * KB, "m1"),
            f("f2", "a copy.wav", "d1", 200 * KB, "m1"),
            f("f3", "._a.wav", "d2", 4 * KB, "m3"),
            f("f4", "edited.docx", "d1", 100 * KB, "m4", used=5 * 1024 * KB),  # 4.9 MB in old versions
        ]
        r = space.build_drive_report("me@example.com", items, [{"id": "t", "quotaBytesUsed": "777"}],
                                     {"limit": 10, "usage": 5})
        self.assertEqual([g.items[0].key for g in r.duplicates], ["f1"])          # older copy kept
        self.assertEqual([j.path for j in r.junk], ["My Drive/EBC/__MACOSX"])     # one row for the folder
        self.assertEqual([o.key for o in r.old_versions], ["f4"])
        self.assertEqual(r.old_versions[0].size, 5 * 1024 * KB - 100 * KB)
        self.assertEqual(r.trash, 777)
        self.assertEqual(r.biggest_folders[0].path, "My Drive/EBC")
        self.assertEqual({i.key for i in r.safe()}, {"d2", "f2"})


class DeleteOldVersionsTests(unittest.TestCase):
    def deleted(self, revisions):
        """Run delete_old_versions on a fake Drive file; returns (its answer, the deleted ids)."""
        service = mock.MagicMock()
        api = service.revisions.return_value
        api.list.return_value.execute.return_value = {"revisions": revisions}
        n = space.delete_old_versions(service, "f1")
        self.assertIn("keepForever", api.list.call_args.kwargs["fields"])
        return n, [c.kwargs["revisionId"] for c in api.delete.call_args_list]

    def test_removes_old_versions_but_not_the_current_one(self):
        self.assertEqual(self.deleted([{"id": "r1", "keepForever": False}, {"id": "r2"}, {"id": "r3"}]),
                         (2, ["r1", "r2"]))

    def test_versions_marked_keep_forever_stay(self):
        self.assertEqual(self.deleted([{"id": "r1", "keepForever": True}, {"id": "r2", "keepForever": False},
                                       {"id": "r3"}]), (1, ["r2"]))

    def test_nothing_is_removed_when_every_old_version_is_kept_forever(self):
        self.assertEqual(self.deleted([{"id": "r1", "keepForever": True}, {"id": "r2"}]), (0, []))

    def test_a_pinned_current_version_does_not_protect_the_old_ones(self):
        self.assertEqual(self.deleted([{"id": "r1"}, {"id": "r2", "keepForever": True}]), (1, ["r1"]))


if __name__ == "__main__":
    unittest.main()
