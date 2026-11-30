"""Mouse input for the wallpaper page through the browser's DevTools protocol (standard library only).

The page sits behind Explorer's desktop layer, so Windows never hands it the mouse. Instead the
pointer position, buttons and wheel are replayed into the page with Input.dispatchMouseEvent,
which gives it real pointer events (hover, drag, pointer capture, double click) and needs no
window focus. The browser only listens on 127.0.0.1, and refuses connections that come from web pages.
"""
import base64
import http.client
import json
import os
import queue
import socket
import struct
import threading

HOST = "127.0.0.1"
TIMEOUT = 3.0


def free_port():
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


class _WebSocket:
    """The small part of the WebSocket protocol that DevTools needs."""

    def __init__(self, port, path):
        self.sock = socket.create_connection((HOST, port), TIMEOUT)
        self.buf = b""
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            # No Origin header on purpose: Chromium rejects unknown origins.
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {HOST}:{port}\r\n"
                               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
            while b"\r\n\r\n" not in self.buf:
                self._fill()
            head, self.buf = self.buf.split(b"\r\n\r\n", 1)
            if b" 101 " not in head.split(b"\r\n")[0]:
                raise ConnectionError("DevTools refused the connection")
        except BaseException:
            self.close()
            raise

    def _fill(self):
        data = self.sock.recv(65536)
        if not data:
            raise ConnectionError("DevTools connection closed")
        self.buf += data

    def _read(self, n):
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, opcode, payload):
        n = len(payload)
        if n < 126:
            head = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv(self):
        message = b""
        while True:
            first, second = self._read(2)
            opcode, n = first & 0x0F, second & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            payload = self._read(n)
            if opcode == 0x8:
                raise ConnectionError("DevTools connection closed")
            if opcode == 0x9:                       # ping
                self._send_frame(0xA, payload)
            elif opcode in (0x0, 0x1, 0x2):
                message += payload
                if first & 0x80:                    # final fragment
                    return message.decode("utf-8")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class InputSender(threading.Thread):
    """One per wallpaper window.

    Every method returns at once, so it is safe to call from a low-level input hook. A worker
    thread delivers the events to the page in order. Pointer moves that pile up while the page is
    busy are merged into the newest one, so hover and dragging never lag behind the real pointer
    and a click is never held up by a backlog of old positions.
    """

    BUTTONS = {1: "left", 2: "right", 4: "middle"}

    def __init__(self, port, on_error=None):
        super().__init__(daemon=True, name="DeskWallpaperCDP")
        self.port, self.on_error = port, on_error
        self.events = queue.Queue()
        self.ws = None
        self.next_id = 0
        self._reported = False
        self.start()

    # ---- called from the input hook (never blocks)
    def move(self, x, y, buttons=0, modifiers=0):
        """x, y: position in the page (CSS pixels). buttons: 1 left, 2 right, 4 middle (held now)."""
        held = next((name for bit, name in self.BUTTONS.items() if buttons & bit), "none")
        self.events.put(("move", {"type": "mouseMoved", "x": x, "y": y, "button": held,
                                  "buttons": buttons, "modifiers": modifiers}))

    def leave(self):
        """The pointer left the wallpaper: clears :hover and fires pointerleave in the page."""
        self.move(-1, -1, 0, 0)

    def button(self, pressed, x, y, bit, buttons, clicks, modifiers=0):
        """bit: 1 / 2 / 4. buttons: the mask AFTER this press or release. clicks: 1, 2, 3 ..."""
        self.events.put(("button", {"type": "mousePressed" if pressed else "mouseReleased",
                                    "x": x, "y": y, "button": self.BUTTONS[bit], "buttons": buttons,
                                    "clickCount": clicks, "modifiers": modifiers}))

    def scroll(self, x, y, dx, dy, modifiers=0):
        """dx, dy: scroll distance in page pixels, positive = right / down."""
        self.events.put(("wheel", {"type": "mouseWheel", "x": x, "y": y, "deltaX": dx,
                                   "deltaY": dy, "modifiers": modifiers}))

    def key(self, params):
        """params: an Input.dispatchKeyEvent payload (type, key, code, text, vk codes, modifiers)."""
        self.events.put(("key", params))

    def reload(self):
        """Reload the page, skipping the browser cache."""
        self.events.put(("reload", {"ignoreCache": True}))

    def close(self):
        self.events.put(None)

    # ---- worker thread
    def run(self):
        try:
            self._connect()                         # warm up, so the first hover is not delayed
        except Exception:
            pass
        held = None
        while True:
            item = held or self.events.get()
            held = None
            if item is None:
                break
            kind, params = item
            while kind in ("move", "wheel"):        # merge what piled up while we were busy
                try:
                    nxt = self.events.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self._drop()
                    return
                nkind, nparams = nxt
                if kind == "move" and nkind == "move":
                    params = nparams                # only the newest position matters
                elif (kind == "wheel" and nkind == "wheel"
                      and (nparams["x"], nparams["y"], nparams["modifiers"])
                      == (params["x"], params["y"], params["modifiers"])):
                    params = dict(params, deltaX=params["deltaX"] + nparams["deltaX"],
                                  deltaY=params["deltaY"] + nparams["deltaY"])
                else:
                    held = nxt
                    break
            method = {"reload": "Page.reload", "key": "Input.dispatchKeyEvent"}.get(
                kind, "Input.dispatchMouseEvent")
            self._deliver(method, params)
        self._drop()

    def _deliver(self, method, params):
        error = "unknown error"
        for attempt in (1, 2):                      # second try covers a connection that went stale
            try:
                self._call(method, params)
                self._reported = False
                return
            except socket.timeout:                  # it may still arrive: do not send it twice
                error = "the page did not answer in time"
                self._drop()
                break
            except Exception as e:
                error = str(e)
                self._drop()
        if method == "Page.reload":                 # asked for by the user: always say if it failed
            error = f"reload failed: {error}"
            self._reported = False
        if not self._reported and self.on_error:    # report once, not on every event
            self._reported = True
            self.on_error(error)

    def _connect(self):
        if not self.ws:
            self.ws = _WebSocket(self.port, self._page_path())
        return self.ws

    def _call(self, method, params):
        ws = self._connect()
        self.next_id += 1
        ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        while True:
            reply = json.loads(ws.recv())
            if reply.get("id") == self.next_id:
                if "error" in reply:
                    raise RuntimeError(reply["error"].get("message", "DevTools error"))
                return reply.get("result")

    def _page_path(self):
        conn = http.client.HTTPConnection(HOST, self.port, timeout=TIMEOUT)   # never uses a proxy
        try:
            conn.request("GET", "/json/list")
            targets = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        for t in targets:
            url = t.get("url", "")
            if (t.get("type") == "page" and t.get("webSocketDebuggerUrl")
                    and not url.startswith(("devtools:", "chrome-extension:", "extension:"))):
                return "/" + t["webSocketDebuggerUrl"].split("/", 3)[3]
        raise RuntimeError("no web page found in the browser")

    def _drop(self):
        if self.ws:
            self.ws.close()
            self.ws = None


WheelSender = InputSender                           # old name
