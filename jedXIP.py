# jedXIP.py
# The main application. Windows 11 (Fluent) style GUI built with Tkinter:
# light and dark themes, rounded cards, a command bar, an address bar and a details pane.
#
# Command line (used by the Explorer right-click menu from setup.py):
#   jedXIP.py [archive]                 open an archive
#   jedXIP.py --extract-here archive    open it and extract next to it, into a folder named after it
#   jedXIP.py --compress path           make "<name>.jed" (or .xip / .xar / .zip, whichever you used last) next to a file or folder
#
# Opens: .jed .xip .xar .zip .zipx .rar .7z .arj .bz2 .cab .gz .lz .lzh .tar .uue .xz .z .zst .001 (and .tgz, .tbz2, .txz ...)
# Only ZIP based archives can be changed; every other format can be opened, extracted and tested.

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

from jedXIP_logic import (APP_NAME, APP_VERSION, ARCHIVE_EXTS, ERR_BAD_PASSWORD, ERR_PASSWORD, OPEN_EXTS, READ_ONLY_MESSAGE,
                          XipManager, archive_kind, archive_stem, describe_format, format_bytes, unique_path)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    _BaseTk = TkinterDnD.Tk
    HAS_DND = True
except ImportError:  # the app still works, only drag and drop is off
    DND_FILES = None
    _BaseTk = tk.Tk
    HAS_DND = False

MAX_SEARCH_RESULTS = 2000
# the Open dialog: everything first, then one entry per family
OPEN_FILE_TYPES = [
    ("All supported archives", " ".join("*" + e for e in OPEN_EXTS)),
    ("jedXIP / ZIP archives", "*.jed *.xip *.xar *.zip *.zipx"),
    ("RAR and 7-Zip", "*.rar *.7z"),
    ("TAR and compressed TAR", "*.tar *.tgz *.tbz2 *.tbz *.txz *.tzst *.tlz *.taz *.gz *.bz2 *.xz *.zst *.lz *.lzma *.z"),
    ("Other formats", "*.arj *.cab *.lzh *.lha *.uue *.uu"),
    ("Split archives", "*.001"),
    ("All files", "*.*"),
]
# opening these straight out of an archive can run code, so jedXIP asks first
RISKY_EXTS = {".exe", ".bat", ".cmd", ".com", ".msi", ".scr", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta",
              ".lnk", ".reg", ".jar", ".cpl"}

# ---------------------------------------------------------------------- design language
# Two palettes with the same keys. COLORS always holds the active one (it is changed in place, so
# everything that reads it sees the new theme).
PALETTES = {
    "light": {
        "bg": "#F3F3F3", "card": "#FFFFFF", "border": "#E4E4E4", "stroke": "#D2D2D2",
        "text": "#1B1B1B", "text2": "#5C5C5C", "text3": "#8A8A8A",
        "accent": "#0F6CBD", "accent_hover": "#115EA3", "accent_press": "#0F548C", "on_accent": "#FFFFFF",
        "accent_text": "#0F6CBD", "accent_tint": "#DCEBF8",
        "hover": "#E8E8E8", "press": "#DDDDDD",
        "control": "#FFFFFF", "control_hover": "#F5F5F5", "control_press": "#EBEBEB",
        "select": "#E2EEF9", "row_hover": "#F5F5F5", "track": "#E6E6E6",
        "folder_back": "#E0A93A", "folder_front": "#F5C85A", "file": "#5D84C4", "file_fold": "#A9C0E8",
    },
    "dark": {
        "bg": "#202020", "card": "#2B2B2B", "border": "#383838", "stroke": "#4A4A4A",
        "text": "#FFFFFF", "text2": "#CFCFCF", "text3": "#9D9D9D",
        "accent": "#4CC2FF", "accent_hover": "#6BCBFF", "accent_press": "#42A1D2", "on_accent": "#00202F",
        "accent_text": "#60CDFF", "accent_tint": "#1E3A4C",
        "hover": "#333333", "press": "#2A2A2A",
        "control": "#373737", "control_hover": "#3E3E3E", "control_press": "#303030",
        "select": "#36485A", "row_hover": "#333333", "track": "#424242",
        "folder_back": "#D49B2E", "folder_front": "#F0C35B", "file": "#8FB0E6", "file_fold": "#C5D6F3",
    },
}
COLORS = dict(PALETTES["light"])

# Segoe Fluent Icons (Windows 11) / Segoe MDL2 Assets (Windows 10): (icon font character, plain fallback)
ICONS = {
    "new": ("", "+"), "open": ("", "▸"), "recent": ("", "↺"),
    "extract": ("", "⤓"), "extract_sel": ("", "☑"), "add": ("", "+"),
    "delete": ("", "✕"), "test": ("", "✓"), "save": ("", "↓"),
    "about": ("", "i"), "team": ("", "☺"), "sun": ("", "☀"), "moon": ("", "☾"),
    "up": ("", "↑"), "search": ("", "⌕"), "chevron": ("", "›"),
    "file_tile": ("", "▤"), "folder_tile": ("", "▣"),
}


def set_theme(name):
    COLORS.clear()
    COLORS.update(PALETTES[name])


def system_theme():
    """'light' or 'dark', following the Windows app mode."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
        except OSError:
            pass
    return "light"


def resource_path(name):
    """Finds a bundled file, both when run from source and from a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def config_dir():
    """Settings live in %APPDATA%\\jedXIP, not in whatever folder the app happened to start from."""
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = tempfile.gettempdir()
    return path


def open_in_system(path):
    """Opens a file or folder with the default app."""
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.call(["open", path])
    else:
        subprocess.call(["xdg-open", path])


