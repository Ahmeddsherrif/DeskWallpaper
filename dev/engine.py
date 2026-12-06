"""Wallpaper engine: one Chromium app window per screen, parented to the desktop.

Runs in its own thread (it owns the Win32 message loop that the input hooks need).
The GUI talks to it through apply()/stop()/quit() and reads engine.status.
"""
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import traceback

import cdp
import winapi as W
from config import APP_DIR, emit, log, screen_setting

ICON_MARKER = os.path.join(APP_DIR, ".icons_hidden")   # exists while WE are hiding the desktop icons


class Wallpaper:
    """One running browser window on one screen."""

    def __init__(self, monitor, muted, sig, proc, hwnd, scroller=None):
        self.device = monitor.device
        self.name = monitor.name
        self.rect = monitor.rect          # full monitor rect (used for input hit-testing)
        self.muted, self.sig, self.proc, self.hwnd = muted, sig, proc, hwnd
        self.target = None
        self.scale = monitor.dpi / 96
        self.scroller = scroller          # sends mouse wheel turns to the page
        self.frozen = False
        self.pids = {proc.pid, W.window_pid(hwnd)}

    def alive(self):
        return bool(W.user32.IsWindow(self.hwnd))

    def kill(self):
        if self.scroller:
            self.scroller.close()
        for pid in self.pids:
            W.kill_tree(pid)
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass


def _mon_sig(monitors):
    return tuple((m.device, m.rect, m.work) for m in monitors)


