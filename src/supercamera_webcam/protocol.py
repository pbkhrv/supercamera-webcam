"""Wire protocol of the Geek szitman "supercamera" USB endoscope.

Pure Python, no USB access: constants, the Frame record and the stream parser.
See PROTOCOL.md in the repository for the full description.
"""

from __future__ import annotations

from dataclasses import dataclass

# (vendor id, product id) pairs, tried in order. 2ce3:3828 is reported by other
# projects to speak the same protocol but is untested here.
KNOWN_DEVICES = [(0x0329, 0x2022), (0x2CE3, 0x3828)]

INTERFACE, ALTSETTING = 1, 1        # "com.ihighsky.dptl": commands + video
EP_OUT, EP_IN = 0x01, 0x81
IAP_INTERFACE, IAP_EP_IN = 0, 0x82  # "iAP Interface": must be drained, see PROTOCOL.md

CMD_START = bytes([0xBB, 0xAA, 0x05, 0x00, 0x00])
CMD_STOP = bytes([0xBB, 0xAA, 0x06, 0x00, 0x00])    # bb aa 08 is ignored by this firmware

BUTTON_BIT = 0x02       # header byte 7: bit0 has-gsensor, bit1 button, bits2-4 zoom keys

PKT_MAGIC = b"\xaa\xbb\x07"
PKT_PREFIX = 5          # aa bb 07 len_lo len_hi
PKT_HEADER = 12         # prefix + frame#, b6, b7, 4 bytes g-sensor/filler
PKT_MAX_LEN = 4096      # sanity bound for the length field (normal max is 939)

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


@dataclass
class Frame:
    jpeg: bytes         # one complete 640x480 baseline JPEG, exactly as the camera sent it
    seq: int            # frame counter from the camera (0-255, wraps)
    flag: int           # header byte 6: bit0 alternates every frame, bits1-7 model type
    t: float            # time.monotonic() when the frame completed
    index: int          # running count of good frames since start()
    button: int = 0     # BUTTON_BIT if the hardware button was pressed during this frame


class StreamParser:
    """Turns the raw bulk-IN byte stream into complete JPEG frames.

    The stream is a sequence of packets

        aa bb 07 | len:u16le | frame# | b6 | b7 | 4 bytes | payload (len - 7 bytes)

    whose payloads, concatenated per frame#, form one JPEG. USB transfer
    boundaries don't matter: feed() accepts arbitrary chunks.

    on_frame(jpeg, seq, flag, button) is called for each complete frame.
    on_button(value) is called as soon as a button-press packet arrives.
    """

    def __init__(self, on_frame, on_button=None):
        self.on_frame = on_frame
        self.on_button = on_button
        self.cur_button = 0
        self.buf = bytearray()
        self.cur = bytearray()
        self.cur_key = None
        self.good = 0
        self.bad = 0        # truncated/corrupt frames discarded
        self.resyncs = 0    # times packet alignment was lost

    def feed(self, data: bytes) -> None:
        buf = self.buf
        buf += data
        pos = 0
        n = len(buf)
        while True:
            if n - pos < PKT_PREFIX:
                break
            if buf[pos:pos + 3] != PKT_MAGIC:
                nxt = buf.find(PKT_MAGIC, pos + 1)
                self.resyncs += 1
                self._drop_current()
                if nxt < 0:
                    pos = max(pos, n - 2)   # keep a possible partial magic
                    break
                pos = nxt
                continue
            length = buf[pos + 3] | (buf[pos + 4] << 8)
            if length < PKT_HEADER - PKT_PREFIX or length > PKT_MAX_LEN:
                pos += 1                    # false magic; resync next loop
                continue
            end = pos + PKT_PREFIX + length
            if end > n:
                break
            self._packet(buf[pos + 5], buf[pos + 6], buf[pos + 7], buf[pos + PKT_HEADER:end])
            pos = end
        del buf[:pos]

    def _packet(self, seq: int, flag: int, button: int, payload) -> None:
        key = (seq, flag)
        if key != self.cur_key:
            self._drop_current()            # previous frame never got its EOI
            self.cur_key = key
        button &= BUTTON_BIT
        if button:                          # a press is flagged in a single packet
            self.cur_button = button
            if self.on_button:
                self.on_button(button)
        self.cur += payload
        if payload[-2:] == JPEG_EOI:        # frame complete
            jpeg = bytes(self.cur)
            button, self.cur_button = self.cur_button, 0
            self.cur.clear()
            self.cur_key = None
            if jpeg[:2] == JPEG_SOI:
                self.good += 1
                self.on_frame(jpeg, seq, flag, button)
            else:
                self.bad += 1               # tail of a frame we joined mid-way

    def _drop_current(self) -> None:
        if self.cur:
            self.bad += 1
            self.cur.clear()
        self.cur_key = None
        self.cur_button = 0


def make_packet(seq: int, payload: bytes, flag: int = 0, b7: int = 0,
                extra: bytes = b"\0\0\0\0") -> bytes:
    """Build one video packet (used by the tests; handy for simulators)."""
    length = 7 + len(payload)
    return (PKT_MAGIC + bytes([length & 0xFF, length >> 8, seq & 0xFF, flag, b7])
            + extra + payload)
