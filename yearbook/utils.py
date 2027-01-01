"""Shared, framework-light helpers."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path

MAX_CAPTION = 500
MAX_DESCRIPTION = 3000
MAX_NAME = 100
MIN_PASSWORD = 4
MAX_PASSWORD = 128


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^\w\s-]", "", value).strip().lower()
    value = re.sub(r"[-\s_]+", "-", value).strip("-")
    return value[:80] or "chapter"


def clean_original_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*').strip()
    return (name or "untitled")[:255]


def clean_text(value: str | None, max_length: int, field: str = "Text") -> str:
    text = (value or "").strip()
    if len(text) > max_length:
        raise ValueError(f"{field} must be {max_length} characters or fewer.")
    return text


def parse_date(value) -> date:
    """Parse a YYYY-MM-DD value; raise ValueError when invalid."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None or str(value).strip() == "":
        return date.today()
    return date.fromisoformat(str(value).strip())


def format_date(value, fmt: str = "%d %B %Y") -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            value = parse_date(value)
        except ValueError:
            return value
    return value.strftime(fmt)


def format_date_short(value) -> str:
    return format_date(value, "%d.%m.%Y")


def human_size(num: int | float | None) -> str:
    size = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def utc_timestamp() -> float:
    return datetime.now(timezone.utc).timestamp()


def is_safe_redirect(target: str | None) -> bool:
    """Only allow same-site absolute paths (prevents open redirects)."""
    if not target or not isinstance(target, str):
        return False
    if not target.startswith("/") or target.startswith("//"):
        return False
    if "\\" in target or "\r" in target or "\n" in target:
        return False
    return True


def parse_positive_int(value, default: int = 1, minimum: int = 1, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def file_extension(filename: str | None) -> str:
    return Path(filename or "").suffix.lower()
