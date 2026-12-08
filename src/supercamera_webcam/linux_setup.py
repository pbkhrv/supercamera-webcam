"""`supercamera-webcam setup-linux`: udev rule, v4l2loopback and the user service."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

SERVICE = "supercamera-webcam.service"
UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


def _data(name: str) -> str:
    return (resources.files("supercamera_webcam") / "linux" / name).read_text()


def _as_root(args: list[str]) -> list[str]:
    if os.geteuid() == 0:
        return args
    graphical = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    if graphical and shutil.which("pkexec"):
        return ["pkexec", *args]
    if shutil.which("sudo"):
        return ["sudo", *args]
    sys.exit("error: need pkexec or sudo to install the udev rule and v4l2loopback config")


def _run(cmd: list[str], check: bool = True) -> int:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=check).returncode


def _systemctl(*args: str, check: bool = True) -> int:
    return _run(["systemctl", "--user", *args], check=check)


def unit_text() -> str:
    exe = sys.executable
    if " " in exe:
        exe = f'"{exe}"'
    return _data(SERVICE + ".in").replace("@EXEC@", exe)


def root_setup(uninstall: bool = False) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "setup-root.sh"
        script.write_text(_data("setup-root.sh"))
        if uninstall:
            cmd = ["sh", str(script), "--uninstall"]
        else:
            rules = Path(tmp) / "99-supercamera-webcam.rules"
            rules.write_text(_data("99-supercamera-webcam.rules"))
            cmd = ["sh", str(script), str(rules)]
        os.chmod(tmp, 0o755)        # readable by root under pkexec / root-squash setups
        rc = _run(_as_root(cmd), check=False)
        if rc:
            sys.exit(f"error: root setup failed (exit {rc})")


def service_setup() -> None:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    unit = UNIT_DIR / SERVICE
    unit.write_text(unit_text())
    print(f"wrote {unit}")
    _systemctl("daemon-reload")
    _systemctl("enable", SERVICE)
    _systemctl("restart", SERVICE)
    # WirePlumber decides once, when it first sees /dev/video42, whether it's a
    # camera. If it looked before the bridge was feeding it, it was classed as an
    # output; a restart makes PipeWire apps (Firefox, GNOME Camera) see the camera.
    if _systemctl("is-active", "--quiet", "wireplumber.service", check=False) == 0:
        _systemctl("restart", "wireplumber.service", check=False)


def service_remove() -> None:
    _systemctl("disable", "--now", SERVICE, check=False)
    unit = UNIT_DIR / SERVICE
    if unit.exists():
        unit.unlink()
        print(f"removed {unit}")
    _systemctl("daemon-reload", check=False)


def main(args) -> None:
    if not sys.platform.startswith("linux"):
        sys.exit("setup-linux is for Linux only")
    if args.print_unit:
        print(unit_text(), end="")
        return
    if args.uninstall:
        if not args.no_service:
            service_remove()
        if not args.no_root:
            root_setup(uninstall=True)
        return
    if not args.no_service:
        try:
            import pyvirtualcam  # noqa: F401
        except ImportError:
            sys.exit("error: the webcam needs pyvirtualcam: pip install 'supercamera-webcam[webcam]'")
    if not args.no_root:
        root_setup()
    if not args.no_service:
        service_setup()
        print("\nDone. The endoscope is now the webcam \"Endoscope Camera\" (/dev/video42).\n"
              "Logs: journalctl --user -u supercamera-webcam -f")
