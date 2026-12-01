"""Tests for recent changes "jumping the queue": a long full check steps aside between files so
changes made meanwhile sync within seconds, then carries on where it was (it doesn't start over).
Run:  python -m unittest test_jump_queue -v
"""
import json
import os
import queue
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import tray_app
from drive_sync import DEFAULT_EXCLUDES, Syncer, sync_folder
from test_drive_sync import FakeDrive as OneWayFakeDrive
from test_twoway import FakeDrive as TwoWayFakeDrive
from test_twoway import local_tree
from twoway import TwoWaySyncer
from watcher import ChangeTracker


def write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    time.sleep(0.01)  # make sure the modified time changes
    p.write_text(text)


def after(n: int):
    """should_yield that asks to step aside once n items have been looked at."""
    seen = {"n": 0}

    def should_yield():
        seen["n"] += 1
        return seen["n"] > n
    return should_yield


class TwoWayFullCheckStepsAside(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pc = Path(self.tmp.name) / "pc"
        self.pc.mkdir()
        self.state = Path(self.tmp.name) / "state.2way.json"
        self.drive = TwoWayFakeDrive()
        for d in ("A", "B", "C"):
            for i in range(3):
                write(self.pc, f"{d}/f{i}.txt", f"{d}{i}")
        self.run_sync()                      # in sync on both sides

    def syncer(self):
        return TwoWaySyncer(self.drive, self.pc, "root", excludes=DEFAULT_EXCLUDES, state_path=self.state,
                            recycle=lambda p: shutil.rmtree(p) if os.path.isdir(p) else os.remove(p))

    def run_sync(self, **kw):
        return self.syncer().run(**kw)

    def test_steps_aside_then_carries_on_without_starting_over(self):
        for d in ("A", "B", "C"):
            write(self.pc, f"{d}/f0.txt", f"{d} edited")
        first = self.run_sync(should_yield=after(5))
        self.assertTrue(first.get("partial"))
        done = first["done_dirs"]
        self.assertIn("A", done)                         # A was finished before stepping aside
        self.assertNotIn("", done)                       # the whole folder isn't
        self.drive.listed.clear()
        second = self.run_sync(resume=done, should_yield=lambda: False)
        self.assertFalse(second.get("partial"))
        self.assertNotIn(self.drive.find("A"), self.drive.listed)   # not looked at again
        self.assertEqual(local_tree(self.pc), self.drive.tree())
        self.assertEqual(self.drive.tree()["C/f0.txt"], "C edited")
        self.assertEqual(self.run_sync()["uploaded"] + self.run_sync()["updated"], 0)

    def test_a_move_across_the_step_aside_is_still_a_move(self):
        """Renamed from A to C on this PC: its old place (A) is looked at before stepping aside and
        its new place (C) after. It must be moved on Drive, not trashed and uploaded again."""
        (self.pc / "A/f1.txt").rename(self.pc / "C/moved.txt")
        first = self.run_sync(should_yield=after(5))
        self.assertTrue(first.get("partial"))
        self.assertEqual(first["trashed"], 0)            # nothing trashed while half-way
        second = self.run_sync(resume=first["done_dirs"], should_yield=lambda: False)
        self.assertEqual((second["moved"], second["uploaded"], second["trashed"]), (1, 0, 0))
        self.assertEqual(local_tree(self.pc), self.drive.tree())

    def test_a_quick_sync_in_between_is_kept(self):
        first = self.run_sync(should_yield=after(2))
        write(self.pc, "A/f2.txt", "saved during the full check")   # A already looked at
        s = self.syncer()
        s.run(targets=s.targets_for([str(self.pc / "A/f2.txt")]))   # the change jumps the queue
        self.assertEqual(self.drive.tree()["A/f2.txt"], "saved during the full check")
        self.run_sync(resume=first["done_dirs"], should_yield=lambda: False)
        self.assertEqual(local_tree(self.pc), self.drive.tree())

    def test_quick_syncs_never_step_aside(self):
        write(self.pc, "B/f1.txt", "edited")
        s = self.syncer()
        stats = s.run(targets={"B"}, should_yield=lambda: True)
        self.assertFalse(stats.get("partial"))
        self.assertEqual(stats["updated"], 1)

    def test_sync_folder_reports_a_partial_full_check(self):
        with mock.patch("drive_sync.APP_DIR", Path(self.tmp.name)):
            stats = sync_folder(self.drive, str(self.pc), drive_folder_id="root", mode="two_way",
                                should_yield=after(2))
            self.assertEqual(stats["scope"], "partial")
            stats = sync_folder(self.drive, str(self.pc), drive_folder_id="root", mode="two_way",
                                resume=stats["done_dirs"])
            self.assertEqual(stats["scope"], "full")


class OneWayFullCheckStepsAside(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "src"
        self.state = Path(self.tmp.name) / "state.json"
        for d in ("A", "B", "C"):
            for i in range(3):
                write(self.root, f"{d}/f{i}.txt", f"{d}{i}")
        self.drive = OneWayFakeDrive()

    def run_sync(self, **kw):
        self.drive.calls.clear()
        return Syncer(self.drive, self.root, "root", excludes=DEFAULT_EXCLUDES, delete=True,
                      state_path=self.state).run(**kw)

    def test_steps_aside_then_carries_on(self):
        first = self.run_sync(should_yield=after(5))
        self.assertTrue(first.get("partial"))
        self.assertIn("A", first["done_dirs"])
        self.run_sync(resume=first["done_dirs"], should_yield=lambda: False)
        self.assertEqual(len([k for k in self.drive.tree() if k.endswith(".txt")]), 9)
        # Checksums of the files looked at before stepping aside are kept (not worked out again).
        cache = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(len(cache), 9)
        self.assertEqual(self.run_sync()["uploaded"], 0)

    def test_a_move_across_the_step_aside_is_still_a_move(self):
        self.run_sync()
        (self.root / "A/f1.txt").rename(self.root / "C/moved.txt")
        first = self.run_sync(should_yield=after(5))
        self.assertEqual(first["trashed"], 0)
        second = self.run_sync(resume=first["done_dirs"])
        self.assertEqual((second["moved"], second["uploaded"], second["trashed"]), (1, 0, 0))


# ------------------------------------------------------------------------ the app
EMAIL = "teacher@example.com"
A = {"local": r"C:\A", "account": EMAIL, "mode": "two_way"}
B = {"local": r"C:\B", "account": EMAIL, "mode": "two_way"}
UP = {"local": r"C:\Up", "account": EMAIL, "mode": "upload"}


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.config = self.dir / "config.json"
        self.creds = self.dir / "credentials.json"
        self.creds.write_text("{}", encoding="utf-8")
        for name, value in (("CONFIG_PATH", self.config), ("CREDS_PATH", self.creds),
                            ("SYNC_STATE_PATH", self.dir / "sync_state.json")):
            p = mock.patch.object(tray_app, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(tray_app.accounts, "list_accounts", lambda: [EMAIL])
        p.start()
        self.addCleanup(p.stop)
        self.write_config([A, B])

    def write_config(self, folders):
        self.config.write_text(json.dumps({"folders": folders}), encoding="utf-8")

    def app(self):
        app = tray_app.App.__new__(tray_app.App)
        app.sync_state = app._load_sync_state()
        app.change_tokens = app.sync_state["tokens"]
        app.change_tokens[EMAIL] = "1"
        app.changes = ChangeTracker()
        app.drive_marked = set()
        app.needs_signin = set()
        app.drives = {EMAIL: object()}
        app.cfg = app.load_config()
        app.stopping = threading.Event()
        app.wake = threading.Event()
        app.ui = queue.Queue()
        app.paused = False
        app.metered_held = False
        app.full_round = None
        app.next_poll = float("inf")
        app._full_reset = {}
        app.watcher = mock.Mock(watched=1)
        app.remote_ids, app.storage_full, app._full_notified = {}, {}, frozenset()
        app.progress, app.file_lines, app.menu_file_lines = None, [], []
        app.states, app.detail = [], ""
        app.set_state = lambda state, status, detail="": app.states.append((state, status, detail))
        app.notify = lambda msg: None
        app._record = lambda entry: None
        app._update_quota = lambda email, drive: None
        app._migrate_legacy_token = lambda: None
        return app

    def key(self, f):
        return tray_app.App.folder_key(f, [EMAIL])

    def round(self, app, yield_in=None, during=None, part1=None, **kwargs):
        """Run one sync round with a fake engine; returns [(folder, what it was asked)].
        during(local, kw): called while a folder syncs. part1: extra stats of the stepped-aside part."""
        calls = []

        def fake_sync(drive, local, **kw):
            calls.append((local, kw))
            if during:
                during(local, kw)
            if local == yield_in and kw.get("should_yield") and not kw.get("resume"):
                return {"scope": "partial", "done_dirs": {"Done", "Other"}, **(part1 or {})}
            return {"scope": "quick" if kw.get("quick") else "full"}

        with mock.patch.object(tray_app, "sync_folder", fake_sync), \
                mock.patch.object(tray_app, "count_files", lambda *_a, **_k: (0, 0)):
            app._sync_all(**kwargs)
        return calls

    def test_a_full_check_that_steps_aside_is_finished_afterwards(self):
        app = self.app()
        calls = self.round(app, yield_in=A["local"], trigger="manual", full=True, scan=True)
        self.assertEqual([c[0] for c in calls], [A["local"]])     # B waits: changes go first
        self.assertIsNotNone(app.full_round)
        self.assertNotIn(self.app_key(A), app.sync_state["last_full"])
        # Resumed: A carries on from where it was, B gets its full check (it was "Sync now").
        calls = self.round(app, trigger="scheduled", scan=True)
        self.assertEqual([c[0] for c in calls], [A["local"], B["local"]])
        self.assertEqual(calls[0][1]["resume"], {"Done", "Other"})
        self.assertIsNone(calls[1][1]["quick"])                   # B: every file, as asked
        self.assertIsNone(app.full_round)
        self.assertIn(self.app_key(A), app.sync_state["last_full"])

    def app_key(self, f):
        return tray_app.App._state_key(self.key(f))

    def test_sync_now_checks_every_file_of_two_way_folders(self):
        """Bug: "Sync now" asked for every file, but the flag was overwritten (by the storage-full
        list) before it was used, so two-way folders checked only what changed."""
        app = self.app()
        for f in (A, B):
            app.sync_state["last_full"][self.app_key(f)] = time.time()   # fully checked just now
        calls = self.round(app, trigger="manual", full=True, scan=True)
        self.assertEqual([c[1]["quick"] for c in calls], [None, None])
        calls = self.round(app, trigger="scheduled", scan=True)
        self.assertTrue(all(c[1]["quick"] for c in calls))              # the timer: only what changed

    def test_a_change_waiting_in_a_finished_part_is_not_forgotten(self):
        app = self.app()
        self.round(app, yield_in=A["local"], trigger="scheduled", scan=True)
        app.changes.mark(self.key(A), paths=[r"C:\A\Done\new.txt"])       # not settled yet
        self.round(app, trigger="scheduled", scan=True)                     # carries on A
        self.assertEqual(app.changes.take_paths(self.key(A)), {r"C:\A\Done\new.txt"})

    def test_a_round_that_cannot_start_is_dropped(self):
        """No credentials any more: the stepped-aside check is dropped, not retried in a tight loop."""
        app = self.app()
        self.round(app, yield_in=A["local"], trigger="scheduled", scan=True)
        self.creds.unlink()
        self.round(app, trigger="scheduled", scan=True)
        self.assertIsNone(app.full_round)

    def test_not_up_to_date_while_a_check_of_every_file_waits(self):
        app = self.app()
        self.round(app, yield_in=A["local"], trigger="scheduled", scan=True)
        self.round(app, only={self.key(B)}, trigger="changes")
        self.assertIn("Checking all files", app.states[-1][1])

    # -- security review fixes ------------------------------------------------------------
    def in_round(self, app, **round_kw):
        """A check of every folder that stepped aside in A (A finished "Done" and "Other")."""
        self.round(app, yield_in=A["local"], trigger="scheduled", full=True, scan=True, **round_kw)
        self.assertIsNotNone(app.full_round)

    def test_review1_a_change_in_an_overdue_folder_stays_quick(self):
        """Finding 1: a change sync of a folder whose weekly check is due turned into a check of every
        file that couldn't step aside."""
        app = self.app()
        app.sync_state["last_full"][self.app_key(A)] = time.time() - 30 * 86400
        self.in_round(app)
        app.changes.mark(self.key(A), paths=[A["local"] + "\\Done\\x.txt"])
        calls = self.round(app, only={self.key(A)}, trigger="changes")
        self.assertIsNotNone(calls[0][1]["quick"])                    # only what changed
        self.assertIsNotNone(app.full_round)                          # the check still carries on

    def test_review1_never_checked_folder_hands_its_change_to_the_check(self):
        app = self.app()                                              # A never fully checked
        self.in_round(app)
        app.changes.mark(self.key(A), paths=[A["local"] + "\\Done\\x.txt"])
        calls = self.round(app, only={self.key(A)}, trigger="changes")
        self.assertEqual(calls, [])                                   # no second check of every file
        self.assertEqual(app.full_round["done"][self.key(A)], {"Other"})   # "Done" is looked at again

    def test_review1_drive_change_in_never_checked_folder_rechecks_it_all(self):
        app = self.app()
        self.in_round(app)
        app.sync_state["pending"][self.app_key(A)] = ["changed-on-drive"]
        app.changes.mark(self.key(A), settle=0)
        self.round(app, only={self.key(A)}, trigger="drive")
        self.assertNotIn(self.key(A), app.full_round["done"])        # where it is isn't known: all of A

    def test_review2_drive_changes_found_during_the_check_are_kept(self):
        """Finding 2: ids found by a poll during the check were wiped when it ended."""
        app = self.app()
        k = self.app_key(A)
        app.sync_state["pending"][k] = ["before"]

        def poll_during(local, kw):
            if local == A["local"]:
                app.sync_state["pending"][k] = sorted(set(app.sync_state["pending"].get(k, ())) | {"late"})
        self.round(app, trigger="scheduled", full=True, scan=True, during=poll_during)
        self.assertEqual(app.sync_state["pending"][k], ["late"])

    def test_review2_kept_across_a_step_aside_too(self):
        app = self.app()
        k = self.app_key(A)
        app.sync_state["pending"][k] = ["before"]

        def poll_during(local, kw):
            if local == A["local"] and not kw.get("resume"):
                app.sync_state["pending"][k] = sorted(set(app.sync_state["pending"].get(k, ())) | {"late"})
        self.in_round(app, during=poll_during)
        self.round(app, trigger="scheduled", scan=True)              # carries on and finishes A
        self.assertEqual(app.sync_state["pending"][k], ["late"])

    def test_review3_problems_before_the_step_aside_are_reported(self):
        app = self.app()
        self.in_round(app, part1={"errors": 1})
        self.round(app, trigger="scheduled", scan=True)
        self.assertEqual(app.states[-1][0], "error")
        self.assertIn("1 problem", app.states[-1][1])

    def test_review3_a_lost_place_in_the_change_list_during_a_check_is_not_hidden(self):
        """Finding 3b: Google's change list restarted mid-check: the check must not record "every file
        checked", since changes in folders it had already looked at are unknown."""
        app = self.app()
        k = self.app_key(A)

        def reset_during(local, kw):
            if local == A["local"]:
                app._forget_full(k)
        self.round(app, trigger="scheduled", full=True, scan=True, during=reset_during)
        self.assertNotIn(k, app.sync_state["last_full"])
        self.round(app, trigger="scheduled", full=True, scan=True)  # the next check counts
        self.assertIn(k, app.sync_state["last_full"])

    def test_change_syncs_never_step_aside(self):
        app = self.app()
        calls = self.round(app, only={self.key(A)}, trigger="changes")
        self.assertIsNone(calls[0][1].get("should_yield"))

    def test_full_checks_can_step_aside(self):
        app = self.app()
        calls = self.round(app, trigger="scheduled", full=True, scan=True)
        self.assertTrue(all(callable(c[1].get("should_yield")) for c in calls))

    def test_step_aside_when_a_change_has_settled(self):
        app = self.app()
        should_yield = app._yield_check(current=self.key(A), one_way=False)
        self.assertFalse(should_yield())
        app.changes.mark(self.key(B), settle=0)
        self.assertTrue(should_yield())

    def test_a_change_to_the_upload_only_folder_being_checked_waits(self):
        """An upload-only folder's change sync is itself a look at every file: stepping aside for
        it would just start the same work over."""
        app = self.app()
        should_yield = app._yield_check(current=self.key(UP), one_way=True)
        app.changes.mark(self.key(UP), settle=0)
        self.assertFalse(should_yield())
        app.changes.mark(self.key(B), settle=0)
        self.assertTrue(should_yield())

    def test_drive_is_asked_for_changes_during_a_long_full_check(self):
        app = self.app()
        polled = []
        app._poll_drive = lambda: polled.append(1)
        app._poll_interval = lambda: 60
        app.next_poll = 0
        should_yield = app._yield_check(current=self.key(A), one_way=False)
        should_yield()
        should_yield()                                   # not again until the next poll is due
        self.assertEqual(polled, [1])

    def test_worker_runs_waiting_changes_before_carrying_on(self):
        app = self.app()
        app.full_round = {"remaining": {self.key(A)}, "done": {}, "full": False, "trigger": "scheduled"}
        app.force_full = app.resume_full = False
        now = time.monotonic()
        self.assertEqual(app._next_round(now, next_full=now + 900), "full")    # nothing waiting: carry on
        app.changes.mark(self.key(B), settle=0)
        self.assertEqual(app._next_round(now + 1, next_full=now + 900), "changes")
        app.force_full = True                            # "Sync now" still starts a full check at once
        self.assertEqual(app._next_round(now + 1, next_full=now + 900), "full")

    def test_worker_without_a_round_in_progress(self):
        app = self.app()
        app.force_full = app.resume_full = False
        now = time.monotonic()
        self.assertEqual(app._next_round(now, next_full=now + 900), "changes")
        self.assertEqual(app._next_round(now + 901, next_full=now + 900), "full")


if __name__ == "__main__":
    unittest.main()
