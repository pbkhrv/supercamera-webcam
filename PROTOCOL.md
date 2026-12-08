# Geek szitman "supercamera" endoscope (USB 0329:2022): protocol notes

Sold as a generic "industrial endoscope" (the unit documented here says *model W400* in its
manual) and meant for the Android/iOS apps **Sup-Anesok** / **UseePlus** by i4season. USB reports
manufacturer `Geek szitman`, product `supercamera`, ID `0329:2022`.

Status: **fully understood for this unit** (firmware that reports no version). It streams
640x480 JPEG at ~20 fps with no dropped frames, has a hardware button and no tilt sensor.
Sources: traffic captured from the camera, the Java of the Android app, and a static
disassembly of the app's native library `libOtgCameraLibUSB.so`. Behaviour described as
"verified" was tested on the camera.

## USB layout

| Interface | Alt | Name | Endpoints | Use |
|---|---|---|---|---|
| 0 | 0 | `iAP Interface` | bulk IN 0x82, OUT 0x02 | Apple iAP2 control channel (see below) |
| 1 | 0 | `com.ihighsky.dptl` | none | |
| 1 | 1 | `com.ihighsky.dptl` | bulk IN 0x81, OUT 0x01 | commands + video |

Both interfaces are class 0xFF / subclass 0xF0 (protocol 0 and 1). This matches Apple's layout
for an iPhone accessory: an iAP2 interface plus an "External Accessory native transport"
interface named after the iOS app's protocol string (`com.ihighsky.dptl`). On an iPhone, alt 1
is selected when the app opens its session. On Android and Linux we select it directly and skip
the Apple handshake.

## Commands (bulk OUT 0x01)

The vendor library has two protocol generations. **This camera is "old protocol" (devflag 1):**
it never sends the device-info reply below.

| Bytes | Old protocol (this camera) | New protocol (other firmware) |
|---|---|---|
| `bb aa 05 00 00` | **start streaming** | GET_ALLINFO: replies with device info (type 05) |
| `bb aa 06 00 00` | **stop streaming** (verified: data stops at once) | OPEN_STREAM: start (replies type 06) |
| `bb aa 08 00 00` | **ignored** (verified: the stream continues) | stop |
| `bb aa 0b 00 02 <cam> <res> 00` | **ignored** (verified for res 8 = 1280x720 and cam 0/1: no reply, still 640x480) | SWITCH_CAMERA: select camera/resolution, replies type 0B with status byte 5 = 0 |

* A START sent while the camera is still streaming for an earlier session (e.g. one killed
  without STOP) is ignored. So the driver always sends STOP, waits 0.2 s, then START.
* The native library also sends a vendor control-OUT (`bmRequestType 0x20, bRequest 1,
  wValue 5, wIndex 0`, 64 bytes, "camera_up") before start/stop on old-protocol units. The Java
  path and our driver don't, and the camera works without it.
* The library knows no commands for LED/brightness, exposure, white balance, mirror/flip, frame
  rate or JPEG quality. Its UVC functions (`uvc_get_brightness` etc., bundled libuvc) are for a
  different camera family that is a standard webcam.
* The library also contains mass-storage "licence" commands (`USBC` CBWs with vendor SCSI
  opcodes 0xE0/0xC7/0xFF). The app never calls them for this camera. **Don't send them.**

### New-protocol device info (not available on this unit)

On newer firmware, the type-05 reply to `bb aa 05` carries 98 bytes from offset 6: version u8,
vendor[16], product[16], firmware version[16], licence-valid u8, flash id[8], flash uid[16],
cam_num u8, cam_cur u8, res_cur u16, res_list[8] u16, capacity u32 (bit 1 g-sensor, bit 2
multi-camera, bit 4 NTC thermistor). The resolution codes are a bitmask: 1 = 320x240,
2 = 480x480, 4 = 640x480, 8 = 1280x720, 16 = 1280x960, 32 = 1920x1080, 64 = 1920x1440,
128 = 2592x1944, 256 = 3840x2160. **This camera never sends it**, so its firmware version, serial
and capabilities can't be read over USB, and 640x480 is the only resolution.

### About the "2 MP / 1920x1440" on the box

The manual lists "Camera resolution: 2 MP, Photo resolution: 1920x1440, Video resolution:
1920x1440". That's app-side upscaling, exactly 3x the real 640x480 in each direction. The
Android app's `I4seasonMfiCamera.getSize()` maps a 4:3 picture to 1920x1440 (16:9 to
1920x1080). `isSavePhotoSuccful()` then enlarges each photo to that size with
`ImgUtil.zoomBitmapNoRecyled()`, and video recording starts at that size, at 15 fps. The sensor
output is the 640x480 stream; enlarging it adds no detail.

