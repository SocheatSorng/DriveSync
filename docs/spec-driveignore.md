# Spec Delta: `.driveignore` files — V1

Status: proposed

## Objective
Let people say what not to sync by putting a `.driveignore` file in a synced folder, with the
same rules as a `.gitignore`. This works alongside the skip patterns each synced folder already
has in Settings. For example, a project folder can carry its own rules (`build/`, `*.tmp`,
`!keep.tmp`) without editing Settings on every PC.

## Current behaviour
- Each synced folder has skip patterns (`exclude` in the config, plus `DEFAULT_EXCLUDES`). They use
  `fnmatch` and match either an item's name or its path inside the synced folder.
- They are checked in `drive_sync.Syncer._excluded`, `twoway.TwoWaySyncer._excluded` /
  `_in_skipped`, `twoway.migration_base`, `watcher.is_excluded` and `count_files` in `tray_app`.
- A skipped item isn't synced in either direction. Copies that already exist are left alone on both sides.

## New behaviour
1. **File name**: `.driveignore`. `.gitignore` files are not read.
2. **Rules**: the same as Git's `.gitignore`:
   - blank lines and `#` comments are ignored, and `\#` / `\!` match a literal `#` / `!`
   - trailing spaces are dropped unless escaped
   - `!pattern` brings back something an earlier rule ignored, and the last matching rule wins
   - `pattern/` matches folders only
   - a pattern with a `/` at the start or in the middle is relative to the folder that holds the
     `.driveignore`; one without matches at any depth below it
   - `*`, `?` and `[...]` don't cross `/`; `**/`, `/**` and `/**/` work as in Git
   - Git's rule holds: a file inside an ignored folder can't be brought back with `!`
   - matching ignores case, because Windows paths ignore case
3. **Subfolders**: a `.driveignore` in any folder applies to that folder and everything inside
   it. A deeper file's rules win over a shallower one's, the same as Git.
4. **Skip patterns in Settings**: unchanged. An item is skipped if a Settings pattern **or** the
   `.driveignore` rules skip it. A `!` rule can't bring back something a Settings pattern skips.
5. **The `.driveignore` file is synced** like any other file, unless a Settings pattern or one of
   its own rules skips it.
6. **Where the rules come from**: the `.driveignore` files on this PC. In two-way sync, when a
   folder's `.driveignore` exists only on Drive (for example the first sync on a new PC), it is
   downloaded before anything else in that folder. Its rules then apply to the rest of that
   folder in the same pass, so ignored folders such as `node_modules` are never downloaded.
7. **When rules change**: editing, adding or deleting a `.driveignore` makes the next sync
   recheck that folder and everything inside it.
   - Something newly ignored is left as it is on both sides. Nothing is deleted or trashed.
   - Something no longer ignored is synced as normal.
   - The file watcher also stops reporting changes to ignored paths.
8. Rules are cached per file and reread only when the file's modified time or size changes, so
   a sync never reads one `.driveignore` twice.

## Success criteria
- A new `ignore_rules.py` module answers "is this path ignored?" for a synced folder. Its unit
  tests cover each rule in point 2.
- **Independent check**: a test builds a temporary Git repo with a set of `.gitignore` files and
  paths, and asserts that our answers match `git check-ignore` for every path. The test is
  skipped when `git` isn't installed.
- Upload sync, two-way sync, the migration scan, the watcher and the file count all skip the
  paths that `.driveignore` ignores. Each one has a test with a fake Drive.
- Two-way sync on a "new PC" (the `.driveignore` exists only on Drive) downloads the
  `.driveignore`, then skips the ignored folder. This has its own test.
- Changing a `.driveignore` rechecks its folder (test), and newly ignored items are never
  trashed or deleted (test).
- The README explains `.driveignore` with an example. The docs-drift test covers the file name.
- `ruff` passes, all tests pass and `build.ps1` succeeds.

## Boundaries
- Always: tests only use temporary folders and a fake Drive, never real accounts or folders.
- Ask first: adding a dependency. The plan is to write the matcher ourselves, about 150 lines,
  checked against `git check-ignore`, rather than add `pathspec`.
- Never: delete or trash anything because a rule changed.

## Out of scope (deferred)
- Reading `.gitignore`. You chose `.driveignore` only.
- A Settings screen that edits `.driveignore` or shows which rule skipped a file. That can come
  later if it's wanted.
- Rules that apply to every synced folder at once, such as a global ignore file. Settings
  patterns already cover that.

## Open questions
- None for now. Decisions made: the file is `.driveignore`, subfolders count like Git, and the
  file itself is synced.
