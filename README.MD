# jedXIP

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-27.0-brightgreen)](CHANGES.MD)
[![Platform](https://img.shields.io/badge/platform-Windows-blue)](#)

**jedXIP** is a lightweight archive manager for Windows with a clean Windows 11 (Fluent) look, light and dark themes, and
its own `.jed`, `.xip` and `.xar` archive types. It also opens most common archive formats (ZIP, TAR, GZ, 7Z, RAR ...).
Built in Python with Tkinter, no heavy dependencies.

> **Note:** archives made by jedXIP (`.jed`, `.xip`, `.xar`) are normal ZIP containers, so any ZIP tool can open them
> (rename to `.zip`). They are **not** Apple's own XIP/XAR package format; jedXIP tells you when you open one of those.

## Features

- **Open, browse and search** archives: folder navigation with a clickable address bar, folder sizes, Ctrl+F search
- **Create** `.jed`, `.xip`, `.xar` or `.zip` archives from files or folders, by dialog or drag and drop
- **Add and delete** files inside an existing archive
- **Extract** everything, a selection, or "Extract here" next to the archive; extracted files keep their dates
- **Test** an archive (CRC check) without writing anything
- **Preview** files straight from the archive
- **Passwords**: opens password-protected ZIP files (asked once per archive); creating encrypted archives is not supported
- **Cancel** long jobs safely; an existing archive is never left half-written
- **Light and dark theme** (follows Windows, switch with the button in the toolbar), high-DPI aware
- **Keyboard shortcuts**: Ctrl+O / N / E, Ctrl+Shift+E (extract selected), Ctrl+Shift+A (add), Ctrl+F, Ctrl+A, Enter, Backspace, Delete, F5
- **Windows Explorer integration**: double-click to open, right-click *Extract here with jedXIP*, right-click *Add to jedXIP archive*

### Supported formats

| | Formats |
|---|---|
| Create, edit, open | `.jed`, `.xip`, `.xar`, `.zip` |
| Open and extract (built in) | `.tar`, `.tar.gz` / `.tgz`, `.tar.bz2`, `.tar.xz`, `.gz`, `.bz2`, `.xz`, `.lzma`, `.lz`, `.uue`, split `.001` volumes, `.zst` (needs the `zstandard` package or Python 3.14+) |
| Open and extract (needs [7-Zip](https://www.7-zip.org/)) | `.rar`, `.7z`, `.arj`, `.cab`, `.lzh` / `.lha`, `.Z`, `.zipx`, AES-encrypted ZIP |

jedXIP finds `7z.exe` automatically (next to the program, on the PATH, or in the usual install folders).

## Requirements

- Windows 10 or 11
- Python 3.10+ (only if you run from source)
- Optional: `tkinterdnd2` for drag and drop, `zstandard` for `.zst` files, 7-Zip for RAR / 7Z and friends

## Install and run from source

```bash
pip install tkinterdnd2          # drag and drop (optional but recommended)
pip install zstandard            # .zst support (optional)
python jedXIP.py
```

### Explorer integration

```bash
python setup.py install                      # current user, no administrator needed
python setup.py install --all-users          # every user (run as Administrator)
python setup.py install --exe "C:\path\jedXIP.exe"   # point at a built jedXIP.exe
python setup.py install --default-all        # also make jedXIP the default for .zip .rar .7z .tar.gz ...
python setup.py uninstall                    # remove it again (add --all-users if you installed that way)
```

After installing:

- Double-click `.jed`, `.xip` or `.xar` to open them in jedXIP
- Other formats appear under **Open with → jedXIP** (or become the default with `--default-all`)
- Right-click an archive: **Extract here with jedXIP**
- Right-click a file or folder: **Add to jedXIP archive**

On Windows 11 these entries are under *Show more options* (or Shift + right-click).

## Build the .exe

```bash
pip install pyinstaller tkinterdnd2
pyinstaller jedXIP.spec
```

The build needs `jedXIP.ico` and the PNG icons next to `jedXIP.spec`. To bundle 7-Zip, put `7z.exe` and `7z.dll` next to the
spec file as well (7-Zip is LGPL: keep its license file with your download).

## Project files

| File | What it does |
|---|---|
| `jedXIP.py` | The window and everything you see |
| `jedXIP_logic.py` | Creating, editing, extracting and testing archives (`APP_VERSION` lives here) |
| `jedXIP_formats.py` | Readers for the other formats (TAR, GZ, 7-Zip based formats ...) |
| `setup.py` | Windows Explorer integration |
| `jedXIP.spec`, `version_info.txt` | PyInstaller build and the .exe version info |
| `CHANGES.MD` | What changed in this version |

## Why?

Because a small, no-nonsense archive tool that handles `.xip` / `.xar` / `.jed` and the usual formats is handy to have on Windows.
It's there when you need it.

## License

MIT, see [LICENSE](LICENSE).