#!/bin/sh
# Root part of the Linux setup. Normally run by `supercamera-webcam setup-linux`.
#   sh setup-root.sh <path/to/99-supercamera-webcam.rules>    install
#   sh setup-root.sh --uninstall                               remove
set -eu

MODPROBE_CONF=/etc/modprobe.d/supercamera-webcam.conf
MODULES_LOAD=/etc/modules-load.d/supercamera-webcam.conf
RULES=/etc/udev/rules.d/99-supercamera-webcam.rules
VIDEO_NR=42             # /dev/video42; the service and the docs assume this
# This v4l2loopback grants exactly max_buffers whatever the app asks for.
# guvcview and PipeWire's v4l2 plugin ask for 4 and break on any other count
# (2: guvcview can't start a stream; 8: guvcview and PipeWire crash).
MAX_BUFFERS=4

if [ "$(id -u)" != 0 ]; then
    echo "run as root (pkexec or sudo)" >&2
    exit 1
fi

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$MODPROBE_CONF" "$MODULES_LOAD" "$RULES"
    udevadm control --reload-rules
    modprobe -r v4l2loopback 2>/dev/null || echo "note: v4l2loopback stays loaded until reboot (in use)"
    echo "removed $MODPROBE_CONF $MODULES_LOAD $RULES"
    exit 0
fi
RULES_SRC=${1:?usage: setup-root.sh RULES_FILE | --uninstall}

# 1. v4l2loopback: one device, /dev/video42 "Endoscope Camera", loaded at boot.
#    exclusive_caps=1 is needed for Chrome/WebRTC apps to list it as a camera.
if ! modinfo v4l2loopback >/dev/null 2>&1; then
    cat >&2 <<MSG
The v4l2loopback kernel module is not installed. Install it, then run setup again:
  Ubuntu/Debian:  sudo apt install v4l2loopback-dkms   (or your kernel's extra-modules package)
  Fedora:         sudo dnf install akmod-v4l2loopback   (RPM Fusion)
  Arch:           sudo pacman -S v4l2loopback-dkms
With Secure Boot, a DKMS module needs its signing key enrolled (mokutil).
MSG
    exit 2
fi
OPTIONS="devices=1 video_nr=$VIDEO_NR card_label=\"Endoscope Camera\" exclusive_caps=1 max_buffers=$MAX_BUFFERS"
echo "options v4l2loopback $OPTIONS" > "$MODPROBE_CONF"
echo v4l2loopback > "$MODULES_LOAD"
if lsmod | grep -q '^v4l2loopback '; then
    current="$(cat /sys/module/v4l2loopback/parameters/max_buffers 2>/dev/null || echo ?)"
    if [ "$current" != "$MAX_BUFFERS" ] || [ ! -e "/dev/video$VIDEO_NR" ]; then
        echo "reloading v4l2loopback with new options..."
        if ! modprobe -r v4l2loopback; then
            echo "ERROR: v4l2loopback is in use. Close apps using virtual cameras, run" >&2
            echo "  systemctl --user stop supercamera-webcam    and try again." >&2
            exit 1
        fi
        modprobe v4l2loopback
    fi
else
    modprobe v4l2loopback
fi

# 2. udev: camera permissions + start the user's bridge when it's plugged in.
install -m 644 "$RULES_SRC" "$RULES"
udevadm control --reload-rules
udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=0329
udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=2ce3

ls -l "/dev/video$VIDEO_NR"
echo "root setup done"
