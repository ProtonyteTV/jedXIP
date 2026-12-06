# jedXIP_formats.py
# Reading support for archive formats other than ZIP (ZIP, .jed, .xip and .xar are handled in jedXIP_logic.py).
#
#   built in (no extra program needed):
#       TAR (.tar, .tgz, .tbz2, .txz, .tar.gz, .tar.bz2, .tar.xz), GZIP (.gz), BZIP2 (.bz2), XZ (.xz, .lzma),
#       LZIP (.lz), UUencoded (.uue, .uu), split volumes (.001) of any of those and of ZIP
#   built in when the 'zstandard' package (or Python 3.14+) is available:
#       Zstandard (.zst, .tar.zst, .tzst)
#   through 7-Zip (7z.exe, found automatically; see find_7z):
#       RAR, 7Z, ARJ, CAB, LZH / LHA, Unix compress (.Z), ZIPX / ZIP with AES or exotic methods, XAR, split volumes
#
# Every reader has the same three methods:
#       list()                                                      -> [{"filename", "size", "packed", "modified", "encrypted"}]
#       extract(members, dest, password, progress_queue, cancel)    -> optional note (or raises ReaderError)
#       test(password, progress_queue, cancel)                      -> number of files tested (or raises ReaderError)
# Problems are reported with ReaderError(message); the message is what the user sees.

import atexit
import binascii
import bz2
import functools
import gzip
import lzma
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
import zlib
from datetime import datetime

ERR_PASSWORD = "password-required"
ERR_BAD_PASSWORD = "bad-password"

_CHUNK = 1024 * 1024

# every extension jedXIP can open (the last suffix is what counts: "x.tar.gz" ends in ".gz")
OPEN_EXTS = (".jed", ".xip", ".xar", ".zip", ".zipx", ".rar", ".7z", ".arj", ".bz2", ".cab", ".gz", ".lz", ".lzh",
             ".lha", ".tar", ".uue", ".uu", ".xz", ".z", ".zst", ".001", ".tgz", ".tbz2", ".tbz", ".txz", ".tzst",
             ".tlz", ".taz", ".lzma")
NATIVE_EXTS = (".jed", ".xip", ".xar")  # jedXIP's own names (all ZIP containers)

_EXT_KIND = {".rar": "rar", ".7z": "7z", ".arj": "arj", ".cab": "cab", ".lzh": "lzh", ".lha": "lzh", ".z": "Z",
             ".taz": "Z", ".uue": "uue", ".uu": "uue", ".tar": "tar", ".lzma": "lzma"}

_LABELS = {"rar": "RAR", "7z": "7-Zip (7Z)", "arj": "ARJ", "cab": "CAB (Cabinet)", "lzh": "LZH / LHA",
           "gz": "GZIP", "bz2": "BZIP2", "xz": "XZ", "lzma": "LZMA", "zst": "Zstandard", "lz": "Lzip",
           "Z": "Unix compress (.Z)", "uue": "UUencoded", "tar": "TAR", "xar": "XAR (Apple)"}

SEVENZIP_MISSING = ("This format needs 7-Zip to be read. Install 7-Zip (7-zip.org), or put 7z.exe and 7z.dll "
                    "next to jedXIP.exe, then open the file again.")
ZSTD_MISSING = ("Opening Zstandard (.zst) files needs the 'zstandard' package (pip install zstandard), "
                "Python 3.14 or newer, or 7-Zip with Zstandard support.")


_FilterError = getattr(tarfile, "FilterError", tarfile.TarError)  # only Python 3.12+ (and security updates) has filters


class Cancelled(Exception):
    """Raised inside a task when the user pressed Cancel."""


class ReaderError(Exception):
    """A problem that can be shown to the user as it is."""


def format_bytes(size):
    """1536 -> '1.5 KB'. Returns '' for zero / unknown sizes."""
    if not isinstance(size, (int, float)) or size <= 0:
        return ""
    labels = ["B", "KB", "MB", "GB", "TB"]
    n = 0
    size = float(size)
    while round(size, 1) >= 1024 and n < len(labels) - 1:
        size /= 1024
        n += 1
    return f"{int(size)} B" if n == 0 else f"{size:.1f} {labels[n]}"


