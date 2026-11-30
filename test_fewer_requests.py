"""Tests for a cheaper check of every file: Drive is asked about up to 50 folders per request, and
the check runs weekly by default (a setting: daily, weekly, monthly or never).
Run:  python -m unittest test_fewer_requests -v
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import twoway
import ui_model
from drive_sync import DEFAULT_EXCLUDES
from test_jump_queue import write
from test_twoway import FakeDrive, local_tree
from twoway import TwoWaySyncer


class CountingDrive(FakeDrive):
    """A fake Drive that can list many folders in one request, like the real one, and counts requests."""

    def __init__(self):
        super().__init__()
        self.requests = 0

    def list_children(self, fid):
        self.requests += 1
        return super().list_children(fid)

    def list_children_of(self, ids):
        assert len(ids) <= 50, "Google allows about 50 folders per request"
        self.requests += 1
        return [{**c, "parents": [f]} for f in ids for c in FakeDrive.list_children(self, f)]


class BatchedListing(unittest.TestCase):
    FOLDERS = 120

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pc = Path(self.tmp.name) / "pc"
        self.pc.mkdir()
        self.state = Path(self.tmp.name) / "state.2way.json"
        self.drive = CountingDrive()
        for i in range(self.FOLDERS):
            (self.pc / f"F{i:03}" / "sub").mkdir(parents=True)
            (self.pc / f"F{i:03}" / "a.txt").write_text(f"a{i}")
        self.sync()                                   # first sync: both sides the same

    def sync(self, **kw):
        return TwoWaySyncer(self.drive, self.pc, "root", excludes=DEFAULT_EXCLUDES, state_path=self.state,
                            recycle=lambda p: shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)).run(**kw)

    def test_far_fewer_requests_than_folders(self):
        self.drive.requests = 0
        s = self.sync()
        folders = 2 * self.FOLDERS + 1
        self.assertLessEqual(self.drive.requests, folders // 50 + 5)   # was one request per folder
        self.assertEqual(s["unchanged"], self.FOLDERS)

    def test_same_result_as_one_folder_at_a_time(self):
        self.drive.web_edit("F010/a.txt", "edited on Drive")
        self.drive.web_add("F099/sub", "new.txt", "new on Drive")
        write(self.pc, "F050/a.txt", "edited on PC")
        write(self.pc, "F120/b.txt", "new folder on PC")
        self.sync()
        self.assertEqual(local_tree(self.pc), self.drive.tree())
        self.assertEqual((self.pc / "F010/a.txt").read_text(), "edited on Drive")
        self.assertEqual(self.drive.tree()["F050/a.txt"], "edited on PC")

    def test_an_old_listing_is_asked_for_again(self):
        """A listing fetched ahead of time is only used while fresh: a slow check (big uploads in
        between) must not act on what a folder held minutes ago."""
        real = self.drive.list_children_of

        def then_add(ids):
            got = real(ids)
            if not hasattr(self, "added"):                     # once, right after the first batch
                self.added = self.drive.web_add("F030", "late.txt", "added after F030 was fetched")
            return got
        self.drive.list_children_of = then_add
        with mock.patch.object(twoway, "LISTING_FRESH", -1):    # every listing fetched ahead is old
            self.sync()
        self.assertEqual((self.pc / "F030/late.txt").read_text(), "added after F030 was fetched")

    def test_a_fresh_listing_is_used(self):
        real = self.drive.list_children_of
        calls = []
        self.drive.list_children_of = lambda ids: (calls.append(ids), real(ids))[1]
        self.sync()
        listed = [i for batch in calls for i in batch]
        self.assertEqual(len(listed), len(set(listed)))          # no folder asked about twice

    def test_carrying_on_skips_finished_folders_in_batches_too(self):
        n = {"i": 0}

        def should_yield():
            n["i"] += 1
            return n["i"] > 60
        first = self.sync(should_yield=should_yield)
        self.drive.listed.clear()
        self.sync(resume=first["done_dirs"])
        finished = {self.drive.find(d) for d in first["done_dirs"] if d}
        self.assertFalse(finished & set(self.drive.listed))   # not asked for again


class SettingsMenu(unittest.TestCase):
    DEFAULTS = {"interval_minutes": 15, "drive_poll_seconds": 10, "speed_limit_kbps": 0, "folders": []}

    def test_shows_weekly_when_not_set(self):
        self.assertEqual(ui_model.option_labels(self.DEFAULTS).full_check, "Once a week")
        self.assertEqual(list(ui_model.FULL_CHECKS), ["Once a day", "Once a week", "Once a month", "Never"])

    def test_saves_the_choice(self):
        o = ui_model.option_labels(self.DEFAULTS)
        cfg = ui_model.options_cfg(self.DEFAULTS, interval=o.interval, poll=o.poll, limit=o.limit,
                                   priority=o.priority, watch=o.watch, notify=o.notify, metered=o.metered,
                                   auto_update=o.auto_update, full_check="Never")
        self.assertEqual(cfg["full_check_days"], 0)
        self.assertEqual(ui_model.option_labels(cfg).full_check, "Never")

    def test_a_value_not_in_the_menu_still_shows(self):
        o = ui_model.option_labels({**self.DEFAULTS, "full_check_days": 3})
        self.assertEqual(o.full_check, "Every 3 days")
        self.assertEqual(o.full_checks[0], "Every 3 days")


if __name__ == "__main__":
    unittest.main()
