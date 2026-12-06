# Spec Delta: "Don't sync" from File Explorer's right-click menu — V1

Status: proposed
Builds on: [spec-driveignore.md](spec-driveignore.md)

## Objective
Let people pick one or many files and folders in File Explorer, right-click, and choose
**Don't sync (Drive Sync)**. After one confirmation, every picked item gets a rule in a
`.driveignore`. Writing rules by hand keeps working exactly as before.

## Decisions (made with the user)
- **Where:** in Explorer's right-click menu, for files and folders. On Windows 10 it's in the
  menu itself; on Windows 11 it's under **Show more options**.
- **Which file:** the `.driveignore` in the picked item's own folder. It is created if it
  doesn't exist yet.
- **Confirm:** a small window lists the picked items and the exact lines it will add, with
  **Add** and **Cancel**.
- **Drive copy:** left alone. Ignoring never deletes anything, the same as editing
  `.driveignore` by hand.

## New behaviour
1. **Menu entry.** Setup adds per-user registry keys, with no admin rights needed:
   `HKCU\Software\Classes\*\shell\DriveSyncIgnore` (files) and
   `HKCU\Software\Classes\Directory\shell\DriveSyncIgnore` (folders).
   - The text is "Don't sync (Drive Sync)", with the app's icon.
   - The command is `"<app>\DriveSync.exe" --ignore "%1"`.
   - `MultiSelectModel=Player`, so selecting more than 15 items still shows the entry.
   - Uninstall removes the keys. The portable `DriveSync.exe` and copies run from source add no
     menu entry.
2. **Many items, one window.** Windows starts `DriveSync.exe --ignore <path>` once for each
   picked item.
   - Each start writes its path to a request file in `%LOCALAPPDATA%\DriveSync\ignore-requests\`
     and exits right away. Only one copy of the app ever runs.
   - The running app collects the requests until none has arrived for about 0.7 s, then shows
     **one** confirm window for all of them.
   - If the app isn't running, the first start becomes the app (in the tray) and handles the
     requests itself.
3. **The rule written:**
   - `/name` for a file and `/name/` for a folder, so it matches exactly that item only.
   - Wildcards and special characters in the name (`* ? [ \`, a leading `!` or `#`, trailing
     spaces) are escaped, so they match literally.
   - Lines are added at the end of the file. Everything already in it is kept as it is, and a
     missing final newline is added first.
   - The file is written to a temporary file first, then moved into place.
4. **Checked before writing.** Each of these is listed in the window with a reason, and gets no
   rule:
   - not inside any synced folder;
   - the synced folder itself;
   - a `.driveignore` file;
   - something already skipped, whether by a `.driveignore` rule or a Settings pattern.

   If nothing is left to add, the window just says why, with an **OK** button.
5. **After Add:** the next sync uses the new rules right away. Items that are already on Drive
   stay there, and the window says so in one line.

## Success criteria
- **Escaping round trip:** for names with `[ ] * ? ! # \`, spaces, a trailing space (where
  Windows allows it) and non-Latin letters, the line we write makes `IgnoreRules` ignore exactly
  that item and not a same-named item in a subfolder. Checked against `git check-ignore` too.
- **Writing:** a file without a final newline, a file with a BOM and CRLF lines, and a missing
  file are each handled correctly, and existing lines are never changed. Each has a test.
- **Batching:** requests that arrive close together give one window; a request after the quiet
  time starts a new batch; request files are removed once handled. Tested with a fake clock.
- **Checks:** each case in point 4 gets the right reason (test).
- **Installer:** `installer.iss` holds both registry keys, with removal on uninstall. A test
  checks this, and the README's quoted menu text matches the code.
- **UI pass:** the confirm window gets a UI-designer pass in light and dark mode.
- **Security review:** a review of the registry entries, the `--ignore` argument handling and the
  file writing, with every must-fix item fixed.
- `ruff`, all tests and `build.ps1` pass.

## Boundaries
- Always: tests only use temporary folders and never write to the real registry. The registry
  part is checked by reading `installer.iss`.
- Ask first: anything touching `HKLM` (not needed: per-user keys only).
- Never: delete or trash anything, or run a sync with paths from the command line other than
  through this check.

## Out of scope (deferred)
- A Windows 11 top-level menu entry (needs a packaged shell extension).
- Showing the entry only inside synced folders (Explorer's `AppliesTo` filters can't follow the
  app's settings without rewriting the registry each time they change).
- "Sync again" (removing a rule) from the right-click menu.
- Moving the Drive copy to Drive trash.

## Open questions
- None. You'll test the menu on your PC with the installed build, since Setup is what adds it.
