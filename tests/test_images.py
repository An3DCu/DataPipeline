"""Photos built in each test hold known metadata. Sizes are worked out by hand."""

import io
import struct
import zlib

import pytest
from PIL import Image, ImageChops, ImageCms, PngImagePlugin

from datapipeline.sources import images

ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
ARTIST, MAKE, SOFTWARE, DESCRIPTION, ORIENTATION, GPS = (
    0x013B,
    0x010F,
    0x0131,
    0x010E,
    0x0112,
    0x8825,
)
XMP = b'<x:xmpmeta xmlns:x="adobe:ns:meta/">Someone Private</x:xmpmeta>'


def picture(width: int = 80, height: int = 40) -> Image.Image:
    """Red with a blue band on the left. A turn moves the band."""
    image = Image.new("RGB", (width, height), (220, 30, 30))
    image.paste((30, 30, 220), (0, 0, width // 4, height))
    return image


def exif(orientation: int | None = None) -> Image.Exif:
    tags = Image.Exif()
    tags[ARTIST] = "Someone Private"
    tags[MAKE] = "TestCam"
    tags[SOFTWARE] = "Tool  \x00"
    tags[DESCRIPTION] = "      "
    tags[GPS] = {1: "N", 2: (43.0, 51.0, 30.0)}
    if orientation is not None:
        tags[ORIENTATION] = orientation
    return tags


def jpeg(image: Image.Image | None = None, orientation: int | None = None) -> bytes:
    out = io.BytesIO()
    (image or picture()).save(
        out,
        "JPEG",
        quality=95,
        exif=exif(orientation).tobytes(),
        icc_profile=ICC,
        comment=b"a private comment",
        xmp=XMP,
    )
    body = out.getvalue()
    iptc = b"Photoshop 3.0\x00" + b"8BIM\x04\x04\x00\x00\x00\x00\x00\x00"
    segment = b"\xff\xed" + struct.pack(">H", len(iptc) + 2) + iptc
    return body[:2] + segment + body[2:]


def png() -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "Someone Private")
    out = io.BytesIO()
    picture().save(out, "PNG", exif=exif().tobytes(), icc_profile=ICC, pnginfo=info)
    return out.getvalue()


def webp(**options) -> bytes:
    out = io.BytesIO()
    picture().save(out, "WEBP", exif=exif().tobytes(), icc_profile=ICC, xmp=XMP, **options)
    return out.getvalue()


def same_pixels(first: bytes, second: bytes) -> bool:
    a, b = (
        Image.open(io.BytesIO(first)).convert("RGB"),
        Image.open(io.BytesIO(second)).convert("RGB"),
    )
    return a.size == b.size and ImageChops.difference(a, b).getbbox() is None


def png_with_size(width: int, height: int) -> bytes:
    """A PNG whose header claims a size. Pillow reads the header before any pixel."""
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + header
    ihdr = struct.pack(">I", len(header)) + chunk + struct.pack(">I", zlib.crc32(chunk))
    end = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))
    return b"\x89PNG\r\n\x1a\n" + ihdr + end


def test_a_jpeg_loses_exif_gps_xmp_iptc_and_its_comment():
    body = jpeg()
    stripped, dropped = images.strip("jpeg", body)
    assert set(dropped) == {"Exif", "XMP", "IPTC", "comment"}
    image = Image.open(io.BytesIO(stripped))
    assert len(image.getexif()) == 0
    assert b"Someone Private" not in stripped
    assert b"private comment" not in stripped
    assert image.info.get("icc_profile") == ICC
    assert same_pixels(body, stripped)


def test_a_png_loses_its_exif_and_text_and_keeps_its_color_profile():
    body = png()
    stripped, dropped = images.strip("png", body)
    assert set(dropped) == {"eXIf", "tEXt"}
    image = Image.open(io.BytesIO(stripped))
    assert len(image.getexif()) == 0
    assert image.info.get("icc_profile") == ICC
    assert b"Someone Private" not in stripped
    assert same_pixels(body, stripped)


@pytest.mark.parametrize("options", [{"quality": 80}, {"lossless": True}])
def test_a_webp_loses_its_exif_and_xmp_and_keeps_its_color_profile(options):
    body = webp(**options)
    stripped, dropped = images.strip("webp", body)
    assert dropped == ["EXIF", "XMP"]
    image = Image.open(io.BytesIO(stripped))
    assert len(image.getexif()) == 0
    assert not image.info.get("xmp")
    assert image.info.get("icc_profile") == ICC
    assert b"Someone Private" not in stripped
    assert same_pixels(body, stripped)


def test_the_record_keeps_allowed_tags_and_names_the_rest():
    kept, left_out = images.exif_fields(Image.open(io.BytesIO(jpeg())))
    assert kept == {"Make": "TestCam", "Software": "Tool"}
    assert "Artist" in left_out
    assert "GPSLatitudeRef" in left_out
    assert "GPSLatitude" in left_out
    assert "ImageDescription" in left_out


@pytest.mark.parametrize(
    ("value", "cleaned"),
    [
        ("OLYMPUS DIGITAL CAMERA   ", "OLYMPUS DIGITAL CAMERA"),
        ("   \x00\x00", None),
        (b"0230", None),
        (7, 7),
        ((1, 2), [1, 2]),
        (float("nan"), None),
    ],
)
def test_clean_value(value, cleaned):
    assert images.clean_value(value) == cleaned


