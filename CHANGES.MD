# jedXIP 27.0 – changes

Files (copy over the same names in your project):
`jedXIP.py`, `jedXIP_logic.py`, `setup.py`, `jedXIP.spec`, and the new `version_info.txt`.
The version now lives in one place: `APP_VERSION = "27.0"` in `jedXIP_logic.py` (shown in the sidebar and About window;
`version_info.txt` gives jedXIP.exe the same file version).

## New: more useful

- **Add files to an open archive** (toolbar *Add*, or drop files on the window and answer Yes). Goes into the folder you are looking at; same names are replaced.
- **Delete from an archive** (toolbar *Delete* / Delete key / right-click).
- **Test archive**: checks every file's CRC without writing anything.
- **Search box** (Ctrl+F): finds files anywhere in the archive, Esc clears it.
- **Cancel button** for long jobs. Cancelling never damages an existing archive.
- **Password-protected archives**: asks for the password (once per archive) when extracting, previewing or testing.
- **Info panel** in the sidebar (name, items, size, packed size and % saved) and folder sizes in the list.
- **Drop an .xip / .xar on the window to open it** (before it was treated as a file to compress).
- **Extract Here** now extracts into a folder named after the archive, next to it; after extracting you can open the folder.
- **Keyboard**: Ctrl+O / N / E, Ctrl+Shift+E (extract selected), Ctrl+Shift+A (add), Ctrl+A, Enter, Backspace (up), Delete, F5.
- **Explorer integration** (`setup.py`): double-click opens jedXIP, right-click an archive for *Extract here with jedXIP*, right-click a file or folder for *Add to jedXIP archive*. Works for the current user with no administrator (use `--all-users` for everyone, `--exe` to point at a built jedXIP.exe).
- Window size and last folder are remembered; recent list holds 8 files and has *Clear list*.
- Already-compressed files (jpg, mp4, zip, docx, ...) are stored instead of re-compressed: faster archives.
- Empty folders are kept; two items with the same name no longer overwrite each other (`name (2)`).
- Clearer errors: an Apple XAR/XIP package, an empty file or a damaged archive each get their own message.

## Bugs fixed

- **Extracting a folder extracted nothing** (only an empty folder). Selecting a folder now extracts everything inside it, also for *Compress Selected* and Preview.
- **A new archive was never opened after creating it** (the open ran while the task was still "in progress" and was ignored).
- **App could freeze on "in progress" forever** when a task crashed (disk full, access denied, wrong password). Errors are now always reported.
- **Progress bar lag and leaks**: it handled one message per 100 ms and left old messages for the next job. Now the queue is drained and renewed per job.
- **Icons and settings missing when started from Explorer or the built .exe**: they were loaded from the current folder. Icons now load from the app folder / PyInstaller bundle, settings go to `%APPDATA%\jedXIP\config.json`.
- **Tooltips never showed** (a Tk error on hover). **Row hover highlight** never worked. Both fixed.
- **Archive could be left half-written** if creating failed or was cancelled; archives are now written to a temp file and only replace the old one when finished. An archive saved inside the folder being archived no longer includes itself.
- **Sizes**: 1024 B showed as "1024.0" with no unit; now `1.0 KB`, and small files show `B`.
- **Preview** no longer freezes the window on big files and works for password-protected files.
- Folders are sorted before files; the archive listing is looked up with an index (was slow on big archives).
- Extracted files keep their original modification time; free disk space is checked before extracting.
- `setup.py` no longer needs administrator by default, points to jedXIP.exe (no console window), makes double-click work, and on uninstall only removes `.xip` / `.xar` if they still point to jedXIP.
- `.xap` typo in the logic file header corrected (`.xip` / `.xar`).

## Notes

- I could not run the GUI here (no Tk on my side). The logic module is covered by tests (create, folder extract, add, delete, test, cancel, passwords, duplicates), and the GUI methods were run against a stubbed Tk with real threads and archives. Please click through it once on Windows: open, drag and drop, search, add / delete, password file, right-click menus after `python setup.py install`.
- Explorer starts one jedXIP per selected item, so the *Add to jedXIP archive* entry is set to single selection only.
- Windows 11 puts the new entries under *Show more options* (or Shift + right-click).
- Encrypted archives can be read but not changed or created (the Python zip library cannot write encryption).
- Build: `pyinstaller jedXIP.spec` (needs `jedXIP.ico` and the PNG icons next to it). The spec now also bundles the drag and drop files of `tkinterdnd2`.

jedXIP 27.0 – changes

Files (copy over the same names in your project): jedXIP.py, jedXIP_logic.py, setup.py, version_info.txt, and this file. jedXIP.spec is unchanged. The version lives in one place: APP_VERSION = "27.0" in jedXIP_logic.py.

New: .jed support (your own zip format)
.jed is now a native archive type next to .xip and .xar: open, create, add, delete, test, extract, preview, drag and drop.
A .jed file is a normal ZIP container with a jedXIP marker in the ZIP comment, so any ZIP tool can still open it (rename to .zip). The marker is kept when you add or delete files.
The save dialog remembers the format you used last (.jed, .xip or .xar) and offers it first; Explorer's Add to jedXIP archive uses it too.
The sidebar has a new FORMAT line.
python setup.py install now registers .jed as well (double-click, Extract here with jedXIP).
Bugs fixed
Files dated before 1980 (or with a broken date) made creating an archive crash. They are now stored with the nearest valid date.
Two folders with the same name (e.g. a from two places) were merged into one and their files renamed (2). Now the second folder becomes a (2) as a whole.
Adding a folder that already exists in the archive created duplicate folder entries.
Archiving a drive root (C:\) produced a broken ./ folder name.
Unsupported encryption (AES) or compression gave a vague "Unexpected error"; it now says what is wrong (Test, Extract, Preview).
Test now reports disk read errors instead of an unexpected error.
Double-clicking empty space in the list opened whatever was selected before.
Hover colour hid the selection colour on the row under the mouse.
Preview of a file still open in another program failed (file locked); each preview now gets its own temp folder.
Opening an .exe / .bat / .ps1 / script from an archive now asks first.
A folder called v1.2 was suggested as v1.xip; the dot is no longer treated as an extension.
Closing the window during a task could leave a .part file behind; it now asks, cancels and waits for the task to clean up.
The window could open off screen after a monitor change (saved position); only the size is saved now.
After Add / Delete the result message was overwritten by the file count; it stays visible now.
Right-click menu could stay open on Windows when clicking elsewhere (now released properly).
1 MB - 1 byte showed as "1024.0 KB"; now "1.0 MB".
setup.py --exe with no path crashed with a traceback; it now explains what is missing.
Notes
I could not run the GUI here (no Tk on my side). The logic module was tested (.jed create/add/delete/extract, 1970-dated file, same-name folders, duplicate folder, marker kept, format sizes) and the GUI and setup files compile. Please click through once on Windows: open a .jed, create one, drag and drop, search, add / delete, double-click empty space, close during a task, right-click menus after python setup.py install.
Encrypted archives can still be read but not changed or created (the Python zip library cannot write encryption).
Build: pyinstaller jedXIP.spec (needs jedXIP.ico and the PNG icons next to it).