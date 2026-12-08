"""Stream parser tests on synthetic packets (no camera needed)."""

from __future__ import annotations

import random

from supercamera_webcam.protocol import BUTTON_BIT, StreamParser, make_packet

FULL = 932      # payload bytes in a full packet (len 0x03ab = 939 - 7)


def fake_jpeg(n: int, seed: int) -> bytes:
    rnd = random.Random(seed)
    body = bytes(rnd.randrange(0, 255) for _ in range(n - 4))   # no 0xff -> no stray EOI
    return b"\xff\xd8" + body + b"\xff\xd9"


def packets_for(jpeg: bytes, seq: int, flag: int = 0, button_at: int | None = None) -> list[bytes]:
    chunks = [jpeg[i:i + FULL] for i in range(0, len(jpeg), FULL)]
    return [make_packet(seq, c, flag, BUTTON_BIT if i == button_at else 0)
            for i, c in enumerate(chunks)]


class Collector:
    def __init__(self):
        self.frames = []
        self.buttons = []
        self.parser = StreamParser(lambda j, s, f, b: self.frames.append((j, s, f, b)),
                                   self.buttons.append)


def test_full_packets_are_944_bytes():
    assert len(make_packet(0, bytes(FULL))) == 944


def test_frames_reassembled_across_arbitrary_chunking():
    jpegs = [fake_jpeg(n, i) for i, n in enumerate([5000, 932 * 3, 17, 30000])]
    stream = b"".join(p for i, j in enumerate(jpegs) for p in packets_for(j, i, i & 1))
    for chunk in (1, 7, 944, 16384, len(stream)):
        c = Collector()
        for i in range(0, len(stream), chunk):
            c.parser.feed(stream[i:i + chunk])
        assert [f[0] for f in c.frames] == jpegs
        assert [f[1] for f in c.frames] == [0, 1, 2, 3]
        assert c.parser.bad == 0 and c.parser.resyncs == 0


def test_short_last_packet_header_is_not_mistaken():
    # Regression: the length field of the last packet differs from 0x03ab.
    jpeg = fake_jpeg(FULL + 100, 1)
    pkts = packets_for(jpeg, 9)
    assert pkts[-1][3:5] != b"\xab\x03"
    c = Collector()
    c.parser.feed(b"".join(pkts))
    assert c.frames[0][0] == jpeg


def test_button_reported_once_and_latched_on_frame():
    j1, j2 = fake_jpeg(3000, 1), fake_jpeg(3000, 2)
    c = Collector()
    c.parser.feed(b"".join(packets_for(j1, 1, button_at=1) + packets_for(j2, 2)))
    assert c.buttons == [BUTTON_BIT]
    assert [f[3] for f in c.frames] == [BUTTON_BIT, 0]


def test_other_b7_bits_are_not_a_button():
    c = Collector()
    c.parser.feed(make_packet(1, fake_jpeg(100, 1), b7=0x01 | 0x04))
    assert c.buttons == [] and c.frames[0][3] == 0


def test_truncated_frame_dropped_next_frame_kept():
    j1, j2 = fake_jpeg(4000, 1), fake_jpeg(4000, 2)
    p1 = packets_for(j1, 1)
    c = Collector()
    c.parser.feed(b"".join(p1[:-1] + packets_for(j2, 2)))    # j1 loses its last packet
    assert [f[0] for f in c.frames] == [j2]
    assert c.parser.bad == 1


def test_joining_mid_frame_discards_the_tail():
    j1, j2 = fake_jpeg(4000, 1), fake_jpeg(4000, 2)
    c = Collector()
    c.parser.feed(b"".join(packets_for(j1, 1)[2:] + packets_for(j2, 2)))
    assert [f[0] for f in c.frames] == [j2]


def test_resync_after_garbage():
    j1, j2 = fake_jpeg(2000, 1), fake_jpeg(2000, 2)
    c = Collector()
    c.parser.feed(b"\x00\x01garbage\xaa\xbb" + b"".join(packets_for(j1, 1)) + b"junk"
                  + b"".join(packets_for(j2, 2)))
    assert [f[0] for f in c.frames] == [j1, j2]
    assert c.parser.resyncs >= 2


def test_bogus_length_is_skipped():
    j = fake_jpeg(2000, 3)
    bogus = b"\xaa\xbb\x07\xff\xff"     # length 65535: not a real header
    c = Collector()
    c.parser.feed(bogus + b"".join(packets_for(j, 5)))
    assert [f[0] for f in c.frames] == [j]


def test_partial_magic_at_chunk_end_is_kept():
    j = fake_jpeg(1500, 4)
    data = b"xx" + b"".join(packets_for(j, 7))
    c = Collector()
    c.parser.feed(data[:3])     # "xx" + 0xaa
    c.parser.feed(data[3:])
    assert [f[0] for f in c.frames] == [j]
