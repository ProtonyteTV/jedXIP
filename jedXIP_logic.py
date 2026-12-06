# jedXIP_logic.py
# Handles the logic for creating, reading, testing, changing and extracting archives.
# * .jed / .xip / .xar (and .zip) are ZIP containers, so the standard library does all the heavy lifting.
#   .jed is jedXIP's own format: a plain ZIP that is stamped with a jedXIP marker in the archive comment,
#   so any ZIP tool can still open it by renaming it to .zip.
# * Other formats (RAR, 7Z, TAR, GZ, BZ2, XZ, ZST, LZ, Z, ARJ, CAB, LZH, UUE, ZIPX, 001 ...) are opened, extracted
#   and tested through jedXIP_formats.py. Those archives are read-only; ZIP based ones can also be changed.

import os
import shutil
import tempfile
import time
import zipfile
from datetime import datetime

import jedXIP_formats as fmt
from jedXIP_formats import Cancelled, ERR_BAD_PASSWORD, ERR_PASSWORD, ReaderError, format_bytes

APP_NAME = "jedXIP"
APP_VERSION = "27.0"

ARCHIVE_EXTS = (".jed", ".xip", ".xar", ".zip")   # what jedXIP can create (all ZIP containers)
OPEN_EXTS = fmt.OPEN_EXTS                          # everything jedXIP can open
JED_COMMENT = b"jedXIP archive"   # written into the ZIP comment of every .jed archive


def archive_kind(path):
    """'JED', 'XIP' or 'XAR' (from the extension); anything else is plain 'ZIP'."""
    ext = os.path.splitext(path or "")[1].lower()
    return ext[1:].upper() if ext in fmt.NATIVE_EXTS else "ZIP"


def describe_format(path):
    """Text for the info panel: 'JED (jedXIP, ZIP based)', 'RAR', 'TAR (GZIP)' ..."""
    return fmt.describe_format(path)


def archive_stem(path):
    """'/x/data.tar.gz' -> '/x/data' (the folder name that 'Extract here' uses)."""
    return fmt.archive_stem(path)


def _stamp(zf, archive_path):
    """New .jed archives carry the jedXIP marker in their ZIP comment."""
    if archive_path.lower().endswith(".jed"):
        zf.comment = JED_COMMENT


# Files that are already compressed are stored as they are: faster, and no size gain from deflating them again.
_ALREADY_COMPRESSED = {
    ".zip", ".zipx", ".xip", ".xar", ".7z", ".rar", ".gz", ".bz2", ".xz", ".zst", ".lz", ".lzma", ".cab", ".dmg", ".iso",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif",
    ".mp3", ".aac", ".m4a", ".ogg", ".opus", ".flac", ".wma",
    ".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm", ".wmv",
    ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub", ".apk", ".jar", ".ipa", ".pdf",
}

_CHUNK = 1024 * 1024


