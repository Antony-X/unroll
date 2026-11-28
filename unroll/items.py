"""What can be judged: text, or an image, a sound or a video given as a file path, bytes or an https URL.

    unroll.Text("Thanks for writing in! ...")
    unroll.Image(Path("tries/a.png"))        unroll.Image(png_bytes)      unroll.Image("https://example.com/a.jpg")
    unroll.Audio("voice_a.mp3")              unroll.Video("clip.mp4")     (a str given to Image/Audio/Video is a path)

Plain values are turned into items by :func:`as_item`:

- ``pathlib.Path``              a file, uploaded; its type comes from the extension (or the first bytes)
- ``bytes``                     an image, sound or video, told apart by the file's first bytes
- ``"https://..."``             a link, typed by its extension (.png, .jpg, .jpeg, .gif, .webp, .mp3, .wav, .ogg,
                                .oga, .opus, .flac, .m4a, .mp4, .webm); other links must be wrapped, e.g. Image(url)
- any other string              text. A plain string never reads a file on this computer.
- a dict with a "type" key      an item exactly as the HTTP API takes it (see docs/API.md)

One guard rail: a one-line string that names an existing image, sound or video file raises ValueError instead of
being shown as text, since it is far more likely a file meant for upload (pass Path(...)) than words for raters
(pass unroll.Text(...)). Model output that looks like a file name but names no file stays text.
Local files are uploaded to the job; links are loaded straight from their address by each rater's browser.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, ClassVar, Union
from urllib.parse import urlsplit

from ._media import KIND_OF_MIME, MIME_OF_EXT, normalize_mime, sniff


class Text:
    """A text item, shown as it is (no HTML or Markdown)."""

    __slots__ = ("text",)

    def __init__(self, text: str) -> None:
        if not isinstance(text, str):
            raise TypeError(f"Text needs a str, got {type(text).__name__}")
        self.text = text

    def __repr__(self) -> str:
        short = self.text if len(self.text) <= 40 else self.text[:37] + "..."
        return f"Text({short!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Text) and other.text == self.text

    def __hash__(self) -> int:
        return hash(("text", self.text))


class _Media:
    """An image, sound or video: a local file, bytes, or an https URL."""

    kind: ClassVar[str] = ""
    __slots__ = ("url", "path", "data", "mime")

    def __init__(self, source: Union[str, bytes, bytearray, memoryview, "os.PathLike[str]"], mime: str | None = None) -> None:
        self.url: str | None = None
        self.path: Path | None = None
        self.data: bytes | None = None
        self.mime = normalize_mime(mime) if mime else None
        if isinstance(source, (bytes, bytearray, memoryview)):
            self.data = bytes(source)
        elif isinstance(source, os.PathLike):
            self.path = Path(source)
        elif isinstance(source, str):
            if source.startswith("https://"):
                self.url = source
            elif source.startswith("http://"):
                raise ValueError(f"{source!r}: only https:// links can be shown on a vote page; "
                                 "pass the file itself (a path or bytes) to upload it instead")
            else:
                self.path = Path(source)
        else:
            raise TypeError(f"{type(self).__name__} takes a path, bytes or an https URL, not {type(source).__name__}")
        if self.mime and KIND_OF_MIME.get(self.mime) != self.kind:
            raise ValueError(f"{self.mime!r} is not a supported {self.kind} type "
                             f"(supported: {', '.join(m for m, k in KIND_OF_MIME.items() if k == self.kind)})")

    def __repr__(self) -> str:
        src = self.url or (str(self.path) if self.path else f"<{len(self.data or b'')} bytes>")
        return f"{type(self).__name__}({src!r})"

    @property
    def is_upload(self) -> bool:
        """True when the bytes have to be uploaded (a file or bytes), False for a link."""
        return self.url is None

    def read(self) -> tuple[bytes, str]:
        """The bytes to upload and their media type. Raises ValueError if the file is not a supported {kind}."""
        if self.url is not None:
            raise ValueError("a link is not uploaded")
        if self.data is not None:
            data, name = self.data, "bytes"
        else:
            assert self.path is not None
            if not self.path.is_file():
                raise FileNotFoundError(f"no such file: {self.path}")
            data, name = self.path.read_bytes(), str(self.path)
        sniffed = sniff(data)
        mime = self.mime or (MIME_OF_EXT.get(self.path.suffix.lower()) if self.path else None) or sniffed
        if mime in ("video/mp4", "audio/mp4") and sniffed in ("video/mp4", "audio/mp4"):
            mime = "audio/mp4" if self.kind == "audio" else "video/mp4"      # one container, two uses
        if mime in ("video/webm", "audio/webm") and sniffed == "video/webm":
            mime = "audio/webm" if self.kind == "audio" else "video/webm"
        if mime is None or KIND_OF_MIME.get(mime) != self.kind:
            found = f"it looks like {mime}" if mime else "its type is not recognised"
            raise ValueError(f"{name}: not a supported {self.kind} ({found}). Supported {self.kind} types: "
                             f"{', '.join(m for m, k in KIND_OF_MIME.items() if k == self.kind)}")
        return data, mime

    def __eq__(self, other: object) -> bool:
        return (type(other) is type(self) and other.url == self.url and other.path == self.path  # type: ignore[attr-defined]
                and other.data == self.data)  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash((self.kind, self.url, self.path, self.data))


class Image(_Media):
    """An image: PNG, JPEG, GIF or WebP. SVG is not accepted (it can carry script)."""

    kind = "image"
    __slots__ = ()


class Audio(_Media):
    """A sound: MP3, WAV, Ogg (Vorbis or Opus), FLAC, M4A or WebM audio."""

    kind = "audio"
    __slots__ = ()


class Video(_Media):
    """A video: MP4 or WebM. Shown muted and looping, like a GIF."""

    kind = "video"
    __slots__ = ()


class RawItem:
    """An item already in the HTTP API's form, e.g. {"type": "image", "url": "https://..."}. Sent as it is."""

    __slots__ = ("value",)

    def __init__(self, value: dict[str, Any]) -> None:
        if not isinstance(value.get("type"), str):
            raise ValueError(f"an item dict needs a 'type' key: {value!r}")
        self.value = dict(value)

    def __repr__(self) -> str:
        return f"RawItem({self.value!r})"


