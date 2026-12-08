"""Replay a real USB capture (tests/data/capture.bin, made with
`supercamera-webcam dump`) through the parser.

The capture is ~1 s of the camera filming its own box and manual."""

from pathlib import Path

import pytest

from supercamera_webcam.protocol import StreamParser

CAPTURE = Path(__file__).parent / "data" / "capture.bin"


def parse(chunk_size: int):
    frames = []
    parser = StreamParser(lambda j, s, f, b: frames.append((j, s)))
    data = CAPTURE.read_bytes()
    for i in range(0, len(data), chunk_size):
        parser.feed(data[i:i + chunk_size])
    return frames, parser


@pytest.mark.skipif(not CAPTURE.exists(), reason="no capture file")
@pytest.mark.parametrize("chunk_size", [16384, 944, 333])
def test_capture_frames(chunk_size):
    frames, parser = parse(chunk_size)
    assert len(frames) >= 15
    assert parser.bad <= 1          # only a frame cut by the start of the dump
    assert parser.resyncs <= 1
    seqs = [s for _, s in frames]
    assert all((b - a) % 256 == 1 for a, b in zip(seqs, seqs[1:])), "dropped frames"
    for jpeg, _ in frames:
        assert jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9"


@pytest.mark.skipif(not CAPTURE.exists(), reason="no capture file")
def test_capture_frames_decode_to_640x480():
    cv2 = pytest.importorskip("cv2")
    from supercamera_webcam.imaging import decode
    frames, _ = parse(16384)
    for jpeg, _ in frames:
        img = decode(jpeg)
        assert img is not None and img.shape == (480, 640, 3)
    del cv2