def apply_titlebar(window, dark):
    """Dark or light title bar on Windows 10 (20H1+) and 11. Silently does nothing anywhere else."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (older builds used 19)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


def rounded_points(x1, y1, x2, y2, r):
    """Corner points for a smooth canvas polygon that looks like a rounded rectangle."""
    return [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r, x2, y2 - r, x2, y2 - r,
            x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
            x1, y1 + r, x1, y1]


def make_icon(kind, zoom=1):
    """Small list icons drawn in code, in the colours of the active theme."""
    c = COLORS
    img = tk.PhotoImage(width=20, height=18)
    if kind == "folder":
        img.put(c["folder_back"], to=(1, 2, 8, 6))       # tab
        img.put(c["folder_back"], to=(1, 4, 19, 15))     # back panel
        img.put(c["folder_front"], to=(1, 6, 19, 16))    # front panel
    else:
        img.put(c["file"], to=(4, 1, 16, 17))            # sheet
        img.put(c["file_fold"], to=(11, 1, 16, 6))       # folded corner
        for y in (9, 11, 13):                            # text lines
            img.put(c["card"], to=(6, y, 14, y + 1))
    return img.zoom(zoom) if zoom > 1 else img


# ---------------------------------------------------------------------- custom widgets
class Tooltip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tooltip_window = None
        self.widget.bind("<Enter>", self.show_tooltip, add="+")
        self.widget.bind("<Leave>", self.hide_tooltip, add="+")
        self.widget.bind("<ButtonPress>", self.hide_tooltip, add="+")

    def show_tooltip(self, event=None):
        if self.tooltip_window or not self.text:
            return
        x = self.widget.winfo_rootx() + 8
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tooltip_window = tk.Toplevel(self.widget)
        self.tooltip_window.wm_overrideredirect(True)
        self.tooltip_window.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tooltip_window, text=self.text, justify=tk.LEFT, background=COLORS["card"],
                 foreground=COLORS["text"], padx=10, pady=6, borderwidth=0, highlightthickness=1,
                 highlightbackground=COLORS["stroke"]).pack()

    def hide_tooltip(self, event=None):
        if self.tooltip_window:
            self.tooltip_window.destroy()
        self.tooltip_window = None

    def update_text(self, new_text):
        self.text = new_text


class Card(tk.Canvas):
    """A rounded surface. Put content into `.body`."""

    def __init__(self, parent, radius=8, inset=4, fill="card", border="border", outer="bg", **kw):
        super().__init__(parent, highlightthickness=0, bd=0, **kw)
        self.radius, self.inset = radius, inset
        self.fill_key, self.border_key, self.outer_key = fill, border, outer
        self._shape = self.create_polygon(rounded_points(1, 1, 30, 30, radius), smooth=True, width=1)
        self.body = tk.Frame(self, bd=0, highlightthickness=0)
        self._win = self.create_window(inset, inset, window=self.body, anchor="nw")
        self.bind("<Configure>", self._on_resize)
        self.retheme()
        registry = getattr(self._root(), "_custom", None)  # so the app re-colours this card on theme change
        if registry is not None:
            registry.append(self)

    def _on_resize(self, event):
        w, h = event.width, event.height
        self.coords(self._shape, *rounded_points(1, 1, max(w - 1, 4), max(h - 1, 4), self.radius))
        self.itemconfigure(self._win, width=max(1, w - 2 * self.inset), height=max(1, h - 2 * self.inset))

    def set_border(self, key):
        self.border_key = key
        self.retheme()

    def retheme(self):
        tk.Canvas.configure(self, background=COLORS[self.outer_key])
        self.itemconfigure(self._shape, fill=COLORS[self.fill_key], outline=COLORS[self.border_key])
        self.body.configure(background=COLORS[self.fill_key])


class CommandButton(tk.Canvas):
    """A flat Fluent button with an optional icon. Styles: 'subtle' (command bar), 'standard', 'accent'."""

    def __init__(self, parent, app, text, command, glyph="", style="subtle", tip=None, outer="bg", height=36):
        self.app = app
        self._bh = app.px(height)
        super().__init__(parent, height=self._bh, highlightthickness=0, bd=0, cursor="hand2")
        self.text, self.command, self.glyph = text, command, glyph
        self.style_name, self.outer_key = style, outer
        self._hover = self._down = self._disabled = False
        self._bw = 10
        self._shape = self.create_polygon(0, 0, 0, 0, 0, 0, smooth=True, width=1)
        self._gid = self.create_text(0, 0, anchor="w")
        self._tid = self.create_text(0, 0, anchor="w")
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, down=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(down=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.tooltip = Tooltip(self, tip) if tip else None
        self._layout()
        app._custom.append(self)

    def _layout(self):
        app = self.app
        font_g, font_t = app.icon_font, app.fonts["main"]
        pad, gap = app.px(12), app.px(8)
        gw = font_g.measure(self.glyph) if self.glyph else 0
        tw = font_t.measure(self.text) if self.text else 0
        both = gap if (gw and tw) else 0
        w = pad * 2 + gw + both + tw
        if not self.text:
            w = max(w, self._bh)
        self._bw = w
        tk.Canvas.configure(self, width=w)
        self.coords(self._shape, *rounded_points(1, 1, w - 1, self._bh - 1, app.px(5)))
        x = pad if self.text else (w - gw) / 2
        cy = self._bh / 2
        self.coords(self._gid, x, cy)
        self.itemconfigure(self._gid, text=self.glyph, font=font_g)
        self.coords(self._tid, x + gw + both, cy)
        self.itemconfigure(self._tid, text=self.text, font=font_t)
        self._paint()

    def _paint(self):
        c, s = COLORS, self.style_name
        active = not self._disabled
        press, hover = active and self._down, active and self._hover
        glyph_fg = None
        if s == "accent":
            fill = c["accent_press"] if press else c["accent_hover"] if hover else c["accent"]
            outline, fg = fill, c["on_accent"]
        elif s == "standard":
            fill = c["control_press"] if press else c["control_hover"] if hover else c["control"]
            outline, fg = c["stroke"], c["text"]
        else:
            fill = c["press"] if press else c["hover"] if hover else c[self.outer_key]
            outline, fg = fill, c["text"]
            glyph_fg = c["accent_text"]
        if self._disabled:
            fg = glyph_fg = c["text3"]
            if s == "accent":
                fill = outline = c["stroke"]
            elif s == "standard":
                fill = c["control"]
        tk.Canvas.configure(self, background=c[self.outer_key])
        self.itemconfigure(self._shape, fill=fill, outline=outline)
        self.itemconfigure(self._gid, fill=glyph_fg or fg)
        self.itemconfigure(self._tid, fill=fg)

    def _set(self, hover=None, down=None):
        if hover is not None:
            self._hover = hover
        if down is not None and not self._disabled:
            self._down = down
        elif down is False:
            self._down = False
        self._paint()

    def _release(self, event):
        was = self._down
        self._set(down=False)
        if was and not self._disabled and 0 <= event.x <= self._bw and 0 <= event.y <= self._bh and self.command:
            self.command()

    def retheme(self):
        self._paint()

    def state(self, flags=None):
        """Same call style as ttk widgets: state(['disabled']) / state(['!disabled'])."""
        if flags is None:
            return ("disabled",) if self._disabled else ()
        for flag in flags:
            if flag == "disabled":
                self._disabled = True
            elif flag == "!disabled":
                self._disabled = False
        self._down = False
        tk.Canvas.configure(self, cursor="arrow" if self._disabled else "hand2")
        self._paint()

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            self.text = kw.pop("text")
            self._layout()
        if cnf or kw:
            return super().configure(cnf, **kw)

    def set_glyph(self, glyph):
        self.glyph = glyph
        self._layout()

    def set_tip(self, text):
        if self.tooltip:
            self.tooltip.update_text(text)


# ---------------------------------------------------------------------- the application
class XipApp(_BaseTk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        try:
            self.iconbitmap(resource_path("jedXIP.ico"))
        except tk.TclError:
            pass
        self.ui_scale = max(1.0, float(self.tk.call("tk", "scaling")) / (96 / 72))
        self.minsize(self.px(1000), self.px(560))

        self.config_file = os.path.join(config_dir(), "config.json")
        self.config = self._load_config()
        self.theme_name = self.config.get("theme") if self.config.get("theme") in PALETTES else system_theme()
        set_theme(self.theme_name)
        self._themed = []   # [(widget, {option: colour key})] re-coloured when the theme changes
        self._custom = []   # Card / CommandButton objects, which draw themselves
        self._setup_fonts()
        self.folder_icon = make_icon("folder", self._icon_zoom())
        self.file_icon = make_icon("file", self._icon_zoom())

        self.logic = XipManager()
        self.source_type = None          # None, 'archive' or 'staged'
        self.source_path = None
        self.view_contents = []
        self.index = {}                  # filename -> entry, for fast lookups
        self.folder_stats = {}           # 'folder/' -> (total size, file count)
        self.staged_paths = []
        self.current_nav_path = ""
        self.item_path_map = {}
        self.task_in_progress = False
        self.cancel_event = threading.Event()
        self.progress_queue = queue.Queue()
        self.password_cache = {}         # archive path -> password, so you are asked only once
        self.temp_dir = tempfile.mkdtemp(prefix="jedxip_preview_")
        self.last_hovered_item = None
        self._task_thread = None
        self._preview_count = 0
        self.recent_files = [p for p in self.config.get("recent_files", []) if isinstance(p, str)]
        self.ratio = None                # packed size / original size of the open archive

        self.geometry(self._saved_size())
        self.configure(background=COLORS["bg"])
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._on_search_changed())
        self.info_vars = {k: tk.StringVar(value="-") for k in ("name", "format", "items", "size", "packed")}
        self.ratio_var = tk.StringVar(value="")
        self.hint_title = tk.StringVar(value="No archive open")

        self._setup_styles()
        self._create_widgets()
        self._bind_shortcuts()
        if HAS_DND:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", self._handle_drag_drop)
        self.protocol("WM_DELETE_WINDOW", self._on_closing)
        apply_titlebar(self, self.theme_name == "dark")
        self._update_state()
        self.populate_view()

    # ------------------------------------------------------------------ scaling, fonts, theme helpers
    def px(self, value):
        """Scales a size in pixels for high-DPI screens."""
        return int(round(value * self.ui_scale))

    def _icon_zoom(self):
        return 2 if self.ui_scale >= 1.75 else 1

    def _setup_fonts(self):
        families = set(tkfont.families(self))
        ui = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue", "DejaVu Sans")
                   if f in families), "Helvetica")
        make = lambda size, weight="normal": tkfont.Font(root=self, family=ui, size=size, weight=weight)
        self.fonts = {"main": make(10), "small": make(9), "bold": make(10, "bold"), "caption": make(9, "bold"),
                      "title": make(15, "bold"), "big": make(12, "bold"), "badge": make(12, "bold")}
        icon_family = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), None)
        self.has_icons = icon_family is not None
        if icon_family:
            self.icon_font = tkfont.Font(root=self, family=icon_family, size=12)
            self.icon_font_small = tkfont.Font(root=self, family=icon_family, size=9)
        else:
            self.icon_font, self.icon_font_small = self.fonts["main"], self.fonts["small"]

    def glyph(self, name):
        return ICONS[name][0 if self.has_icons else 1]

    def th(self, widget, **options):
        """Colours a tk widget from the palette and remembers it for theme changes."""
        widget.configure(**{opt: COLORS[key] for opt, key in options.items()})
        self._themed.append((widget, options))
        return widget

    def _apply_theme(self, name):
        self.theme_name = name
        set_theme(name)
        self.configure(background=COLORS["bg"])
        self._setup_styles()
        self.folder_icon = make_icon("folder", self._icon_zoom())
        self.file_icon = make_icon("file", self._icon_zoom())
        alive = []
        for widget, options in self._themed:
            try:
                widget.configure(**{opt: COLORS[key] for opt, key in options.items()})
                alive.append((widget, options))
            except tk.TclError:
                pass  # the widget was destroyed (a closed dialog)
        self._themed = alive
        custom = []
        for widget in self._custom:
            try:
                widget.retheme()
                custom.append(widget)
            except tk.TclError:
                pass
        self._custom = custom
        self.tree.tag_configure("hover", background=COLORS["row_hover"])
        self._style_menu(self.recent_menu)
        self.theme_btn.set_glyph(self.glyph("sun" if name == "dark" else "moon"))
        self.theme_btn.set_tip("Switch to light theme" if name == "dark" else "Switch to dark theme")
        self._update_breadcrumb_bar()
        self._draw_badge()
        self._draw_ratio()
        self.populate_view()
        apply_titlebar(self, name == "dark")

    def _toggle_theme(self):
        new = "light" if self.theme_name == "dark" else "dark"
        self._apply_theme(new)
        self.config["theme"] = new
        self._save_config()

    # ------------------------------------------------------------------ setup
    @property
    def default_ext(self):
        ext = self.config.get("default_ext", ".xip")
        return ext if ext in ARCHIVE_EXTS else ".xip"

    @property
    def file_types(self):
        """Save dialog types, with the extension you used last on top (that is the one Windows pre-selects)."""
        names = {".jed": "JED Archive", ".xip": "XIP Archive", ".xar": "XAR Archive", ".zip": "ZIP Archive"}
        order = [self.default_ext] + [e for e in ARCHIVE_EXTS if e != self.default_ext]
        return [(names[e], "*" + e) for e in order] + [("All files", "*.*")]

    def _remember_ext(self, path):
        ext = os.path.splitext(path)[1].lower()
        if ext in ARCHIVE_EXTS:
            self.config["default_ext"] = ext

    def _saved_size(self):
        """Only the size is restored, never the position: a saved position can be off screen after a monitor change."""
        match = re.match(r"\d+x\d+", str(self.config.get("geometry") or ""))
        return match.group(0) if match else f"{self.px(1120)}x{self.px(700)}"

    def _setup_styles(self):
        c, f = COLORS, self.fonts
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=c["bg"], foreground=c["text"], font=f["main"], bordercolor=c["border"],
                        focuscolor=c["card"])
        style.configure("TFrame", background=c["bg"])
        style.configure("Treeview", rowheight=self.px(36), font=f["main"], background=c["card"],
                        fieldbackground=c["card"], foreground=c["text"], borderwidth=0, bordercolor=c["card"],
                        lightcolor=c["card"], darkcolor=c["card"])
        style.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["text"])])
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # no inner border
        style.configure("Treeview.Heading", font=f["small"], padding=(self.px(10), self.px(9)), background=c["card"],
                        foreground=c["text2"], relief="flat", borderwidth=0, bordercolor=c["card"],
                        lightcolor=c["card"], darkcolor=c["card"])
        style.map("Treeview.Heading", background=[("active", c["control_hover"])], foreground=[("active", c["text"])])
        for orient in ("Vertical", "Horizontal"):
            style.configure(f"{orient}.TScrollbar", background=c["stroke"], troughcolor=c["card"],
                            bordercolor=c["card"], lightcolor=c["stroke"], darkcolor=c["stroke"],
                            arrowcolor=c["text3"], arrowsize=self.px(12), relief="flat", gripcount=0)
            style.map(f"{orient}.TScrollbar", background=[("active", c["text3"]), ("pressed", c["text3"])],
                      lightcolor=[("active", c["text3"])], darkcolor=[("active", c["text3"])])
        style.configure("Fluent.Horizontal.TProgressbar", background=c["accent"], troughcolor=c["track"],
                        bordercolor=c["track"], lightcolor=c["accent"], darkcolor=c["accent"], thickness=self.px(4))

    def _style_menu(self, menu):
        c = COLORS
        menu.configure(background=c["control"], foreground=c["text"], activebackground=c["select"],
                       activeforeground=c["text"], disabledforeground=c["text3"], relief=tk.FLAT, borderwidth=1,
                       activeborderwidth=0, font=self.fonts["main"])

    def _menu(self, parent):
        menu = tk.Menu(parent, tearoff=0)
        self._style_menu(menu)
        return menu

    def _create_widgets(self):
        self._create_command_bar()
        self._create_statusbar()
        self._create_nav_row()
        self._create_body()

    # ------------------------------------------------------------------ command bar
    def _command(self, parent, text, command, glyph, tip, style="subtle", side=tk.LEFT):
        btn = CommandButton(parent, self, text, command, glyph=self.glyph(glyph), style=style, tip=tip)
        btn.pack(side=side, padx=self.px(2))
        return btn

    def _bar_separator(self, bar):
        sep = self.th(tk.Frame(bar, width=1, height=self.px(20)), background="stroke")
        sep.pack(side=tk.LEFT, padx=self.px(8))

    def _create_command_bar(self):
        bar = self.th(tk.Frame(self, padx=self.px(14), pady=self.px(10)), background="bg")
        bar.pack(side=tk.TOP, fill=tk.X)
        self.new_save_button = self._command(bar, "New", self.create_archive, "new", "New Archive (Ctrl+N)", "accent")
        self.open_button = self._command(bar, "Open", self.open_archive, "open", "Open Archive (Ctrl+O)")
        self.recent_btn = self._command(bar, "Recent", self._show_recent, "recent", "Recently opened archives")
        self.recent_menu = self._menu(self)
        self._populate_recent_files_menu()
        self._bar_separator(bar)
        self.extract_btn = self._command(bar, "Extract all", self.extract_archive, "extract", "Extract All (Ctrl+E)")
        self.extract_sel_btn = self._command(bar, "Extract selected", self.extract_selected, "extract_sel",
                                             "Extract Selected (Ctrl+Shift+E)")
        self._bar_separator(bar)
        self.add_btn = self._command(bar, "Add", self.add_files, "add",
                                     "Add files or a folder to this archive (Ctrl+Shift+A)")
        self.delete_btn = self._command(bar, "Delete", self.delete_selected, "delete",
                                        "Remove the selected items from this archive (Delete)")
        self.test_btn = self._command(bar, "Test", self.test_archive, "test",
                                      "Check that every file in the archive is intact")
        self._command(bar, "", self._show_about_window, "about", "About jedXIP", side=tk.RIGHT)
        self._command(bar, "", self._show_developers_window, "team", "Developers", side=tk.RIGHT)
        dark = self.theme_name == "dark"
        self.theme_btn = self._command(bar, "", self._toggle_theme, "sun" if dark else "moon",
                                       "Switch to light theme" if dark else "Switch to dark theme", side=tk.RIGHT)

    def _show_recent(self):
        btn = self.recent_btn
        try:
            self.recent_menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            self.recent_menu.grab_release()

    # ------------------------------------------------------------------ address bar and search
    def _create_nav_row(self):
        nav = self.th(tk.Frame(self), background="bg")
        nav.pack(side=tk.TOP, fill=tk.X, padx=self.px(16), pady=(0, self.px(12)))
        self.up_btn = CommandButton(nav, self, "", self._go_up, glyph=self.glyph("up"), style="standard",
                                    tip="Up one folder (Backspace)", height=38)
        self.up_btn.pack(side=tk.LEFT, padx=(0, self.px(8)))

        self.search_card = Card(nav, width=self.px(300), height=self.px(38))
        self.search_card.pack(side=tk.RIGHT, padx=(self.px(8), 0))
        sb = self.search_card.body
        self.th(tk.Label(sb, text=self.glyph("search"), font=self.icon_font_small), background="card",
                foreground="text3").pack(side=tk.LEFT, padx=(self.px(10), self.px(4)))
        self.search_entry = self.th(
            tk.Entry(sb, textvariable=self.search_var, relief=tk.FLAT, bd=0, highlightthickness=0,
                     font=self.fonts["main"]),
            background="card", foreground="text", insertbackground="text", selectbackground="accent",
            selectforeground="on_accent")
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=self.px(4), padx=(0, self.px(8)))
        self.search_placeholder = self.th(
            tk.Label(self.search_entry, text="Search in archive", font=self.fonts["main"], cursor="xterm"),
            background="card", foreground="text3")
        self.search_placeholder.place(x=0, rely=0.5, anchor="w")
        self.search_placeholder.bind("<Button-1>", lambda e: self.search_entry.focus_set())
        self.search_entry.bind("<FocusIn>", lambda e: (self.search_card.set_border("accent"), self._update_placeholder()),
                               add="+")
        self.search_entry.bind("<FocusOut>", lambda e: (self.search_card.set_border("border"), self._update_placeholder()),
                               add="+")

        self.address = Card(nav, height=self.px(38))
        self.address.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.breadcrumb_frame = self.address.body
        self._update_breadcrumb_bar()

    def _crumb(self, text, target, current):
        label = tk.Label(self.breadcrumb_frame, text=text, cursor="hand2", padx=self.px(8), pady=self.px(2),
                         font=self.fonts["bold"] if current else self.fonts["main"],
                         background=COLORS["card"], foreground=COLORS["text"] if current else COLORS["text2"])
        label.bind("<Enter>", lambda e: label.configure(background=COLORS["hover"]))
        label.bind("<Leave>", lambda e: label.configure(background=COLORS["card"]))
        label.bind("<Button-1>", lambda e: self._navigate_to(target))
        label.pack(side=tk.LEFT, padx=self.px(1), pady=self.px(2))

    def _update_breadcrumb_bar(self):
        for widget in self.breadcrumb_frame.winfo_children():
            widget.destroy()
        parts = [p for p in self.current_nav_path.strip("/").split("/") if p]
        self._crumb("Root", "", not parts)
        full = ""
        for n, part in enumerate(parts):
            full += part + "/"
            tk.Label(self.breadcrumb_frame, text=self.glyph("chevron"), font=self.icon_font_small,
                     background=COLORS["card"], foreground=COLORS["text3"]).pack(side=tk.LEFT)
            self._crumb(part, full, n == len(parts) - 1)

    # ------------------------------------------------------------------ main area
    def _create_body(self):
        body = self.th(tk.Frame(self), background="bg")
        body.pack(fill=tk.BOTH, expand=True, padx=self.px(16), pady=(0, self.px(8)))
        self.details = Card(body, width=self.px(272))
        self.details.pack(side=tk.LEFT, fill=tk.Y, padx=(0, self.px(12)))
        self._build_details(self.details.body)
        self.list_card = Card(body)
        self.list_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._build_list(self.list_card.body)

    def _build_details(self, b):
        f, pad = self.fonts, self.px(18)
        self.badge = self.th(tk.Canvas(b, width=self.px(56), height=self.px(56), highlightthickness=0, bd=0),
                             background="card")
        self._badge_shape = self.badge.create_polygon(
            rounded_points(1, 1, self.px(55), self.px(55), self.px(14)), smooth=True, width=0)
        self._badge_text = self.badge.create_text(self.px(28), self.px(28), text="◆", font=f["badge"])
        self.badge.pack(anchor=tk.W, padx=pad, pady=(self.px(22), self.px(12)))
        self._draw_badge()
        self.th(tk.Label(b, textvariable=self.info_vars["name"], font=f["big"], wraplength=self.px(230),
                         justify=tk.LEFT, anchor=tk.W), background="card", foreground="text").pack(anchor=tk.W, padx=pad)
        self.th(tk.Label(b, textvariable=self.info_vars["format"], font=f["small"], wraplength=self.px(230),
                         justify=tk.LEFT, anchor=tk.W), background="card", foreground="text2").pack(anchor=tk.W, padx=pad)
        self.th(tk.Frame(b, height=1), background="border").pack(fill=tk.X, padx=pad, pady=self.px(16))
        for key, caption in (("items", "Items"), ("size", "Original size"), ("packed", "Packed size")):
            self.th(tk.Label(b, text=caption, font=f["small"], anchor=tk.W), background="card",
                    foreground="text3").pack(anchor=tk.W, padx=pad)
            self.th(tk.Label(b, textvariable=self.info_vars[key], font=f["main"], anchor=tk.W, wraplength=self.px(230),
                             justify=tk.LEFT), background="card", foreground="text").pack(anchor=tk.W, padx=pad,
                                                                                         pady=(0, self.px(12)))
        self.ratio_canvas = self.th(tk.Canvas(b, height=self.px(6), highlightthickness=0, bd=0), background="card")
        self.ratio_canvas.pack(fill=tk.X, padx=pad, pady=(self.px(2), self.px(6)))
        self.ratio_canvas.bind("<Configure>", lambda e: self._draw_ratio())
        self.th(tk.Label(b, textvariable=self.ratio_var, font=f["small"], anchor=tk.W), background="card",
                foreground="text2").pack(anchor=tk.W, padx=pad)
        self.th(tk.Label(b, text=f"jedXIP {APP_VERSION}  ·  © jedPlatforms", font=f["small"]),
                background="card", foreground="text3").pack(side=tk.BOTTOM, pady=self.px(14))

    def _badge_label(self):
        if self.source_type == "archive":
            word = describe_format(self.source_path).split(" ")[0].strip("()")
            return word.upper()[:4] or "◆"
        return "◆"

    def _draw_badge(self):
        self.badge.itemconfigure(self._badge_shape, fill=COLORS["accent_tint"], outline=COLORS["accent_tint"])
        self.badge.itemconfigure(self._badge_text, text=self._badge_label(), fill=COLORS["accent_text"])

    def _draw_ratio(self):
        cv = self.ratio_canvas
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 8 or h < 2:
            return
        cv.create_polygon(rounded_points(0, 0, w, h, h // 2), smooth=True, fill=COLORS["track"], outline="")
        if self.ratio is not None:
            fill_w = max(h, int(w * min(1.0, self.ratio)))
            cv.create_polygon(rounded_points(0, 0, fill_w, h, h // 2), smooth=True, fill=COLORS["accent"], outline="")

    def _build_list(self, parent):
        self.tree = ttk.Treeview(parent, columns=("size", "modified"), show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="Name", anchor=tk.W)
        self.tree.column("#0", width=self.px(380), stretch=tk.YES)
        self.tree.heading("size", text="Size", anchor=tk.E)
        self.tree.heading("modified", text="Date modified", anchor=tk.W)
        self.tree.column("size", width=self.px(110), anchor=tk.E, stretch=tk.NO)
        self.tree.column("modified", width=self.px(170), anchor=tk.W, stretch=tk.NO)
        self.tree.tag_configure("hover", background=COLORS["row_hover"])
        self.tree.bind("<Button-3>", self._show_context_menu)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Leave>", self._on_tree_leave)
        self.tree.bind("<<TreeviewSelect>>", self.on_item_select)
        self.tree.bind("<Double-1>", self._on_item_double_click)
        scrollbar = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # the welcome panel shown while the list is empty
        hint = ("Drop files or folders here to create an archive,\nor drop an archive (.jed, .zip, .rar, .7z, .tar.gz ...) to open it."
                if HAS_DND else "Create a new archive, or open an existing one to get started.")
        f = self.fonts
        self.empty_hint = self.th(tk.Frame(self.tree), background="card")
        self.th(tk.Label(self.empty_hint, textvariable=self.hint_title, font=f["title"]), background="card",
                foreground="text").pack(pady=(0, self.px(6)))
        self.th(tk.Label(self.empty_hint, text=hint, justify=tk.CENTER, font=f["main"]), background="card",
                foreground="text2").pack()
        buttons = self.th(tk.Frame(self.empty_hint), background="card")
        buttons.pack(pady=(self.px(20), 0))
        CommandButton(buttons, self, "New archive", self.create_archive, glyph=self.glyph("new"), style="accent",
                      outer="card").pack(side=tk.LEFT, padx=self.px(5))
        CommandButton(buttons, self, "Open archive", self.open_archive, glyph=self.glyph("open"), style="standard",
                      outer="card").pack(side=tk.LEFT, padx=self.px(5))

    def _create_statusbar(self):
        self.statusbar_frame = self.th(tk.Frame(self), background="bg")
        self.statusbar_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=self.px(18), pady=(0, self.px(10)))
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = self.th(
            tk.Label(self.statusbar_frame, textvariable=self.status_var, anchor=tk.W, font=self.fonts["small"]),
            background="bg", foreground="text2")
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.progress_bar = ttk.Progressbar(self.statusbar_frame, orient="horizontal", mode="determinate",
                                            length=self.px(260), style="Fluent.Horizontal.TProgressbar")
        self.cancel_btn = CommandButton(self.statusbar_frame, self, "Cancel", self._cancel_task, style="standard",
                                        height=30)

    def _bind_shortcuts(self):
        self.bind("<Control-o>", lambda e: self.open_archive())
        self.bind("<Control-n>", lambda e: self.create_archive())
        self.bind("<Control-e>", lambda e: self.extract_archive())
        self.bind("<Control-E>", lambda e: self.extract_selected())
        self.bind("<Control-A>", lambda e: self.add_files())
        self.bind("<Control-f>", lambda e: (self.search_entry.focus_set(), self.search_entry.select_range(0, tk.END)))
        self.bind("<F5>", lambda e: self._reload_archive())
        self.tree.bind("<Control-a>", self._select_all)
        self.tree.bind("<Return>", lambda e: self._on_item_double_click(e))
        self.tree.bind("<BackSpace>", lambda e: self._go_up())
        self.tree.bind("<Delete>", lambda e: self.delete_selected())
        self.search_entry.bind("<Escape>", lambda e: (self.search_var.set(""), self.tree.focus_set()))

    def _select_all(self, event=None):
        self.tree.selection_set([i for i in self.tree.get_children("") if self.item_path_map.get(i) != ".."])
        return "break"

    # ------------------------------------------------------------------ search box
    def _update_placeholder(self):
        """The grey hint inside the search box is only shown while the box is empty and not being typed in."""
        if not hasattr(self, "search_placeholder"):
            return
        if self.search_var.get() or self.focus_get() is self.search_entry:
            self.search_placeholder.place_forget()
        else:
            self.search_placeholder.place(x=0, rely=0.5, anchor="w")

    def _on_search_changed(self):
        self._update_placeholder()
        self.populate_view()

    # ------------------------------------------------------------------ dialogs
    def _dialog(self, title, width, height):
        """A themed, centred, modal window."""
        win = tk.Toplevel(self)
        win.title(title)
        win.resizable(False, False)
        win.transient(self)
        win.configure(background=COLORS["card"])
        w, h = self.px(width), self.px(height)
        x = self.winfo_rootx() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - h) // 3)
        win.geometry(f"{w}x{h}+{x}+{y}")
        apply_titlebar(win, self.theme_name == "dark")
        win.bind("<Escape>", lambda e: win.destroy())
        try:
            win.wait_visibility()
            win.grab_set()
        except tk.TclError:
            pass
        return win

    def _dialog_button(self, parent, text, command, accent=False):
        return CommandButton(parent, self, text, command, style="accent" if accent else "standard", outer="card",
                             height=34)

    def _plain(self, parent, text, key="text", font="main", **kw):
        return tk.Label(parent, text=text, background=COLORS["card"], foreground=COLORS[key], font=self.fonts[font], **kw)

    def _show_about_window(self):
        f = self.fonts
        win = self._dialog("About jedXIP", 460, 380)
        row = tk.Frame(win, background=COLORS["card"], padx=self.px(24), pady=self.px(16))
        row.pack(side=tk.BOTTOM, fill=tk.X)
        self._dialog_button(row, "Close", win.destroy, accent=True).pack(side=tk.RIGHT)
        frame = tk.Frame(win, background=COLORS["card"], padx=self.px(32), pady=self.px(26))
        frame.pack(expand=True, fill=tk.BOTH)
        logo = tk.Canvas(frame, width=self.px(64), height=self.px(64), highlightthickness=0, bd=0,
                         background=COLORS["card"])
        logo.create_polygon(rounded_points(1, 1, self.px(63), self.px(63), self.px(16)), smooth=True,
                            fill=COLORS["accent"], outline="")
        logo.create_text(self.px(32), self.px(32), text="◆", font=f["title"], fill=COLORS["on_accent"])
        logo.pack()
        self._plain(frame, "jedXIP Archive Manager", font="title").pack(pady=(self.px(12), 0))
        self._plain(frame, f"Version {APP_VERSION}", "text3", "small").pack(pady=(self.px(2), self.px(14)))
        self._plain(frame, "A modern, lightweight tool for creating and managing .jed, .xip, .xar and .zip archives for "
                    "Windows. It also opens RAR, 7Z, TAR, GZ, BZ2, XZ, ZST, LZ, Z, ARJ, CAB, LZH, UUE, ZIPX and split "
                    "(.001) archives.", "text2", wraplength=self.px(380), justify=tk.CENTER).pack()
        self._plain(frame, "© 2026 jedPlatforms", "text3", "small").pack(pady=(self.px(14), 0))

    def _show_developers_window(self):
        f = self.fonts
        developers = [("Kyle L.", "Head of Development"), ("Michael S.", "Lead Backend Developer"),
                      ("Mark A.", "UI/UX Designer")]
        win = self._dialog("Developers", 420, 340)
        row = tk.Frame(win, background=COLORS["card"], padx=self.px(24), pady=self.px(16))
        row.pack(side=tk.BOTTOM, fill=tk.X)
        self._dialog_button(row, "Close", win.destroy, accent=True).pack(side=tk.RIGHT)
        frame = tk.Frame(win, background=COLORS["card"], padx=self.px(28), pady=self.px(24))
        frame.pack(expand=True, fill=tk.BOTH)
        self._plain(frame, "Team behind jedXIP", font="big").pack(anchor=tk.W, pady=(0, self.px(12)))
        for name, role in developers:
            line = tk.Frame(frame, background=COLORS["card"], pady=self.px(8))
            line.pack(fill=tk.X)
            size = self.px(44)
            avatar = tk.Canvas(line, width=size, height=size, highlightthickness=0, bd=0, background=COLORS["card"])
            avatar.create_oval(1, 1, size - 1, size - 1, fill=COLORS["accent_tint"], outline="")
            initials = "".join(part[0] for part in name.replace(".", "").split())[:2].upper()
            avatar.create_text(size // 2, size // 2, text=initials, font=f["bold"], fill=COLORS["accent_text"])
            avatar.pack(side=tk.LEFT)
            text = tk.Frame(line, background=COLORS["card"])
            text.pack(side=tk.LEFT, padx=(self.px(14), 0))
            self._plain(text, name, font="bold").pack(anchor=tk.W)
            self._plain(text, role, "text2", "small").pack(anchor=tk.W)

    def _ask_source_type(self):
        dialog = self._dialog("Choose source", 480, 260)
        result = tk.StringVar()

        def choose(choice):
            result.set(choice)
            dialog.destroy()

        frame = tk.Frame(dialog, background=COLORS["card"], padx=self.px(26), pady=self.px(24))
        frame.pack(fill=tk.BOTH, expand=True)
        self._plain(frame, "What would you like to archive?", font="big").pack(anchor=tk.W, pady=(0, self.px(16)))
        cards = tk.Frame(frame, background=COLORS["card"])
        cards.pack(fill=tk.BOTH, expand=True)
        for column, (key, glyph, title, sub) in enumerate((
                ("files", "file_tile", "Files", "Pick one or more files"),
                ("folder", "folder_tile", "Folder", "Pick a whole folder"))):
            tile = Card(cards, fill="control", border="stroke", outer="card", height=self.px(120))
            tile.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else self.px(6),
                                                                 0 if column == 1 else self.px(6)))
            cards.columnconfigure(column, weight=1, uniform="tiles")
            cards.rowconfigure(0, weight=1)
            body = tile.body
            labels = [tk.Label(body, text=self.glyph(glyph), font=self.icon_font if self.has_icons else self.fonts["big"],
                               foreground=COLORS["accent_text"], cursor="hand2"),
                      tk.Label(body, text=title, font=self.fonts["big"], foreground=COLORS["text"], cursor="hand2"),
                      tk.Label(body, text=sub, font=self.fonts["small"], foreground=COLORS["text2"], cursor="hand2")]
            labels[0].pack(anchor=tk.W, padx=self.px(14), pady=(self.px(14), self.px(4)))
            labels[1].pack(anchor=tk.W, padx=self.px(14))
            labels[2].pack(anchor=tk.W, padx=self.px(14))

            def paint(tile=tile, labels=labels):
                try:
                    inside = self.winfo_containing(*self.winfo_pointerxy())
                    hovered = False
                    while inside is not None:
                        if inside is tile:
                            hovered = True
                            break
                        inside = inside.master
                    tile.fill_key = "control_hover" if hovered else "control"
                    tile.retheme()
                    for label in labels:
                        label.configure(background=COLORS[tile.fill_key])
                except (tk.TclError, KeyError):
                    pass

            paint()
            for part in [tile, body] + labels:
                part.bind("<Button-1>", lambda e, k=key: choose(k))
                part.bind("<Enter>", lambda e, p=paint: self.after(1, p), add="+")
                part.bind("<Leave>", lambda e, p=paint: self.after(1, p), add="+")
        self.wait_window(dialog)
        return result.get()

    # ------------------------------------------------------------------ context menu
    def _show_context_menu(self, event):
        item_id = self.tree.identify_row(event.y)
        if not item_id:
            return
        selection = self.tree.selection()
        if item_id not in selection:
            self.tree.selection_set(item_id)
            selection = (item_id,)
        menu = self._menu(self)
        menu.add_command(label="Copy Path", command=self._copy_item_path)
        if self.source_type == "archive":
            menu.add_separator()
            item_path = self.item_path_map.get(selection[0], "")
            if len(selection) == 1 and item_path and item_path != ".." and not item_path.endswith("/"):
                menu.add_command(label="Preview / Open", command=self._context_preview)
            menu.add_command(label="Extract To...", command=self.extract_selected)
            menu.add_command(label="Extract Here (next to the archive)", command=self._context_extract_here)
            menu.add_command(label="Compress Selected to New Archive...", command=self._context_compress_selected)
            if self.logic.can_modify(self.source_path):
                menu.add_separator()
                menu.add_command(label="Delete from Archive", command=self.delete_selected)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _selected_members(self):
        return [p for p in (self.item_path_map.get(i) for i in self.tree.selection()) if p and p != ".."]

    def _context_preview(self):
        members = self._selected_members()
        if members:
            self._preview_file(members[0])

    def _context_extract_here(self):
        members = self._selected_members()
        if members and self.source_type == "archive":
            self._extract_to(self._default_extract_dir(), members)

    def _context_compress_selected(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        members = self._selected_members()
        if not members:
            return messagebox.showwarning("No Selection", "Please select items to compress.")
        new_path = filedialog.asksaveasfilename(title="Save New Archive As", filetypes=self.file_types,
                                                defaultextension=self.default_ext, initialdir=self._dialog_dir())
        if not new_path:
            return
        self._remember_ext(new_path)
        self._run_task("Compressing selection...", self.logic.create_archive_from_members,
                       self.source_path, members, new_path)

    def _copy_item_path(self):
        members = self._selected_members()
        if not members:
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(members))
        self._set_status_message(f"Copied to clipboard: {members[0]}" + (" ..." if len(members) > 1 else ""))

    # ------------------------------------------------------------------ navigation and view
    def _navigate_to(self, new_path):
        self.current_nav_path = new_path
        self._update_breadcrumb_bar()
        self.up_btn.state(["!disabled"] if new_path else ["disabled"])
        if self.search_var.get():
            self.search_var.set("")  # the trace repopulates the view
        else:
            self.populate_view()

    def _go_up(self):
        if self.current_nav_path:
            parent = os.path.dirname(self.current_nav_path.strip("/"))
            self._navigate_to(parent + "/" if parent else "")
        return "break"

    def _on_item_double_click(self, event=None):
        selection = self.tree.selection()
        if event is not None and getattr(event, "type", None) == tk.EventType.ButtonPress:
            row = self.tree.identify_row(event.y)  # double-clicking empty space must not open the old selection
            if not row:
                return
            selection = (row,)
        if not selection:
            return
        path = self.item_path_map.get(selection[0])
        if path is None:
            return
        if path == "..":
            return self._go_up()
        if path.endswith("/"):
            self._navigate_to(path)
        elif self.source_type == "archive":
            self._preview_file(path)

    def _set_contents(self, contents):
        """Stores the listing and prepares fast lookups and folder totals."""
        self.view_contents = contents
        self.index = {c["filename"]: c for c in contents}
        stats = {}
        for c in contents:
            if c["filename"].endswith("/"):
                continue
            parts = c["filename"].split("/")
            for i in range(1, len(parts)):
                key = "/".join(parts[:i]) + "/"
                size, count = stats.get(key, (0, 0))
                stats[key] = (size + c["size"], count + 1)
        self.folder_stats = stats

    def populate_view(self):
        self.tree.delete(*self.tree.get_children())
        self.item_path_map.clear()
        self.last_hovered_item = None
        query = self.search_var.get().strip().lower()
        if query and self.view_contents:
            self._populate_search(query)
        else:
            self._populate_folder()
        if self.view_contents:
            self.empty_hint.place_forget()
        else:
            self.hint_title.set("This archive is empty" if self.source_type == "archive" else "No archive open")
            self.empty_hint.place(relx=0.5, rely=0.45, anchor="center")

    def _populate_folder(self):
        prefix = self.current_nav_path
        if prefix:
            iid = self.tree.insert("", tk.END, text="  ..", values=("", ""))
            self.item_path_map[iid] = ".."
        children = {}
        for item in self.view_contents:
            path = item["filename"]
            if not path.startswith(prefix):
                continue
            parts = path[len(prefix):].split("/")
            name = parts[0]
            if not name:
                continue
            is_folder = len(parts) > 1
            children[name] = children.get(name, False) or is_folder
        # folders first, then files, each A to Z
        for name in sorted(children, key=lambda n: (not children[n], n.lower())):
            is_folder = children[name]
            full = prefix + name + ("/" if is_folder else "")
            entry = self.index.get(full, {})
            if is_folder:
                size, _count = self.folder_stats.get(full, (0, 0))
                size_text = format_bytes(size)
            else:
                size_text = format_bytes(entry.get("size", 0)) or ("0 B" if entry else "")
            lock = "  \U0001F512" if entry.get("encrypted") else ""
            iid = self.tree.insert("", tk.END, text="  " + name + lock,
                                   image=self.folder_icon if is_folder else self.file_icon,
                                   values=(size_text, entry.get("modified", "")))
            self.item_path_map[iid] = full

    def _populate_search(self, query):
        shown = 0
        for item in self.view_contents:
            path = item["filename"]
            if path.endswith("/") or query not in path.lower():
                continue
            iid = self.tree.insert("", tk.END, text="  " + path, image=self.file_icon,
                                   values=(format_bytes(item["size"]) or "0 B", item["modified"]))
            self.item_path_map[iid] = path
            shown += 1
            if shown >= MAX_SEARCH_RESULTS:
                break
        suffix = f" (showing the first {MAX_SEARCH_RESULTS})" if shown >= MAX_SEARCH_RESULTS else ""
        self._set_status_message(f"{shown} match{'es' if shown != 1 else ''} for \"{query}\"{suffix}")

    def on_item_select(self, event=None):
        selected = self.tree.selection()
        for iid in selected:  # a hover colour must never hide the selection colour
            self.tree.item(iid, tags=())
        if selected:
            total = len(self.tree.get_children(""))
            self._set_status_message(f"{len(selected)} of {total} selected")
        else:
            self._set_status_message(self._default_status())

    def _default_status(self):
        if self.source_type == "archive":
            s = self.logic.summarize(self.view_contents)
            return f"{s['files']} files, {s['folders']} folders"
        if self.source_type == "staged":
            return f"{len(self.staged_paths)} items staged. Press Save to create the archive."
        return "Ready"

    def _on_tree_motion(self, event):
        item_id = self.tree.identify_row(event.y)
        if self.last_hovered_item and self.last_hovered_item != item_id and self.tree.exists(self.last_hovered_item):
            self.tree.item(self.last_hovered_item, tags=())
        self.last_hovered_item = item_id
        if item_id and self.tree.exists(item_id) and item_id not in self.tree.selection():
            self.tree.item(item_id, tags=("hover",))

    def _on_tree_leave(self, event):
        if self.last_hovered_item and self.tree.exists(self.last_hovered_item):
            self.tree.item(self.last_hovered_item, tags=())
        self.last_hovered_item = None

    # ------------------------------------------------------------------ state, config, status
    def _update_state(self):
        """Enables / disables the command bar and updates the details pane."""
        is_archive = self.source_type == "archive"
        staged = self.source_type == "staged"
        self.new_save_button.configure(text="Save" if staged else "New")
        self.new_save_button.set_glyph(self.glyph("save" if staged else "new"))
        self.new_save_button.set_tip("Save Archive" if staged else "New Archive (Ctrl+N)")
        for btn in (self.extract_btn, self.extract_sel_btn, self.test_btn):
            btn.state(["!disabled"] if is_archive else ["disabled"])
        writable = is_archive and self.logic.can_modify(self.source_path)  # RAR, 7Z, TAR ... are read-only
        for btn in (self.add_btn, self.delete_btn):
            btn.state(["!disabled"] if writable else ["disabled"])
        self.up_btn.state(["!disabled"] if self.current_nav_path else ["disabled"])
        self.ratio = None
        self.ratio_var.set("")
        if is_archive:
            s = self.logic.summarize(self.view_contents)
            self.info_vars["name"].set(os.path.basename(self.source_path))
            self.info_vars["format"].set(describe_format(self.source_path))
            self.info_vars["items"].set(f"{s['files']} files, {s['folders']} folders")
            self.info_vars["size"].set(format_bytes(s["size"]) or "0 B")
            self.info_vars["packed"].set(format_bytes(s["packed"]) or "0 B")
            if s["size"] and s["packed"] <= s["size"]:
                self.ratio = s["packed"] / s["size"]
                self.ratio_var.set(f"{100 - round(100 * self.ratio)}% smaller than the original")
        elif staged:
            self.info_vars["name"].set("New archive (not saved yet)")
            self.info_vars["format"].set("-")
            self.info_vars["items"].set(f"{len(self.view_contents)} files")
            self.info_vars["size"].set(format_bytes(sum(c["size"] for c in self.view_contents)) or "0 B")
            self.info_vars["packed"].set("-")
        else:
            for var in self.info_vars.values():
                var.set("-")
        self._draw_badge()
        self._draw_ratio()

    def _load_config(self):
        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_config(self):
        self.config["recent_files"] = self.recent_files
        try:
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(self.config, f)
        except OSError:
            pass  # settings are a convenience, never worth an error

    def _dialog_dir(self):
        if self.source_path and os.path.isdir(os.path.dirname(self.source_path)):
            return os.path.dirname(self.source_path)
        last = self.config.get("last_dir")
        return last if last and os.path.isdir(last) else os.path.expanduser("~")

    def _remember_dir(self, path):
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        if folder and os.path.isdir(folder):
            self.config["last_dir"] = folder

    def _update_recent_files(self, filepath):
        if filepath in self.recent_files:
            self.recent_files.remove(filepath)
        self.recent_files.insert(0, filepath)
        self.recent_files = self.recent_files[:8]
        self._save_config()
        self._populate_recent_files_menu()

    def _populate_recent_files_menu(self):
        self.recent_menu.delete(0, tk.END)
        for path in self.recent_files:
            self.recent_menu.add_command(label=os.path.basename(path), command=lambda p=path: self.open_archive(p))
        if self.recent_files:
            self.recent_menu.add_separator()
            self.recent_menu.add_command(label="Clear list", command=self._clear_recent)
        else:
            self.recent_menu.add_command(label="No recent files", state=tk.DISABLED)

    def _clear_recent(self):
        self.recent_files = []
        self._save_config()
        self._populate_recent_files_menu()

    def _set_status_message(self, message):
        self.status_var.set(message)
        self.update_idletasks()

    # ------------------------------------------------------------------ opening and staging
    def open_archive(self, filepath=None):
        if self.task_in_progress:
            return
        if not filepath:
            filepath = filedialog.askopenfilename(filetypes=OPEN_FILE_TYPES, initialdir=self._dialog_dir())
        if not filepath:
            return
        contents = self.logic.list_contents(filepath)
        if contents is None:
            messagebox.showerror("Error", f"Could not open this archive.\n\n{self.logic.describe_problem(filepath)}")
            self._set_status_message("Error opening file")
            if filepath in self.recent_files and not os.path.exists(filepath):
                self.recent_files.remove(filepath)
                self._save_config()
                self._populate_recent_files_menu()
            return
        self.source_type = "archive"
        self.source_path = filepath
        self._set_contents(contents)
        self.title(f"jedXIP - {os.path.basename(filepath)}")
        self.search_var.set("")
        self._remember_dir(filepath)
        self._navigate_to("")
        self._update_recent_files(filepath)
        self._update_state()
        self._set_status_message(self._default_status())

    def _reload_archive(self, keep_path=True):
        """Re-reads the open archive (after Add / Delete, or F5)."""
        if self.source_type != "archive" or self.task_in_progress:
            return
        contents = self.logic.list_contents(self.source_path)
        if contents is None:
            return self.open_archive(self.source_path)
        nav = self.current_nav_path if keep_path else ""
        self._set_contents(contents)
        while nav and not any(c["filename"].startswith(nav) for c in contents):
            nav = os.path.dirname(nav.strip("/"))
            nav = nav + "/" if nav else ""
        self._navigate_to(nav)
        self._update_state()
        self._set_status_message(self._default_status())

    def _stage_paths(self, paths):
        self.source_type = "staged"
        self.source_path = None
        self.staged_paths = list(paths)
        contents = []
        for path in self.staged_paths:
            try:
                if os.path.isfile(path):
                    contents.append(self._staged_entry(os.path.basename(path), path))
                elif os.path.isdir(path):
                    base = os.path.dirname(os.path.normpath(path))
                    for root, _, files in os.walk(path):
                        for file in files:
                            full = os.path.join(root, file)
                            contents.append(self._staged_entry(os.path.relpath(full, base).replace("\\", "/"), full))
            except OSError:
                continue
        self._set_contents(contents)
        self.title("jedXIP - New Archive")
        self.search_var.set("")
        self._navigate_to("")
        self._update_state()
        self._set_status_message(self._default_status())

    @staticmethod
    def _staged_entry(name, full):
        st = os.stat(full)
        return {"filename": name, "size": st.st_size, "packed": st.st_size, "encrypted": False,
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")}

    def _handle_drag_drop(self, event):
        if self.task_in_progress:
            return
        paths = list(self.tk.splitlist(event.data))
        if not paths:
            return
        # one archive dropped on the window: open it
        if len(paths) == 1 and os.path.isfile(paths[0]) and paths[0].lower().endswith(OPEN_EXTS):
            return self.open_archive(paths[0])
        if self.source_type == "archive" and self.logic.can_modify(self.source_path):
            answer = messagebox.askyesnocancel(
                "Add to archive?",
                f"Add {len(paths)} dropped item{'s' if len(paths) != 1 else ''} to\n{os.path.basename(self.source_path)}?\n\n"
                "Yes: add them to this archive\nNo: start a new archive from them")
            if answer is None:
                return
            if answer:
                return self._add_paths(paths)
        self._stage_paths(paths)

    # ------------------------------------------------------------------ the task runner
    def _run_task(self, action, func, *args, needs_password=False, password=None, on_done=None, dialog="info"):
        """Runs `func(*args, progress_queue=, cancel_event=[, password=])` in a thread.

        The thread only returns (ok, message); everything on screen happens on the main thread,
        so a crash inside a task can never leave the app stuck on "in progress".
        """
        if self.task_in_progress:
            return messagebox.showwarning("In Progress", "Another operation is already in progress.")
        if needs_password and password is None:
            password = self.password_cache.get(self.source_path)
        self.task_in_progress = True
        self.cancel_event = threading.Event()
        self.progress_queue = queue.Queue()  # fresh queue: nothing from an earlier task can leak in
        q, ev = self.progress_queue, self.cancel_event
        ctx = {"action": action, "func": func, "args": args, "needs_password": needs_password,
               "password": password, "on_done": on_done, "dialog": dialog, "result": None, "count": 0}
        self._set_status_message(action)  # the message stays visible next to the progress bar
        self.progress_bar.configure(value=0, maximum=1)
        self.cancel_btn.pack(side=tk.RIGHT, padx=(self.px(8), 0))
        self.progress_bar.pack(side=tk.RIGHT, padx=self.px(6))

        def worker():
            kwargs = {"progress_queue": q, "cancel_event": ev}
            if needs_password:
                kwargs["password"] = password
            try:
                ctx["result"] = func(*args, **kwargs)
            except Exception as e:  # never let a thread die silently
                ctx["result"] = (False, f"Unexpected error: {e}")

        thread = threading.Thread(target=worker, daemon=True)
        self._task_thread = thread
        thread.start()
        self.after(40, self._poll_task, thread, ctx, q)

    def _drain(self, q, ctx):
        """Handles every waiting progress message at once (one per tick was far too slow)."""
        try:
            while True:
                message = q.get_nowait()
                if isinstance(message, dict) and "total" in message:
                    self.progress_bar.configure(maximum=max(1, message["total"]), value=0)
                    ctx["count"] = 0
                elif message == "increment":
                    ctx["count"] += 1
        except queue.Empty:
            pass
        self.progress_bar.configure(value=ctx["count"])

    def _poll_task(self, thread, ctx, q):
        self._drain(q, ctx)
        if thread.is_alive():
            self.after(40, self._poll_task, thread, ctx, q)
        else:
            self._drain(q, ctx)
            self._finish_task(ctx)

    def _cancel_task(self):
        self.cancel_event.set()
        self._set_status_message("Cancelling...")

    def _finish_task(self, ctx):
        self.progress_bar.pack_forget()
        self.cancel_btn.pack_forget()
        self.task_in_progress = False
        ok, msg = ctx["result"] or (False, "The task did not finish.")
        if not ok and ctx["needs_password"] and msg in (ERR_PASSWORD, ERR_BAD_PASSWORD):
            prompt = ("This archive is password protected.\nEnter the password:" if msg == ERR_PASSWORD
                      else "That password is not correct.\nTry again:")
            pw = simpledialog.askstring("Password", prompt, show="*", parent=self)
            if pw:
                return self._run_task(ctx["action"], ctx["func"], *ctx["args"], needs_password=True, password=pw,
                                      on_done=ctx["on_done"], dialog=ctx["dialog"])
            self._set_status_message("Cancelled.")
            return
        if ok:
            if ctx["needs_password"] and ctx["password"]:
                self.password_cache[self.source_path] = ctx["password"]
            self._set_status_message(msg or "Done")
            if ctx["on_done"]:
                ctx["on_done"](msg)
            elif ctx["dialog"] == "info":
                messagebox.showinfo("Success", msg)
        elif msg == "Cancelled.":
            self._set_status_message("Cancelled.")
        else:
            self._set_status_message("An error occurred.")
            messagebox.showerror("Error", msg)

    # ------------------------------------------------------------------ actions
    def _pick_sources(self, title):
        choice = self._ask_source_type()
        if choice == "files":
            return list(filedialog.askopenfilenames(title=title, initialdir=self._dialog_dir()))
        if choice == "folder":
            path = filedialog.askdirectory(title=title, initialdir=self._dialog_dir())
            return [path] if path else []
        return []

    def create_archive(self):
        if self.task_in_progress:
            return
        if self.source_type == "staged":
            sources = self.staged_paths
        else:
            sources = self._pick_sources("Select what to compress")
        if not sources:
            return
        first = os.path.normpath(sources[0])
        if len(sources) != 1:
            suggested = "Archive"
        elif os.path.isfile(first):
            suggested = os.path.splitext(os.path.basename(first))[0]
        else:  # a folder called "v1.2" must stay "v1.2", not "v1"
            suggested = os.path.basename(first) or "Archive"
        ext = self.default_ext
        archive_path = filedialog.asksaveasfilename(title="Save Archive As", filetypes=self.file_types,
                                                    defaultextension=ext, initialfile=suggested + ext,
                                                    initialdir=os.path.dirname(first) or self._dialog_dir())
        if not archive_path:
            return
        self._remember_ext(archive_path)
        self._start_create(sources, archive_path)

    def _start_create(self, sources, archive_path):
        self._run_task("Creating Archive...", self.logic.create_archive, list(sources), archive_path,
                       on_done=lambda msg: (self.open_archive(archive_path), self._set_status_message(msg),
                                            messagebox.showinfo("Success", msg)))

    def _default_extract_dir(self):
        """A folder named after the archive, next to it (never overwrites an existing folder)."""
        return unique_path(archive_stem(self.source_path))

    def _extract_to(self, dest, members=None):
        action = "Extracting..." if members is None else "Extracting selection..."
        func = self.logic.extract_archive if members is None else self.logic.extract_selected
        args = (self.source_path, dest) if members is None else (self.source_path, members, dest)

        def done(msg):
            self._set_status_message(f"Extracted to {dest}")
            if messagebox.askyesno("Extracted", f"{msg}\n\nOpen the folder?"):
                try:
                    open_in_system(dest)
                except OSError as e:
                    messagebox.showerror("Error", f"Could not open the folder.\n{e}")

        self._run_task(action, func, *args, needs_password=True, on_done=done)

    def extract_archive(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        dest = filedialog.askdirectory(title="Select Destination Folder", initialdir=self._dialog_dir())
        if dest:
            self._extract_to(dest)

    def extract_selected(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        members = self._selected_members()
        if not members:
            return messagebox.showwarning("No Selection", "Please select items to extract.")
        dest = filedialog.askdirectory(title="Select Destination Folder", initialdir=self._dialog_dir())
        if dest:
            self._extract_to(dest, members)

    def add_files(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        if not self.logic.can_modify(self.source_path):
            return messagebox.showinfo("Read-only archive", READ_ONLY_MESSAGE)
        paths = self._pick_sources("Select what to add")
        if paths:
            self._add_paths(paths)

    def _add_paths(self, paths):
        prefix = "" if self.search_var.get() else self.current_nav_path  # add into the folder you are looking at
        self._run_task("Adding to archive...", self.logic.add_to_archive, self.source_path, list(paths), prefix,
                       dialog=None, on_done=self._after_change)

    def _after_change(self, msg):
        """After Add / Delete: refresh the list but keep the result message in the status bar."""
        self._reload_archive()
        self._set_status_message(msg)

    def delete_selected(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        if not self.logic.can_modify(self.source_path):
            return messagebox.showinfo("Read-only archive", READ_ONLY_MESSAGE)
        members = self._selected_members()
        if not members:
            return
        what = f"{len(members)} selected items" if len(members) > 1 else f"'{members[0].rstrip('/').split('/')[-1]}'"
        if not messagebox.askyesno("Delete from archive", f"Remove {what} from the archive?\n\n"
                                   "This changes the archive file and cannot be undone.", icon="warning"):
            return
        self._run_task("Removing from archive...", self.logic.delete_members, self.source_path, members,
                       dialog=None, on_done=self._after_change)

    def test_archive(self):
        if self.task_in_progress or self.source_type != "archive":
            return
        self._run_task("Testing archive...", self.logic.test_archive, self.source_path, needs_password=True)

    def _preview_file(self, item_path):
        if os.path.splitext(item_path)[1].lower() in RISKY_EXTS and not messagebox.askyesno(
                "Open program or script?", f"'{os.path.basename(item_path)}' can run code on your computer.\n\n"
                "Only open it if you trust this archive. Open it anyway?", icon="warning", default="no"):
            return
        # every preview gets its own folder, so a file that is still open in another program cannot block it
        self._preview_count += 1
        folder = os.path.join(self.temp_dir, str(self._preview_count))

        def open_it(_msg):
            target = os.path.join(folder, *item_path.split("/"))
            try:
                open_in_system(target)
            except OSError as e:
                messagebox.showerror("Error", f"Could not open the file.\n{e}")
            self._set_status_message("Ready")

        self._run_task(f"Opening: {os.path.basename(item_path)}...", self.logic.extract_selected, self.source_path,
                       [item_path], folder, needs_password=True, on_done=open_it)

    # ------------------------------------------------------------------ command line
    def handle_command_line(self, argv):
        """Runs what the Explorer right-click menu asked for."""
        if not argv:
            return
        if argv[0] == "--compress" and len(argv) > 1:
            paths = [p for p in argv[1:] if os.path.exists(p)]
            if paths:
                first = os.path.normpath(paths[0])
                base = os.path.splitext(first)[0] if os.path.isfile(first) else first
                self._start_create(paths, unique_path(base + self.default_ext))
        elif argv[0] == "--extract-here" and len(argv) > 1 and os.path.isfile(argv[1]):
            self.open_archive(argv[1])
            if self.source_type == "archive":
                self._extract_to(self._default_extract_dir())
        elif os.path.exists(argv[0]):
            self.open_archive(argv[0])

    # ------------------------------------------------------------------ closing
    def _on_closing(self):
        if self.task_in_progress:
            if not messagebox.askyesno("Quit jedXIP", "An operation is still running.\nCancel it and quit?"):
                return
            self.cancel_event.set()
            if self._task_thread is not None:
                self._task_thread.join(timeout=3)  # lets the task remove its temporary .part file
        self.cancel_event.set()
        try:
            if self.state() == "normal":
                self.config["geometry"] = f"{self.winfo_width()}x{self.winfo_height()}"
        except tk.TclError:
            pass
        self._save_config()
        shutil.rmtree(self.temp_dir, ignore_errors=True)
        self.destroy()


def main():
    if sys.platform == "win32":
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = XipApp()
    argv = sys.argv[1:]
    if argv:
        app.after(150, lambda: app.handle_command_line(argv))
    app.mainloop()


if __name__ == "__main__":
    main()