def unique_path(path):
    """Returns `path`, or 'name (2).ext' / 'name (3).ext' ... if it already exists."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} ({n}){ext}"):
        n += 1
    return f"{root} ({n}){ext}"


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


READ_ONLY_MESSAGE = ("This kind of archive can be opened, extracted and tested, but not changed. "
                     "Extract it, then make a new .jed, .xip, .xar or .zip archive from the files.")


class XipManager:
    """Manages all archive operations. Every task method returns (ok, message)."""

    def __init__(self):
        self._problems = {}   # archive path -> why list_contents could not open it

    @staticmethod
    def can_modify(archive_path):
        """True for ZIP based archives (add / delete work); every other format is read-only."""
        return fmt.is_modifiable(archive_path)

    # ------------------------------------------------------------------ reading
    def describe_problem(self, archive_path):
        """Explains why a file cannot be opened (used for a clear error message)."""
        try:
            if not os.path.exists(archive_path):
                return "The file no longer exists."
            if archive_path in self._problems:
                return self._problems[archive_path]
            with open(archive_path, "rb") as f:
                head = f.read(4)
            if head == b"xar!":
                return ("This is an Apple XAR / XIP package. jedXIP for Windows opens archives "
                        "made by jedXIP (ZIP based), not Apple's own package format.")
            if os.path.getsize(archive_path) == 0:
                return "The file is empty."
            return "The file is damaged or is not a supported archive."
        except OSError as e:
            return f"The file could not be read ({e.strerror or e})."

    def list_contents(self, archive_path):
        """Lists the contents of an archive of any supported format. Returns None when it cannot be opened."""
        self._problems.pop(archive_path, None)
        try:
            reader, real = fmt.open_reader(archive_path)
            if reader is not None:
                return reader.list()
            with zipfile.ZipFile(real, "r") as zf:
                content_list = []
                for info in zf.infolist():
                    try:
                        modified = datetime(*info.date_time).strftime("%Y-%m-%d %H:%M:%S")
                    except ValueError:
                        modified = ""
                    content_list.append({
                        "filename": info.filename,
                        "size": info.file_size,
                        "packed": info.compress_size,
                        "modified": modified,
                        "encrypted": bool(info.flag_bits & 0x1),
                    })
                return content_list
        except ReaderError as e:
            self._problems[archive_path] = str(e)
            return None
        except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, FileNotFoundError, OSError):
            return None

    @staticmethod
    def summarize(contents):
        """Totals for the status bar: files, folders, size, packed size."""
        files = sum(1 for c in contents if not c["filename"].endswith("/"))
        size = sum(c["size"] for c in contents)
        packed = sum(c.get("packed", 0) for c in contents)
        folders = set()
        for c in contents:
            parts = c["filename"].split("/")
            for i in range(1, len(parts)):
                if parts[i - 1] or i > 1:
                    folders.add("/".join(parts[:i]))
        return {"files": files, "folders": len(folders), "size": size, "packed": packed}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _check_cancel(cancel_event):
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled()

    @staticmethod
    def _expand_members(zf, member_list):
        """Turns a list of names (files and 'folder/' entries) into the real ZipInfo list.

        Selecting a folder includes everything inside it; each entry is listed once.
        """
        infos = zf.infolist()
        wanted = []
        seen = set()
        for member in member_list:
            if member.endswith("/"):
                for info in infos:
                    if info.filename.startswith(member) and info.filename not in seen:
                        seen.add(info.filename)
                        wanted.append(info)
            else:
                for info in infos:
                    if info.filename == member and info.filename not in seen:
                        seen.add(info.filename)
                        wanted.append(info)
        return wanted

    @staticmethod
    def _pwd(password):
        return password.encode("utf-8") if password else None

    @staticmethod
    def _copy_member(src_zf, info, dst_zf):
        """Copies one member between archives without loading it all into memory."""
        new = zipfile.ZipInfo(info.filename, info.date_time)
        new.compress_type = info.compress_type
        new.external_attr = info.external_attr
        new.comment = info.comment
        if info.filename.endswith("/"):
            dst_zf.writestr(new, b"")
            return
        with src_zf.open(info) as fin, dst_zf.open(new, "w", force_zip64=info.file_size >= 0x7FFFFFFF) as fout:
            shutil.copyfileobj(fin, fout, _CHUNK)

    @staticmethod
    def _collect(source_paths, archive_path=None, prefix=""):
        """Walks files / folders and returns [(real_path or None, arcname)] ready to be written.

        * empty folders are kept (arcname ends with '/', real path is None)
        * the archive being written is never added to itself
        * two items with the same name get ' (2)' so that nothing is lost
        """
        entries, used, skipped = [], set(), []

        def add(real, arc):
            """Registers an entry and returns the name it really got (a clash becomes 'name (2)')."""
            base, n = arc, 2
            while arc in used:
                root, ext = os.path.splitext(base)
                arc = f"{root} ({n}){ext}" if not base.endswith("/") else f"{base[:-1]} ({n})/"
                n += 1
            used.add(arc)
            entries.append((real, arc))
            return arc

        def onerror(err):
            skipped.append(str(getattr(err, "filename", "") or err))

        for source in source_paths:
            source = os.path.normpath(source)
            if os.path.isfile(source):
                if archive_path and _same_file(source, archive_path):
                    continue
                add(source, prefix + os.path.basename(source))
            elif os.path.isdir(source):
                # a drive root such as C:\ has no name of its own
                top = os.path.basename(source) or os.path.splitdrive(source)[0].replace(":", "") or "root"
                top_arc = add(None, prefix + top + "/")  # two folders with the same name stay apart
                for root, dirs, files in os.walk(source, onerror=onerror):
                    dirs.sort()
                    rel = os.path.relpath(root, source).replace("\\", "/")
                    arc_dir = top_arc if rel == "." else top_arc + rel + "/"
                    if not dirs and not files and rel != ".":
                        add(None, arc_dir)
                    for name in sorted(files):
                        real = os.path.join(root, name)
                        if archive_path and _same_file(real, archive_path):
                            continue
                        add(real, arc_dir + name)
            else:
                skipped.append(source)
        return entries, skipped

    @staticmethod
    def _write_entries(zf, entries, progress_queue, cancel_event):
        skipped = []
        for real, arc in entries:
            XipManager._check_cancel(cancel_event)
            if real is None:
                info = zipfile.ZipInfo(arc, time.localtime()[:6])
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
            else:
                ext = os.path.splitext(real)[1].lower()
                mode = zipfile.ZIP_STORED if ext in _ALREADY_COMPRESSED else zipfile.ZIP_DEFLATED
                try:
                    zf.write(real, arc, compress_type=mode)
                except (OSError, ValueError):
                    skipped.append(real)
            if progress_queue:
                progress_queue.put("increment")
        return skipped

    @staticmethod
    def _skipped_note(skipped):
        if not skipped:
            return ""
        return f" ({len(skipped)} item{'s' if len(skipped) != 1 else ''} could not be read and {'were' if len(skipped) != 1 else 'was'} skipped)"

    # ------------------------------------------------------------------ extracting
    def _extract_infos(self, zf, infos, destination_path, password, progress_queue, cancel_event):
        os.makedirs(destination_path, exist_ok=True)
        need = sum(i.file_size for i in infos)
        try:
            free = shutil.disk_usage(destination_path).free
            if need > free:
                return False, f"Not enough free space: {format_bytes(need)} needed, {format_bytes(free)} free."
        except OSError:
            pass
        if any(i.flag_bits & 0x1 for i in infos) and not password:
            return False, ERR_PASSWORD
        if progress_queue:
            progress_queue.put({"total": len(infos)})
        pwd = self._pwd(password)
        for info in infos:
            self._check_cancel(cancel_event)
            try:
                out = zf.extract(info, destination_path, pwd=pwd)
            except RuntimeError as e:  # wrong password
                if "password" in str(e).lower():
                    return False, ERR_BAD_PASSWORD
                raise
            except NotImplementedError:
                return False, (f"'{info.filename}' uses a compression or encryption method "
                               "(for example AES) that jedXIP cannot read.")
            except zipfile.BadZipFile as e:  # also raised for a wrong ZipCrypto password check
                if info.flag_bits & 0x1:
                    return False, ERR_BAD_PASSWORD
                return False, f"'{info.filename}' is damaged ({e})."
            if not info.filename.endswith("/"):
                try:  # keep the original modification time
                    ts = time.mktime(tuple(info.date_time) + (0, 0, -1))
                    os.utime(out, (ts, ts))
                except (OSError, OverflowError, ValueError):
                    pass
            if progress_queue:
                progress_queue.put("increment")
        return True, ""

    def extract_archive(self, archive_path, destination_path, progress_queue=None, cancel_event=None, password=None):
        """Extracts all contents of an archive, reporting progress."""
        try:
            reader, real = fmt.open_reader(archive_path)
            if reader is not None:
                note = reader.extract(None, destination_path, password, progress_queue, cancel_event)
                return True, "Archive extracted successfully!" + (note or "")
            with zipfile.ZipFile(real, "r") as zf:
                ok, msg = self._extract_infos(zf, zf.infolist(), destination_path, password, progress_queue, cancel_event)
            return (True, "Archive extracted successfully!") if ok else (False, msg)
        except ReaderError as e:
            return False, str(e)
        except Cancelled:
            return False, "Cancelled."
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(archive_path)
        except OSError as e:
            return False, f"Could not extract: {e.strerror or e}"

    def extract_selected(self, archive_path, member_list, destination_path, progress_queue=None, cancel_event=None,
                         password=None):
        """Extracts a list of members (folders include everything inside them)."""
        try:
            reader, real = fmt.open_reader(archive_path)
            if reader is not None:
                note = reader.extract(member_list, destination_path, password, progress_queue, cancel_event)
                return True, "Selected items extracted successfully!" + (note or "")
            with zipfile.ZipFile(real, "r") as zf:
                infos = self._expand_members(zf, member_list)
                if not infos:
                    return False, "Nothing to extract."
                ok, msg = self._extract_infos(zf, infos, destination_path, password, progress_queue, cancel_event)
            return (True, "Selected items extracted successfully!") if ok else (False, msg)
        except ReaderError as e:
            return False, str(e)
        except Cancelled:
            return False, "Cancelled."
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(archive_path)
        except OSError as e:
            return False, f"Could not extract: {e.strerror or e}"

    # ------------------------------------------------------------------ testing
    def test_archive(self, archive_path, progress_queue=None, cancel_event=None, password=None):
        """Reads every file and checks its CRC. Nothing is written to disk."""
        try:
            reader, real = fmt.open_reader(archive_path)
            if reader is not None:
                count = reader.test(password, progress_queue, cancel_event)
                return True, f"All {count} files passed the integrity check."
            with zipfile.ZipFile(real, "r") as zf:
                infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
                if any(i.flag_bits & 0x1 for i in infos) and not password:
                    return False, ERR_PASSWORD
                if progress_queue:
                    progress_queue.put({"total": len(infos)})
                pwd = self._pwd(password)
                for info in infos:
                    self._check_cancel(cancel_event)
                    try:
                        with zf.open(info, pwd=pwd) as f:
                            while f.read(_CHUNK):
                                pass
                    except RuntimeError:
                        return False, ERR_BAD_PASSWORD
                    except NotImplementedError:
                        return False, (f"'{info.filename}' uses a compression or encryption method "
                                       "(for example AES) that jedXIP cannot read.")
                    except (zipfile.BadZipFile, EOFError, OSError) as e:
                        return False, f"'{info.filename}' is damaged ({e})."
                    if progress_queue:
                        progress_queue.put("increment")
            return True, f"All {len(infos)} files passed the integrity check."
        except ReaderError as e:
            return False, str(e)
        except Cancelled:
            return False, "Cancelled."
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(archive_path)
        except OSError as e:
            return False, f"Could not test the archive: {e.strerror or e}"

    # ------------------------------------------------------------------ creating / changing
    def create_archive(self, source_paths, archive_path, progress_queue=None, cancel_event=None):
        """Creates a new archive from local files and folders. The old file is only replaced when everything worked."""
        tmp_path = archive_path + ".part"
        try:
            entries, skipped = self._collect(source_paths, archive_path)
            if not entries:
                return False, "There is nothing to archive."
            if progress_queue:
                progress_queue.put({"total": len(entries)})
            with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True, strict_timestamps=False) as zf:
                _stamp(zf, archive_path)
                skipped += self._write_entries(zf, entries, progress_queue, cancel_event)
            os.replace(tmp_path, archive_path)
            return True, "Archive created successfully!" + self._skipped_note(skipped)
        except Cancelled:
            return False, "Cancelled."
        except OSError as e:
            return False, f"Could not create the archive: {e.strerror or e}"
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _rewrite(self, archive_path, drop_names, new_entries, progress_queue, cancel_event):
        """Rebuilds an archive without `drop_names` and with `new_entries` added (atomic replace)."""
        tmp_path = archive_path + ".part"
        try:
            with zipfile.ZipFile(archive_path, "r") as src:
                old = [i for i in src.infolist() if i.filename not in drop_names]
                if any(i.flag_bits & 0x1 for i in old):
                    return False, "Archives that contain password-protected files cannot be changed."
                if progress_queue:
                    progress_queue.put({"total": len(old) + len(new_entries)})
                skipped = []
                with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True, strict_timestamps=False) as dst:
                    dst.comment = src.comment  # keeps the .jed marker (and any note) intact
                    for info in old:
                        self._check_cancel(cancel_event)
                        self._copy_member(src, info, dst)
                        if progress_queue:
                            progress_queue.put("increment")
                    skipped = self._write_entries(dst, new_entries, progress_queue, cancel_event)
            os.replace(tmp_path, archive_path)
            return True, self._skipped_note(skipped)
        except Cancelled:
            return False, "Cancelled."
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(archive_path)
        except OSError as e:
            return False, f"Could not update the archive: {e.strerror or e}"
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def add_to_archive(self, archive_path, source_paths, folder_prefix="", progress_queue=None, cancel_event=None):
        """Adds files / folders to an existing archive (into `folder_prefix`, e.g. 'docs/'). Same names are replaced."""
        if not self.can_modify(archive_path):
            return False, READ_ONLY_MESSAGE
        entries, skipped = self._collect(source_paths, archive_path, folder_prefix)
        if not entries:
            return False, "There is nothing to add."
        names = {arc for _, arc in entries}
        ok, msg = self._rewrite(archive_path, names, entries, progress_queue, cancel_event)
        if not ok:
            return False, msg
        count = sum(1 for real, _ in entries if real is not None)
        return True, f"Added {count} file{'s' if count != 1 else ''} to the archive." + msg + self._skipped_note(skipped)

    def delete_members(self, archive_path, member_list, progress_queue=None, cancel_event=None):
        """Removes files / folders from an archive."""
        if not self.can_modify(archive_path):
            return False, READ_ONLY_MESSAGE
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                drop = {i.filename for i in self._expand_members(zf, member_list)}
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(archive_path)
        if not drop:
            return False, "Nothing to delete."
        ok, msg = self._rewrite(archive_path, drop, [], progress_queue, cancel_event)
        if not ok:
            return False, msg
        removed = sum(1 for n in drop if not n.endswith("/"))
        return True, f"Removed {removed} file{'s' if removed != 1 else ''} from the archive."

    def create_archive_from_members(self, source_archive_path, member_list, new_archive_path, progress_queue=None,
                                    cancel_event=None):
        """Creates a new archive from selected files within an existing archive."""
        tmp_path = new_archive_path + ".part"
        try:
            if _same_file(source_archive_path, new_archive_path):
                return False, "Choose a different file name for the new archive."
            if not self.can_modify(source_archive_path):  # RAR, TAR, 7Z ...: unpack the selection, then pack it again
                work = tempfile.mkdtemp(prefix="jedxip_sel_")
                try:
                    ok, msg = self.extract_selected(source_archive_path, member_list, work, None, cancel_event)
                    if not ok:
                        return False, ("Password-protected files cannot be copied into a new archive."
                                       if msg in (ERR_PASSWORD, ERR_BAD_PASSWORD) else msg)
                    tops = [os.path.join(work, n) for n in sorted(os.listdir(work))]
                    ok, msg = self.create_archive(tops, new_archive_path, progress_queue, cancel_event)
                    return (True, "New archive created from selection!") if ok else (False, msg)
                finally:
                    shutil.rmtree(work, ignore_errors=True)
            with zipfile.ZipFile(source_archive_path, "r") as src:
                infos = self._expand_members(src, member_list)
                if any(i.flag_bits & 0x1 for i in infos):
                    return False, "Password-protected files cannot be copied into a new archive."
                if progress_queue:
                    progress_queue.put({"total": len(infos)})
                with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True, strict_timestamps=False) as dst:
                    _stamp(dst, new_archive_path)
                    for info in sorted(infos, key=lambda i: i.filename):
                        self._check_cancel(cancel_event)
                        self._copy_member(src, info, dst)
                        if progress_queue:
                            progress_queue.put("increment")
            os.replace(tmp_path, new_archive_path)
            return True, "New archive created from selection!"
        except Cancelled:
            return False, "Cancelled."
        except (zipfile.BadZipFile, FileNotFoundError):
            return False, self.describe_problem(source_archive_path)
        except OSError as e:
            return False, f"Could not create the archive: {e.strerror or e}"
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass