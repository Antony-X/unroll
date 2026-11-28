// Media types the API accepts and the check of a file's first bytes: the same rules as unroll/_media.py.
// SVG and HTML are refused on purpose: a file served from the API's own address must not be able to run script.

export const KIND_OF_MIME = {
  "image/png": "image", "image/jpeg": "image", "image/gif": "image", "image/webp": "image",
  "audio/mpeg": "audio", "audio/wav": "audio", "audio/ogg": "audio", "audio/flac": "audio", "audio/mp4": "audio",
  "audio/webm": "audio",
  "video/mp4": "video", "video/webm": "video",
};
export const MEDIA_KINDS = ["image", "audio", "video"];

const ALIASES = {
  "image/jpg": "image/jpeg", "audio/mp3": "audio/mpeg", "audio/x-wav": "audio/wav", "audio/wave": "audio/wav",
  "audio/vnd.wave": "audio/wav", "audio/x-flac": "audio/flac", "audio/x-m4a": "audio/mp4", "audio/m4a": "audio/mp4",
};

export function normalizeMime(mime) {
  const m = String(mime || "").split(";")[0].trim().toLowerCase();
  return ALIASES[m] || m;
}

const ascii = (bytes, from, to) => String.fromCharCode(...bytes.subarray(from, to));

/** The type a file's first bytes show, or null (MP4 and WebM containers come back as video/*). */
export function sniff(bytes) {
  const h = bytes.subarray(0, 16);
  const starts = (...sig) => sig.every((b, i) => h[i] === b);
  if (starts(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a)) return "image/png";
  if (starts(0xff, 0xd8, 0xff)) return "image/jpeg";
  if (ascii(h, 0, 6) === "GIF87a" || ascii(h, 0, 6) === "GIF89a") return "image/gif";
  if (ascii(h, 0, 4) === "RIFF" && ascii(h, 8, 12) === "WEBP") return "image/webp";
  if (ascii(h, 0, 4) === "RIFF" && ascii(h, 8, 12) === "WAVE") return "audio/wav";
  if (ascii(h, 0, 4) === "OggS") return "audio/ogg";
  if (ascii(h, 0, 4) === "fLaC") return "audio/flac";
  if (ascii(h, 0, 3) === "ID3" || (h.length > 1 && h[0] === 0xff && (h[1] & 0xe0) === 0xe0)) return "audio/mpeg";
  if (ascii(h, 4, 8) === "ftyp") return ascii(h, 8, 11) === "M4A" ? "audio/mp4" : "video/mp4";
  if (starts(0x1a, 0x45, 0xdf, 0xa3)) return "video/webm";
  return null;
}

/** Does a declared type agree with the sniffed one? audio/mp4 and video/mp4 share a container, as do the WebMs. */
export function compatible(declared, sniffed) {
  if (!sniffed || !(declared in KIND_OF_MIME)) return false;
  if (declared === sniffed) return true;
  const families = [["audio/mp4", "video/mp4"], ["audio/webm", "video/webm"]];
  return families.some((f) => f.includes(declared) && f.includes(sniffed));
}
