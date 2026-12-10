# supercamera-webcam

Use the cheap **Geek szitman "supercamera" USB endoscope** as a normal webcam, and take full-quality
stills, without the phone app.

![Endoscope video of the camera's own box, held in a hand](docs/demo.webp)

*Recorded from the webcam with guvcview, shown at real speed (640x480, 20 fps).*

These cameras are sold under many names as "industrial endoscope", "borescope" or "inspection camera"
(e.g. model **W400**) and come with the **Sup-Anesok** or **UseePlus** Android/iOS app. On a computer
they show up as:

```
$ lsusb
Bus 001 Device 012: ID 0329:2022 Geek szitman supercamera
```

They aren't standard (UVC) webcams, so no app on the computer can see them. This project talks to
the camera's protocol over libusb and:

* streams **640x480 at ~20 fps** with no dropped frames,
* turns it into a **webcam** that Firefox, Chrome, Zoom, OBS, guvcview, GNOME Camera etc. can use
  (Linux, via v4l2loopback; macOS via OBS's virtual camera is experimental),
* takes **stills** as the camera's original JPEGs, also while the webcam is in use,
* makes the camera's **hardware button** save a still (the sharpest frame around the press),
* works as a **Python library** (`cv2.VideoCapture`-style `read()`).

The full protocol is in [PROTOCOL.md](PROTOCOL.md).

> **Resolution:** the box may say "2 MP" or "1920x1440". The sensor stream is 640x480; the phone
> app enlarges pictures 3x before saving them. See [PROTOCOL.md](PROTOCOL.md#about-the-2-mp--1920x1440-on-the-box).

## Install

Requires Python 3.10+ and libusb (preinstalled on most Linux distributions; `brew install libusb`
on macOS).

```sh
pipx install 'supercamera-webcam[webcam] @ git+https://github.com/pbkhrv/supercamera-webcam'
# or, in a virtualenv:
pip install 'supercamera-webcam[webcam] @ git+https://github.com/pbkhrv/supercamera-webcam'
```

Leave out `[webcam]` if you only want stills, the viewer and the library.

## Linux: set up as a webcam

You need the **v4l2loopback** kernel module (`sudo apt install v4l2loopback-dkms` on
Ubuntu/Debian, `akmod-v4l2loopback` on Fedora, `v4l2loopback-dkms` on Arch). Then:

```sh
supercamera-webcam setup-linux
```

This asks for your password once (pkexec or sudo) and:

1. installs a udev rule so you can use the camera without root,
2. configures v4l2loopback to create `/dev/video42`, **"Endoscope Camera"**, at every boot,
3. installs and starts a systemd **user** service, `supercamera-webcam`, that keeps
   `/dev/video42` fed: live video while the endoscope is plugged in, a "not connected" card otherwise.

Plug in the endoscope and pick "Endoscope Camera" in any app. Unplugging and replugging is handled.

```sh
systemctl --user status supercamera-webcam          # is it running?
journalctl --user -u supercamera-webcam -f          # logs
systemctl --user edit supercamera-webcam            # e.g. add --rotate 180 or --button-dir to ExecStart
supercamera-webcam setup-linux --uninstall          # remove everything
```

Why the service runs all the time: with `exclusive_caps=1` (needed for Chrome) a v4l2loopback device
that nobody feeds looks like an *output*, and PipeWire/WirePlumber then never offers it as a camera.

### Troubleshooting (Linux)

* **Not listed in Firefox / GNOME Camera (PipeWire apps)**, but works in guvcview:
  `systemctl --user restart wireplumber`. WirePlumber decides whether a device is a camera only
  when it first sees it.
* **guvcview "could not start a video stream", or crashes in PipeWire:** v4l2loopback must be
  loaded with `max_buffers=4` (setup does this). Re-run `supercamera-webcam setup-linux` after
  closing every app that uses the camera.
* **Secure Boot:** a DKMS-built v4l2loopback must be signed with a key you enrolled (mokutil).
  Ubuntu also ships pre-signed builds in its kernel module packages.
* **"Camera is in use by another program"**: the webcam service owns the USB device. Use the webcam,
  or `snap` (which asks the service), or `systemctl --user stop supercamera-webcam`.

## macOS (experimental)

```sh
brew install libusb
supercamera-webcam view          # live preview
supercamera-webcam snap          # still picture
```

For a webcam, install [OBS Studio](https://obsproject.com/), start its virtual camera once
(Tools → Start Virtual Camera, then approve the system extension), then run
`supercamera-webcam webcam` and pick "OBS Virtual Camera" in your app. This path is still
being tested; reports are welcome.

## Stills

```sh
supercamera-webcam snap                    # still_<date>_<time>.jpg
supercamera-webcam snap pic.jpg --best 1   # watch for 1 s, keep the sharpest frame (hand shake)
supercamera-webcam snap --burst 5          # 5 consecutive frames
```

Stills are the camera's own JPEG bytes, never re-encoded (unless you use `--rotate`). While the
webcam service is running, `snap` gets frames from it over a Unix socket, so the webcam
keeps working.

**Hardware button:** while the webcam service runs, each press saves the sharpest frame from just
before the press (pressing shakes the camera) to `~/Pictures/Endoscope/` and shows a notification.
In `supercamera-webcam view` it saves to the current folder.

## Other commands

```sh
supercamera-webcam view [--rotate 90]           # preview window: q quit, s save, r rotate
supercamera-webcam record out.mp4 --seconds 10
supercamera-webcam stream | ffmpeg -f mjpeg -i - out.mkv   # raw MJPEG on stdout
supercamera-webcam stats --seconds 10            # fps, dropped frames
supercamera-webcam dump raw.bin --seconds 2      # raw USB stream, for bug reports
```

## Python

```python
from supercamera_webcam import SuperCamera, snapshot

with SuperCamera(on_button=lambda v: print("button!")) as cam:
    ok, img = cam.read()          # BGR numpy array, like cv2.VideoCapture
    frame = cam.read_jpeg()       # Frame: .jpeg (original bytes), .seq, .t, .button
    print(cam.stats())

jpeg = snapshot(best_of=1.0)      # works whether or not the webcam service is running
```

If the webcam service is running, read the webcam instead: `cv2.VideoCapture(42)` on Linux.

## Compatibility

Tested with a unit that reports `0329:2022 Geek szitman supercamera`, single lens, no tilt sensor,
on Ubuntu (kernel 7.0, PipeWire) with Firefox, Chrome, guvcview and OpenCV. Cameras with ID
`2ce3:3828` reportedly use the same protocol and are tried too, untested. If yours behaves
differently, please open an issue with the output of `supercamera-webcam stats` and a
`supercamera-webcam dump`.

## Related projects

[hbens/geek-szitman-supercamera](https://github.com/hbens/geek-szitman-supercamera) published the
first description of the packet format.
[Revise-Robotics/supercamera-endoscope](https://github.com/Revise-Robotics/supercamera-endoscope),
[echase/ProbeView](https://github.com/echase/ProbeView) and
[artpej/supercamera-v4l2](https://github.com/artpej/supercamera-v4l2) are other drivers for the same
camera. What this project adds is mostly in [PROTOCOL.md](PROTOCOL.md): draining the iAP
interface (the difference between ~13 and 20 fps), the stop command, and the v4l2loopback and
PipeWire details for a webcam that just works.

## License

MIT. Not affiliated with the camera's manufacturer or the app vendors.
