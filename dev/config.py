"""Config load/save + logging. Everything persistent lives in /app/DeskWallpaper_Config.json.

Internally the app uses a flat dict (DEFAULTS); on disk it is stored grouped into sections.
Old flat config files are migrated automatically on first load.
"""
import base64
import json
import os
import queue
import re
import sys
import time
import traceback
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

CONFIG_NAME = "DeskWallpaper_Config.json"
CONFIG_VERSION = 2


def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    here = os.path.dirname(os.path.abspath(__file__))
    app = os.path.normpath(os.path.join(here, "..", "app"))
    return app if os.path.isdir(app) else here


APP_DIR = _app_dir()
CONFIG_PATH = os.path.join(APP_DIR, CONFIG_NAME)

DEFAULTS = {
    # wallpaper
    "url": "https://example.com",
    "browser": "auto",                 # "auto" = Edge, else Chrome, or a full path
    # API: ONE string, copied from Apps Script (run setup): <web app address>?key=<access key>.
    # It is kept encrypted (Windows DPAPI) and is never written to a link, the recent list or the log.
    "api": "",
    "recent_urls": [],
    # sound
    "sound_enabled": False,
    # per screen, keyed by Windows device name, e.g. "\\\\.\\DISPLAY1":
    #   {"show": True, "sound": False, "url": ""}   (blank url = use the default url)
    # Screens not listed show the wallpaper, muted (sound is switched on per screen).
    "screens": {},
    # behavior
    "respect_taskbar": True,
    "hide_titlebar": True,
    "titlebar_height": 0,
    "forward_mouse": True,
    "forward_keyboard": True,
    "keep_awake": True,                # stop Windows turning the screens off / sleeping
    "never_pause": True,               # stop the browser throttling or pausing the page
    "ignore_icons": True,              # hide the desktop icons while running: the wallpaper owns the pointer
    "follow_audio": True,              # sound follows the Windows default playback device
    # startup
    "auto_start": False,
    "start_minimized": False,
    "minimize_to_tray": False,
    "startup_delay_seconds": 3,
    # window (remembered between runs)
    "window_geometry": "",
    "last_screen": "",
    "log_open": True,                  # log panel expanded
    "log_keep_lines": 200,             # lines kept in the log panel
    # advanced
    "profile_dir": "",
    "extra_browser_args": [],
    "load_delay_seconds": 1.0,
    "startup_timeout_seconds": 20,
    "log_file": "DeskWallpaper.log",
}

# flat key -> (section, name in file); file order = order here
SECTIONS = {
    "wallpaper": {"url": "default_url", "browser": "browser", "recent_urls": "recent_urls"},
    "sound": {"sound_enabled": "enabled"},
    "behavior": {"respect_taskbar": "respect_taskbar", "hide_titlebar": "hide_titlebar",
                 "titlebar_height": "titlebar_height", "forward_mouse": "forward_mouse",
                 "forward_keyboard": "forward_keyboard", "keep_awake": "keep_awake",
                 "never_pause": "never_pause", "follow_audio": "follow_audio_device",
                 "ignore_icons": "ignore_icons"},
    "startup": {"auto_start": "auto_start", "start_minimized": "start_minimized",
                "minimize_to_tray": "minimize_to_tray", "startup_delay_seconds": "delay_seconds"},
    "window": {"window_geometry": "geometry", "last_screen": "last_screen",
               "log_open": "log_open", "log_keep_lines": "log_keep_lines"},
    "advanced": {"profile_dir": "profile_dir", "extra_browser_args": "extra_browser_args",
                 "load_delay_seconds": "load_delay_seconds",
                 "startup_timeout_seconds": "startup_timeout_seconds", "log_file": "log_file"},
}


# Live log shown in the GUI. Any thread can call emit(); the GUI drains LOG_QUEUE.
LOG_QUEUE = queue.Queue()
LEVELS = ("Debug", "Info", "Warning", "Error")


def emit(level, text):
    """Add one line to the in-app log (thread-safe). Warning/Error are also written to the log file."""
    now = time.time()
    stamp = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int((now % 1) * 1000):03d}"
    for line in str(text).splitlines() or [""]:
        LOG_QUEUE.put((stamp, level if level in LEVELS else "Info", line))
    if level in ("Warning", "Error"):
        log(text)


def log(text):
    """Write to DeskWallpaper.log (file only)."""
    try:
        path = os.path.join(APP_DIR, DEFAULTS["log_file"])
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text.rstrip() + "\n")
    except Exception:
        pass


# ------------------------------------------------------------ secrets
# The access key is encrypted with Windows DPAPI: only this Windows user can read it back, and a copied
# config file (or a screenshot of it, or a git push) holds nothing usable. Off Windows it is only obscured.
try:
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
except Exception:                       # not Windows (development only)
    ctypes = None

_ENTROPY = b"DeskWallpaper.api-key.v1"


def _dpapi(data, protect):
    def blob(raw):
        buf = ctypes.create_string_buffer(raw, len(raw))
        return _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    src, keep1 = blob(data)
    ent, keep2 = blob(_ENTROPY)
    out = _Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    args = (ctypes.byref(src), "DeskWallpaper", ctypes.byref(ent), None, None, 0, ctypes.byref(out)) if protect else \
           (ctypes.byref(src), None, ctypes.byref(ent), None, None, 0, ctypes.byref(out))
    if not fn(*args):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def protect_secret(text):
    if not text:
        return ""
    raw = text.encode("utf-8")
    try:
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    except Exception:
        return "plain:" + base64.b64encode(raw).decode("ascii")


