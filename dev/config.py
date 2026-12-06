"""Config load/save + logging. Everything persistent lives in /app/DeskWallpaper_Config.json.

Internally the app uses a flat dict (DEFAULTS); on disk it is stored grouped into sections.
Old flat config files are migrated automatically on first load.
"""
import json
import os
import queue
import sys
import time
import traceback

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
    "pause_when_covered": False,       # freeze a screen's page while a full-screen app covers it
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
                 "ignore_icons": "ignore_icons",
                 "pause_when_covered": "pause_when_covered"},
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


def to_nested(cfg):
    out = {"version": CONFIG_VERSION}
    for section, keys in SECTIONS.items():
        out[section] = {name: cfg.get(flat, DEFAULTS[flat]) for flat, name in keys.items()}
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
    return cfg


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
