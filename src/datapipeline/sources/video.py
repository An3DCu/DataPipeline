"""Films. PyAV takes a frame every 30 seconds. The soundtrack goes through the audio code."""

import io
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
from PIL import Image

SOURCE = "video"
KINDS = {".mp4": "mp4", ".mkv": "mkv", ".webm": "webm", ".mov": "mov"}
KIND_NAMES = "MP4, MKV, WebM or MOV"

FRAME_SECONDS = 30
FRAME_QUALITY = 80
# A frame longer than this on its long side is scaled down.
MAX_FRAME_SIDE = 1280
# Pillow's own default effort for WebP is 4. The photo copies use it too.
WEBP_METHOD = 4


@dataclass
class Frame:
    number: int
    at: float
    width: int
    height: int
    turned: bool
    webp: bytes


def has_sound(path: Path) -> bool:
    with av.open(str(path)) as container:
        return len(container.streams.audio) > 0


def upright(image: Image.Image, rotation: int, aspect: Fraction | None) -> Image.Image:
    """The frame as a viewer shows it. It's turned, given square pixels and capped in size.

    PyAV gives the angle the film's display turns the frame counterclockwise. Pillow's rotate
    turns counterclockwise too.
    """
    # An unknown shape (None or 0) counts as square pixels.
    if aspect and aspect != 1:
        width = round(image.width * aspect)
        image = image.resize((width, image.height), Image.Resampling.LANCZOS)
    if rotation:
        image = image.rotate(rotation, expand=True)
    if max(image.size) > MAX_FRAME_SIDE:
        image = image.copy()
        image.thumbnail(
            (MAX_FRAME_SIDE, MAX_FRAME_SIDE), Image.Resampling.LANCZOS, reducing_gap=None
        )
    return image


def webp(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "WEBP", quality=FRAME_QUALITY, method=WEBP_METHOD)
    return out.getvalue()


def frames(path: Path) -> list[Frame]:
    """The first decoded frame at or after each 30-second mark from 0. Every frame is decoded."""
    kept: list[Frame] = []
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        aspect = stream.sample_aspect_ratio
        mark = 0.0
        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            at = float(frame.pts * stream.time_base)
            if at + 1e-9 < mark:
                continue
            image = upright(frame.to_image(), frame.rotation, aspect)
            kept.append(
                Frame(
                    number=len(kept) + 1,
                    at=at,
                    width=image.width,
                    height=image.height,
                    turned=bool(frame.rotation),
                    webp=webp(image),
                )
            )
            while mark <= at:
                mark += FRAME_SECONDS
    return kept
