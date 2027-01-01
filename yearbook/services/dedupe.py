"""Find and remove duplicate photographs inside a group's archive.

Two layers of detection are used:

* **Exact** — the stored original files have the same SHA-256 digest (for
  example ``Pasted image (47).png`` and ``Pasted image (48).png``).
* **Visual** — a 64-bit difference hash and a 16x16 RGB thumbprint match,
  which catches the same photograph saved twice in different formats or
  re-encoded at the same size (for example a JPEG and a PNG copy of it).

Only media inside the same group are compared: the same frame may legitimately
appear in two different chapters.  The oldest record (lowest id) is kept.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from ..extensions import db
from ..models import Media
from . import storage

# A 64-bit dHash may differ by at most this many bits, and the average colour
# difference on the 0-255 scale must stay below NEAR_RGB_RMSE.  Both limits are
# deliberately strict so distinct frames are never merged.
NEAR_DHASH_BITS = 2
NEAR_RGB_RMSE = 2.0


@dataclass(frozen=True)
class Fingerprint:
    sha256: str
    dhash: int | None = None
    rgb: bytes | None = None


def file_sha256(path: Path) -> str:
    """Streaming SHA-256 of a file (used by the importer and dedupe)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _visual_fingerprint(path: Path) -> tuple[int, bytes] | None:
    """(dHash, 16x16 RGB bytes) for an image, or None when it can't be read."""
    try:
        with Image.open(path) as image:
            image.load()
            flat = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None

    gray = flat.convert("L").resize((9, 8), Image.LANCZOS)
    pixels = gray.tobytes()
    bits = 0
    bit = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            if pixels[base + col] > pixels[base + col + 1]:
                bits |= 1 << bit
            bit += 1
    rgb = flat.resize((16, 16), Image.LANCZOS).tobytes()
    return bits, rgb


def fingerprint_path(path: Path, media_type: str) -> Fingerprint | None:
    if not path.is_file():
        return None
    sha = file_sha256(path)
    if media_type != storage.PHOTO:
        return Fingerprint(sha256=sha)
    visual = _visual_fingerprint(path)
    if visual is None:
        return Fingerprint(sha256=sha)
    return Fingerprint(sha256=sha, dhash=visual[0], rgb=visual[1])


def fingerprint_media(media: Media) -> Fingerprint | None:
    dirs = storage.storage_dirs()
    folder = "videos" if media.media_type == storage.VIDEO else "photos"
    return fingerprint_path(dirs[folder] / media.filename, media.media_type)


def _rgb_rmse(a: bytes, b: bytes) -> float:
    if len(a) != len(b) or not a:
        return float("inf")
    total = sum((x - y) ** 2 for x, y in zip(a, b))
    return (total / len(a)) ** 0.5


def duplicate_reason(first: Fingerprint, second: Fingerprint) -> str | None:
    if first.sha256 == second.sha256:
        return "identical file"
    if (
        first.dhash is not None
        and second.dhash is not None
        and first.rgb is not None
        and second.rgb is not None
        and (first.dhash ^ second.dhash).bit_count() <= NEAR_DHASH_BITS
        and _rgb_rmse(first.rgb, second.rgb) <= NEAR_RGB_RMSE
    ):
        return "visually identical"
    return None


def find_duplicates(group) -> list[dict]:
    """Return duplicate entries for one group, keeping the oldest copy."""
    kept: list[tuple[Media, Fingerprint]] = []
    duplicates: list[dict] = []
    for media in sorted(group.media, key=lambda row: row.id):
        fingerprint = fingerprint_media(media)
        if fingerprint is None:
            continue
        for keeper, keeper_fp in kept:
            reason = duplicate_reason(keeper_fp, fingerprint)
            if reason:
                duplicates.append(
                    {"keep": keeper, "duplicate": media, "reason": reason}
                )
                break
        else:
            kept.append((media, fingerprint))
    return duplicates


def delete_media_record(media: Media) -> None:
    """Remove a media row and every stored file that belongs to it."""
    storage.delete_media_files(media)
    db.session.delete(media)


def dedupe_group(group, *, apply: bool = False) -> list[dict]:
    """Find duplicates in ``group``; delete them only when ``apply`` is true."""
    duplicates = find_duplicates(group)
    if apply and duplicates:
        for entry in duplicates:
            delete_media_record(entry["duplicate"])
        db.session.commit()
    return duplicates
