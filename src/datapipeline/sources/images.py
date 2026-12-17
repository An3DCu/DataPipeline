"""Reads photos. Each gets a copy without its metadata, a thumbnail and a WebP copy.

The record keeps a fixed list of EXIF tags. GPS, serial number and owner tags aren't on it.
"""

import io
import math
import struct
import warnings
from dataclasses import dataclass
from typing import Any

from PIL import ExifTags, Image, ImageCms, ImageOps

SOURCE = "image"
KINDS = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}
KIND_NAMES = "JPEG, PNG or WebP"

MAX_PIXELS = Image.MAX_IMAGE_PIXELS
MAX_COPY_BYTES = 15 * 1024 * 1024
THUMBNAIL_PIXELS = 320
THUMBNAIL_QUALITY = 80
WEBP_QUALITY = 90
# A turned photo is encoded again. JPEG and lossy WebP use this quality.
TURNED_QUALITY = 95
# Pillow's own default effort for WebP is 4.
WEBP_METHOD = 4

# The EXIF tags a record keeps. They use the names in the EXIF standard.
ALLOWED_TAGS = frozenset(
    {
        # camera
        "Make",
        "Model",
        "LensMake",
        "LensModel",
        "LensSpecification",
        # exposure
        "ExposureTime",
        "FNumber",
        "ExposureProgram",
        "ISOSpeedRatings",
        "ExposureBiasValue",
        "ApertureValue",
        "MaxApertureValue",
        "ShutterSpeedValue",
        "BrightnessValue",
        "MeteringMode",
        "LightSource",
        "Flash",
        "FocalLength",
        "FocalLengthIn35mmFilm",
        "ExposureMode",
        "WhiteBalance",
        "SceneCaptureType",
        "DigitalZoomRatio",
        "Contrast",
        "Saturation",
        "Sharpness",
        "GainControl",
        "SensingMethod",
        "CustomRendered",
        # size
        "ExifImageWidth",
        "ExifImageHeight",
        "XResolution",
        "YResolution",
        "ResolutionUnit",
        "Orientation",
        "ColorSpace",
        # time
        "DateTime",
        "DateTimeOriginal",
        "DateTimeDigitized",
        "SubsecTimeOriginal",
        "SubsecTimeDigitized",
        "OffsetTime",
        "OffsetTimeOriginal",
        "OffsetTimeDigitized",
        # text
        "ImageDescription",
        "Software",
    }
)
# The tags that only point at another block of tags.
POINTERS = {ExifTags.IFD.Exif, ExifTags.IFD.GPSInfo, ExifTags.IFD.Interop}
ORIENTATION = 0x0112


class Skip(Exception):
    """A photo the stage doesn't read. The message follows the file's name."""


@dataclass
class Photo:
    width: int
    height: int
    turned: bool
    exif: dict[str, Any]
    exif_left_out: list[str]
    segments_dropped: list[str]
    stripped: bytes
    thumbnail: bytes
    thumbnail_width: int
    thumbnail_height: int
    webp: bytes | None


def open_photo(body: bytes) -> Image.Image:
    """Opens a photo and checks its limits. A broken file raises Pillow's own error."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            image = Image.open(io.BytesIO(body))
        except Image.DecompressionBombError, Image.DecompressionBombWarning:
            raise Skip("is over 89.5 million pixels") from None
    if image.width * image.height > MAX_PIXELS:
        raise Skip("is over 89.5 million pixels")
    # A JPEG can hold a second picture (MPO). Only PNG and WebP count as animated.
    if image.format in ("PNG", "WEBP") and getattr(image, "n_frames", 1) > 1:
        raise Skip("is animated")
    image.load()
    return image


def upright_size(image: Image.Image) -> tuple[int, int]:
    """The width and height once the photo stands the way its Orientation tag says."""
    if image.getexif().get(ORIENTATION) in (5, 6, 7, 8):
        return image.height, image.width
    return image.width, image.height


def clean_value(value: Any) -> Any:
    """A tag's value as MongoDB can store it. None means the value is left out."""
    if isinstance(value, str):
        return value.rstrip(" \x00") or None
    if isinstance(value, bytes):
        return None
    if isinstance(value, tuple):
        parts = [clean_value(part) for part in value]
        return None if any(part is None for part in parts) else parts
    if isinstance(value, bool | int):
        return value
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def exif_fields(image: Image.Image) -> tuple[dict[str, Any], list[str]]:
    """The allowed tags with their values. The names of every tag left out come second."""
    exif = image.getexif()
    found: list[tuple[str, Any]] = [
        (ExifTags.TAGS.get(tag, f"0x{tag:x}"), value)
        for tag, value in exif.items()
        if tag not in POINTERS
    ]
    for block, names in (
        (ExifTags.IFD.Exif, ExifTags.TAGS),
        (ExifTags.IFD.Interop, ExifTags.TAGS),
        (ExifTags.IFD.GPSInfo, ExifTags.GPSTAGS),
    ):
        for tag, value in exif.get_ifd(block).items():
            if block == ExifTags.IFD.GPSInfo or tag not in POINTERS:
                found.append((names.get(tag, f"0x{tag:x}"), value))
    kept: dict[str, Any] = {}
    left_out: list[str] = []
    for name, value in found:
        cleaned = clean_value(value) if name in ALLOWED_TAGS else None
        if cleaned is None:
            if name not in left_out:
                left_out.append(name)
        elif name not in kept:
            kept[name] = cleaned
    return kept, left_out


