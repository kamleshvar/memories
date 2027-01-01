"""Secure file processing and on-disk media storage.

Nothing in this module ever derives an on-disk path from user input: stored
names are random tokens generated here, and the original filename is kept
only as metadata for display.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

UPLOAD_CHUNK = 1024 * 1024

try:  # Optional: lets the studio accept iPhone HEIC/HEIF photographs.
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_AVAILABLE = True
except Exception:  # pragma: no cover - pillow-heif not installed
    HEIF_AVAILABLE = False

HEIF_EXTENSIONS = {".heic", ".heif"} if HEIF_AVAILABLE else set()

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"} | HEIF_EXTENSIONS
IMAGE_ALIASES = {".jpeg": ".jpg", ".jpe": ".jpg"}
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".webm"}
VIDEO_MIMETYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm"}
IMAGE_MIMETYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
# Pillow format name -> canonical extension we store.  HEIC/HEIF input is
# converted to JPEG so every browser and download works after upload.
IMAGE_FORMATS = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "GIF": ".gif",
    "HEIF": ".jpg",
}

VIDEO = "video"
PHOTO = "photo"


class UploadError(Exception):
    """User-facing upload validation error."""

    def __init__(self, message: str, code: str = "invalid"):
        super().__init__(message)
        self.message = message
        self.code = code


def storage_dirs() -> dict[str, Path]:
    root = Path(current_app.config["STORAGE_ROOT"]).expanduser().resolve()
    dirs = {
        "root": root,
        "photos": root / "photos",
        "videos": root / "videos",
        "thumbnails": root / "thumbnails",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


def _extension(filename: str | None) -> str:
    ext = Path((filename or "").replace("\\", "/")).suffix.lower()
    return IMAGE_ALIASES.get(ext, ext)


def _read_head(path: Path, length: int = 16) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(length)


def _image_signature_ok(ext: str, head: bytes) -> bool:
    if ext == ".jpg":
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext in HEIF_EXTENSIONS:
        # ISO-BMFF container with a HEIF brand in the ftyp box.
        return len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in {
            b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis", b"hevm", b"hevs",
        }
    return False


def _video_signature_ok(ext: str, head: bytes) -> bool:
    if ext in {".mp4", ".m4v"}:
        return len(head) >= 12 and head[4:8] == b"ftyp"
    if ext == ".webm":
        return head.startswith(b"\x1aE\xdf\xa3")
    return False


def _save_temp(file_storage, directory: Path, max_bytes: int, label: str = "File") -> tuple[Path, int]:
    """Stream an upload to a hidden temp file while enforcing a hard size cap."""
    tmp = directory / f".upload-{uuid.uuid4().hex}.part"
    size = 0
    try:
        stream = file_storage.stream
        try:
            stream.seek(0)
        except (AttributeError, OSError):
            pass
        with open(tmp, "wb") as out:
            while True:
                chunk = stream.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    limit_mb = max_bytes / (1024 * 1024)
                    raise UploadError(
                        f"{label} is larger than the {limit_mb:g} MB limit.", code="too_large"
                    )
                out.write(chunk)
    except UploadError:
        tmp.unlink(missing_ok=True)
        raise
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise UploadError("The file could not be saved. Please try again.", code="io_error") from exc

    if size == 0:
        tmp.unlink(missing_ok=True)
        raise UploadError("The file is empty.", code="empty")
    return tmp, size


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:  # pragma: no cover - filesystem failure path
        logger.warning("Could not delete %s: %s", path, exc)


def _safe_unlink(directory: Path, filename: str | None) -> None:
    if not filename:
        return
    # Stored names are generated tokens, but re-check to make traversal
    # impossible even if a database row were tampered with.
    name = Path(filename).name
    if name != filename or name in {"", ".", ".."}:
        logger.warning("Refusing to delete unsafe filename %r", filename)
        return
    _unlink(directory / name)


def _open_and_validate_image(tmp: Path, allowed_ext: set[str], label: str = "Image") -> tuple[Image.Image, str]:
    """Verify an image with Pillow and return (decoded image, canonical ext)."""
    ext = _extension(tmp.name)
    max_pixels = int(current_app.config["MAX_IMAGE_PIXELS"])
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(tmp) as probe:
            detected_format = (probe.format or "").upper()
            probe.verify()
        if detected_format not in IMAGE_FORMATS:
            allowed = "JPEG, PNG, WebP, GIF or HEIC" if HEIF_AVAILABLE else "JPEG, PNG, WebP or GIF"
            raise UploadError(f"{label} must be a {allowed} image.", code="invalid_type")
        with Image.open(tmp) as img:
            if getattr(img, "is_animated", False):
                img.seek(0)
            img.load()
            width, height = img.size
            if width < 1 or height < 1 or width * height > max_pixels:
                raise UploadError("Image dimensions are too large to process safely.", code="invalid")
            oriented = ImageOps.exif_transpose(img)
            if oriented.mode in ("RGBA", "LA") or (oriented.mode == "P" and "transparency" in oriented.info):
                decoded = oriented.convert("RGBA")
            else:
                decoded = oriented.convert("RGB")
    except UploadError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise UploadError(f"{label} is not a valid or readable image.", code="invalid_content") from exc

    canonical_ext = ".jpg" if detected_format == "HEIF" else IMAGE_FORMATS[detected_format]
    allowed_canonical = {
        ".jpg" if e in HEIF_EXTENSIONS else IMAGE_ALIASES.get(e, e) for e in allowed_ext
    }
    if canonical_ext not in allowed_canonical:
        raise UploadError(f"{label} type is not allowed.", code="invalid_type")
    return decoded, canonical_ext


def _save_webp(image: Image.Image, target: Path, max_side: int, quality: int) -> None:
    copy = image.copy()
    if max(copy.size) > max_side:
        copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS, reducing_gap=2.0)
    tmp_target = target.with_name(f".{target.name}.tmp")
    try:
        copy.save(tmp_target, "WEBP", quality=quality, method=3)
        os.replace(tmp_target, target)
    finally:
        copy.close()
        _unlink(tmp_target)


def save_photo_upload(file_storage) -> dict:
    """Validate, process and store one photo. Returns stored file metadata."""
    original = getattr(file_storage, "filename", None) or ""
    ext = _extension(original)
    if ext not in IMAGE_EXTENSIONS:
        allowed = "JPG, PNG, WebP, GIF or HEIC" if HEIF_AVAILABLE else "JPG, PNG, WebP or GIF"
        raise UploadError(f"Photos must be {allowed} files.", code="invalid_type")
    max_bytes = int(current_app.config["MAX_PHOTO_SIZE"])
    dirs = storage_dirs()
    tmp, size = _save_temp(file_storage, dirs["photos"], max_bytes, label="Photo")
    token = uuid.uuid4().hex
    is_heif = ext in HEIF_EXTENSIONS
    canonical_ext = ".jpg" if is_heif else IMAGE_ALIASES.get(ext, ext)
    photo_target = dirs["photos"] / f"{token}{canonical_ext}"
    thumb_target = dirs["thumbnails"] / f"{token}_thumb.webp"
    display_target = dirs["thumbnails"] / f"{token}_display.webp"
    try:
        # Pillow validates the actual format; the extension/signature check
        # rejects obvious spoofing before decoding.
        if not _image_signature_ok(ext, _read_head(tmp)):
            raise UploadError("The file content does not match its image extension.", code="invalid_content")
        image, detected_ext = _open_and_validate_image(tmp, IMAGE_EXTENSIONS)
        if detected_ext != canonical_ext:
            raise UploadError("The file content does not match its image extension.", code="invalid_content")
        quality = int(current_app.config["IMAGE_QUALITY"])
        _save_webp(image, thumb_target, int(current_app.config["THUMBNAIL_MAX"]), max(60, quality - 8))
        _save_webp(image, display_target, int(current_app.config["DISPLAY_MAX"]), quality)
        width, height = image.size
        if is_heif:
            # Store a universally viewable JPEG (original + downloads).
            tmp_jpg = photo_target.with_name(f".{photo_target.name}.tmp.jpg")
            try:
                image.save(tmp_jpg, "JPEG", quality=92, optimize=True)
                os.replace(tmp_jpg, photo_target)
            finally:
                _unlink(tmp_jpg)
            image.close()
            _unlink(tmp)
        else:
            image.close()
            os.replace(tmp, photo_target)
        size = photo_target.stat().st_size
    except Exception:
        _unlink(tmp)
        _unlink(photo_target)
        _unlink(thumb_target)
        _unlink(display_target)
        raise

    return {
        "filename": photo_target.name,
        "thumbnail_filename": thumb_target.name,
        "display_filename": display_target.name,
        "width": width,
        "height": height,
        "file_size": size,
        "ext": canonical_ext,
        "media_type": PHOTO,
    }


def _ffmpeg_exe() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _probe_video(path: Path) -> tuple[float, int | None, int | None]:
    """Return (duration, width, height) using the bundled ffmpeg."""
    timeout = int(current_app.config["FFMPEG_TIMEOUT"])
    try:
        proc = subprocess.run(
            [_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UploadError("The video could not be analysed. Is ffmpeg available?", code="invalid_content") from exc

    text = proc.stderr or ""
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    video_line = next((line for line in text.splitlines() if "Video:" in line), "")
    dim_match = re.search(r"(\d{2,5})x(\d{2,5})", video_line)
    if not duration_match or not video_line:
        raise UploadError(
            "The file is not a readable video or has no video track.", code="invalid_content"
        )
    hours, minutes, seconds = duration_match.groups()
    duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if duration <= 0:
        raise UploadError("The video has no playable duration.", code="invalid_content")
    width = int(dim_match.group(1)) if dim_match else None
    height = int(dim_match.group(2)) if dim_match else None
    return duration, width, height


def _extract_poster(source: Path, target: Path, duration: float) -> bool:
    timeout = int(current_app.config["FFMPEG_TIMEOUT"])
    seek = min(1.0, max(0.0, duration * 0.25))
    for position in (seek, 0.0):
        tmp_target = target.with_name(f".{target.name}.tmp.jpg")
        cmd = [
            _ffmpeg_exe(),
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-ss", f"{position:.3f}",
            "-i", str(source),
            "-frames:v", "1",
            "-vf", "scale='min(960,iw)':-2",
            "-q:v", "4",
            str(tmp_target),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError):
            _unlink(tmp_target)
            continue
        if proc.returncode == 0 and tmp_target.exists() and tmp_target.stat().st_size > 0:
            os.replace(tmp_target, target)
            return True
        _unlink(tmp_target)
    return False


def save_video_upload(file_storage) -> dict:
    """Validate and store one video plus an extracted poster thumbnail."""
    original = getattr(file_storage, "filename", None) or ""
    ext = _extension(original)
    if ext not in VIDEO_EXTENSIONS:
        raise UploadError(
            "Videos must be MP4, M4V or WebM files. Convert MOV clips to MP4 first.",
            code="invalid_type",
        )
    if ext not in VIDEO_MIMETYPES:  # pragma: no cover - defensive
        raise UploadError("Unsupported video format.", code="invalid_type")
    max_bytes = int(current_app.config["MAX_VIDEO_SIZE"])
    dirs = storage_dirs()
    tmp, size = _save_temp(file_storage, dirs["videos"], max_bytes, label="Video")
    token = uuid.uuid4().hex
    video_target = dirs["videos"] / f"{token}{ext}"
    poster_target = dirs["thumbnails"] / f"{token}_poster.jpg"
    try:
        if not _video_signature_ok(ext, _read_head(tmp)):
            raise UploadError("The file content does not match its video extension.", code="invalid_content")
        duration, width, height = _probe_video(tmp)
        has_poster = _extract_poster(tmp, poster_target, duration)
        os.replace(tmp, video_target)
    except Exception:
        _unlink(tmp)
        _unlink(poster_target)
        raise

    return {
        "filename": video_target.name,
        "thumbnail_filename": poster_target.name if has_poster else None,
        "display_filename": None,
        "width": width,
        "height": height,
        "duration": duration,
        "file_size": size,
        "ext": ext,
        "media_type": VIDEO,
    }


def save_cover_upload(file_storage) -> dict:
    """Validate and store a group cover photograph (WebP only)."""
    original = getattr(file_storage, "filename", None) or ""
    ext = _extension(original)
    if ext not in IMAGE_EXTENSIONS:
        allowed = "JPG, PNG, WebP, GIF or HEIC" if HEIF_AVAILABLE else "JPG, PNG, WebP or GIF"
        raise UploadError(f"Cover photographs must be {allowed} images.", code="invalid_type")
    max_bytes = int(current_app.config["MAX_COVER_SIZE"])
    dirs = storage_dirs()
    tmp, size = _save_temp(file_storage, dirs["thumbnails"], max_bytes, label="Cover image")
    token = uuid.uuid4().hex
    target = dirs["thumbnails"] / f"cover_{token}.webp"
    try:
        canonical_ext = ".jpg" if ext in HEIF_EXTENSIONS else IMAGE_ALIASES.get(ext, ext)
        if not _image_signature_ok(ext, _read_head(tmp)):
            raise UploadError("The file content does not match its image extension.", code="invalid_content")
        image, _ = _open_and_validate_image(tmp, IMAGE_EXTENSIONS, label="Cover image")
        _save_webp(image, target, int(current_app.config["COVER_MAX"]), int(current_app.config["IMAGE_QUALITY"]))
        width, height = image.size
        image.close()
    except Exception:
        _unlink(tmp)
        _unlink(target)
        raise
    else:
        _unlink(tmp)
    return {"filename": target.name, "width": width, "height": height, "file_size": size}


def delete_media_files(media) -> None:
    """Remove an original and every derived file for a Media row."""
    dirs = storage_dirs()
    if media.media_type == VIDEO:
        _safe_unlink(dirs["videos"], media.filename)
    else:
        _safe_unlink(dirs["photos"], media.filename)
    names = {media.thumbnail_filename, media.display_filename}
    for name in names:
        _safe_unlink(dirs["thumbnails"], name)


def delete_cover_file(filename: str | None) -> None:
    if filename:
        _safe_unlink(storage_dirs()["thumbnails"], filename)


def storage_usage_bytes() -> int:
    """Actual bytes currently occupied by the managed storage directory."""
    dirs = storage_dirs()
    total = 0
    for key in ("photos", "videos", "thumbnails"):
        for path in dirs[key].iterdir():
            try:
                if path.is_file() and not path.name.startswith("."):
                    total += path.stat().st_size
            except OSError:
                continue
    return total


def disk_free_bytes() -> int:
    dirs = storage_dirs()
    try:
        return shutil.disk_usage(dirs["root"]).free
    except OSError:  # pragma: no cover
        return 0
