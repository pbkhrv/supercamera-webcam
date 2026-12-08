"""The webcam bridge: feeds a virtual camera with the endoscope's video.

Linux: a v4l2loopback device (see `supercamera-webcam setup-linux`).
macOS / Windows: pyvirtualcam's OBS backend (experimental).
"""

from __future__ import annotations

import os
import socket
import sys
import time
from collections import deque

from .protocol import Frame

NOT_CONNECTED = "Endoscope camera\nnot connected"
IN_USE = "Endoscope camera is in use\nby another program"

# Kept free of heavy imports so `--help` works without libusb/OpenCV.
DEFAULT_DEVICE = "/dev/video42" if sys.platform.startswith("linux") else None
DEFAULT_PIXFMT = "yuyv" if sys.platform.startswith("linux") else "bgr"


def sd_notify(msg: str) -> None:
    """Tell systemd (Type=notify) about our state; no-op outside systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr[0] == "@":
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(addr)
        sock.sendall(msg.encode())


def run_webcam(device: str | None = DEFAULT_DEVICE, fps: float = 20, pixfmt: str = DEFAULT_PIXFMT,
               rotation: int = 0, button_dir: str | None = "~/Pictures/Endoscope") -> None:
    """Feed the virtual camera forever: live video while the endoscope is plugged
    in, a "not connected" card otherwise.

    Keeping the device fed at all times means it always looks like a capture
    device, which PipeWire and Chrome need in order to list it (with
    exclusive_caps=1 an unfed v4l2loopback device looks like an output).
    """
    import pyvirtualcam

    from .device import CameraBusy, SuperCamera
    from .imaging import bgr_to_yuyv, decode, placeholder, rotate
    from .stills import FrameHub, notify, save_button_still, serve_stills

    if pixfmt == "yuyv":    # what real webcams send raw; the most compatible on Linux
        fmt, convert = pyvirtualcam.PixelFormat.YUYV, bgr_to_yuyv
    else:
        fmt, convert = pyvirtualcam.PixelFormat.BGR, lambda x: x
    w, h = (480, 640) if rotation in (90, 270) else (640, 480)
    idle = {msg: convert(placeholder(w, h, msg)) for msg in (NOT_CONNECTED, IN_USE)}

    hub = FrameHub()
    serve_stills(hub)
    button_dir = os.path.expanduser(button_dir) if button_dir else None
    recent: deque[Frame] = deque()      # last ~1.5 s of frames, for button stills
    presses: deque[float] = deque()     # press times, appended from the USB thread

    def on_button(_value):
        presses.append(time.monotonic())

    kwargs = {"device": device} if device else {}
    with pyvirtualcam.Camera(w, h, fps, fmt=fmt, **kwargs) as vcam:
        vcam.send(idle[NOT_CONNECTED])
        sd_notify("READY=1")
        print(f"feeding {vcam.device} ({w}x{h} {pixfmt})", flush=True)
        cam, last_try, msg = None, 0.0, NOT_CONNECTED
        try:
            while True:
                if cam is None:
                    if time.monotonic() - last_try >= 2.0:
                        last_try = time.monotonic()
                        try:
                            cam = SuperCamera(on_button=on_button).start()
                            print("camera connected", flush=True)
                            sd_notify("STATUS=camera connected")
                        except CameraBusy:
                            msg = IN_USE
                        except Exception:       # not plugged in, no permission, USB error
                            msg = NOT_CONNECTED
                    if cam is None:
                        vcam.send(idle[msg])
                        time.sleep(0.2)                     # 5 fps while idle
                        continue
                try:
                    frame = cam.read_jpeg(timeout=1.0)
                except TimeoutError:
                    continue        # transient: the driver's watchdog is restarting the stream
                except Exception as e:                      # unplugged
                    print(f"camera disconnected: {cam.error or e}", flush=True)
                    sd_notify("STATUS=camera not connected")
                    hub.set_disconnected()
                    cam.stop()
                    cam, msg = None, NOT_CONNECTED
                    continue
                hub.publish(frame)
                recent.append(frame)
                while recent and frame.t - recent[0].t > 1.5:
                    recent.popleft()
                while presses and time.monotonic() - presses[0] >= 0.25:
                    pressed_at = presses.popleft()
                    if button_dir:
                        path = save_button_still(recent, pressed_at, button_dir)
                        print(f"button: saved {path}", flush=True)
                        notify("Endoscope still saved", os.path.basename(path), path)
                img = decode(frame.jpeg)
                if img is not None:
                    vcam.send(convert(rotate(img, rotation)))
        finally:
            if cam is not None:     # release USB cleanly, else interpreter exit can hang
                cam.stop()