class Engine(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.cmds = queue.Queue()
        self.status = queue.Queue()      # (text, running) tuples for the GUI
        self.windows = []
        self.cfg = None
        self.forwarder = None
        self._mon_sig = None
        self._last_watch = 0.0
        self._cleaned = False
        self._restarts = []
        self.audio_id = None             # Windows default playback device the sound windows were opened on
        self.audio_name = ""
        self._audio_pending = None       # a changed default device, waiting to be stable for one more poll

    # ---- called from the GUI thread
    def apply(self, cfg):
        self.cmds.put(("apply", dict(cfg)))

    def stop(self):
        self.cmds.put(("stop", None))

    def pause(self):
        """Close the wallpaper windows until the next apply(). Reported as "Paused"."""
        self.cmds.put(("pause", None))

    def reload(self):
        self.cmds.put(("reload", None))

    def show_icons(self, on):
        """Show or hide the desktop icons of a running wallpaper without restarting it."""
        self.cmds.put(("icons", bool(on)))

    def quit(self):
        self.cmds.put(("quit", None))

    # ---- engine thread
    def run(self):
        W.timer_resolution(True)                 # 1 ms sleeps instead of ~15 ms
        try:
            self._guard(W.hide_desktop_icons, False, ICON_MARKER, quiet=True)   # repair after a crash
            self._loop()
        finally:
            W.timer_resolution(False)

    def _loop(self):
        while True:
            W.pump()
            try:                                  # wakes at once for a command, else every 20 ms
                cmd, arg = self.cmds.get(timeout=0.02)
            except queue.Empty:
                cmd, arg = None, None
            if cmd == "quit":
                self._guard(self._shutdown, quiet=True)
                return
            if cmd == "stop":
                self._guard(self._stop_all)
            elif cmd == "pause":
                self._guard(self._stop_all, "Paused")
            elif cmd == "reload":
                self._guard(self._reload)
            elif cmd == "icons":
                self._guard(self._set_icons, arg)
            elif cmd == "apply":
                self._guard(self._reconcile, arg)
            elif self.windows and time.time() - self._last_watch > 1.0:
                self._last_watch = time.time()
                self._guard(self._watch)

    def _emit(self, text, running=None, to_log=True):
        self.status.put((text, bool(self.windows) if running is None else running))
        if to_log:
            emit("Error" if text.startswith("Error") else "Info", text)

    def _guard(self, fn, *args, quiet=False):
        try:
            fn(*args)
        except Exception as e:
            log(traceback.format_exc())
            if not quiet:
                self._emit(f"Error: {e}")

    def _sleep(self, seconds):
        """Sleep while still pumping messages (hooks stall the whole desktop otherwise)."""
        end = time.time() + seconds
        while time.time() < end:
            W.pump()
            time.sleep(0.02)

    @staticmethod
    def _profile_root(cfg):
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        return cfg["profile_dir"] or os.path.join(base, "DeskWallpaper", "profiles")

    def _drop_forwarder(self):
        if self.forwarder:
            self.forwarder.uninstall()
            self.forwarder = None

    def _stop_all(self, status="Stopped"):
        self._drop_forwarder()
        for w in self.windows:
            w.kill()
        self.windows = []
        self.cfg = None
        W.keep_awake(False)
        W.hide_desktop_icons(False, ICON_MARKER)
        self._emit(status, False)

    def _refresh_desktop(self):
        """Make input forwarding and the desktop icons match the open windows and the settings."""
        self._drop_forwarder()
        cfg = self.cfg
        active = bool(cfg and self.windows)
        hide = active and bool(cfg.get("ignore_icons", True))
        if active:
            self.forwarder = W.InputForwarder(lambda: self.windows, cfg["forward_mouse"],
                                              cfg["forward_keyboard"], swallow_right=hide)
            self.forwarder.install()
            emit("Debug", f"Input forwarding: mouse {'on' if cfg['forward_mouse'] else 'off'}, "
                          f"keyboard {'on' if cfg['forward_keyboard'] else 'off'}")
        W.hide_desktop_icons(hide, ICON_MARKER)

    def _set_icons(self, visible):
        if not self.cfg:
            return                            # stopped: the icons are not hidden by us
        if bool(self.cfg.get("ignore_icons", True)) != visible:
            return                            # already so
        self.cfg = dict(self.cfg, ignore_icons=not visible)
        self._refresh_desktop()
        emit("Info", "Desktop icons " + ("shown" if visible else "hidden"))

    def _reload(self):
        """Reload every page. A window without a DevTools connection is reopened instead."""
        if not (self.cfg and self.windows):
            return
        emit("Info", "Reloading the wallpaper")
        reopen = [w for w in self.windows if not w.scroller]
        for w in self.windows:
            if w.scroller:
                w.scroller.reload()
        if reopen:
            for w in reopen:
                w.kill()
            self.windows = [w for w in self.windows if w not in reopen]
            self._reconcile(self.cfg)

    def _shutdown(self):
        """Exit: close every wallpaper window and any leftover browser using our profiles."""
        cfg = self.cfg
        self._stop_all()
        if cfg:
            emit("Debug", "Closing leftover browser sessions")
            W.kill_orphans(self._profile_root(cfg))

    def _wait_desktop(self, timeout=60):
        """At login the desktop/monitors may not be ready yet - wait for them."""
        end = time.time() + timeout
        announced = False
        while not W.desktop_ready():
            if time.time() > end:
                raise RuntimeError("the desktop was not ready in time")
            if not announced:
                emit("Debug", "Desktop not ready yet, waiting…")
                announced = True
            self._emit("Waiting for the desktop…", bool(self.windows), to_log=False)
            self._sleep(1)
        if announced:
            emit("Debug", "Desktop is ready")

    def _watch(self):
        dead = [w for w in self.windows if not w.alive()]
        if dead:
            emit("Warning", "Wallpaper window closed on: " + ", ".join(
                w.name for w in dead))
            now = time.time()
            self._restarts = [t for t in self._restarts if now - t < 120]
            self.windows = [w for w in self.windows if w not in dead]
            for w in dead:
                w.kill()                      # clean up what is left of that browser
            if self.cfg and len(self._restarts) < 5:
                self._restarts.append(now)    # e.g. Explorer restarted: bring it back
                emit("Info", "Restarting closed wallpaper window(s)")
                self._reconcile(self.cfg)
            else:
                if not self.windows:
                    self._refresh_desktop()   # nothing left to click: give the desktop back
                self._emit_running(["a wallpaper window closed"])
            return
        if self.cfg and _mon_sig(W.list_monitors()) != self._mon_sig:
            emit("Info", "Screen layout changed, re-applying")
            self._reconcile(self.cfg)         # screen plugged / unplugged / moved
            return
        self._update_covered()
        if self.cfg and self.cfg.get("ignore_icons"):
            W.hide_desktop_icons(True, ICON_MARKER)   # Explorer can bring the icons back
        if self._audio_changed():
            self._reconcile(self.cfg)         # only windows with sound get a new signature -> only they restart

    def _update_covered(self):
        """Freeze the page of every screen a full-screen app covers; thaw it when that ends."""
        on = bool(self.cfg and self.cfg.get("pause_when_covered"))
        own = {w.hwnd for w in self.windows}
        for w in self.windows:
            if not w.scroller:
                continue
            cover = on and W.covered_by_fullscreen(w.rect, own)
            if cover != w.frozen:
                w.frozen = cover
                w.scroller.freeze(cover)
                emit("Debug", f"{w.name}: " + ("paused (covered)" if cover else "resumed"))

    def _audio_changed(self):
        """True once the Windows default playback device has changed and stayed changed for two polls."""
        cfg = self.cfg
        if not (cfg and cfg.get("follow_audio") and any(not w.muted for w in self.windows)):
            self._audio_pending = None
            return False
        cur = W.default_audio_device()
        if cur is None or cur[0] == self.audio_id:
            self._audio_pending = None
            return False
        if self._audio_pending != cur[0]:     # wait one more poll: devices flicker while connecting
            self._audio_pending = cur[0]
            emit("Debug", f"Default audio device is changing: {cur[1]}")
            return False
        self._audio_pending = None
        emit("Info", f"Audio output changed to {cur[1]}, moving the sound there")
        return True

    def _reconcile(self, cfg):
        self.cfg = cfg
        self._emit("Starting…")
        self._drop_forwarder()
        self._wait_desktop()
        browser = W.find_browser(cfg["browser"])
        monitors = W.list_monitors()
        self._mon_sig = _mon_sig(monitors)
        self.audio_id = None
        if cfg.get("follow_audio"):
            cur = W.default_audio_device()
            if cur:
                self.audio_id, self.audio_name = cur
                emit("Debug", f"Audio output: {cur[1]}")
        emit("Debug", f"Browser: {browser}")
        emit("Debug", "Screens: " + ", ".join(
            f"{m.name} {m.width}x{m.height}{' (primary)' if m.primary else ''}" for m in monitors))
        if not self._cleaned and not self.windows:
            W.kill_orphans(self._profile_root(cfg))
            self._cleaned = True
            emit("Debug", "Cleaned up leftover browser sessions")

        plan = {}
        for m in monitors:
            s = screen_setting(cfg, m.device, m.primary)
            if not s["show"]:
                continue
            url = s["url"] or cfg["url"]
            muted = not (cfg["sound_enabled"] and s["sound"])
            rect = m.work if cfg["respect_taskbar"] else m.rect
            sig = (url, browser, muted, rect, cfg["hide_titlebar"], cfg["titlebar_height"],
                   m.dpi, cfg["profile_dir"], tuple(cfg["extra_browser_args"]), cfg["never_pause"],
                   cfg["forward_mouse"],
                   None if muted else self.audio_id)     # new default device -> sound windows restart
            plan[m.device] = (m, muted, rect, sig, url)

        # Keep windows whose settings did not change; restart only the ones that did.
        keep = []
        for w in self.windows:
            p = plan.get(w.device)
            if p and p[3] == w.sig and w.alive():
                keep.append(w)
                emit("Debug", f"{w.name}: unchanged, keeping window")
            else:
                emit("Debug", f"{w.name}: closing window")
                w.kill()
        self.windows = keep
        have = {w.device for w in keep}

        errors = []
        for dev, (m, muted, rect, sig, url) in sorted(plan.items(), key=lambda kv: -kv[1][0].rect[1]):
            if dev in have:
                continue
            # Two tries in private mode (browsers can be slow right after login). Some Edge versions
            # crash on InPrivate + app window, so a last try without it still gets a wallpaper up.
            for attempt, private in enumerate((True, True, False), 1):
                try:
                    self.windows.append(self._launch(m, muted, rect, sig, url, cfg, browser, private))
                    if not private:
                        emit("Warning", f"{m.name}: private mode failed to start, so this window is NOT "
                                        "private (extensions are still disabled)")
                    break
                except Exception as e:
                    log(traceback.format_exc())
                    if attempt == 3:
                        errors.append(f"{m.name}: {e}")
                        emit("Error", f"{m.name}: launch failed - {e}")
                    else:
                        emit("Warning", f"{m.name}: launch attempt {attempt} failed ({e}), retrying"
                                        + (" without private mode" if attempt == 2 else ""))

        # Top-most screens go on top, so a title bar nudged above a lower screen's
        # edge is hidden underneath the screen above it.
        for w in sorted(self.windows, key=lambda w: -w.rect[1]):
            W.raise_window(w.hwnd)
        self._refresh_desktop()
        W.keep_awake(bool(cfg["keep_awake"]) and bool(self.windows))
        emit("Debug", "Keep screens awake: " + ("on" if cfg["keep_awake"] and self.windows else "off"))
        self._emit_running(errors)

    def _emit_running(self, errors):
        n = len(self.windows)
        sound = sum(1 for w in self.windows if not w.muted)
        if n == 0:
            self._emit("Stopped" + (" - " + "; ".join(errors) if errors else ""), False)
            return
        text = f"Running on {n} screen{'s' if n != 1 else ''} · " + \
               (f"sound on ({sound})" if sound else "sound off")
        if errors:
            text += " · " + "; ".join(errors)
        self._emit(text, True)

    def _fit_viewport(self, m, hwnd, layer, width, height, port):
        for _ in range(4):
            got = cdp.page_metrics(port)
            if not got:
                emit("Debug", f"{m.name}: could not read the page size")
                return
            iw, ih, dpr = got
            dw, dh = width - round(iw * dpr), height - round(ih * dpr)
            emit("Debug", f"{m.name}: page is {round(iw * dpr)}x{round(ih * dpr)} px, "
                          f"wanted {width}x{height} (missing {dw}, {dh})")
            if dw < 2 and dh < 2:
                return
            W.grow_window(hwnd, layer, max(dw, 0), max(dh, 0))
            self._sleep(0.4)

    def _launch(self, m, muted, rect, sig, url, cfg, browser, private=True):
        l, t, r, b = rect
        width, height = r - l, b - t
        profile = os.path.join(self._profile_root(cfg), re.sub(r"[^A-Za-z0-9]+", "_", m.device).strip("_"))
        args = [browser, f"--app={url}", f"--user-data-dir={profile}",
                f"--window-position={l},{t}", f"--window-size={width},{height}",
                "--no-first-run", "--no-default-browser-check",
                "--disable-extensions",          # no extension pop-ups over the wallpaper
                "--autoplay-policy=no-user-gesture-required",
                "--overscroll-history-navigation=0", "--disable-pinch"]   # no swipe-back / zoom surprises
        if private:
            edge = "msedge" in os.path.basename(browser).lower()
            args.append("--inprivate" if edge else "--incognito")
        port = None
        if cfg["forward_mouse"]:
            port = cdp.free_port()                # local DevTools port, used for wheel scrolling
            args.append(f"--remote-debugging-port={port}")
        if muted:
            args.append("--mute-audio")
        if cfg["never_pause"]:
            # Chromium throttles / pauses pages it thinks are hidden or covered; wallpapers must not.
            args += ["--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                     "--disable-backgrounding-occluded-windows", "--disable-ipc-flooding-protection",
                     "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling"]
        # Smooth drawing / high fps: GPU raster + zero-copy, no throttled input or frame pacing hacks.
        args += ["--enable-gpu-rasterization", "--ignore-gpu-blocklist", "--enable-zero-copy",
                 "--enable-features=PlatformHEVCDecoderSupport",
                 "--disable-background-networking", "--disable-sync", "--disable-breakpad",
                 "--disable-component-update", "--disable-hang-monitor"]
        args += [a for a in cfg["extra_browser_args"] if a not in args]

        emit("Debug", f"{m.name}: opening {url} ({width}x{height}, {'muted' if muted else 'sound on'}, "
                      f"{'private' if private else 'not private'})")
        before = W.chromium_windows()
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        hwnd = None
        deadline = time.time() + float(cfg["startup_timeout_seconds"])
        while time.time() < deadline and not hwnd:
            self._sleep(0.2)
            new = W.chromium_windows() - before
            if new:
                mine = [h for h in new if W.window_pid(h) == proc.pid]
                hwnd = (mine or list(new))[0]
            elif proc.poll() not in (None, 0):
                raise RuntimeError(f"browser exited with code {proc.returncode}")
        if not hwnd:
            W.kill_tree(proc.pid)
            raise RuntimeError("browser window did not appear in time")
        emit("Debug", f"{m.name}: browser window appeared")
        self._sleep(float(cfg["load_delay_seconds"]))
        if proc.poll() not in (None, 0) or not W.user32.IsWindow(hwnd):
            W.kill_tree(proc.pid)
            raise RuntimeError("browser closed right after starting")

        # Hide the app-mode title bar by sliding the window up so the bar sits above
        # the screen edge, where it gets clipped.
        tb = 0
        if cfg["hide_titlebar"]:
            tb = int(cfg["titlebar_height"]) or round(34 * m.dpi / 96)
        layer = W.get_desktop_layer()
        W.parent_to_desktop(hwnd, layer, l, t - tb, width, height + tb)
        self._sleep(0.3)
        # Make the PAGE fill the screen edge to edge (removes the gap left by the window's
        # invisible borders) - measured, so it works at any DPI scale and with any browser.
        if W.fit_content(hwnd, layer, rect, bool(cfg["hide_titlebar"]), self._sleep):
            emit("Debug", f"{m.name}: page fills {width}x{height}")
        else:
            emit("Warning", f"{m.name}: could not make the page fill the screen exactly")
        # Second check, from inside the page: what the browser itself lays out. Any pixels still
        # missing on the right / bottom are added to the window (it stays anchored top-left).
        if port:
            self._fit_viewport(m, hwnd, layer, width, height, port)
        emit("Info", f"{m.name}: wallpaper is live")
        scroller = None
        if port:
            scroller = cdp.InputSender(port, lambda why, name=m.name: emit(
                "Warning", f"{name}: browser control failed - {why}"))
        return Wallpaper(m, muted, sig, proc, hwnd, scroller)