def test_an_upright_photo_keeps_its_pixels_and_gets_its_copies():
    photo = images.read("jpeg", jpeg(picture(640, 480)))
    assert not photo.turned
    assert (photo.width, photo.height) == (640, 480)
    assert (photo.thumbnail_width, photo.thumbnail_height) == (320, 240)
    thumbnail = Image.open(io.BytesIO(photo.thumbnail))
    assert (thumbnail.format, thumbnail.size) == ("WEBP", (320, 240))
    assert thumbnail.info.get("icc_profile") == ICC
    copy = Image.open(io.BytesIO(photo.webp))
    assert (copy.format, copy.size) == ("WEBP", (640, 480))
    assert copy.info.get("icc_profile") == ICC
    assert len(copy.getexif()) == 0


def test_a_photo_tagged_rotate_90_is_turned_before_stripping():
    body = jpeg(picture(1000, 400), orientation=6)
    photo = images.read("jpeg", body)
    assert photo.turned
    # 1000 by 400 stood up is 400 by 1000. Its thumbnail is 320 high and 400 * 320 / 1000 wide.
    assert (photo.width, photo.height) == (400, 1000)
    assert (photo.thumbnail_width, photo.thumbnail_height) == (128, 320)
    stripped = Image.open(io.BytesIO(photo.stripped))
    assert stripped.size == (400, 1000)
    assert len(stripped.getexif()) == 0
    assert stripped.info.get("icc_profile") == ICC
    # The blue band on the left ends up on top after a turn of 90 degrees clockwise.
    assert stripped.convert("RGB").getpixel((200, 10))[2] > 150


def test_a_small_photo_keeps_its_size_in_the_thumbnail():
    photo = images.read("jpeg", jpeg(picture(200, 100)))
    assert (photo.thumbnail_width, photo.thumbnail_height) == (200, 100)


def test_a_webp_copy_over_the_limit_is_not_kept(monkeypatch):
    monkeypatch.setattr(images, "MAX_COPY_BYTES", 10)
    assert images.read("jpeg", jpeg()).webp is None


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
def test_an_animated_file_is_skipped(kind):
    frames = [Image.new("RGB", (20, 20), (shade, 0, 0)) for shade in (0, 120, 240)]
    out = io.BytesIO()
    frames[0].save(out, kind, save_all=True, append_images=frames[1:], duration=100)
    with pytest.raises(images.Skip, match="is animated"):
        images.read(kind.lower(), out.getvalue())


@pytest.mark.parametrize("side", [10_000, 20_000])
def test_a_photo_over_the_pixel_limit_is_skipped(side):
    # 10,000 by 10,000 is 100 million pixels. Pillow's limit is 89,478,485.
    with pytest.raises(images.Skip, match="is over 89.5 million pixels"):
        images.read("png", png_with_size(side, side))


def test_broken_bytes_raise_an_error_that_isnt_a_skip():
    with pytest.raises(Exception) as raised:
        images.read("jpeg", b"\xff\xd8 not a photo")
    assert not isinstance(raised.value, images.Skip)


PRIVATE = (b"Someone Private", b"private comment", b"TestCam")


def turned_png() -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", "Someone Private")
    out = io.BytesIO()
    picture().save(out, "PNG", exif=exif(6).tobytes(), icc_profile=ICC, pnginfo=info)
    return out.getvalue()


def turned_webp(**options) -> bytes:
    out = io.BytesIO()
    picture().save(out, "WEBP", exif=exif(6).tobytes(), icc_profile=ICC, xmp=XMP, **options)
    return out.getvalue()


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("jpeg", jpeg()),
        ("png", png()),
        ("webp", webp(quality=80)),
        ("jpeg", jpeg(orientation=6)),
        ("png", turned_png()),
        ("webp", turned_webp(quality=80)),
        ("webp", turned_webp(lossless=True)),
    ],
)
def test_no_copy_holds_the_private_text(kind, body):
    photo = images.read(kind, body)
    for copy in (photo.stripped, photo.thumbnail, photo.webp):
        assert not any(text in copy for text in PRIVATE)
        assert len(Image.open(io.BytesIO(copy)).getexif()) == 0


def test_a_second_picture_is_left_out_with_its_exif():
    out = io.BytesIO()
    picture().save(
        out, "MPO", save_all=True, append_images=[picture(40, 20)], exif=exif().tobytes()
    )
    body = out.getvalue()
    assert Image.open(io.BytesIO(body)).n_frames == 2
    stripped, dropped = images.strip("jpeg", body)
    assert "MPF" in dropped
    assert "trailing data" in dropped
    assert not any(text in stripped for text in PRIVATE)
    single = Image.open(io.BytesIO(stripped))
    assert getattr(single, "n_frames", 1) == 1
    assert same_pixels(body, stripped)


def test_copies_carry_a_profile_only_when_it_is_rgb():
    lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    assert images.rgb_profile(ICC)
    assert not images.rgb_profile(lab)
    assert not images.rgb_profile(None)
    out = io.BytesIO()
    Image.new("L", (60, 30), 128).save(out, "JPEG", icc_profile=lab)
    photo = images.read("jpeg", out.getvalue())
    assert Image.open(io.BytesIO(photo.webp)).info.get("icc_profile") is None
    assert Image.open(io.BytesIO(photo.thumbnail)).info.get("icc_profile") is None
    assert Image.open(io.BytesIO(photo.stripped)).info.get("icc_profile") == lab