def strip(kind: str, body: bytes) -> tuple[bytes, list[str]]:
    """The photo without its Exif, XMP, IPTC and comment data. The names it dropped come second."""
    if kind == "jpeg":
        return _strip_jpeg(body)
    if kind == "png":
        return _strip_png(body)
    return _strip_webp(body)


def _jpeg_segment_name(marker: int, payload: bytes) -> str | None:
    """The name of a segment the copy drops. It's None for every segment the copy keeps."""
    if marker == 0xE1 and payload.startswith(b"Exif\x00"):
        return "Exif"
    if marker == 0xE1 and payload.startswith(b"http://ns.adobe.com/x"):
        return "XMP"
    if marker == 0xE2 and payload.startswith(b"MPF\x00"):
        return "MPF"
    if marker == 0xED and payload.startswith(b"Photoshop 3.0\x00"):
        return "IPTC"
    if marker == 0xFE:
        return "comment"
    return None


def _scan_end(body: bytes, at: int) -> int:
    """Where a scan's image data ends. That's the next marker that isn't part of the data."""
    while True:
        at = body.index(b"\xff", at)
        following = body[at + 1]
        if following == 0xFF:  # A fill byte before a marker.
            at += 1
        elif following == 0x00 or 0xD0 <= following <= 0xD7:  # A stuffed byte or a restart.
            at += 2
        else:
            return at


def _strip_jpeg(body: bytes) -> tuple[bytes, list[str]]:
    """Keeps the first picture only. A second picture (MPO) and anything after the end go."""
    if not body.startswith(b"\xff\xd8"):
        raise ValueError("A JPEG starts with FFD8.")
    kept, dropped, at = [body[:2]], [], 2
    while at < len(body):
        if body[at] != 0xFF:
            raise ValueError("A JPEG segment starts with FF.")
        while body[at + 1] == 0xFF:  # Fill bytes before a marker.
            at += 1
        marker = body[at + 1]
        if marker == 0xD9:  # The end of the first picture.
            kept.append(body[at : at + 2])
            if body[at + 2 :]:
                dropped.append("trailing data")
            break
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            kept.append(body[at : at + 2])
            at += 2
            continue
        length = struct.unpack(">H", body[at + 2 : at + 4])[0]
        end = at + 2 + length
        if marker == 0xDA:  # A scan. Its image data follows the header.
            data_end = _scan_end(body, end)
            kept.append(body[at:data_end])
            at = data_end
            continue
        name = _jpeg_segment_name(marker, body[at + 4 : end])
        if name is None:
            kept.append(body[at:end])
        elif name not in dropped:
            dropped.append(name)
        at = end
    return b"".join(kept), dropped


PNG_DROPPED = ("eXIf", "tEXt", "iTXt", "zTXt", "tIME")


def _strip_png(body: bytes) -> tuple[bytes, list[str]]:
    if not body.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("A PNG starts with its signature.")
    kept, dropped, at = [body[:8]], [], 8
    while at < len(body):
        length = struct.unpack(">I", body[at : at + 4])[0]
        name = body[at + 4 : at + 8].decode("latin-1")
        end = at + 12 + length
        if name in PNG_DROPPED:
            if name not in dropped:
                dropped.append(name)
        else:
            kept.append(body[at:end])
        at = end
    return b"".join(kept), dropped


