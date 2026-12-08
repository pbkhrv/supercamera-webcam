import sys

import pytest

from supercamera_webcam.cli import build_parser


def test_help_needs_no_usb_or_opencv(capsys):
    with pytest.raises(SystemExit) as e:
        build_parser().parse_args(["--help"])
    assert e.value.code == 0
    assert "snap" in capsys.readouterr().out


def test_snap_defaults():
    a = build_parser().parse_args(["snap"])
    assert a.best == 0 and a.burst == 1 and a.out is None


def test_webcam_defaults_by_platform():
    a = build_parser().parse_args(["webcam"])
    if sys.platform.startswith("linux"):
        assert a.device == "/dev/video42" and a.pixfmt == "yuyv"
    else:
        assert a.device is None and a.pixfmt == "bgr"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_unit_points_at_this_interpreter():
    from supercamera_webcam.linux_setup import unit_text
    text = unit_text()
    assert f"ExecStart={sys.executable} -m supercamera_webcam webcam" in text
    assert "@EXEC@" not in text