Item = Union[Text, Image, Audio, Video, RawItem]
_CLASS_OF_KIND: dict[str, type[_Media]] = {"image": Image, "audio": Audio, "video": Video}


def _kind_of_ext(suffix: str) -> str | None:
    mime = MIME_OF_EXT.get(suffix.lower())
    return KIND_OF_MIME.get(mime) if mime else None


def as_item(value: Any) -> Item:
    """Turn a plain value into an item, by the rules in this module's docstring."""
    if isinstance(value, (Text, _Media, RawItem)):
        return value
    if isinstance(value, dict):
        return RawItem(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        mime = sniff(bytes(value[:16]))
        if mime is None:
            raise ValueError("these bytes are not a recognised image, sound or video; wrap them in "
                             "unroll.Image/Audio/Video with mime=... if you know the type")
        return _CLASS_OF_KIND[KIND_OF_MIME[mime]](bytes(value))
    if isinstance(value, os.PathLike):
        path = Path(value)
        if not path.is_file():
            raise FileNotFoundError(f"no such file: {path}")
        kind = _kind_of_ext(path.suffix)
        if kind is None and path.is_file():
            with path.open("rb") as f:
                mime = sniff(f.read(16))
            kind = KIND_OF_MIME.get(mime) if mime else None
        if kind is None:
            raise ValueError(f"{path}: not a recognised image, sound or video file")
        return _CLASS_OF_KIND[kind](path)
    if isinstance(value, str):
        if value.startswith(("https://", "http://")):
            kind = _kind_of_ext(Path(urlsplit(value).path).suffix)
            if kind is None:
                raise ValueError(f"{value!r}: cannot tell from the link whether this is an image, a sound or a video; "
                                 "wrap it: unroll.Image(url), unroll.Audio(url) or unroll.Video(url) "
                                 "(or unroll.Text(url) to show the link as text)")
            return _CLASS_OF_KIND[kind](value)
        if "\n" not in value and len(value) < 1024 and _kind_of_ext(Path(value).suffix) is not None:
            try:
                exists = Path(value).is_file()
            except (OSError, ValueError):          # not a usable path on this system: plainly text
                exists = False
            if exists:
                raise ValueError(f"{value!r} names a file on this computer. A plain string is sent as text: pass "
                                 f"Path({value!r}) to upload the file, or unroll.Text({value!r}) to show the words")
        return Text(value)
    raise TypeError(f"cannot judge a {type(value).__name__}: use text, a pathlib.Path, bytes, an https URL, "
                    "or unroll.Text/Image/Audio/Video")
