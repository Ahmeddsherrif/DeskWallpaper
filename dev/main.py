"""DeskWallpaper entry point.  Usage: DeskWallpaper.exe [url] [--minimized]"""
import ctypes
import sys
import traceback

import winapi


def already_running():
    """Single instance: a second launch (e.g. startup shortcut + manual) just exits."""
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\DeskWallpaperSingleInstance")
    main.mutex = handle                  # keep the handle alive for the life of the process
    return ctypes.windll.kernel32.GetLastError() == 183   # ERROR_ALREADY_EXISTS


def main():
    sys.setswitchinterval(0.001)        # let the input threads get the interpreter within 1 ms
    winapi.set_dpi_awareness()          # must happen before any window exists
    import config
    args = sys.argv[1:]
    minimized = "--minimized" in args
    rest = [a for a in args if not a.startswith("--")]
    if already_running():
        if not minimized:
            import tkinter.messagebox as mb
            mb.showinfo("Desk Wallpaper", "Desk Wallpaper is already running (check the system tray).")
        return
    try:
        from gui import run_gui
        run_gui(rest[0] if rest else None, minimized)
    except Exception:
        config.log(traceback.format_exc())
        try:
            import tkinter.messagebox as mb
            mb.showerror("Desk Wallpaper", "Crashed - see DeskWallpaper.log next to the exe.")
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
