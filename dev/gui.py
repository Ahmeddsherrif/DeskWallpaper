"""Tk front-end (modern Fluent look via sv_ttk when available).

Layout: header (status + one main button) -> wallpaper link -> screens -> collapsible log.
Rarely-changed options live in the Settings dialog; everyday actions are in the tray menu.
The screens map is to scale; click a monitor to edit its link, visibility and sound.
"""
import base64
import io
import os
import queue
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from tkinter import filedialog, messagebox, ttk

import config as C
import winapi as W
from engine import Engine

try:                                   # modern theme (optional - falls back to plain ttk)
    import sv_ttk
except Exception:
    sv_ttk = None
try:                                   # tray icon (optional)
    import pystray
    from PIL import Image, ImageDraw
except Exception:
    pystray = None

FONT = "Segoe UI"
ACCENT = "Accent.TButton" if sv_ttk else "TButton"
SWITCH = "Switch.TCheckbutton" if sv_ttk else "TCheckbutton"
# Status indication: a "●" in front of the text, both drawn in the same state colour.
STATE_FG = {"running": "#2e7d32", "busy": "#b26a00", "error": "#c62828", "stopped": "#6e6e6e"}
# Log line colours per level (Debug is dimmed, Info uses the normal text colour).
LOG_FG = {"Debug": "#8a8a8a", "Info": None, "Warning": "#b26a00", "Error": "#c62828"}
LOG_FONT = (FONT, 9)
LOG_BORDER = "#c9c9c9"
# Screen map colours (neutral greys; change these three to re-theme the map)
MAP_ON, MAP_SELECTED, MAP_OFF = "#6b7075", "#202124", "#d6d6d6"
HINT_FG = "#6e6e6e"              # one-line explanations in the Settings dialog
# On/off switches are drawn by the app (the theme's own switch is blue)
SWITCH_ON = (46, 160, 67)        # green
SWITCH_OFF_LINE = (110, 110, 110)
# Main action button (Start / Apply / Done): dark neutral instead of the theme's blue
BTN_NORMAL, BTN_HOVER, BTN_PRESSED, BTN_DISABLED = (32, 33, 36), (60, 64, 67), (0, 0, 0), (214, 214, 214)
APPLY_KEYS = ("url", "browser", "sound_enabled", "screens", "respect_taskbar", "hide_titlebar",
              "forward_mouse", "forward_keyboard", "keep_awake", "never_pause", "follow_audio",
              "ignore_icons", "pause_when_covered")
LNK_NAME = "Desk Wallpaper.lnk"


# --------------------------------------------------------------- helpers
def normalize_url(text):
    text = text.strip().strip('"')
    if not text:
        return ""
    if os.path.exists(text):
        return Path(text).resolve().as_uri()
    if "://" not in text and not text.startswith(("about:", "data:")):
        return "https://" + text
    return text


def fit_geometry(geo, monitors):
    """Saved window geometry, minus the position if that spot is no longer on any screen."""
    m = re.fullmatch(r"(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?", geo or "")
    if not m:
        return ""
    w, h, x, y = m.groups()
    if x is None:
        return f"{w}x{h}"
    px, py = int(x) + 40, int(y) + 20
    if any(r[0] <= px < r[2] and r[1] <= py < r[3] for r in (mo.rect for mo in monitors)):
        return geo
    return f"{w}x{h}"


def startup_dir():
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
                        "Programs", "Startup")


def startup_enabled():
    return os.path.exists(os.path.join(startup_dir(), LNK_NAME))


def set_startup(on):
    """Create/remove a shortcut in shell:startup (no admin needed)."""
    lnk = os.path.join(startup_dir(), LNK_NAME)
    if not on:
        if os.path.exists(lnk):
            os.remove(lnk)
        return
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Only available in the built DeskWallpaper.exe.")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DW_LNK);"
          "$s.TargetPath=$env:DW_EXE;$s.Arguments='--minimized';$s.WorkingDirectory=$env:DW_DIR;$s.Save()")
    env = dict(os.environ, DW_LNK=lnk, DW_EXE=sys.executable, DW_DIR=os.path.dirname(sys.executable))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, check=True,
                   creationflags=0x08000000, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=20)


try:
    from appicon import make_tray_image   # same drawing as the exe icon
except Exception:
    make_tray_image = None


# ------------------------------------------------------------------- app
class LinkFields(ttk.Frame):
    """One field for each part of a sync link (page, Firebase database, key) plus a Copy full link button.

    It edits a full-link StringVar in both directions: typing in a field rebuilds  page?db=...&key=...,
    and a link pasted into the full-link box is split back into the fields. Other query parts are kept.
    """
    def __init__(self, parent, fallback=None, browse=None):
        super().__init__(parent)
        self.var, self._trace, self._guard, self._extra = None, None, False, []
        self._fallback = fallback or (lambda: "")
        self.page_v, self.db_v, self.key_v = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.columnconfigure(1, weight=1)
        ttk.Label(self, text="URL").grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Entry(self, textvariable=self.page_v).grid(row=0, column=1, columnspan=2 if browse else 3, sticky="ew")
        if browse:
            ttk.Button(self, text="Browse…", command=browse).grid(row=0, column=3, padx=(8, 0), sticky="ew")
        ttk.Label(self, text="Database").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        ttk.Entry(self, textvariable=self.db_v).grid(row=1, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(self, text="Key").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        self.key_entry = ttk.Entry(self, textvariable=self.key_v, show="•")
        self.key_entry.grid(row=2, column=1, sticky="ew", pady=(6, 0))
        self.show_v = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text="Show", variable=self.show_v,
                        command=lambda: self.key_entry.config(show="" if self.show_v.get() else "•")
                        ).grid(row=2, column=2, padx=(8, 0), pady=(6, 0))
        self.copy_btn = ttk.Button(self, text="Copy full link", command=self.copy)
        self.copy_btn.grid(row=2, column=3, padx=(8, 0), pady=(6, 0))
        for v in (self.page_v, self.db_v, self.key_v):
            v.trace_add("write", lambda *a: self._compose())

    def set_var(self, var):
        """Point the fields at another full-link variable (a screen was selected)."""
        if self.var is not None and self._trace:
            try:
                self.var.trace_remove("write", self._trace)
            except Exception:
                pass
        self.var = var
        self._trace = var.trace_add("write", lambda *a: self._parse()) if var is not None else None
        self._parse()

    def _parse(self):
        text = (self.var.get() if self.var is not None else "").strip()
        page, db, key, extra = text, "", "", []
        try:
            u = urlsplit(text)
            if u.scheme in ("http", "https") and u.netloc:
                pairs = parse_qsl(u.query, keep_blank_values=True)
                db = next((v for k, v in pairs if k in ("db", "rt")), "")
                key = next((v for k, v in pairs if k == "key"), "")
                extra = [(k, v) for k, v in pairs if k not in ("db", "rt", "key")]
                page = urlunsplit((u.scheme, u.netloc, u.path, "", u.fragment))
        except ValueError:
            pass
        self._guard = True
        try:
            self._extra = extra
            for var, val in ((self.page_v, page), (self.db_v, db), (self.key_v, key)):
                if var.get() != val:
                    var.set(val)
        finally:
            self._guard = False

    def _compose(self):
        if self._guard or self.var is None:
            return
        page, db, key = self.page_v.get().strip(), self.db_v.get().strip(), self.key_v.get().strip()
        if not page:
            return
        if "://" not in page and not os.path.exists(page):
            page = "https://" + page
        params = list(self._extra) + [(k, v) for k, v in (("db", db), ("key", key)) if v]
        try:
            u = urlsplit(page)
            link = urlunsplit((u.scheme, u.netloc, u.path, urlencode(params, safe=":/", quote_via=quote), u.fragment))
        except ValueError:
            return
        if link != self.var.get():
            self._guard = True      # the change came from here: no need to split it again
            try:
                self.var.set(link)
            finally:
                self._guard = False

    def copy(self):
        link = normalize_url(self.var.get() if self.var is not None else "") or normalize_url(self._fallback())
        if not link:
            return
        self.clipboard_clear()
        self.clipboard_append(link)
        self.update()
        self.copy_btn.config(text="Copied ✓")
        self.after(1600, lambda: self.copy_btn.config(text="Copy full link"))


