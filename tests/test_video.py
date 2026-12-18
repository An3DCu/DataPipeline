"""Frames from videos written in each test. Counts and colors are worked out by hand."""

import io
from fractions import Fraction

import av
import numpy as np
from PIL import Image

from datapipeline.read_video import Named, Row, all_line, end_words, header, missing_line, row_line
from datapipeline.sources import video

SIZE = 64


def color(second):
    """A flat color for each second of the test video."""
    return ((second * 37) % 256, (second * 91) % 256, (second * 53) % 256)


def write_video(path, seconds=60, sound=False):
    """One frame a second at 64 by 64. Each second has its own color.

    mpeg4 ships on both systems.
    """
    container = av.open(str(path), "w", format="mp4")
    stream = container.add_stream("mpeg4", rate=1)
    stream.width = stream.height = SIZE
    stream.pix_fmt = "yuv420p"
    if sound:
        tone = container.add_stream("aac", rate=16_000, layout="mono")
    for second in range(seconds):
        pixels = np.full((SIZE, SIZE, 3), color(second), np.uint8)
        for packet in stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")):
            container.mux(packet)
    for packet in stream.encode(None):
        container.mux(packet)
    if sound:
        samples = np.zeros((1, 16_000 * seconds), dtype=np.float32)
        frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
        frame.sample_rate = 16_000
        for packet in tone.encode(frame):
            container.mux(packet)
        for packet in tone.encode(None):
            container.mux(packet)
    container.close()


def close(got, want):
    return all(abs(a - b) <= 8 for a, b in zip(got, want, strict=True))


def test_a_generated_video_gives_a_frame_every_30_seconds(tmp_path):
    path = tmp_path / "test.mp4"
    write_video(path)
    frames = video.frames(path)
    # The last frame sits at 59 seconds. Marks at 0 and 30 are the only ones it reaches.
    assert [frame.number for frame in frames] == [1, 2]
    assert [frame.at for frame in frames] == [0.0, 30.0]
    for frame, second in zip(frames, (0, 30), strict=True):
        image = Image.open(io.BytesIO(frame.webp))
        assert image.format == "WEBP"
        assert (frame.width, frame.height) == (SIZE, SIZE)
        assert close(image.convert("RGB").getpixel((32, 32)), color(second))
        assert not frame.turned


def test_a_film_with_no_sound_track_is_told_apart(tmp_path):
    silent, sounding = tmp_path / "silent.mp4", tmp_path / "sound.mp4"
    write_video(silent, seconds=2)
    write_video(sounding, seconds=2, sound=True)
    assert not video.has_sound(silent)
    assert video.has_sound(sounding)


def test_frames_are_turned_given_square_pixels_and_capped():
    wide = Image.new("RGB", (720, 480))
    # 720 by 480 with pixels 32/27 wide shows as 853 by 480.
    assert video.upright(wide, 0, Fraction(32, 27)).size == (853, 480)
    # A blue band on the left. Turned 90 degrees counterclockwise, it ends up at the bottom.
    # FFmpeg showed a film tagged with a rotation of 90 the same way.
    banded = Image.new("RGB", (40, 20), (220, 30, 30))
    banded.paste((30, 30, 220), (0, 0, 10, 20))
    turned = video.upright(banded, 90, None)
    assert turned.size == (20, 40)
    assert turned.getpixel((10, 38)) == (30, 30, 220)
    assert turned.getpixel((10, 2)) == (220, 30, 30)
    assert video.upright(Image.new("RGB", (40, 20)), 0, Fraction(0, 1)).size == (40, 20)
    # 3840 by 2160 capped at 1280 on the long side is 1280 by 720.
    assert video.upright(Image.new("RGB", (3840, 2160)), 0, Fraction(1, 1)).size == (1280, 720)


def test_the_table_lines_up_its_columns():
    rows = [
        Row("HowtoKee1949_512kb.mp4", "mp4", 682.65, 23, "en", 0.999, 11, 1434, "new"),
        Row("OfficeCo1952_512kb.mp4", "mp4", 687.12, 23, "en", 0.992, 11, 1314, "new"),
        Row("OfficeEt1950_512kb.mp4", "mp4", 795.16, 27, "en", 0.999, 13, 1416, "new"),
        Row("selling_as_a_career_512kb.mp4", "mp4", 633.13, 22, "en", 0.985, 11, 1173, "new"),
    ]
    width = 31
    assert header(width) == (
        "file                           kind  length  frames  language  chunks  words  seen"
    )
    assert [row_line(row, width) for row in rows] == [
        "HowtoKee1949_512kb.mp4         mp4    11:22      23  en 0.999      11  1,434  new",
        "OfficeCo1952_512kb.mp4         mp4    11:27      23  en 0.992      11  1,314  new",
        "OfficeEt1950_512kb.mp4         mp4    13:15      27  en 0.999      13  1,416  new",
        "selling_as_a_career_512kb.mp4  mp4    10:33      22  en 0.985      11  1,173  new",
    ]
    assert all_line(rows, width) == (
        "all                                              95                46  5,337"
        "  4 new, 0 seen again"
    )


def test_the_named_lines_and_the_end_line():
    named = Named(
        no_track=["mute.mp4"],
        track_failed=["hiss.mkv"],
        uncertain=[("quiet.mov", "en", 0.612)],
        no_speech=["silent.webm"],
        unreadable=["broken.mp4"],
        not_listed=["extra.mp4"],
        mismatched=["changed.mp4"],
        too_big=["big.mkv"],
        too_long=["long.mp4"],
    )
    assert named.lines() == [
        "mute.mp4 has no sound track.",
        "hiss.mkv's sound track couldn't be read.",
        "quiet.mov's language is uncertain (en 0.612).",
        "silent.webm had no speech.",
        "broken.mp4 couldn't be read.",
        "extra.mp4 isn't in the manifest. It wasn't read.",
        "changed.mp4 doesn't match the manifest. It wasn't read.",
        "big.mkv is over 200 MB. It wasn't read.",
        "long.mp4 is over 30 minutes. It wasn't read.",
    ]
    assert end_words(1, named) == (
        "The batch is complete. 1 file was skipped (not MP4, MKV, WebM or MOV). "
        "1 film had no sound track. 1 sound track couldn't be read. 1 language was uncertain. "
        "1 film had no speech. 1 file couldn't be read. 1 file wasn't in the manifest. "
        "1 file didn't match the manifest. 1 file was too big. 1 file was too long."
    )


def test_missing_films_are_named_with_the_fetch_command():
    assert missing_line(["a.mp4", "b.mp4"], "media/video") == (
        "2 listed films aren't in media/video: a.mp4 and b.mp4.\n"
        "Run uv run python scripts/get_media.py --kind video first."
    )
    assert missing_line(["a.mp4"], "media/video").startswith(
        "1 listed film isn't in media/video: a.mp4."
    )
