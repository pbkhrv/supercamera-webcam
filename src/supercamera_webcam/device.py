"""USB driver: opens the endoscope with libusb and streams frames on a background thread."""

from __future__ import annotations

import sys
import threading
import time

try:
    import usb1
except OSError as e:     # python-libusb1 loads the libusb shared library at import time
    hint = "brew install libusb" if sys.platform == "darwin" else "install libusb-1.0"
    raise ImportError(f"libusb-1.0 not found ({e}); {hint}") from e

from .protocol import (ALTSETTING, CMD_START, CMD_STOP, EP_IN, EP_OUT, IAP_EP_IN,
                       IAP_INTERFACE, INTERFACE, KNOWN_DEVICES, Frame, StreamParser)

RESTART_AFTER = 1.0     # s without video before re-sending stop+start
N_TRANSFERS = 8         # bulk reads kept queued so the camera never stalls
TRANSFER_SIZE = 16384


class CameraBusy(RuntimeError):
    """Another process (usually the webcam bridge) has the camera open."""


class SuperCamera:
    """Streams 640x480 JPEG frames from the endoscope.

        with SuperCamera() as cam:
            ok, img = cam.read()        # BGR numpy array, like cv2.VideoCapture
            frame = cam.read_jpeg()     # Frame(jpeg=bytes, seq=..., t=..., button=...)
    """

    def __init__(self, on_button=None, on_raw=None):
        """on_button(value) is called from the USB thread (keep it quick) each
        time the camera's hardware button is pressed. on_raw(bytes), if given,
        receives the raw video byte stream as it arrives (for dumps)."""
        self.on_button = on_button
        self.on_raw = on_raw
        self.button_presses = 0
        self.device_id: tuple[int, int] | None = None
        self._ctx = None
        self._handle = None
        self._thread = None
        self._running = False
        self._transfers = []
        self._cond = threading.Condition()
        self._latest: Frame | None = None
        self._last_read_index = 0
        self._parser = StreamParser(self._on_frame, self._on_button_event)
        self.bytes_received = 0
        self.iap_pings = 0
        self._iap_claimed = False
        self.error: Exception | None = None
        self._started_at = 0.0
        self._last_video = 0.0
        self.restarts = 0

    # ---- lifecycle -------------------------------------------------------

    def _open(self):
        for vid, pid in KNOWN_DEVICES:
            handle = self._ctx.openByVendorIDAndProductID(vid, pid, skip_on_error=True)
            if handle is not None:
                self.device_id = (vid, pid)
                return handle
        if sys.platform.startswith("linux"):
            hint = ("Is it plugged in, and is the udev rule installed "
                    "(`supercamera-webcam setup-linux`)?")
        else:
            hint = "Is it plugged in?"
        raise RuntimeError(f"Endoscope (USB 0329:2022) not found or not accessible. {hint}")

    def start(self) -> "SuperCamera":
        self._ctx = usb1.USBContext()
        self._ctx.open()
        try:
            handle = self._open()
        except RuntimeError:
            self._ctx.close()
            raise
        self._handle = handle
        try:
            handle.setAutoDetachKernelDriver(True)
        except usb1.USBError:
            pass        # not supported on macOS; nothing to detach there
        try:
            handle.claimInterface(INTERFACE)
        except (usb1.USBErrorBusy, usb1.USBErrorAccess):
            handle.close()
            self._ctx.close()
            self._handle = self._ctx = None
            raise CameraBusy(
                "Camera is in use by another program, probably the webcam bridge. "
                "Use the webcam device instead, take stills with `supercamera-webcam snap` "
                "(it asks the bridge), or stop the bridge with "
                "`systemctl --user stop supercamera-webcam`.") from None
        handle.setInterfaceAltSetting(INTERFACE, ALTSETTING)

        self._running = True
        try:
            handle.claimInterface(IAP_INTERFACE)
            self._iap_claimed = True
            t = handle.getTransfer()
            t.setBulk(IAP_EP_IN, 512, callback=self._on_iap, timeout=0)
            t.submit()
            self._transfers.append(t)
        except usb1.USBError as e:
            print(f"warning: could not drain the iAP interface ({e}); expect periodic stalls",
                  file=sys.stderr)
        for _ in range(N_TRANSFERS):
            t = handle.getTransfer()
            t.setBulk(EP_IN, TRANSFER_SIZE, callback=self._on_transfer, timeout=0)
            t.submit()
            self._transfers.append(t)

        # A START is ignored while the camera is still streaming for an earlier
        # session (e.g. one that was killed), so always STOP first.
        handle.bulkWrite(EP_OUT, CMD_STOP, timeout=1000)
        time.sleep(0.2)
        handle.bulkWrite(EP_OUT, CMD_START, timeout=1000)
        self._started_at = self._last_video = time.monotonic()
        self._thread = threading.Thread(target=self._event_loop, name="supercamera", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._handle is None:
            return
        self._running = False       # also disables the watchdog restart
        if self._thread:
            self._thread.join(timeout=0.5)   # let any in-progress restart finish
        try:
            self._handle.bulkWrite(EP_OUT, CMD_STOP, timeout=1000)
        except usb1.USBError:
            pass
        for t in self._transfers:
            try:
                t.cancel()
            except usb1.USBError:
                pass
        if self._thread:
            self._thread.join(timeout=2)
        for iface in ([INTERFACE, IAP_INTERFACE] if self._iap_claimed else [INTERFACE]):
            try:
                self._handle.releaseInterface(iface)
            except usb1.USBError:
                pass
        self._iap_claimed = False
        self._handle.close()
        self._ctx.close()
        self._handle = self._ctx = self._thread = None
        self._transfers = []
        with self._cond:
            self._cond.notify_all()

    # cv2.VideoCapture-style alias
    release = stop

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # ---- background thread ---------------------------------------------

    def _event_loop(self) -> None:
        try:
            while self._running:
                self._ctx.handleEventsTimeout(0.1)
                if self._running and time.monotonic() - self._last_video > RESTART_AFTER:
                    self._restart_stream()
            while any(t.isSubmitted() for t in self._transfers):
                self._ctx.handleEventsTimeout(0.1)
        except Exception as e:      # surfaced to readers
            self.error = e
            self._running = False
            with self._cond:
                self._cond.notify_all()

    def _restart_stream(self) -> None:
        # Safety net: if video stops, STOP followed by START wakes the camera up.
        self.restarts += 1
        try:
            self._handle.bulkWrite(EP_OUT, CMD_STOP, timeout=500)
            time.sleep(0.2)
            self._handle.bulkWrite(EP_OUT, CMD_START, timeout=500)
        except usb1.USBError:
            pass
        self._last_video = time.monotonic()

    def _on_transfer(self, transfer) -> None:
        status = transfer.getStatus()
        if status == usb1.TRANSFER_COMPLETED:
            n = transfer.getActualLength()
            if n:
                self.bytes_received += n
                self._last_video = time.monotonic()
                data = transfer.getBuffer()[:n]
                if self.on_raw:
                    self.on_raw(bytes(data))
                self._parser.feed(data)
        elif status == usb1.TRANSFER_CANCELLED:
            return
        elif status in (usb1.TRANSFER_NO_DEVICE, usb1.TRANSFER_ERROR, usb1.TRANSFER_STALL):
            self.error = RuntimeError(f"USB transfer failed (status {status}); camera unplugged?")
            self._running = False
            with self._cond:
                self._cond.notify_all()
            return
        if self._running:
            transfer.submit()

    def _on_iap(self, transfer) -> None:
        status = transfer.getStatus()
        if status == usb1.TRANSFER_COMPLETED:
            self.iap_pings += 1     # ff 55 02 00 ee 10: iAP2 detect; never answered
        elif status != usb1.TRANSFER_TIMED_OUT:
            return                  # cancelled / error: the video path reports errors
        if self._running:
            transfer.submit()

    def _on_button_event(self, value: int) -> None:
        self.button_presses += 1
        if self.on_button:
            try:
                self.on_button(value)
            except Exception as e:      # never let a user callback kill the USB thread
                print(f"on_button callback failed: {e!r}", file=sys.stderr)

    def _on_frame(self, jpeg: bytes, seq: int, flag: int, button: int = 0) -> None:
        with self._cond:
            idx = (self._latest.index + 1) if self._latest else 1
            self._latest = Frame(jpeg, seq, flag, time.monotonic(), idx, button)
            self._cond.notify_all()

    # ---- reading ---------------------------------------------------------

    @property
    def latest(self) -> Frame | None:
        """The most recent frame, without waiting or marking it as read."""
        return self._latest

    def read_jpeg(self, timeout: float = 3.0) -> Frame:
        """Block until a frame newer than the last one returned is available."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._latest is None or self._latest.index <= self._last_read_index:
                if self.error:
                    raise self.error
                if self._handle is None:
                    raise RuntimeError("camera is not started")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("no frame from camera within %.1fs" % timeout)
                self._cond.wait(remaining)
            self._last_read_index = self._latest.index
            return self._latest

    def read(self, timeout: float = 3.0):
        """cv2.VideoCapture-style: returns (ok, BGR ndarray or None)."""
        from .imaging import decode
        try:
            f = self.read_jpeg(timeout)
        except Exception:           # timeout, stopped, or USB error (see self.error)
            return False, None
        img = decode(f.jpeg)
        return img is not None, img

    def stats(self) -> dict:
        elapsed = max(time.monotonic() - self._started_at, 1e-9)
        p = self._parser
        return {
            "seconds": round(elapsed, 2),
            "good_frames": p.good,
            "bad_frames": p.bad,
            "resyncs": p.resyncs,
            "fps": round(p.good / elapsed, 2),
            "kB_per_s": round(self.bytes_received / elapsed / 1024, 1),
            "iap_pings": self.iap_pings,
            "restarts": self.restarts,
            "button_presses": self.button_presses,
        }
