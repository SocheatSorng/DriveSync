# Plan: sync changes in parallel with the full check

## Goal

A change made while a full check is running syncs within seconds, even when the full
check is busy with one big transfer (for example a 5 GB upload) in **another** folder.

**Out of scope:** a change in the **same** folder as that big transfer still waits for the
transfer to finish. Two syncs must never work on one folder at the same time, because they
would overwrite each other's saved state.

## Design

Two workers instead of one:

| Worker | Does |
|---|---|
| **Full worker** (today's worker) | Startup check, the timer's check, "Sync now", and carrying on a check that stepped aside |
| **Change worker** (new) | Asks Google for Drive changes every 10 s, and syncs folders whose changes have settled |

1. **One lock per folder.** Every sync of a folder holds that folder's lock.
   - If the change worker finds the folder busy, it doesn't wait there. It marks the change
     again a couple of seconds later and gets on with the other folders.
   - If the full worker is checking that folder, it steps aside between files (the existing
     step-aside), lets the change worker sync the change, then carries on.
2. **Step-aside only for the folder being checked.** A change in another folder no longer
   stops the full check: the change worker syncs it alongside.
3. **One Google connection per worker.** The Google client library isn't safe to share
   between threads, and each connection carries per-sync settings (`on_transfer`,
   `quota_free`).
4. **A lock around the saved sync state** (`sync_state`: Drive change tokens, pending ids,
   when each folder was last fully checked). Both workers read and write it.
5. **Status and progress:**
   - While a change sync runs, the window and tray show it. Afterwards they go back to
     the full check's progress.
   - "Up to date" is shown only once both workers are done.
   - The tray light keeps spinning while either worker is syncing.
   - The self-updater waits until both are idle.
6. **Pause, quit and metered connections stop both workers.** Each one checks the same flags.

## Already safe for two threads

The file-change tracker, Activity storage, the resumable-upload store, the speed limiter
and logging all have their own locks.

## Steps (a test first for each)

1. Per-folder locks, plus a helper that runs one folder's sync under its lock.
2. A change worker thread doing the change branch and Drive polling. The full worker keeps
   full rounds only.
3. Step-aside only for the current folder, and a handoff so the full worker doesn't grab
   the lock back before the change worker has run.
4. One Drive connection per worker, and a lock around `sync_state`.
5. Status, progress, tray light and updater aware of both workers.
6. Lint, the full test suite and a build. Then a security review (this changes what can
   run at the same time as trashing files), and a test by you in the real app.