class App:
    def __init__(self, root, url_override=None, minimized=False):
        self.root = root
        self.cfg = C.load_config()
        if url_override:
            self.cfg["url"] = url_override
        self.engine = Engine()
        self.engine.start()
        self.running = False
        self.closing = False
        self.applied = None            # engine-relevant settings last sent to the engine
        self.monitors = W.list_monitors()
        self.screen_vars = {}
        self.sel_dev = None
        self.map_boxes = []
        self.tray = None
        self.tray_state = {}
        self.phase = "stopped"         # stopped / starting / running / paused
        self._start_job = None         # pending delayed auto-start
        self.settings_apply = None
        self.advanced_open = False
        self.ui_q = queue.Queue()
        self.mode = "light"
        self._save_job = None
        self.log_open = bool(self.cfg["log_open"])
        self.settings_win = None
        self._stop_shown = False

        root.title("Desk Wallpaper")
        root.geometry(fit_geometry(self.cfg["window_geometry"], self.monitors) or "860x680")
        self._build_vars()
        self._build_menu()
        self.apply_theme()
        self._build()
        self._layout_log()
        last = self.cfg["last_screen"]
        self._select(last if last in self.screen_vars else next(
            (m.device for m in self.monitors if m.primary),
            self.monitors[0].device if self.monitors else None))
        self._fit_window(grow=True)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<Unmap>", self._on_unmap)
        root.bind("<Control-Return>", lambda e: self.apply())
        root.bind("<Control-comma>", lambda e: self.open_settings())
        root.bind("<Configure>", lambda e: self._schedule_save() if e.widget is root else None)
        self._start_tray()
        root.after(150, self._poll)

        C.emit("Info", "Desk Wallpaper started")
        C.emit("Debug", "Screens: " + (", ".join(
            f"{m.name} {m.width}x{m.height}{' (primary)' if m.primary else ''}" for m in self.monitors)
            or "none found"))
        C.emit("Debug", f"Settings file: {C.CONFIG_PATH}")
        if self.cfg["auto_start"]:
            delay = max(0, int(self.cfg["startup_delay_seconds"]))
            C.emit("Info", f"Auto-start enabled, starting in {delay}s" if delay else "Auto-start enabled")
            self._set_status(f"Starting in {delay}s…" if delay else "Starting…", "busy")
            self.phase = "starting"
            self._start_job = root.after(delay * 1000 + 100, self.apply)
        if minimized or self.cfg["start_minimized"]:
            root.after(50, self.minimize_now)

    # ----------------------------------------------------------- variables
    def _build_vars(self):
        cfg = self.cfg
        self.url_var = tk.StringVar(value=cfg["url"])
        self.browser_var = tk.StringVar(value=cfg["browser"])
        try:
            delay = int(cfg["startup_delay_seconds"])
        except (TypeError, ValueError):
            delay = 3
        self.delay_var = tk.IntVar(value=delay)
        self.opt_vars = {k: tk.BooleanVar(value=bool(cfg[k])) for k in (
            "minimize_to_tray", "start_minimized", "auto_start", "respect_taskbar",
            "hide_titlebar", "forward_mouse", "forward_keyboard", "keep_awake", "never_pause",
            "follow_audio", "ignore_icons", "pause_when_covered")}
        self.login_var = tk.BooleanVar(value=startup_enabled())
        # the switch reads "Show desktop icons"; the saved setting is its opposite, "ignore_icons"
        self.icons_var = tk.BooleanVar(value=not self.opt_vars["ignore_icons"].get())
        self.icons_var.trace_add("write", lambda *a: self._on_icons_changed())
        try:
            keep = max(20, min(5000, int(cfg["log_keep_lines"])))
        except (TypeError, ValueError):
            keep = 200
        self.keep_var = tk.IntVar(value=keep)
        self.keep_var.trace_add("write", lambda *a: self._on_keep_changed())
        for m in self.monitors:
            s = C.screen_setting(cfg, m.device, m.primary)
            # configs saved with the old master "Sound" switch off keep every screen muted
            self.screen_vars[m.device] = {"show": tk.BooleanVar(value=s["show"]),
                                          "sound": tk.BooleanVar(value=s["sound"] and bool(cfg["sound_enabled"])),
                                          "url": tk.StringVar(value="")}
        watched = [self.url_var, self.browser_var, self.delay_var, *self.opt_vars.values()]
        for v in self.screen_vars.values():
            watched += list(v.values())
        for var in watched:
            var.trace_add("write", lambda *a: self._changed())

    # ---------------------------------------------------------------- menu
    def _build_menu(self):
        bar = tk.Menu(self.root)
        m = tk.Menu(bar, tearoff=0)
        m.add_command(label="Start / Apply changes", accelerator="Ctrl+Enter", command=self.apply)
        m.add_command(label="Stop wallpaper", command=self.stop)
        m.add_command(label="Settings…", accelerator="Ctrl+,", command=self.open_settings)
        m.add_separator()
        m.add_command(label="Minimize", command=self.minimize_now)
        m.add_command(label="Exit (stops everything)", command=self.exit_app)
        bar.add_cascade(label="File", menu=m)

        m = tk.Menu(bar, tearoff=0)
        m.add_command(label="Identify screens", command=self.identify)
        m.add_command(label="Refresh screen list", command=self.refresh_screens)
        m.add_separator()
        m.add_command(label="Show wallpaper on all screens", command=lambda: self._set_all("show", True))
        m.add_command(label="Hide wallpaper on all screens", command=lambda: self._set_all("show", False))
        m.add_command(label="Sound on all screens", command=lambda: self._set_all("sound", True))
        m.add_command(label="Sound on no screens", command=lambda: self._set_all("sound", False))
        bar.add_cascade(label="Screens", menu=m)

        m = tk.Menu(bar, tearoff=0)
        m.add_command(label="Open settings folder", command=lambda: os.startfile(C.APP_DIR))
        m.add_command(label="Show / hide log panel", command=self._toggle_log)
        m.add_command(label="Clear log panel", command=self.clear_log)
        m.add_command(label="Open log file", command=self.open_log)
        bar.add_cascade(label="Help", menu=m)
        self.root.config(menu=bar)

    # --------------------------------------------------------------- theme
    def apply_theme(self):
        if sv_ttk:
            try:
                sv_ttk.set_theme("light")
            except Exception:
                pass
        style = ttk.Style()
        self.bg = style.lookup("TFrame", "background") or "#fafafa"
        self.fg = style.lookup("TLabel", "foreground") or "#1a1a1a"
        self.root.configure(bg=self.bg)
        self.switch = self._make_switch_style(style)
        self.primary = self._make_button_style(style)

    def _make_button_style(self, style):
        """Dark neutral main button (stretchable rounded image). Falls back to the theme's accent button."""
        try:
            from PIL import Image, ImageDraw
            scale = max(1.0, float(self.root.tk.call("tk", "scaling")) * 72 / 96)
            rad, ss = round(6 * scale), 4
            size = 2 * rad + 4
            resample = getattr(Image, "Resampling", Image).LANCZOS

            def render(color):
                img = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
                ImageDraw.Draw(img).rounded_rectangle((0, 0, size * ss - 1, size * ss - 1), rad * ss,
                                                      fill=color + (255,))
                img = img.resize((size, size), resample)
                buf = io.BytesIO()
                img.save(buf, "PNG")
                return tk.PhotoImage(master=self.root, data=base64.b64encode(buf.getvalue()))

            self._btn_imgs = {k: render(c) for k, c in (("n", BTN_NORMAL), ("h", BTN_HOVER),
                                                        ("p", BTN_PRESSED), ("d", BTN_DISABLED))}
            im = {k: str(v) for k, v in self._btn_imgs.items()}
            name = "Dark.TButton"
            style.element_create("DarkButton.bg", "image", im["n"], ("disabled", im["d"]),
                                 ("pressed", im["p"]), ("active", im["h"]),
                                 border=(rad, rad, rad, rad), sticky="nswe")
            style.layout(name, [("DarkButton.bg", {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [
                    ("Button.label", {"sticky": "nswe"})]})]})])
            style.configure(name, foreground="#ffffff", padding=(16, 6), anchor="center")
            style.map(name, foreground=[("disabled", "#8a8a8a")])
            ttk.Button(self.root, style=name).destroy()            # fails here if the layout is bad
            return name
        except Exception as e:
            C.log(f"dark button unavailable, using theme accent button: {e}")
            return ACCENT

    def _make_switch_style(self, style):
        """Green on/off switch. Returns the ttk style name; falls back to the theme's own switch
        (blue) if Pillow is missing or anything goes wrong."""
        try:
            from PIL import Image, ImageDraw
            scale = max(1.0, float(self.root.tk.call("tk", "scaling")) * 72 / 96)
            w, h, gap, ss = round(40 * scale), round(20 * scale), round(8 * scale), 4
            resample = getattr(Image, "Resampling", Image).LANCZOS

            def render(on, disabled):
                img = Image.new("RGBA", ((w + gap) * ss, h * ss), (0, 0, 0, 0))
                d = ImageDraw.Draw(img)
                r = h * ss // 2
                box = (0, 0, w * ss - 1, h * ss - 1)
                if on:
                    a = 110 if disabled else 255
                    d.rounded_rectangle(box, r, fill=SWITCH_ON + (a,))
                    kr, cx = int(h * ss * 0.32), w * ss - r
                    d.ellipse((cx - kr, r - kr, cx + kr, r + kr), fill=(255, 255, 255, 255))
                else:
                    a = 110 if disabled else 255
                    d.rounded_rectangle(box, r, outline=SWITCH_OFF_LINE + (a,), width=max(2, int(1.6 * scale * ss)))
                    kr, cx = int(h * ss * 0.25), r
                    d.ellipse((cx - kr, r - kr, cx + kr, r + kr), fill=SWITCH_OFF_LINE + (a,))
                img = img.resize((w + gap, h), resample)
                buf = io.BytesIO()
                img.save(buf, "PNG")
                return tk.PhotoImage(master=self.root, data=base64.b64encode(buf.getvalue()))

            self._switch_imgs = {k: render(*k) for k in ((False, False), (True, False), (False, True), (True, True))}
            im = {k: str(v) for k, v in self._switch_imgs.items()}
            name = "Green.TCheckbutton"
            style.element_create("GreenSwitch.indicator", "image", im[(False, False)],
                                 ("disabled", "selected", im[(True, True)]),
                                 ("disabled", im[(False, True)]),
                                 ("selected", im[(True, False)]),
                                 width=w + gap, height=h, sticky="")
            style.layout(name, [("Checkbutton.padding", {"sticky": "nswe", "children": [
                ("GreenSwitch.indicator", {"side": "left", "sticky": ""}),
                ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                    ("Checkbutton.label", {"sticky": "nswe"})]})]})])
            style.configure(name, padding=(0, 3))
            ttk.Checkbutton(self.root, style=name).destroy()      # fails here (not later) if the layout is bad
            return name
        except Exception as e:
            C.log(f"green switch unavailable, using theme switch: {e}")
            return SWITCH

    # -------------------------------------------------------------- layout
    def _build(self):
        main = ttk.Frame(self.root, padding=(18, 14, 18, 12))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=2)
        self.main = main

        # header: title | status | buttons
        head = ttk.Frame(main)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        head.columnconfigure(1, weight=1)
        self.head = head
        self.title_lbl = ttk.Label(head, text="Desk Wallpaper", font=(FONT, 16, "bold"))
        self.title_lbl.grid(row=0, column=0, sticky="w")

        pill = ttk.Frame(head)
        pill.grid(row=0, column=1, sticky="e", padx=14)
        self.status_var = tk.StringVar(value="● Stopped")
        self.status_lbl = ttk.Label(pill, textvariable=self.status_var, wraplength=330, justify="left",
                                    foreground=STATE_FG["stopped"])
        self.status_lbl.pack(side="left")
        head.bind("<Configure>", lambda e: self._wrap_status())

        # One primary action at a time: Start -> Apply changes (when edited) -> Stop.
        # A separate Stop button only appears next to "Apply changes".
        btns = ttk.Frame(head)
        btns.grid(row=0, column=2, sticky="e")
        self.btns = btns
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop)
        self.main_btn = ttk.Button(btns, text="Start", style=self.primary, command=self.apply)
        self.main_btn.pack(side="left")
        ttk.Button(btns, text="Settings…", command=self.open_settings).pack(side="left", padx=(8, 0))

        body = ttk.Frame(main)
        body.grid(row=1, column=0, sticky="nsew")
        self._build_screens(body)
        self._build_log(main)

    # ------------------------------------------------------------------ log
    def _build_log(self, parent):
        box = ttk.Frame(parent)
        box.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        self.log_box = box

        bar = ttk.Frame(box)
        bar.grid(row=0, column=0, sticky="ew")
        self.log_btn = ttk.Button(bar, text="▼ Log", width=7, command=self._toggle_log)
        self.log_btn.pack(side="left")
        ttk.Label(bar, text="Keep lines:").pack(side="left", padx=(14, 6))
        ttk.Spinbox(bar, from_=20, to=5000, increment=50, width=6, textvariable=self.keep_var
                    ).pack(side="left")
        ttk.Button(bar, text="Clear log", command=self.clear_log).pack(side="right")

        body = ttk.Frame(box)
        body.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.log_body = body
        t = tk.Text(body, height=4, wrap="word", font=LOG_FONT, bg="#ffffff", fg=self.fg,
                    relief="flat", borderwidth=0, padx=6, pady=4, state="disabled",
                    highlightthickness=1, highlightbackground=LOG_BORDER, highlightcolor=LOG_BORDER)
        sb = ttk.Scrollbar(body, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        for level, color in LOG_FG.items():
            t.tag_configure(level, foreground=color or self.fg)
        t.bind("<Button-1>", lambda e: t.focus_set())        # so Ctrl+C works on selected lines
        t.bind("<Control-a>", lambda e: (t.tag_add("sel", "1.0", "end-1c"), "break")[1])
        self.log_text = t

    def _layout_log(self, grow=False):
        """Show/hide the log body and give the freed (or needed) space to the right widgets."""
        if self.log_open:
            self.log_body.grid()
            self.log_btn.config(text="▼ Log")
            self.main.rowconfigure(2, weight=1)
        else:
            self.log_body.grid_remove()
            self.log_btn.config(text="▶ Log")
            self.main.rowconfigure(2, weight=0)
        self._fit_window(grow)

    def _wrap_status(self):
        """The status text wraps to whatever room the title and buttons leave."""
        room = self.head.winfo_width() - self.title_lbl.winfo_reqwidth() - self.btns.winfo_reqwidth() - 40
        self.status_lbl.config(wraplength=max(120, room))

    def _fit_window(self, grow=False):
        """Minimum window size = what the content really needs (the screen map can't be squeezed away).
        Grows the window if it is currently smaller than that."""
        if not hasattr(self, "head"):
            return
        self.root.update_idletasks()
        minw = self.title_lbl.winfo_reqwidth() + self.btns.winfo_reqwidth() + 120 + 36 + 28
        minw = max(minw, 560)
        minh = self.root.winfo_reqheight()
        self.root.minsize(minw, minh)
        if grow and self.root.state() == "normal":
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if w < minw or h < minh:
                self.root.geometry(f"{max(w, minw)}x{max(h, minh)}")

    def _toggle_log(self):
        self.log_open = not self.log_open
        self._layout_log(grow=True)
        self._schedule_save()

    def _keep(self):
        try:
            return max(20, min(5000, int(self.keep_var.get())))
        except (tk.TclError, ValueError):
            return 200                  # field is empty / mid-typing

    def _on_keep_changed(self):
        if hasattr(self, "log_text"):
            self._trim_log()
            self._schedule_save()

    def _trim_log(self):
        t = self.log_text
        extra = int(t.index("end-1c").split(".")[0]) - 1 - self._keep()
        if extra > 0:
            t.configure(state="normal")
            t.delete("1.0", f"{extra + 1}.0")
            t.configure(state="disabled")

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _drain_log(self):
        """Move queued log lines (from any thread) into the panel; stick to the bottom if it was there."""
        items = []
        try:
            while len(items) < 300:
                items.append(C.LOG_QUEUE.get_nowait())
        except queue.Empty:
            pass
        if not items:
            return
        t = self.log_text
        at_end = t.yview()[1] >= 0.999
        t.configure(state="normal")
        for stamp, level, text in items:
            t.insert("end", f"{stamp} [{level}] {text}\n", level)
        t.configure(state="disabled")
        self._trim_log()
        if at_end:
            t.see("end")

    def _build_screens(self, t):
        t.columnconfigure(0, weight=1)
        t.rowconfigure(1, weight=1)

        # wallpaper link: URL / Database / Key (used by every screen without a link of its own)
        row = ttk.Frame(t)
        row.grid(row=0, column=0, sticky="ew")
        row.columnconfigure(0, weight=1)
        self.url_fields = LinkFields(row, browse=lambda: self._pick_html(self.url_var))
        self.url_fields.grid(row=0, column=0, sticky="ew")
        self.url_fields.set_var(self.url_var)
        self.url_hint = ttk.Label(row, text="", foreground=STATE_FG["error"])   # only shown when there is a problem
        self.url_hint.grid(row=1, column=0, sticky="w", pady=(2, 0))

        # map + selected screen
        mid = ttk.Frame(t)
        mid.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(0, weight=1)
        self.map = tk.Canvas(mid, height=120, highlightthickness=0, bg=self.bg)
        self.map.grid(row=0, column=0, sticky="nsew", pady=(2, 8))
        self.map.bind("<Configure>", lambda e: self.redraw_map())
        self.map.bind("<Button-1>", self._map_click)

        det = ttk.LabelFrame(mid, text=" Screen ", padding=12)
        det.grid(row=1, column=0, sticky="ew")
        det.columnconfigure(1, weight=1)
        self.det_title = det
        self.det_show = ttk.Checkbutton(det, text="Show wallpaper", style=self.switch)
        self.det_show.grid(row=0, column=0, sticky="w")
        self.det_sound = ttk.Checkbutton(det, text="Play sound", style=self.switch)
        self.det_sound.grid(row=0, column=1, sticky="w", padx=(24, 0))

    # ------------------------------------------------------------- settings
    def open_settings(self):
        """Set-and-forget options. The switches use the same variables as before, so changes still
        count as edits ("Apply changes") and are saved automatically."""
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.deiconify()
            self._bring_forward(self.settings_win)
            return
        top = tk.Toplevel(self.root)
        self.settings_win = top
        top.title("Settings")
        top.configure(bg=self.bg)
        on_screen = self.root.state() not in ("withdrawn", "iconic")     # "zoomed" counts too
        if on_screen:                  # a dialog owned by a hidden window would be hidden with it
            top.transient(self.root)
        top.resizable(False, False)
        top.bind("<Escape>", lambda e: top.destroy())

        scale = max(1.0, float(self.root.tk.call("tk", "scaling")) * 72 / 96)
        wrap, indent = round(300 * scale), round(48 * scale)
        o = self.opt_vars

        def section(parent, title, first=False):
            ttk.Label(parent, text=title, font=(FONT, 11, "bold")
                      ).pack(anchor="w", pady=(0 if first else 18, 0))

        def hint(parent, text):
            ttk.Label(parent, text=text, foreground=HINT_FG, wraplength=wrap, justify="left"
                      ).pack(anchor="w", padx=(indent, 0))

        def option(parent, text, explanation, var, **kw):
            w = ttk.Checkbutton(parent, text=text, variable=var, style=self.switch, **kw)
            w.pack(anchor="w", pady=(6, 0))
            hint(parent, explanation)
            return w

        body = ttk.Frame(top, padding=(22, 16, 22, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure((0, 1), weight=1, uniform="col")
        left, right = ttk.Frame(body), ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nw", padx=(0, 28))
        right.grid(row=0, column=1, sticky="nw")

        section(left, "Startup and tray", first=True)
        option(left, "Launch at Windows startup", "Opens minimized at sign-in and starts the wallpaper.",
               self.login_var, command=self._toggle_startup)
        ttk.Button(left, text="Open startup folder", command=lambda: os.startfile(startup_dir())
                   ).pack(anchor="w", padx=(indent, 0), pady=(4, 0))
        option(left, "Start the wallpaper when the app opens", "No need to press Start.", o["auto_start"])
        d = ttk.Frame(left)
        d.pack(anchor="w", padx=(indent, 0), pady=(4, 0))
        ttk.Label(d, text="Delay in seconds").pack(side="left")
        ttk.Spinbox(d, from_=0, to=120, width=5, textvariable=self.delay_var).pack(side="left", padx=8)
        option(left, "Start minimized", "Opens without showing the main window.", o["start_minimized"])
        tray_sw = option(left, "Keep running in the tray",
                         "Closing or minimizing hides the window. Quit from the tray menu.",
                         o["minimize_to_tray"])
        if self.tray is None:
            tray_sw.state(["disabled"])
            ttk.Label(left, text="Tray icon unavailable (pystray/Pillow missing or failed).",
                      foreground=STATE_FG["error"], wraplength=wrap).pack(anchor="w", padx=(indent, 0))

        section(right, "Display and sound", first=True)
        option(right, "Show desktop icons",
               "Icons and the desktop right-click menu work. Empty space stays clickable wallpaper.",
               self.icons_var)
        option(right, "Follow the Windows audio device",
               "Reopens pages with sound when you switch speakers or headphones.", o["follow_audio"])
        section(right, "Input")
        option(right, "Clickable wallpaper", "Clicks, hover and scrolling reach the page.",
               o["forward_mouse"])
        option(right, "Type into the wallpaper", "Keys typed on the bare desktop go to the page.",
               o["forward_keyboard"])
        section(right, "Performance")
        option(right, "Keep screens awake", "Stops the screens and PC from sleeping while running.",
               o["keep_awake"])

        # rarely changed: collapsed until asked for
        adv_btn = ttk.Button(body, command=lambda: self._toggle_advanced(top, adv_btn, adv))
        adv_btn.grid(row=1, column=0, sticky="w", pady=(18, 0))
        adv = ttk.Frame(body)
        adv.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        adv.columnconfigure((0, 1), weight=1, uniform="adv")
        a_left, a_right = ttk.Frame(adv), ttk.Frame(adv)
        a_left.grid(row=0, column=0, sticky="nw", padx=(0, 28))
        a_right.grid(row=0, column=1, sticky="nw")
        option(a_left, "Disable browser throttling", "Keeps pages running at full speed when covered.",
               o["never_pause"])
        option(a_left, "Pause screens covered by a full-screen app",
               "Freezes that screen's page (saves CPU/GPU) and resumes when the app closes.",
               o["pause_when_covered"])
        option(a_left, "Keep clear of the taskbar", "The page stops at the taskbar instead of going behind it.",
               o["respect_taskbar"])
        option(a_right, "Hide the browser title bar", "Moves the title bar out of view.", o["hide_titlebar"])
        ttk.Label(a_right, text="Browser").pack(anchor="w", pady=(10, 2))
        b = ttk.Frame(a_right)
        b.pack(fill="x")
        b.columnconfigure(0, weight=1)
        ttk.Entry(b, textvariable=self.browser_var, width=28).grid(row=0, column=0, sticky="ew")
        ttk.Button(b, text="Browse…", command=self.pick_browser).grid(row=0, column=1, padx=(8, 0))
        ttk.Label(a_right, text='"auto" uses Edge, otherwise Chrome.', foreground=HINT_FG).pack(anchor="w")
        self._show_advanced(adv_btn, adv)

        # Apply lives here too: the main window may be hidden in the tray
        foot = ttk.Frame(body)
        foot.grid(row=3, column=0, columnspan=2, sticky="e", pady=(18, 0))
        ttk.Button(foot, text="Done", command=top.destroy).pack(side="right")
        self.settings_apply = ttk.Button(foot, text="Apply changes", style=self.primary, command=self.apply)
        self._update_buttons()

        top.update_idletasks()
        if on_screen:                  # centre over the main window
            x = self.root.winfo_x() + max(0, (self.root.winfo_width() - top.winfo_reqwidth()) // 2)
            y = self.root.winfo_y() + max(0, (self.root.winfo_height() - top.winfo_reqheight()) // 3)
        else:                          # centre on the primary screen
            l, t, r, btm = next((m.work for m in self.monitors if m.primary),
                                (0, 0, top.winfo_screenwidth(), top.winfo_screenheight()))
            x = l + max(0, (r - l - top.winfo_reqwidth()) // 2)
            y = t + max(0, (btm - t - top.winfo_reqheight()) // 3)
        top.geometry(f"+{x}+{y}")
        self._keep_on_screen(top, x, y)
        self._bring_forward(top)

    def _show_advanced(self, button, frame):
        button.config(text=("▼" if self.advanced_open else "▶") + " Advanced")
        if self.advanced_open:
            frame.grid()
        else:
            frame.grid_remove()

    def _toggle_advanced(self, top, button, frame):
        self.advanced_open = not self.advanced_open
        self._show_advanced(button, frame)
        self._keep_on_screen(top)

    def _keep_on_screen(self, top, x=None, y=None):
        """Move a dialog up if its bottom edge would fall below the screen it is on."""
        top.update_idletasks()
        if x is None:
            x, y = top.winfo_x(), top.winfo_y()
        for m in self.monitors:
            l, t, r, b = m.work
            if l <= x + 40 < r and t <= y + 20 < b:
                title = 40             # room for the window's own title bar
                new_y = max(t, min(y, b - top.winfo_reqheight() - title))
                if new_y != y:
                    top.geometry(f"+{x}+{new_y}")
                return

    @staticmethod
    def _bring_forward(top):
        """Raise a window even when the request came from the tray."""
        top.lift()
        top.attributes("-topmost", True)
        top.attributes("-topmost", False)
        top.focus_force()

    # ------------------------------------------------------- screen map
    def _cur(self):
        return self.screen_vars[self.sel_dev]

    def _select(self, device):
        self.sel_dev = device
        if device is None:
            return
        m = next(x for x in self.monitors if x.device == device)
        v = self._cur()
        self.det_title.config(text=f" {m.name} · {m.width}×{m.height}" + ("  ★ primary " if m.primary else " "))
        self.det_show.config(variable=v["show"])
        self.det_sound.config(variable=v["sound"])
        self._changed()

    def _map_click(self, e):
        for dev, x0, y0, x1, y1 in reversed(self.map_boxes):
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self._select(dev)
                return

    def redraw_map(self):
        c = self.map
        c.delete("all")
        c.config(bg=self.bg)
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 120)
        self.map_boxes = []
        if not self.monitors:
            c.create_text(w / 2, h / 2, text="No screens found", fill=self.fg)
            return
        minx = min(m.rect[0] for m in self.monitors)
        maxx = max(m.rect[2] for m in self.monitors)
        miny = min(m.rect[1] for m in self.monitors)
        maxy = max(m.rect[3] for m in self.monitors)
        sw, sh = maxx - minx, maxy - miny
        pad = 8
        scale = min((w - 2 * pad) / sw, (h - 2 * pad) / sh)
        ox, oy = (w - sw * scale) / 2, (h - sh * scale) / 2
        off_fg = "#7a7a7a"
        for m in self.monitors:
            v = self.screen_vars[m.device]
            show = v["show"].get()
            sound = show and v["sound"].get()
            x0 = ox + (m.rect[0] - minx) * scale + 3
            y0 = oy + (m.rect[1] - miny) * scale + 3
            x1 = ox + (m.rect[2] - minx) * scale - 3
            y1 = oy + (m.rect[3] - miny) * scale - 3
            sel = m.device == self.sel_dev
            c.create_rectangle(x0, y0, x1, y1,
                               fill=(MAP_SELECTED if sel else MAP_ON) if show else MAP_OFF,
                               outline=MAP_SELECTED if sel else self.bg,
                               width=3 if sel else 1)
            fg = "#ffffff" if show else off_fg
            cx, cy, bh = (x0 + x1) / 2, (y0 + y1) / 2, y1 - y0
            big = max(12, min(30, int(bh / 3)))
            c.create_text(cx, cy - (bh * 0.18 if bh > 70 else 0), text=m.number, fill=fg,
                          font=(FONT, big, "bold"))
            if bh > 70:
                label = ("★ " if m.primary else "") + f"{m.width}×{m.height}"
                c.create_text(cx, cy + bh * 0.08, text=label, fill=fg, font=(FONT, 9))
                state = "Hidden" if not show else ("♪ Sound on" if sound else "Muted")
                c.create_text(cx, cy + bh * 0.26, text=state, fill=fg, font=(FONT, 9, "bold" if sound else "normal"))
            self.map_boxes.append((m.device, x0, y0, x1, y1))

    # ----------------------------------------------------------- state sync
    def _changed(self):
        if not hasattr(self, "map"):
            return
        if self.sel_dev:
            v = self._cur()
            on = v["show"].get()
            self.det_sound.state(["!disabled"] if on else ["disabled"])
        if not self.url_var.get().strip():
            self.url_hint.config(text="Paste a link (https://…) or choose an HTML file.")
        else:
            self.url_hint.config(text="")
        self.redraw_map()
        self._update_buttons()
        self._schedule_save()

    def _set_all(self, key, value):
        for v in self.screen_vars.values():
            v[key].set(value)

    def _is_dirty(self):
        if self.applied is None:
            return True
        now = self.collect()
        return any(now[k] != self.applied[k] for k in APPLY_KEYS)

    def _update_buttons(self):
        """One primary button: Start -> Apply changes (only when something was edited) -> Stop."""
        show_stop = False
        if not self.running:
            self.main_btn.config(text="Resume" if self.phase == "paused" else "Start",
                                 style=self.primary, command=self.apply)
        elif self._is_dirty():
            self.main_btn.config(text="Apply changes", style=self.primary, command=self.apply)
            show_stop = True
        else:
            self.main_btn.config(text="Stop", style="TButton", command=self.stop)
        if show_stop and not self._stop_shown:
            self.stop_btn.pack(side="left", padx=(0, 8), before=self.main_btn)
        elif not show_stop and self._stop_shown:
            self.stop_btn.pack_forget()
        changed, self._stop_shown = show_stop != self._stop_shown, show_stop
        if changed:
            self._fit_window(grow=True)
        if self.settings_apply is not None and self.settings_apply.winfo_exists():
            if show_stop:                      # running with unapplied edits
                self.settings_apply.pack(side="right", padx=(0, 8))
            else:
                self.settings_apply.pack_forget()

    def _set_status(self, text, kind):
        self.status_var.set("● " + text)
        self.status_lbl.config(foreground=STATE_FG[kind])

    # -------------------------------------------------------------- actions
    def _pick_html(self, var):
        p = filedialog.askopenfilename(title="Choose an HTML file (or cancel and type a link)",
                                       filetypes=[("Web pages", "*.html *.htm"), ("All files", "*.*")])
        if p:
            var.set(Path(p).resolve().as_uri())

    def pick_browser(self):
        p = filedialog.askopenfilename(title="Choose msedge.exe or chrome.exe",
                                       filetypes=[("Programs", "*.exe"), ("All files", "*.*")])
        if p:
            self.browser_var.set(p)

    def refresh_screens(self):
        """Re-read the monitors (keeps settings of screens that are still there)."""
        old = self.screen_vars
        self.monitors = W.list_monitors()
        C.emit("Info", f"Screen list refreshed ({len(self.monitors)} found)")
        self.screen_vars = {}
        for m in self.monitors:
            if m.device in old:
                self.screen_vars[m.device] = old[m.device]
            else:
                s = C.screen_setting(self.cfg, m.device, m.primary)
                v = {"show": tk.BooleanVar(value=s["show"]),
                     "sound": tk.BooleanVar(value=s["sound"] and bool(self.cfg["sound_enabled"])),
                     "url": tk.StringVar(value="")}
                for var in v.values():
                    var.trace_add("write", lambda *a: self._changed())
                self.screen_vars[m.device] = v
        if self.sel_dev not in self.screen_vars:
            self.sel_dev = None
        self._select(self.sel_dev or (self.monitors[0].device if self.monitors else None))

    def identify(self):
        for m in W.list_monitors():
            t = tk.Toplevel(self.root)
            t.overrideredirect(True)
            t.attributes("-topmost", True)
            w, h = 260, 150
            t.geometry(f"{w}x{h}+{m.rect[0] + (m.width - w) // 2}+{m.rect[1] + (m.height - h) // 2}")
            tk.Label(t, text=m.number, font=(FONT, 64, "bold"), bg=MAP_SELECTED, fg="white"
                     ).pack(expand=True, fill="both")
            t.after(2500, t.destroy)

    def open_log(self):
        path = os.path.join(C.APP_DIR, C.DEFAULTS["log_file"])
        if os.path.exists(path):
            os.startfile(path)
        else:
            messagebox.showinfo("Desk Wallpaper", "No log file yet - nothing has gone wrong.")

    def _toggle_startup(self):
        try:
            set_startup(self.login_var.get())
            C.emit("Info", "Launch at Windows startup: " + ("on" if self.login_var.get() else "off"))
            if self.login_var.get():           # the point of starting at login (the shortcut
                self.opt_vars["auto_start"].set(True)    # itself already asks to open minimized)
        except Exception as e:
            self.login_var.set(startup_enabled())
            C.emit("Error", f"Could not change Windows startup: {e}")
            messagebox.showerror("Desk Wallpaper", f"Could not change Windows startup:\n{e}")

    def collect(self, raw=False):
        """Current UI state as a config dict (raw=True keeps URLs exactly as typed)."""
        norm = (lambda t: t.strip()) if raw else normalize_url
        cfg = dict(self.cfg)
        cfg["url"] = norm(self.url_var.get())
        cfg["browser"] = self.browser_var.get().strip() or "auto"
        cfg["sound_enabled"] = True            # per-screen "Play sound" is the only sound control now
        try:
            cfg["startup_delay_seconds"] = max(0, int(self.delay_var.get()))
        except (tk.TclError, ValueError):
            cfg["startup_delay_seconds"] = 3
        screens = dict(cfg.get("screens", {}))      # keeps settings of unplugged screens
        for dev, v in self.screen_vars.items():
            screens[dev] = {"show": v["show"].get(), "sound": v["sound"].get(),
                            "url": norm(v["url"].get())}
        cfg["screens"] = screens
        for key, var in self.opt_vars.items():
            cfg[key] = var.get()
        return cfg

    # ---------------------------------------------------------- persistence
    def _snapshot(self):
        cfg = self.collect(raw=True)
        if self.root.state() == "normal":
            cfg["window_geometry"] = self.root.geometry()
        else:
            cfg["window_geometry"] = self.cfg.get("window_geometry", "")
        cfg["last_screen"] = self.sel_dev or ""
        cfg["log_open"] = self.log_open
        cfg["log_keep_lines"] = self._keep()
        return cfg

    def _schedule_save(self):
        """Every change is written to the JSON a moment later (debounced)."""
        if self.closing or not hasattr(self, "log_text"):
            return
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(700, self._save_now)

    def _save_now(self):
        self._save_job = None
        try:
            snap = self._snapshot()
            C.save_config(snap)
            for key in ("window_geometry", "last_screen"):
                self.cfg[key] = snap[key]
        except Exception as e:
            C.emit("Warning", f"Autosave failed: {e}")

    def apply(self):
        if self.closing:
            return
        if self._cancel_delayed_start():
            self.phase = "stopped"
            self._set_status("Stopped", "stopped")
            self._update_buttons()
        cfg = self.collect()
        shown = [m for m in self.monitors if self.screen_vars[m.device]["show"].get()]
        if not shown:
            messagebox.showwarning("Desk Wallpaper", "Turn on at least one screen first.")
            return
        for m in shown:
            if not (cfg["screens"][m.device]["url"] or cfg["url"]):
                self._select(m.device)
                messagebox.showwarning("Desk Wallpaper", f"{m.name} has no URL and there is no default URL.")
                return
        recent = [u for u in [cfg["url"], *cfg.get("recent_urls", [])] if u]
        cfg["recent_urls"] = list(dict.fromkeys(recent))[:8]
        self.cfg = cfg
        self.applied = dict(cfg)
        try:
            C.save_config({**self._snapshot(), "url": cfg["url"], "recent_urls": cfg["recent_urls"],
                           "screens": cfg["screens"]})
        except Exception as e:
            C.emit("Error", f"Could not save settings: {e}")
            messagebox.showerror("Desk Wallpaper", f"Could not save settings:\n{e}")
        C.emit("Debug", f"Apply requested ({len(shown)} screen{'s' if len(shown) != 1 else ''} enabled)")
        self._set_status("Starting…", "busy")
        self.phase = "starting"
        self.engine.apply(cfg)
        self._update_buttons()

    def _cancel_delayed_start(self):
        """Drop a pending auto-start. True if there was one."""
        job, self._start_job = self._start_job, None
        if job:
            self.root.after_cancel(job)
        return bool(job)

    def stop(self):
        C.emit("Info", "Stop requested")
        self._cancel_delayed_start()
        self.engine.stop()

    def pause(self):
        C.emit("Info", "Pause requested")
        self._cancel_delayed_start()
        self.engine.pause()

    def toggle_wallpaper(self):
        """The tray's Start / Pause / Resume item."""
        if self.running or self.phase == "starting":
            self.pause()
        else:
            self.apply()

    def toggle_icons(self):
        self.icons_var.set(not self.icons_var.get())

    def _on_icons_changed(self):
        """Takes effect at once: no "Apply changes" and no restarted windows."""
        visible = self.icons_var.get()
        if self.applied is not None:
            self.applied["ignore_icons"] = not visible
        self.engine.show_icons(visible)
        self.opt_vars["ignore_icons"].set(not visible)

    def _poll(self):
        try:
            while True:
                text, running = self.engine.status.get_nowait()
                self.running = running
                if text.startswith(("Starting", "Waiting")):
                    self.phase = "starting"
                elif text == "Paused":
                    self.phase = "paused"
                else:
                    self.phase = "running" if running else "stopped"
                if self.phase == "starting":
                    kind = "busy"
                elif text.startswith("Error") or " - " in text or "·" in text and ": " in text:
                    kind = "error"
                elif running:
                    kind = "running"
                else:
                    kind = "stopped"
                self._set_status(text, kind)
                self._update_buttons()
        except queue.Empty:
            pass
        try:
            while True:
                ev = self.ui_q.get_nowait()
                {"show": self.restore, "toggle": self.toggle_wallpaper, "reload": self.engine.reload,
                 "icons": self.toggle_icons, "settings": self.open_settings, "exit": self.exit_app}[ev]()
        except queue.Empty:
            pass
        if not self.closing:
            self._sync_tray()
            self._drain_log()
            self.root.after(150, self._poll)

    # ------------------------------------------------------- tray / window
    def _tray_state(self):
        """What the tray menu shows. A plain dict, because the tray thread must not touch Tk."""
        busy = self.phase == "starting"
        if self.running or busy:
            toggle = "Pause wallpaper"
        else:
            toggle = "Resume wallpaper" if self.phase == "paused" else "Start wallpaper"
        return {"toggle": toggle, "reload": self.running and not busy, "icons": self.icons_var.get()}

    def _start_tray(self):
        """The tray icon stays up for as long as the app runs."""
        self.tray_state = self._tray_state()
        if pystray is None:
            return

        def send(event):
            return lambda: self.ui_q.put(event)

        def state(key):
            return lambda item: self.tray_state[key]

        try:
            menu = pystray.Menu(
                pystray.MenuItem("Open Desk Wallpaper", send("show"), default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(state("toggle"), send("toggle")),
                pystray.MenuItem("Reload page", send("reload"), enabled=state("reload")),
                pystray.MenuItem("Show desktop icons", send("icons"), checked=state("icons")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Settings…", send("settings")),
                pystray.MenuItem("Exit", send("exit")))
            tray = pystray.Icon("DeskWallpaper", make_tray_image(), "Desk Wallpaper", menu)
            tray.run_detached()
            self.tray = tray
        except Exception as e:
            C.emit("Warning", f"Tray icon unavailable: {e}")

    def _sync_tray(self):
        state = self._tray_state()
        if state == self.tray_state:
            return
        self.tray_state = state
        if self.tray is not None:
            try:
                self.tray.update_menu()
            except Exception as e:
                C.log(f"tray menu update failed: {e}")

    def _tray_ok(self):
        """True when the window may hide in the tray."""
        return self.tray is not None and self.opt_vars["minimize_to_tray"].get()

    def _on_close(self):
        if self._tray_ok():
            self._to_tray()
        else:
            self.exit_app()

    def minimize_now(self):
        if self._tray_ok():
            self._to_tray()
        else:
            self.root.iconify()

    def _on_unmap(self, event):
        if event.widget is self.root and self.root.state() == "iconic" and self._tray_ok():
            self.root.after_idle(self._to_tray)

    def _to_tray(self):
        self.root.withdraw()
        C.emit("Debug", "Minimized to the system tray")

    def restore(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()

    # ---------------------------------------------------------------- exit
    def exit_app(self):
        """Close everything: wallpaper windows, leftover browser sessions, tray, this app."""
        if self.closing:
            return
        self.closing = True
        try:
            C.save_config(self._snapshot())
        except Exception:
            pass
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.engine.quit()
        self.engine.join(25)
        self.root.destroy()


def run_gui(url_override=None, minimized=False):
    root = tk.Tk()
    try:                                   # window / taskbar icon = tray icon = exe icon
        from PIL import ImageTk
        root._icon = ImageTk.PhotoImage(make_tray_image())
        root.iconphoto(True, root._icon)
    except Exception:
        pass
    App(root, url_override, minimized)
    root.mainloop()
