"""Still pictures.

Every frame is a complete JPEG, so a still is just one frame, saved byte-for-byte
as the camera sent it (no re-encoding). While the webcam bridge owns the USB
camera, it serves frames to other programs over a Unix socket; otherwise stills
come straight from USB.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time

from .protocol import Frame


def still_socket_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(base, f"supercamera-{os.getuid()}.sock")


class FrameHub:
    """Fan-out of the bridge's frames to any number of waiting still requests."""

    def __init__(self):
        self._cond = threading.Condition()
        self._frame: Frame | None = None
        self._n = 0
        self.connected = False

    def publish(self, frame: Frame) -> None:
        with self._cond:
            self._frame, self._n = frame, self._n + 1
            self.connected = True
            self._cond.notify_all()

    def set_disconnected(self) -> None:
        with self._cond:
            self.connected = False
            self._cond.notify_all()

    def position(self) -> int:
        with self._cond:
            return self._n

    def next_after(self, n: int, timeout: float):
        """Wait for a frame newer than position n -> (frame, position) or (None, n)."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._n <= n and self.connected:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
            if self._n > n and self.connected:
                return self._frame, self._n
            return None, n


def serve_stills(hub: FrameHub) -> None:
    """Start a background Unix-socket server.

    Request: one JSON line {"frames": N, "seconds": S}.
    Reply: a JSON status line, then per frame
           u32be jpeg_len, u32be meta_len, meta JSON {"seq","flag","button"}, JPEG bytes;
    then a (0, 0) terminator.
    """

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                req = json.loads(self.rfile.readline() or b"{}")
            except ValueError:
                req = {}
            n_frames = max(1, int(req.get("frames", 1)))
            seconds = float(req.get("seconds", 0))
            if not hub.connected:
                self.wfile.write(b'{"ok": false, "error": "camera not connected"}\n')
                return
            self.wfile.write(b'{"ok": true}\n')
            pos, sent = hub.position(), 0
            end = time.monotonic() + seconds
            while sent < n_frames or time.monotonic() < end:
                frame, pos = hub.next_after(pos, timeout=3.0)
                if frame is None:
                    break
                meta = json.dumps({"seq": frame.seq, "flag": frame.flag,
                                   "button": frame.button}).encode()
                self.wfile.write(struct.pack(">II", len(frame.jpeg), len(meta)) + meta + frame.jpeg)
                sent += 1
            self.wfile.write(struct.pack(">II", 0, 0))

    path = still_socket_path()
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    server = socketserver.ThreadingUnixStreamServer(path, Handler)
    os.chmod(path, 0o600)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="stills", daemon=True).start()


def _read_exact(f, n: int) -> bytes:
    data = f.read(n)
    if len(data) != n:
        raise RuntimeError("webcam bridge closed the connection mid-reply")
    return data


def _stills_from_bridge(frames: int, seconds: float) -> list[Frame]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(seconds + 10)
        sock.connect(still_socket_path())       # FileNotFoundError/ConnectionRefused if no bridge
        sock.sendall(json.dumps({"frames": frames, "seconds": seconds}).encode() + b"\n")
        f = sock.makefile("rb")
        status = json.loads(f.readline() or b"{}")
        if not status.get("ok"):
            raise RuntimeError(status.get("error", "webcam bridge refused the request"))
        out = []
        while True:
            jlen, mlen = struct.unpack(">II", _read_exact(f, 8))
            if jlen == 0:
                return out
            meta = json.loads(_read_exact(f, mlen))
            out.append(Frame(_read_exact(f, jlen), meta["seq"], meta["flag"], time.monotonic(),
                             len(out) + 1, meta.get("button", 0)))


def grab_stills(frames: int = 1, seconds: float = 0.0, skip: int = 10) -> tuple[list[Frame], str]:
    """Collect at least `frames` new frames and keep collecting for `seconds`.

    Uses the running webcam bridge if there is one, else opens the USB camera
    (discarding `skip` frames first so auto-exposure settles).
    Returns (frames, "bridge" | "usb").
    """
    try:
        return _stills_from_bridge(frames, seconds), "bridge"
    except (FileNotFoundError, ConnectionRefusedError):
        pass
    from .device import SuperCamera
    out = []
    with SuperCamera() as cam:
        for _ in range(skip):
            cam.read_jpeg()
        end = time.monotonic() + seconds
        while len(out) < frames or time.monotonic() < end:
            out.append(cam.read_jpeg())
    return out, "usb"


def snapshot(best_of: float = 0.0) -> bytes:
    """One still as the camera's original JPEG bytes.

    With best_of > 0, watch for that many seconds and return the sharpest
    frame (good against hand shake)."""
    frames, _ = grab_stills(1, best_of)
    if best_of <= 0:
        return frames[0].jpeg
    from .imaging import sharpness
    return max(frames, key=lambda f: sharpness(f.jpeg)).jpeg


def save_button_still(recent, pressed_at: float, folder: str) -> str:
    """Pick the sharpest frame from 0.75 s before to 0.25 s after a button press
    (the press itself jolts the camera) and save its original JPEG in folder."""
    from .imaging import sharpness
    window = [f for f in recent if pressed_at - 0.75 <= f.t <= pressed_at + 0.25] or list(recent)[-1:]
    best = max(window, key=lambda f: sharpness(f.jpeg))
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
    path = os.path.join(folder, f"still_{stamp}.jpg")
    with open(path, "wb") as fh:
        fh.write(best.jpeg)
    return path


def notify(title: str, body: str, image: str | None = None) -> None:
    """Best-effort desktop notification."""
    if shutil.which("notify-send"):
        cmd = ["notify-send", "-a", "Endoscope", title, body]
        if image:
            cmd[1:1] = ["-i", image]
    elif sys.platform == "darwin" and shutil.which("osascript"):
        cmd = ["osascript", "-e",
               f"display notification {json.dumps(body)} with title {json.dumps(title)}"]
    else:
        return
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