# ---------------------------------------------------------------------- small helpers
def _ext(path):
    return os.path.splitext(path or "")[1].lower()


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled()


def _check_space(folder, need):
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if need > free:
        raise ReaderError(f"Not enough free space: {format_bytes(need)} needed, {format_bytes(free)} free.")


def _select(rows, members):
    """Names (from `rows`) wanted by a member list: files by name, 'folder/' entries with everything inside."""
    if members is None:
        return {r["filename"] for r in rows}
    chosen = set()
    for member in members:
        for r in rows:
            name = r["filename"]
            if name == member or (member.endswith("/") and name.startswith(member)):
                chosen.add(name)
    return chosen


def _scale_packed(rows, packed_total):
    """Solid / compressed containers do not know the packed size of each file: share the file size out by size."""
    total = sum(r["size"] for r in rows)
    if total and packed_total and not any(r["packed"] for r in rows):
        for r in rows:
            r["packed"] = round(r["size"] * packed_total / total)
    return rows


def _row(name, size, packed, modified, encrypted=False, raw=None):
    return {"filename": name, "size": size, "packed": packed, "modified": modified, "encrypted": encrypted,
            "raw": raw if raw is not None else name}


def _mtime_text(ts):
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return ""


def _guard(fn):
    """Turns the many ways a broken archive can fail into one clear message."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except (ReaderError, Cancelled):
            raise
        except (tarfile.TarError, EOFError, lzma.LZMAError, zlib.error, gzip.BadGzipFile, binascii.Error,
                struct.error, ValueError) as e:
            raise ReaderError(f"The archive is damaged or incomplete ({e}).")
        except Exception as e:  # zstandard's own error type, without importing it here
            if type(e).__module__.split(".")[0] in ("zstandard", "compression", "zstd"):
                raise ReaderError(f"The archive is damaged or incomplete ({e}).")
            raise
    return wrapper


_TEMP = None


def _temp_dir():
    """One work folder for joined volumes and unpacked .tar.zst files, removed when the program ends."""
    global _TEMP
    if _TEMP is None or not os.path.isdir(_TEMP):
        _TEMP = tempfile.mkdtemp(prefix="jedxip_work_")
        atexit.register(shutil.rmtree, _TEMP, True)
    return _TEMP


_CACHE = {}


def _cached(key, make):
    """Temporary results are kept, so the listing and the extraction do not repeat the work."""
    path = _CACHE.get(key)
    if path and os.path.exists(path):
        return path
    path = make()
    _CACHE[key] = path
    return path


def _stamp_of(path):
    st = os.stat(path)
    return path, st.st_size, int(st.st_mtime)


# ---------------------------------------------------------------------- recognising a file
def sniff(path):
    """What a file really is, judged by its first bytes (the extension is only a fallback)."""
    try:
        with open(path, "rb") as f:
            head = f.read(512)
    except OSError:
        return None
    ext = _ext(path)
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    if head[:6] == b"Rar!\x1a\x07":
        return "rar"
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    if head[:2] == b"\x1f\x8b":
        return "gz"
    if head[:3] == b"BZh":
        return "bz2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] == b"\x28\xb5\x2f\xfd":
        return "zst"
    if head[:4] == b"LZIP":
        return "lz"
    if head[:2] in (b"\x1f\x9d", b"\x1f\xa0"):
        return "Z"
    if head[:2] == b"\x60\xea":
        return "arj"
    if head[:4] == b"MSCF":
        return "cab"
    if head[:4] == b"xar!":
        return "xar"
    if head[257:262] == b"ustar":
        return "tar"
    if head[2:4] in (b"-l",) and head[4:5] in (b"h", b"z") and head[6:7] == b"-":
        return "lzh"
    if re.match(rb"\s*begin(-base64)?[ \t]+\d+[ \t]+\S", head):
        return "uue"
    return _EXT_KIND.get(ext)


def find_7z():
    """Looks for 7-Zip: next to the program (bundled), on the PATH, then in the usual install folders."""
    names = ("7z.exe", "7zz.exe", "7za.exe") if os.name == "nt" else ("7zz", "7z", "7za")
    folders = []
    if getattr(sys, "_MEIPASS", None):
        folders.append(sys._MEIPASS)
    if getattr(sys, "frozen", False):
        folders.append(os.path.dirname(sys.executable))
    folders.append(os.path.dirname(os.path.abspath(__file__)))
    for folder in folders:
        for name in names:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(var)
        if base:
            candidate = os.path.join(base, "7-Zip", "7z.exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def zstd_available():
    for name in ("zstandard", "compression.zstd"):
        try:
            __import__(name)
            return True
        except ImportError:
            continue
    return False


# ---------------------------------------------------------------------- streams for single-file compressors
def _lzip_chunks(f):
    """Decodes an lzip stream (one or more members) piece by piece and checks the CRC of each member."""
    buf = b""
    first = True
    while True:
        while len(buf) < 6:
            more = f.read(_CHUNK)
            if not more:
                if first:
                    raise ReaderError("This is not a valid lzip file.")
                return  # trailing bytes after the last member are ignored, like lzip does
            buf += more
        if buf[:4] != b"LZIP":
            if first:
                raise ReaderError("This is not a valid lzip file.")
            return
        version, size_byte = buf[4], buf[5]
        if version not in (0, 1):
            raise ReaderError(f"Unsupported lzip version ({version}).")
        dict_size = 1 << (size_byte & 0x1F)
        dict_size -= (dict_size // 16) * (size_byte >> 5)
        if not 4096 <= dict_size <= 1 << 29:
            raise ReaderError("This lzip file is damaged (bad dictionary size).")
        decoder = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[
            {"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": 3, "lp": 0, "pb": 2}])
        buf, crc, size, first = buf[6:], 0, 0, False
        while not decoder.eof:
            if not buf:
                buf = f.read(_CHUNK)
                if not buf:
                    raise ReaderError("This lzip file is incomplete.")
            out = decoder.decompress(buf)
            buf = b""
            if out:
                crc = zlib.crc32(out, crc)
                size += len(out)
                yield out
        buf = decoder.unused_data
        trailer = 20 if version == 1 else 12
        while len(buf) < trailer:
            more = f.read(_CHUNK)
            if not more:
                raise ReaderError("This lzip file is incomplete.")
            buf += more
        t_crc, t_size = struct.unpack("<IQ", buf[:12])
        buf = buf[trailer:]
        if t_crc != crc or t_size != size:
            raise ReaderError("This lzip file is damaged (the checksum does not match).")


def _zstd_stream(path):
    """(stream, things to close) for a Zstandard file."""
    try:
        import zstandard
        fh = open(path, "rb")
        try:
            stream = zstandard.ZstdDecompressor().stream_reader(fh, read_across_frames=True)
        except TypeError:  # older zstandard versions
            stream = zstandard.ZstdDecompressor().stream_reader(fh)
        return stream, [stream, fh]
    except ImportError:
        pass
    try:
        from compression import zstd
        stream = zstd.open(path, "rb")
        return stream, [stream]
    except ImportError:
        raise ReaderError(ZSTD_MISSING)


def _chunks(path, kind):
    """The unpacked data of a single-file compressor, in pieces."""
    if kind == "lz":
        with open(path, "rb") as f:
            yield from _lzip_chunks(f)
        return
    if kind == "zst":
        stream, closers = _zstd_stream(path)
    else:
        stream = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open, "lzma": lzma.open}[kind](path, "rb")
        closers = [stream]
    try:
        while True:
            data = stream.read(_CHUNK)
            if not data:
                break
            yield data
    finally:
        for c in closers:
            try:
                c.close()
            except Exception:
                pass


def _looks_tar(path, kind):
    """Is a compressed file a compressed tar archive?"""
    name = os.path.basename(path).lower()
    hinted = ".tar." in name or _ext(name) in (".tgz", ".tbz2", ".tbz", ".txz", ".tzst", ".tlz", ".taz")
    if kind in ("gz", "bz2", "xz"):
        try:
            return tarfile.is_tarfile(path)
        except (OSError, EOFError, tarfile.TarError, lzma.LZMAError):
            return False
    if kind in ("zst", "lz"):
        try:
            head = b""
            for piece in _chunks(path, kind):
                head += piece
                if len(head) >= 512:
                    break
            return head[257:262] == b"ustar" or (hinted and len(head) >= 512)
        except (ReaderError, OSError, EOFError, lzma.LZMAError):
            return hinted
    return hinted


def _unwrap_tar(path, kind):
    """Unpacks a .tar.zst / .tar.lz into the work folder once and returns the .tar file."""
    def make():
        folder = tempfile.mkdtemp(dir=_temp_dir())
        target = os.path.join(folder, "inner.tar")
        with open(target, "wb") as out:
            for piece in _chunks(path, kind):
                out.write(piece)
        return target
    return _cached(("tar",) + _stamp_of(path), make)


def _join_volumes(path):
    """Joins file.001, file.002 ... into one temporary file (for formats that are read without 7-Zip)."""
    base = path[:-4]
    parts, n = [], 1
    while os.path.isfile(f"{base}.{n:03d}"):
        parts.append(f"{base}.{n:03d}")
        n += 1
    stamp = _stamp_of(path) + (len(parts), sum(os.path.getsize(p) for p in parts))

    def make():
        _check_space(_temp_dir(), stamp[-1])
        target = os.path.join(tempfile.mkdtemp(dir=_temp_dir()), os.path.basename(base) or "joined")
        with open(target, "wb") as out:
            for part in parts:
                with open(part, "rb") as f:
                    shutil.copyfileobj(f, out, _CHUNK)
        return target
    return _cached(("join",) + stamp, make)


_ZIP_VERDICT = {}


def _zip_needs_7z(path):
    """ZIP files with AES encryption or methods Python cannot read (ZIPX) are handed to 7-Zip, if it is there."""
    try:
        key = _stamp_of(path)
    except OSError:
        return False
    if key not in _ZIP_VERDICT:
        try:
            with zipfile.ZipFile(path) as zf:
                _ZIP_VERDICT[key] = any(i.compress_type not in (0, 8, 12, 14) for i in zf.infolist())
        except (zipfile.BadZipFile, OSError, EOFError):
            _ZIP_VERDICT[key] = False
    return _ZIP_VERDICT[key] and bool(find_7z())


def open_reader(path):
    """Returns (reader, real_path). reader is None when the normal ZIP code should handle `real_path`."""
    kind = sniff(path)
    eff = path
    if _ext(path) == ".001" and kind in ("zip", "gz", "bz2", "xz", "zst", "lz", "tar", "uue"):
        eff = _join_volumes(path)  # these are read by jedXIP itself, so the parts are joined first
    if kind == "zip":
        return (SevenZipReader(path), path) if _zip_needs_7z(eff) else (None, eff)
    if kind in ("gz", "bz2", "xz", "zst", "lz"):
        if kind == "zst" and not zstd_available():
            return (SevenZipReader(path) if find_7z() else SingleReader(eff, kind)), path
        if _looks_tar(eff, kind):
            inner = eff if kind in ("gz", "bz2", "xz") else _unwrap_tar(eff, kind)
            return TarReader(inner, packed_total=os.path.getsize(eff)), path
        return SingleReader(eff, kind), path
    if kind == "lzma":
        return (TarReader(eff, packed_total=os.path.getsize(eff)) if _looks_tar(eff, "xz") else SingleReader(eff, kind)), path
    if kind == "tar":
        return TarReader(eff), path
    if kind == "uue":
        return UueReader(eff), path
    if kind == "xar":
        return (SevenZipReader(path), path) if find_7z() else (None, path)
    if kind == "Z":
        return SevenZipReader(path, unwrap_tar=_looks_tar(path, "Z")), path
    if kind in ("rar", "7z", "arj", "cab", "lzh"):
        return SevenZipReader(path), path
    if _ext(path) == ".001" and find_7z():
        return SevenZipReader(path), path
    return None, path


def is_modifiable(path):
    """Only ZIP based archives can be changed (add / delete); everything else is read, extracted and tested."""
    if _ext(path) in (".001", ".zipx"):
        return False
    try:
        return open_reader(path)[0] is None
    except (ReaderError, OSError):
        return False


def describe_format(path):
    """Text for the info panel, for example 'TAR (GZIP)' or 'JED (jedXIP, ZIP based)'."""
    ext = _ext(path)
    try:
        kind = sniff(path)
        suffix = " - split volumes" if ext == ".001" else ""
        if kind == "zip" or kind is None:
            if ext in NATIVE_EXTS:
                return f"{ext[1:].upper()} ({'jedXIP, ' if ext == '.jed' else ''}ZIP based)"
            return ("ZIPX (ZIP based)" if ext == ".zipx" else "ZIP") + suffix
        if kind in ("gz", "bz2", "xz", "zst", "lz", "Z", "lzma") and _looks_tar(path, kind if kind != "lzma" else "xz"):
            return f"TAR ({_LABELS[kind]})" + suffix
        return _LABELS.get(kind, kind.upper()) + suffix
    except OSError:
        return "ZIP"


def archive_stem(path):
    """'/x/data.tar.gz' -> '/x/data' (for the folder that 'Extract here' makes)."""
    root, ext = os.path.splitext(path)
    if ext.lower() in (".gz", ".bz2", ".xz", ".zst", ".lz", ".z", ".lzma") and root.lower().endswith(".tar"):
        root = root[:-4]
    elif ext.lower() == ".001":
        root = os.path.splitext(root)[0]
    return root


# ---------------------------------------------------------------------- TAR
class TarReader:
    def __init__(self, path, packed_total=None):
        self.path = path
        self.packed_total = packed_total or os.path.getsize(path)

    def _open(self):
        return tarfile.open(self.path, "r:*")

    @staticmethod
    def _norm(member):
        """Clean name of a member, or None for things jedXIP does not show (links, devices ...)."""
        name = member.name.replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        name = name.lstrip("/")
        if not name or name == ".":
            return None
        if member.isdir():
            return name.rstrip("/") + "/"
        if member.isfile() or member.islnk():
            return name
        return None

    @_guard
    def list(self):
        rows = []
        with self._open() as tf:
            for m in tf:
                name = self._norm(m)
                if name is not None:
                    rows.append(_row(name, m.size, 0, _mtime_text(m.mtime)))
        return _scale_packed(rows, self.packed_total)

    @_guard
    def extract(self, members, dest, password, progress, cancel):
        os.makedirs(dest, exist_ok=True)
        skipped = 0
        kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
        root = os.path.abspath(dest)
        with self._open() as tf:
            pairs = [(n, m) for n, m in ((self._norm(m), m) for m in tf) if n is not None]
            chosen = _select([{"filename": n} for n, _ in pairs], members)
            todo = [(n, m) for n, m in pairs if n in chosen]
            _check_space(dest, sum(m.size for _, m in todo))
            if progress:
                progress.put({"total": len(todo)})
            for name, m in todo:
                _check_cancel(cancel)
                target = os.path.abspath(os.path.join(dest, *name.split("/")))
                try:
                    inside = os.path.commonpath([target, root]) == root
                except ValueError:
                    inside = False
                if not inside:
                    skipped += 1
                else:
                    try:
                        tf.extract(m, dest, **kw)
                    except _FilterError:
                        skipped += 1
                if progress:
                    progress.put("increment")
        if skipped:
            return f" ({skipped} unsafe item{'s' if skipped != 1 else ''} skipped)"
        return None

    @_guard
    def test(self, password, progress, cancel):
        count = 0
        with self._open() as tf:
            pairs = [(n, m) for n, m in ((self._norm(m), m) for m in tf) if n is not None and not n.endswith("/")]
            if progress:
                progress.put({"total": len(pairs)})
            for _, m in pairs:
                _check_cancel(cancel)
                f = tf.extractfile(m)
                if f is not None:
                    while f.read(_CHUNK):
                        pass
                count += 1
                if progress:
                    progress.put("increment")
        return count


# ---------------------------------------------------------------------- GZ / BZ2 / XZ / ZST / LZ (one file inside)
class SingleReader:
    def __init__(self, path, kind):
        self.path = path
        self.kind = kind
        name = os.path.basename(path)
        stem = os.path.splitext(name)[0]
        self.name = stem or name or "data"

    def _size(self):
        """Only GZIP stores the unpacked size (modulo 4 GB); for the others the size is unknown."""
        if self.kind == "gz":
            try:
                with open(self.path, "rb") as f:
                    f.seek(-4, os.SEEK_END)
                    return struct.unpack("<I", f.read(4))[0]
            except OSError:
                return 0
        return 0

    @_guard
    def list(self):
        if self.kind == "zst" and not zstd_available():
            raise ReaderError(ZSTD_MISSING)
        st = os.stat(self.path)
        return [_row(self.name, self._size(), st.st_size, _mtime_text(st.st_mtime))]

    @_guard
    def extract(self, members, dest, password, progress, cancel):
        if members is not None and self.name not in members:
            raise ReaderError("Nothing to extract.")
        os.makedirs(dest, exist_ok=True)
        size = self._size()
        if size:
            _check_space(dest, size)
        if progress:
            progress.put({"total": 1})
        out = os.path.join(dest, self.name)
        tmp = out + ".part"
        try:
            with open(tmp, "wb") as fo:
                for piece in _chunks(self.path, self.kind):
                    _check_cancel(cancel)
                    fo.write(piece)
            os.replace(tmp, out)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        try:
            st = os.stat(self.path)
            os.utime(out, (st.st_mtime, st.st_mtime))
        except OSError:
            pass
        if progress:
            progress.put("increment")
        return None

    @_guard
    def test(self, password, progress, cancel):
        if progress:
            progress.put({"total": 1})
        for _ in _chunks(self.path, self.kind):
            _check_cancel(cancel)
        if progress:
            progress.put("increment")
        return 1


# ---------------------------------------------------------------------- UUencode
class UueReader:
    def __init__(self, path):
        self.path = path

    @staticmethod
    def _decode_line(line):
        try:
            return binascii.a2b_uu(line)
        except binascii.Error:  # workaround for encoders that pad badly (same as Python's old uu module)
            nbytes = (((line[0] - 32) & 63) * 4 + 5) // 3
            return binascii.a2b_uu(line[:nbytes])

    def _files(self):
        """[(name, bytes, encoded_length)] for every 'begin' block in the file."""
        with open(self.path, "rb") as f:
            if os.path.getsize(self.path) > 512 * 1024 * 1024:
                raise ReaderError("This UUencoded file is too large to open.")
            lines = f.read().splitlines()
        found, used, i = [], set(), 0
        while i < len(lines):
            m = re.match(rb"^begin(-base64)?[ \t]+\d+[ \t]+(.+?)\s*$", lines[i])
            if not m:
                i += 1
                continue
            is_b64 = bool(m.group(1))
            name = m.group(2).decode("utf-8", "replace").replace("\\", "/").split("/")[-1].strip() or "uudecoded"
            name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
            base, n = name, 2
            while name in used:
                root, ext = os.path.splitext(base)
                name, n = f"{root} ({n}){ext}", n + 1
            used.add(name)
            body, i = [], i + 1
            while i < len(lines):
                line = lines[i].rstrip(b"\r\n")
                if (is_b64 and line.strip() == b"====") or (not is_b64 and line.strip() == b"end"):
                    break
                body.append(line)
                i += 1
            if is_b64:
                data = binascii.a2b_base64(b"".join(body))
            else:
                data = b"".join(self._decode_line(line) for line in body if line.strip())
            found.append((name, data, sum(len(b) for b in body)))
            i += 1
        if not found:
            raise ReaderError("No UUencoded data was found in this file.")
        return found

    @_guard
    def list(self):
        stamp = _mtime_text(os.stat(self.path).st_mtime)
        return [_row(name, len(data), packed, stamp) for name, data, packed in self._files()]

    @_guard
    def extract(self, members, dest, password, progress, cancel):
        files = self._files()
        chosen = _select([{"filename": n} for n, _, _ in files], members)
        files = [f for f in files if f[0] in chosen]
        if not files:
            raise ReaderError("Nothing to extract.")
        os.makedirs(dest, exist_ok=True)
        _check_space(dest, sum(len(d) for _, d, _ in files))
        if progress:
            progress.put({"total": len(files)})
        for name, data, _ in files:
            _check_cancel(cancel)
            with open(os.path.join(dest, name), "wb") as fo:
                fo.write(data)
            if progress:
                progress.put("increment")
        return None

    @_guard
    def test(self, password, progress, cancel):
        files = self._files()  # decoding is the check: bad data raises an error
        if progress:
            progress.put({"total": len(files)})
            for _ in files:
                progress.put("increment")
        return len(files)


# ---------------------------------------------------------------------- 7-Zip (RAR, 7Z, ARJ, CAB, LZH, Z, ZIPX, XAR ...)
_PROGRESS_LINE = re.compile(r"^(?:- |T |Extracting {2}|Testing {2})")


class SevenZipReader:
    def __init__(self, path, unwrap_tar=False):
        self.path = path
        self.unwrap_tar = unwrap_tar  # a .tar.Z: unpack the .Z first, then read the TAR inside
        self._inner = None

    def _exe(self):
        exe = find_7z()
        if not exe:
            raise ReaderError(SEVENZIP_MISSING)
        return exe

    def _run(self, args, progress=None, cancel=None):
        """Runs 7-Zip without a console window. Returns (exit code, output lines)."""
        extra = {}
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0
            extra = {"startupinfo": startup, "creationflags": subprocess.CREATE_NO_WINDOW}
        proc = subprocess.Popen([self._exe()] + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, **extra)
        lines_q = queue.Queue()

        def pump():
            for raw in iter(proc.stdout.readline, b""):
                lines_q.put(raw)
            lines_q.put(None)

        threading.Thread(target=pump, daemon=True).start()
        lines = []
        while True:
            if cancel is not None and cancel.is_set():
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise Cancelled()
            try:
                raw = lines_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if raw is None:
                break
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            lines.append(line)
            if progress is not None and _PROGRESS_LINE.match(line):
                progress.put("increment")
        proc.wait()
        return proc.returncode, lines

    @staticmethod
    def _explain(lines, password=None):
        """Turns 7-Zip's output into one clear message."""
        text = "\n".join(lines).lower()
        if "wrong password" in text:
            return ERR_BAD_PASSWORD if password else ERR_PASSWORD
        if "enter password" in text or "cannot open encrypted archive" in text:
            return ERR_PASSWORD if not password else ERR_BAD_PASSWORD
        if "crc failed" in text or "data error" in text or "unexpected end of archive" in text:
            return "The archive is damaged (a checksum or data error was found)."
        if "no space left" in text or "not enough space" in text or "disk full" in text:
            return "There is not enough free space to extract the files."
        errors = [ln.strip() for ln in lines if ln.strip().upper().startswith(("ERROR", "CAN NOT OPEN", "CANNOT OPEN"))]
        if errors:
            return f"7-Zip reported: {errors[-1]}"
        return "The file is damaged or is not a valid archive."

    @_guard
    def list(self):
        if self.unwrap_tar:
            return self._tar().list()
        code, lines = self._run(["l", "-slt", "-sccUTF-8", "-bd", "-y", "--", self.path])
        if "----------" not in lines:
            message = self._explain(lines)
            if message in (ERR_PASSWORD, ERR_BAD_PASSWORD):
                message = ("The file names in this archive are encrypted, so jedXIP cannot list it. "
                           "Open it with 7-Zip instead.")
            raise ReaderError(message)
        blocks, current = [], {}
        for line in lines[lines.index("----------") + 1:]:
            if not line.strip():
                if current:
                    blocks.append(current)
                    current = {}
                continue
            key, sep, value = line.partition(" = ")
            if sep:
                current[key.strip()] = value.strip()
        if current:
            blocks.append(current)
        rows = []
        for d in blocks:
            raw = d.get("Path")
            if not raw:
                continue
            attrs = d.get("Attributes", "")
            is_dir = d.get("Folder") == "+" or (d.get("Folder") is None and attrs.split(" ")[0].startswith("D"))
            name = raw.replace("\\", "/")
            while name.startswith("./"):
                name = name[2:]
            name = name.lstrip("/")
            if not name:
                continue
            if is_dir:
                name = name.rstrip("/") + "/"
            to_int = lambda s: int(s) if s and s.isdigit() else 0
            rows.append(_row(name, to_int(d.get("Size")), to_int(d.get("Packed Size")), d.get("Modified", "")[:19],
                             d.get("Encrypted") == "+", raw))
        if not rows and code >= 2:
            raise ReaderError(self._explain(lines))
        return _scale_packed(rows, os.path.getsize(self.path))

    def _tar(self):
        """For a .tar.Z: 7-Zip unpacks the .Z once into the work folder, TarReader does the rest."""
        if self._inner is None:
            def make():
                folder = tempfile.mkdtemp(dir=_temp_dir())
                code, lines = self._run(["x", "-y", "-bd", "-sccUTF-8", "-o" + folder, "--", self.path])
                files = [os.path.join(folder, n) for n in os.listdir(folder)]
                if code >= 2 or len(files) != 1:
                    raise ReaderError(self._explain(lines))
                return files[0]
            inner = _cached(("z",) + _stamp_of(self.path), make)
            self._inner = TarReader(inner, packed_total=os.path.getsize(self.path))
        return self._inner

    @staticmethod
    def _password_args(password):
        return ["-p" + password] if password else []

    @_guard
    def extract(self, members, dest, password, progress, cancel):
        if self.unwrap_tar:
            return self._tar().extract(members, dest, password, progress, cancel)
        rows = self.list()
        chosen = _select(rows, members)
        todo = [r for r in rows if r["filename"] in chosen]
        if not todo:
            raise ReaderError("Nothing to extract.")
        if any(r["encrypted"] for r in todo) and not password:
            raise ReaderError(ERR_PASSWORD)
        os.makedirs(dest, exist_ok=True)
        _check_space(dest, sum(r["size"] for r in todo))
        args = ["x", "-y", "-aoa", "-bb1", "-bd", "-sccUTF-8", "-spd", "-o" + os.path.normpath(dest)]
        args += self._password_args(password)
        listfile = None
        try:
            if members is None:
                args += ["--", self.path]
            else:
                handle, listfile = tempfile.mkstemp(suffix=".txt", dir=_temp_dir())
                with os.fdopen(handle, "w", encoding="utf-8") as f:
                    f.write("\n".join(r["raw"] for r in todo))
                args += ["-scsUTF-8", "--", self.path, "@" + listfile]
            if progress:
                progress.put({"total": len(todo)})
            code, lines = self._run(args, progress, cancel)
        finally:
            if listfile and os.path.exists(listfile):
                try:
                    os.remove(listfile)
                except OSError:
                    pass
        if code == 0:
            return None
        if code == 1:
            return " (7-Zip reported warnings)"
        raise ReaderError(self._explain(lines, password))

    @_guard
    def test(self, password, progress, cancel):
        if self.unwrap_tar:
            return self._tar().test(password, progress, cancel)
        rows = [r for r in self.list() if not r["filename"].endswith("/")]
        if any(r["encrypted"] for r in rows) and not password:
            raise ReaderError(ERR_PASSWORD)
        if progress:
            progress.put({"total": len(rows) or 1})
        code, lines = self._run(["t", "-y", "-bb1", "-bd", "-sccUTF-8"] + self._password_args(password) +
                                ["--", self.path], progress, cancel)
        if code != 0:
            raise ReaderError(self._explain(lines, password))
        return len(rows)