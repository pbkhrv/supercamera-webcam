"""Driver for the Geek szitman "supercamera" USB endoscope (USB 0329:2022).

    from supercamera_webcam import SuperCamera, snapshot

    with SuperCamera() as cam:
        ok, img = cam.read()        # BGR numpy array, like cv2.VideoCapture
        frame = cam.read_jpeg()     # Frame: the camera's original JPEG bytes + metadata

    jpeg = snapshot(best_of=1.0)    # sharpest frame over 1 s; works while the webcam runs
"""

__version__ = "0.1.0"

from .protocol import Frame, StreamParser  # noqa: E402

__all__ = ["Frame", "StreamParser", "SuperCamera", "CameraBusy", "snapshot", "grab_stills",
           "__version__"]


def __getattr__(name):      # import libusb/OpenCV only when they're used
    if name in ("SuperCamera", "CameraBusy"):
        from . import device
        return getattr(device, name)
    if name in ("snapshot", "grab_stills"):
        from . import stills
        return getattr(stills, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
