"""Media types the API accepts, and how a file's type is checked from its first bytes (the hosted API does the same).

Only these types are stored and served. SVG and HTML are refused on purpose: a file served from the API's own address
must not be able to run script.
"""
from __future__ import annotations

KIND_OF_MIME = {
    "image/png": "image", "image/jpeg": "image", "image/gif": "image", "image/webp": "image",
    "audio/mpeg": "audio", "audio/wav": "audio", "audio/ogg": "audio", "audio/flac": "audio", "audio/mp4": "audio",
    "audio/webm": "audio",
    "video/mp4": "video", "video/webm": "video",
}
MEDIA_KINDS = ("image", "audio", "video")

MIME_OF_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".flac": "audio/flac", ".m4a": "audio/mp4",
    ".mp4": "video/mp4", ".webm": "video/webm",
}

ALIASES = {"image/jpg": "image/jpeg", "audio/mp3": "audio/mpeg", "audio/x-wav": "audio/wav", "audio/wave": "audio/wav",
           "audio/vnd.wave": "audio/wav", "audio/x-flac": "audio/flac", "audio/x-m4a": "audio/mp4", "audio/m4a": "audio/mp4"}


def normalize_mime(mime: str | None) -> str:
    """'Image/JPG; charset=x' -> 'image/jpeg'. Unknown types come back lower-cased, without parameters."""
    m = (mime or "").split(";")[0].strip().lower()
    return ALIASES.get(m, m)


def sniff(data: bytes) -> str | None:
    """The type a file's first bytes show, or None. MP4 and WebM containers come back as video/*; whether they hold
    sound or pictures is the uploader's call (see compatible())."""
    head = bytes(data[:16])
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if head[4:8] == b"ftyp":
        return "audio/mp4" if head[8:11] == b"M4A" else "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return None


def compatible(declared: str, sniffed: str | None) -> bool:
    """Does a declared type agree with what the bytes show? audio/mp4 and video/mp4 share a container, as do the
    two WebM types, so either is accepted for that container."""
    if sniffed is None or declared not in KIND_OF_MIME:
        return False
    if declared == sniffed:
        return True
    families = ({"audio/mp4", "video/mp4"}, {"audio/webm", "video/webm"})
    return any(declared in f and sniffed in f for f in families)