# The VP8X flags for EXIF (bit 3) and XMP (bit 2).
VP8X_METADATA_FLAGS = 0b00001100


def _webp_chunks(body: bytes) -> list[tuple[str, bytes]]:
    if body[:4] != b"RIFF" or body[8:12] != b"WEBP":
        raise ValueError("A WebP starts with RIFF and WEBP.")
    chunks, at = [], 12
    while at < len(body):
        size = struct.unpack("<I", body[at + 4 : at + 8])[0]
        end = at + 8 + size + (size & 1)
        chunks.append((body[at : at + 4].decode("latin-1"), body[at:end]))
        at = end
    return chunks


def _strip_webp(body: bytes) -> tuple[bytes, list[str]]:
    kept, dropped = [], []
    for name, chunk in _webp_chunks(body):
        if name in ("EXIF", "XMP "):
            if name.strip() not in dropped:
                dropped.append(name.strip())
            continue
        if name == "VP8X":
            chunk = chunk[:8] + bytes([chunk[8] & ~VP8X_METADATA_FLAGS]) + chunk[9:]
        kept.append(chunk)
    payload = b"WEBP" + b"".join(kept)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload, dropped


def is_lossless_webp(body: bytes) -> bool:
    return any(name == "VP8L" for name, _ in _webp_chunks(body))


def _encode(image: Image.Image, kind: str, icc: bytes | None, lossless: bool) -> bytes:
    """Encodes a turned photo in its own format. Only the color profile goes with it."""
    out = io.BytesIO()
    extra = {"icc_profile": icc} if icc else {}
    if kind == "jpeg":
        image.save(out, "JPEG", quality=TURNED_QUALITY, **extra)
    elif kind == "png":
        image.save(out, "PNG", **extra)
    elif lossless:
        image.save(out, "WEBP", lossless=True, method=WEBP_METHOD, **extra)
    else:
        image.save(out, "WEBP", quality=TURNED_QUALITY, method=WEBP_METHOD, **extra)
    return out.getvalue()


def rgb_profile(icc: bytes | None) -> bool:
    """True for a color profile an RGB copy can carry. A gray or CMYK profile can't."""
    if not icc:
        return False
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    except OSError, ImageCms.PyCMSError:
        return False
    return profile.profile.xcolor_space.strip() == "RGB"


def _webp(image: Image.Image, quality: int, icc: bytes | None) -> bytes:
    out = io.BytesIO()
    extra = {"icc_profile": icc} if icc else {}
    image.save(out, "WEBP", quality=quality, method=WEBP_METHOD, **extra)
    return out.getvalue()


def read(kind: str, body: bytes) -> Photo:
    """Makes the stripped copy, the thumbnail and the WebP copy of one photo.

    Skip says why a photo isn't read. Any other error means the photo is broken.
    """
    image = open_photo(body)
    exif, left_out = exif_fields(image)
    stripped, dropped = strip(kind, body)
    icc = image.info.get("icc_profile")
    copy_icc = icc if rgb_profile(icc) else None
    turned = image.getexif().get(ORIENTATION) in (2, 3, 4, 5, 6, 7, 8)
    upright = image
    if turned:
        upright = ImageOps.exif_transpose(image)
        lossless = kind == "webp" and is_lossless_webp(body)
        # Pillow's writers can carry a comment over. The new bytes are stripped too.
        stripped = strip(kind, _encode(upright, kind, icc, lossless))[0]
    thumbnail = upright.copy()
    thumbnail.thumbnail(
        (THUMBNAIL_PIXELS, THUMBNAIL_PIXELS), Image.Resampling.LANCZOS, reducing_gap=None
    )
    webp = _webp(upright, WEBP_QUALITY, copy_icc)
    return Photo(
        width=upright.width,
        height=upright.height,
        turned=turned,
        exif=exif,
        exif_left_out=left_out,
        segments_dropped=dropped,
        stripped=stripped,
        thumbnail=_webp(thumbnail, THUMBNAIL_QUALITY, copy_icc),
        thumbnail_width=thumbnail.width,
        thumbnail_height=thumbnail.height,
        webp=webp if len(webp) <= MAX_COPY_BYTES else None,
    )