def unprotect_secret(stored):
    try:
        kind, _, body = str(stored or "").partition(":")
        raw = base64.b64decode(body)
        return (_dpapi(raw, False) if kind == "dpapi" else raw).decode("utf-8") if kind in ("dpapi", "plain") else ""
    except Exception:
        log("Could not read the saved API key (it was saved by another Windows user?). Paste it again.")
        return ""


def _query(url):
    try:
        return urlsplit(url)
    except ValueError:
        return None


def strip_credentials(url):
    """(url without key= / url= parameters, api string or ""): an old link ending in ?key=... can still be pasted."""
    parts = _query(url) if isinstance(url, str) else None
    if not parts or not parts.query:
        return url, ""
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    key = next((v for k, v in pairs if k == "key"), "")
    api = next((v for k, v in pairs if k == "url"), "")
    if not key and not api:
        return url, ""
    rest = urlencode([(k, v) for k, v in pairs if k not in ("key", "url")])
    return urlunsplit(parts._replace(query=rest)), (f"{api}?key={key}" if api and key else "")


def extract_credentials(cfg):
    """Move credentials found in any saved link into the one API field, so no link carries a secret."""
    def clean(u):
        new, api = strip_credentials(u)
        if api and not cfg.get("api"):
            cfg["api"] = api
        return new
    cfg["url"] = clean(cfg.get("url", ""))
    cfg["recent_urls"] = list(dict.fromkeys(clean(u) for u in cfg.get("recent_urls", []) if u))
    for s in cfg.get("screens", {}).values():
        s["url"] = clean(s.get("url", ""))
    return cfg


def api_problem(api):
    """Why the API string cannot work, or "" when it looks right."""
    api = (api or "").strip()
    if not api:
        return ""
    p = _query(api)
    if not p or p.scheme != "https" or p.netloc != "script.google.com" or not p.path.endswith("/exec"):
        return "Paste the API line from Apps Script (https://script.google.com/.../exec?key=...)."
    if len(dict(parse_qsl(p.query)).get("key", "")) < 16:
        return "The API line has no key. Run setup again in Apps Script and copy the whole line."
    return ""


def _site(url):
    p = _query(url)
    if not p or p.scheme not in ("http", "https"):
        return None
    first = [x for x in p.path.split("/") if x][:1]      # github.io/<repo>: another repo is another site
    return (p.scheme, p.netloc.lower(), tuple(first))


def final_url(cfg, url):
    """The address the browser opens: the page plus #api=<API string>. The fragment is never sent to any server, and
    it is only added to the main wallpaper's own site, never to some other link a screen might use."""
    api = (cfg.get("api") or "").strip()
    if not url or not api or api_problem(api) or _site(url) is None or _site(url) != _site(cfg.get("url", "")):
        return url
    return urlunsplit(urlsplit(url)._replace(fragment="api=" + quote(api, safe="")))


def redact(text):
    """For logs: hide the API string wherever it appears."""
    return re.sub(r"(api=|key=)[^&\s\"')]+", r"\1***", str(text))


def to_nested(cfg):
    out = {"version": CONFIG_VERSION}
    for section, keys in SECTIONS.items():
        out[section] = {name: cfg.get(flat, DEFAULTS[flat]) for flat, name in keys.items()}
        if section == "wallpaper":
            out["api"] = {"connection": protect_secret(cfg.get("api", ""))}   # encrypted, right after the wallpaper link
        if section == "sound":      # per-screen settings sit right after the sound switch
            out["screens"] = {
                dev: {"enabled": bool(s.get("show", True)), "sound": bool(s.get("sound", False)),
                      "url": str(s.get("url", "") or "")}
                for dev, s in cfg.get("screens", {}).items() if isinstance(s, dict)}
    return out


def from_nested(data):
    cfg = json.loads(json.dumps(DEFAULTS))
    if "version" in data or any(k in data for k in SECTIONS):
        for section, keys in SECTIONS.items():
            part = data.get(section)
            if isinstance(part, dict):
                for flat, name in keys.items():
                    if name in part:
                        cfg[flat] = part[name]
        api = data.get("api")
        if isinstance(api, dict):
            cfg["api"] = unprotect_secret(api.get("connection", ""))
        screens = data.get("screens")
        if isinstance(screens, dict):
            cfg["screens"] = {
                dev: {"show": bool(s.get("enabled", True)), "sound": bool(s.get("sound", False)),
                      "url": str(s.get("url", "") or "")}
                for dev, s in screens.items() if isinstance(s, dict)}
    else:                               # legacy flat file (earlier versions)
        for key in DEFAULTS:
            if key in data:
                cfg[key] = data[key]
    if not isinstance(cfg["screens"], dict):
        cfg["screens"] = {}
    if not isinstance(cfg["extra_browser_args"], list):
        cfg["extra_browser_args"] = []
    if not isinstance(cfg["recent_urls"], list):
        cfg["recent_urls"] = []
    return extract_credentials(cfg)


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return from_nested(data)
    except FileNotFoundError:
        pass
    except Exception:
        log("Could not read config:\n" + traceback.format_exc())
    return json.loads(json.dumps(DEFAULTS))


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(to_nested(cfg), f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)


def screen_setting(cfg, device, primary=False):
    """Effective {show, sound, url} for one screen (sound is off unless switched on for that screen)."""
    s = cfg.get("screens", {}).get(device, {})
    return {"show": bool(s.get("show", True)), "sound": bool(s.get("sound", False)),
            "url": str(s.get("url", "") or "").strip()}
