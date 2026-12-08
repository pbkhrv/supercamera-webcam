"""Command line: supercamera-webcam {snap,view,record,stream,stats,dump,webcam,setup-linux}."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from collections import deque

from . import __version__

ROTATION_CHOICES = (0, 90, 180, 270)


def cmd_snap(args):
    from .imaging import decode, rotate, sharpness
    from .stills import grab_stills
    out = args.out or time.strftime("still_%Y%m%d_%H%M%S.jpg")
    frames, source = grab_stills(max(1, args.burst), args.best, args.skip)
    if args.burst > 1:
        stem, ext = os.path.splitext(out)
        picks = [(f"{stem}_{i:02d}{ext}", f) for i, f in enumerate(frames[:args.burst], 1)]
    elif args.best > 0:
        scored = sorted(frames, key=lambda f: sharpness(f.jpeg), reverse=True)
        print(f"sharpest of {len(frames)} frames over {args.best:g}s "
              f"(sharpness {sharpness(scored[0].jpeg):.0f}, worst {sharpness(scored[-1].jpeg):.0f})")
        picks = [(out, scored[0])]
    else:
        picks = [(out, frames[0])]
    for name, f in picks:
        if args.rotate:     # rotating means re-encoding; otherwise the bytes are untouched
            import cv2
            cv2.imwrite(name, rotate(decode(f.jpeg), args.rotate), [cv2.IMWRITE_JPEG_QUALITY, 95])
        else:
            with open(name, "wb") as fh:
                fh.write(f.jpeg)
        print(f"saved {name} ({len(f.jpeg)} bytes, camera frame #{f.seq}, via {source})")


def cmd_view(args):
    import cv2
    from .device import SuperCamera
    from .imaging import rotate
    from .stills import save_button_still
    win = "supercamera (q quit, s or camera button: save, r rotate)"
    rot = args.rotate
    presses: deque[float] = deque()
    recent: deque = deque()
    with SuperCamera(on_button=lambda v: presses.append(time.monotonic())) as cam:
        t0, n, fps = time.monotonic(), 0, 0.0
        while True:
            ok, img = cam.read()
            if not ok:
                print("no frame:", cam.error or "timeout", file=sys.stderr)
                break
            frame = cam.latest
            if frame is not None and (not recent or recent[-1] is not frame):
                recent.append(frame)
                while recent and recent[-1].t - recent[0].t > 1.5:
                    recent.popleft()
            while presses and time.monotonic() - presses[0] >= 0.25:
                print("button: saved", save_button_still(recent, presses.popleft(), "."))
            img = rotate(img, rot)
            n += 1
            if time.monotonic() - t0 >= 1.0:
                fps, n, t0 = n / (time.monotonic() - t0), 0, time.monotonic()
            cv2.putText(img, f"{fps:4.1f} fps", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 1)
            cv2.imshow(win, img)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27) or cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("r"):
                rot = (rot + 90) % 360
            if key == ord("s") and frame is not None:
                name = time.strftime("still_%Y%m%d_%H%M%S.jpg")
                with open(name, "wb") as fh:
                    fh.write(frame.jpeg)
                print("saved", name)
        print(cam.stats())
    cv2.destroyAllWindows()


def cmd_record(args):
    import cv2
    from .device import SuperCamera
    from .imaging import rotate
    writer = None
    with SuperCamera() as cam:
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            ok, img = cam.read()
            if not ok:
                print("no frame:", cam.error or "timeout", file=sys.stderr)
                break
            img = rotate(img, args.rotate)
            if writer is None:
                h, w = img.shape[:2]
                writer = cv2.VideoWriter(args.out, cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (w, h))
            writer.write(img)
        st = cam.stats()
    if writer:
        writer.release()
    print(f"saved {args.out}", st)


def cmd_stream(args):
    from .device import SuperCamera
    out = sys.stdout.buffer
    with SuperCamera() as cam:
        try:
            while True:
                out.write(cam.read_jpeg().jpeg)
                out.flush()
        except (BrokenPipeError, KeyboardInterrupt):
            pass


def cmd_stats(args):
    from .device import SuperCamera
    with SuperCamera() as cam:
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            cam.read_jpeg()
        print(cam.stats())


def cmd_dump(args):
    """Save the raw video byte stream, e.g. for a bug report or as test data."""
    from .device import SuperCamera
    chunks = []
    with SuperCamera(on_raw=chunks.append) as cam:
        for _ in range(args.skip):
            cam.read_jpeg()
        chunks.clear()      # start at a transfer boundary after exposure settled
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            cam.read_jpeg()
    data = b"".join(chunks)
    with open(args.out, "wb") as fh:
        fh.write(data)
    print(f"saved {args.out} ({len(data)} bytes, ~{args.seconds:g}s of raw USB video)")


def cmd_webcam(args):
    from .webcam import run_webcam
    run_webcam(device=args.device, fps=args.fps, pixfmt=args.pixfmt,
               rotation=args.rotate, button_dir=args.button_dir)


def cmd_setup_linux(args):
    from .linux_setup import main as setup_main
    setup_main(args)


def build_parser() -> argparse.ArgumentParser:
    from .webcam import DEFAULT_DEVICE, DEFAULT_PIXFMT
    ap = argparse.ArgumentParser(
        prog="supercamera-webcam",
        description="Use a Geek szitman \"supercamera\" USB endoscope (USB 0329:2022) "
                    "as a webcam and take stills.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    p = sub.add_parser("snap", help="save a still picture (also while the webcam runs)")
    p.add_argument("out", nargs="?", help="file name (default still_<date>_<time>.jpg)")
    p.add_argument("--best", type=float, default=0, metavar="SECONDS",
                   help="watch this long and keep the sharpest frame")
    p.add_argument("--burst", type=int, default=1, metavar="N", help="save N consecutive frames")
    p.add_argument("--skip", type=int, default=10,
                   help="direct-USB mode only: frames to discard first (exposure settle)")
    p.add_argument("--rotate", type=int, choices=ROTATION_CHOICES, default=0)
    p.set_defaults(fn=cmd_snap)

    p = sub.add_parser("view", help="live preview window")
    p.add_argument("--rotate", type=int, choices=ROTATION_CHOICES, default=0)
    p.set_defaults(fn=cmd_view)

    p = sub.add_parser("record", help="record to a video file")
    p.add_argument("out")
    p.add_argument("--seconds", type=float, default=10)
    p.add_argument("--fps", type=float, default=20, help="playback fps written to the file")
    p.add_argument("--rotate", type=int, choices=ROTATION_CHOICES, default=0)
    p.set_defaults(fn=cmd_record)

    p = sub.add_parser("stream", help="write MJPEG to stdout (pipe into ffmpeg)")
    p.set_defaults(fn=cmd_stream)

    p = sub.add_parser("stats", help="measure frame rate and dropped frames")
    p.add_argument("--seconds", type=float, default=10)
    p.set_defaults(fn=cmd_stats)

    p = sub.add_parser("dump", help="save the raw USB video stream (for bug reports)")
    p.add_argument("out")
    p.add_argument("--seconds", type=float, default=2)
    p.add_argument("--skip", type=int, default=10, help="frames to discard first")
    p.set_defaults(fn=cmd_dump)

    p = sub.add_parser("webcam", help="feed a virtual webcam (v4l2loopback on Linux, OBS on macOS)")
    p.add_argument("--device", default=DEFAULT_DEVICE,
                   help="v4l2loopback device (default %(default)s)")
    p.add_argument("--fps", type=float, default=20, help="frame rate advertised to apps")
    p.add_argument("--pixfmt", choices=["yuyv", "bgr"], default=DEFAULT_PIXFMT)
    p.add_argument("--button-dir", default="~/Pictures/Endoscope",
                   help="where the hardware button saves stills ('' to disable)")
    p.add_argument("--rotate", type=int, choices=ROTATION_CHOICES, default=0)
    p.set_defaults(fn=cmd_webcam)

    p = sub.add_parser("setup-linux",
                       help="install udev rule, v4l2loopback config and the webcam user service")
    p.add_argument("--no-root", action="store_true",
                   help="skip the root part (udev rule, v4l2loopback)")
    p.add_argument("--no-service", action="store_true", help="skip the systemd user service")
    p.add_argument("--uninstall", action="store_true", help="remove what setup-linux installed")
    p.add_argument("--print-unit", action="store_true", help="just print the systemd unit")
    p.set_defaults(fn=cmd_setup_linux)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # unwind -> camera.stop()
    try:
        sys.exit(args.fn(args) or 0)
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, ImportError) as e:
        sys.exit(f"error: {e}")