## Video stream (bulk IN 0x81)

A plain byte stream of packets. USB transfer boundaries don't matter.

```
offset  0  1  2     3  4         5       6       7       8..11      12..
        aa bb type  len(LE16)    frame#  b6      b7      b8..b11    JPEG payload
                    \_________ len bytes, counted from offset 5 _________/
```

* `type` is `07` for video. The library treats `0A` the same way (never seen here). Command
  replies (05, 06, 0B) are `len + 6` bytes long instead of `len + 5`, with a status byte at
  offset 5. The library also accepts `bb aa` as the magic.
* `len` counts the bytes after offset 5, so a video packet is `5 + len` bytes and its payload
  is `len - 7` bytes. Full packets have `len = 0x03ab` (939), giving 944 bytes. The **last packet
  of each frame is shorter**. The original scripts mistook `ab 03` for a fixed magic number,
  which missed those headers and corrupted about 30% of frames.
* `frame#` is the same for every packet of a frame and wraps at 256. Concatenating the payloads
  gives one baseline JFIF JPEG (`FF D8` ... `FF D9`), 640x480, typically 10-40 kB. A frame is
  complete when a packet's payload ends in `FF D9`. A frame whose number changes first is
  truncated and gets discarded.
* `b6`: bits 1-7 are a vendor/model type (0 here). Bit 0 alternates every frame, and the
  library ignores it.
* `b7` is a bitfield: bit 0 = has g-sensor, **bit 1 = hardware button**, bit 2 = zoom, bit 3 =
  zoom up, bit 4 = zoom down. On this camera only bit 1 ever appears. A press sets it in
  **exactly one packet**: it's an event, not a held state, and a 3-second hold also gives one
  event. The library latches it onto the next new frame.
* `b8..b11` is a packed g-sensor reading (u32 LE: x = bits 20-28, y = bits 10-18, z = bits 0-8,
  each with a sign bit), used only when b7 bit 0 is set. The library turns it into a roll angle
  for auto-rotation. Here bit 0 is never set, and the bytes just cycle through 4 filler values.
* **No tilt sensor on this unit.** Rotating and tilting the camera for ~40 s changed nothing.
* **The brightness wheel is purely electrical.** It dims the LEDs; turning it end to end
  changed nothing in the USB data. Auto-exposure compensates for part of the change.

## Interface 0: iAP2 detect pings

In some sessions the camera sends `ff 55 02 00 ee 10` on EP 0x82 about once a second. That's
the iAP2 "detect" message (iAP1-style framing: sync `ff 55`, length 02, lingo 00, command EE,
checksum 0x10). It asks whether the host is an Apple device. **If nobody reads it, video stalls
for ~0.5 s and ~11 frames are skipped**, so the driver keeps a read pending on 0x82 and discards
what arrives. It never answers: an answer would start Apple's handshake and authentication. The
native library sends `ff 55 ff 55 ee 10` once on connect; we don't need to. Other sessions have
no pings, and stream fine either way.

## Where this came from

* Packet format: captured USB traffic, checked against the live camera.
* Button, tilt and brightness wheel: recordings while pressing and holding the button,
  rotating and tilting the camera, and turning the wheel end to end.
* Commands, bitfields and device info: the Android app's Java and a disassembly of
  `libOtgCameraLibUSB.so` (exports such as `mfi_handle_data`, `handle_pro`, `check_cmd_return`,
  `getangleyz`, plus the JNINativeMethod table). The stop and resolution behaviour was then
  verified on the camera.

## Other projects for this camera

* [hbens/geek-szitman-supercamera](https://github.com/hbens/geek-szitman-supercamera):
  the original C++ proof of concept; first public description of the packet format.
* [Revise-Robotics/supercamera-endoscope](https://github.com/Revise-Robotics/supercamera-endoscope)
  (PyPI `supercamera`), [echase/ProbeView](https://github.com/echase/ProbeView) (macOS viewer),
  [artpej/supercamera-v4l2](https://github.com/artpej/supercamera-v4l2) (Linux kernel module).

As of December 2026 they send `ff 55 ff 55 ee 10` on EP 0x02 before `bb aa 05`, read EP 0x82
only at startup (if at all), and send no stop command. Two things learned here may help them:

* Not reading EP 0x82 continuously cost us ~0.5 s stalls about once a second (we measured
  12.7 fps before draining it, 20 fps after); those projects report 12-15.5 fps.
* Without a stop, the camera keeps streaming after the program exits, and ignores the next START
  until it's replugged (artpej's README describes this after a SIGKILL). Sending `bb aa 06` on
  exit, and `bb aa 06` + 0.2 s before every `bb aa 05`, avoids it.
