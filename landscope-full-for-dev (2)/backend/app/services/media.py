"""Media services: archived screenshots and listing photos for ru09, cian, avito."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import settings

RU09_ORIGIN = "https://www.tomsk.ru09.ru"
PHOTO_LIMIT = 10
CACHE_LIMIT = 2000
QUEUE_LIMIT = 90
CONCURRENCY = 3
TTL_WITH_PHOTOS = 24 * 60 * 60
TTL_EMPTY = 30
TTL_ERROR = 60
REQUEST_TIMEOUT = 9.0

SOURCE_DIRS = ("ru09", "cian", "avito")
SOURCE_ALIASES = {
    "ру09": "ru09",
    "ru09": "ru09",
    "циан": "cian",
    "cian": "cian",
    "авито": "avito",
    "avito": "avito",
}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
CIAN_SCREENSHOT_FORMAT = "cian-print-v3"

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}


def media_content_type(path: Path) -> str | None:
    return MEDIA_TYPES.get(path.suffix.lower())


def normalize_media_source(source: str | None) -> str | None:
    if not source:
        return None
    return SOURCE_ALIASES.get(str(source).strip().lower())


def _candidate_buckets(identifier: str, source: str | None = None) -> list[tuple[str, Path]]:
    bucket = identifier[-2:].zfill(2)
    slug = normalize_media_source(source)
    sources = (slug,) if slug else SOURCE_DIRS
    return [(s, Path(settings.media_dir) / s / bucket) for s in sources]


def _read_archive_manifest(folder: Path) -> dict:
    try:
        value = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _approved_cian(entry: dict) -> bool:
    return entry.get("format") == CIAN_SCREENSHOT_FORMAT and entry.get("authenticated") is True


def _archive_image(folder: Path, entry: dict) -> Path | None:
    try:
        path = (folder / str(entry.get("file") or "")).resolve()
        if path.is_relative_to(folder.resolve()) and path.suffix.lower() in IMAGE_EXTS and path.is_file():
            return path
    except (OSError, ValueError):
        pass
    return None


def find_screenshot(identifier: str, source: str | None = None) -> Path | None:
    """Locate the archived screenshot for an external id across media sources."""
    for slug, folder in _candidate_buckets(identifier, source):
        item_dir = folder / identifier
        if slug == "cian":
            manifest = _read_archive_manifest(item_dir)
            entries = [x for x in manifest.get("screenshots", []) if isinstance(x, dict) and _approved_cian(x)]
            entries.sort(key=lambda x: x.get("file") == manifest.get("current_snapshot"))
            for entry in reversed(entries):
                path = _archive_image(item_dir, entry)
                if path is not None:
                    return path
            continue
        try:
            if item_dir.is_dir():
                for fixed in (
                    "screenshot.png",
                    "screenshot.jpg",
                    "screenshot.jpeg",
                    "screenshot.webp",
                    "screenshot-gallery-color.png",
                ):
                    candidate = item_dir / fixed
                    if candidate.is_file():
                        return candidate
                dynamic = sorted(
                    (
                        p
                        for p in item_dir.iterdir()
                        if p.is_file()
                        and p.name.lower().startswith("screenshot")
                        and p.suffix.lower() in IMAGE_EXTS
                    ),
                    key=lambda p: p.name,
                    reverse=True,
                )
                if dynamic:
                    return dynamic[0]
            for ext in IMAGE_EXTS:
                flat = folder / f"{identifier}{ext}"
                if flat.is_file():
                    return flat
        except OSError:
            continue
    return None


def read_screenshot(
    identifier: str, source: str | None = None
) -> tuple[bytes, str] | None:
    path = find_screenshot(identifier, source)
    if path is None:
        return None
    try:
        return path.read_bytes(), media_content_type(path) or "image/png"
    except OSError:
        return None


def history_screenshot(identifier: str, source: str | None, history_id: int) -> tuple[Path, str | None] | None:
    """Resolve an exact price version; never substitute the current screenshot."""
    for slug, folder in _candidate_buckets(identifier, source):
        item_dir = folder / identifier
        try:
            manifest = json.loads((item_dir / "manifest.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}
        for entry in reversed(manifest.get("screenshots") or []):
            if not isinstance(entry, dict) or str(entry.get("price_history_id")) != str(history_id):
                continue
            if slug == "cian" and not _approved_cian(entry):
                continue
            try:
                path = (item_dir / str(entry.get("file") or "")).resolve()
                if path.is_relative_to(item_dir.resolve()) and path.suffix.lower() in IMAGE_EXTS and path.is_file():
                    return path, entry.get("captured_at")
            except OSError:
                continue
        if slug == "cian":
            continue
        # Older archives encode the version ID in the file name.
        try:
            files = sorted((item_dir / "history").glob("screenshot-price-*.png"), reverse=True)
            for path in files:
                match = re.match(r"screenshot-price-\d+-(\d+)(?:-|\.)", path.name)
                if match and int(match[1]) == history_id and path.resolve().is_relative_to(item_dir.resolve()) and path.is_file():
                    return path, None
        except OSError:
            continue
    return None


def resolve_media_file(relative_path: str) -> Path | None:
    """Resolve a path inside MEDIA_DIR, rejecting traversal and directories."""
    base = Path(settings.media_dir).resolve()
    try:
        target = (base / relative_path).resolve()
    except OSError:
        return None
    if target != base and not target.is_relative_to(base):
        return None
    try:
        return target if target.is_file() else None
    except OSError:
        return None


def _local_listing_photos(
    identifier: str, source: str | None = None, limit: int = PHOTO_LIMIT
) -> list[str]:
    cap = max(1, min(limit, PHOTO_LIMIT))
    for src_slug, folder in _candidate_buckets(identifier, source):
        item_dir = folder / identifier
        try:
            if not item_dir.is_dir():
                continue
        except OSError:
            continue

        bucket = folder.name
        photos: list[str] = []

        def add_url(u: str) -> None:
            if u and u not in photos and len(photos) < cap:
                photos.append(u)

        manifest_path = item_dir / "manifest.json"
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}

        for item in data.get("photos") or []:
            if len(photos) >= cap:
                break
            if isinstance(item, dict):
                file_name = item.get("file")
                if (
                    isinstance(file_name, str)
                    and file_name
                    and "/" not in file_name
                    and "\\" not in file_name
                    and ".." not in file_name
                ):
                    try:
                        if (item_dir / file_name).is_file():
                            add_url(f"/media/{src_slug}/{bucket}/{identifier}/{file_name}")
                            continue
                    except OSError:
                        pass
                url = item.get("url")
            else:
                url = item
            if isinstance(url, str) and re.match(r"^https?://", url, re.IGNORECASE):
                add_url(url)

        if len(photos) < cap:
            try:
                extra_files = sorted(
                    (
                        p
                        for p in item_dir.iterdir()
                        if p.is_file()
                        and p.suffix.lower() in IMAGE_EXTS
                        and not p.name.lower().startswith("screenshot")
                    ),
                    key=lambda p: p.name,
                )
            except OSError:
                extra_files = []
            for p in extra_files:
                add_url(f"/media/{src_slug}/{bucket}/{identifier}/{p.name}")
                if len(photos) >= cap:
                    break

        if photos:
            return photos[:cap]
    return []


async def _remote_photos(identifier: str, limit: int = PHOTO_LIMIT) -> list[str]:
    cap = max(1, min(limit, PHOTO_LIMIT))
    url = f"{RU09_ORIGIN}/realty?subaction=detail&id={identifier}"
    pattern = re.compile(
        r"/img/tomsk/realty/\d+/\d+/"
        + re.escape(identifier)
        + r"/thumb_[a-z0-9_.%-]+\.(?:jpe?g|png|webp)(?=[\"\s])",
        re.IGNORECASE,
    )
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=False,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; LandScope/1.0)",
            "Accept-Language": "ru-RU,ru;q=0.9",
        },
    ) as client:
        response = await client.get(url)
    if not response.is_success:
        raise RuntimeError(f"Ru09 returned {response.status_code}")
    found = list(dict.fromkeys(pattern.findall(response.text)))
    return [RU09_ORIGIN + path for path in found[:cap]]


@dataclass
class _CacheEntry:
    task: asyncio.Task[list[str]] | None = None
    until: float = float("inf")


_photo_cache: dict[tuple[str, str, int], _CacheEntry] = {}
_photo_semaphore = asyncio.Semaphore(CONCURRENCY)
_pending = 0


class PhotoQueueFull(Exception):
    pass


async def _run(identifier: str, limit: int, entry: _CacheEntry) -> list[str]:
    async with _photo_semaphore:
        try:
            photos = await _remote_photos(identifier, limit)
        except Exception:
            entry.until = time.monotonic() + TTL_ERROR
            raise
        entry.until = time.monotonic() + (TTL_WITH_PHOTOS if photos else TTL_EMPTY)
        return photos


async def listing_photos(
    identifier: str, source: str | None = None, limit: int = PHOTO_LIMIT
) -> list[str]:
    """Return up to 10 photo URLs from local media archive or ru09 fallback."""
    global _pending
    cap = max(1, min(limit, PHOTO_LIMIT))

    local = _local_listing_photos(identifier, source=source, limit=cap)
    if local:
        return local

    slug = normalize_media_source(source)
    if slug in ("avito", "cian"):
        return []

    key = (slug or "ru09", identifier, cap)
    now = time.monotonic()
    cached = _photo_cache.get(key)
    if cached is not None and cached.task is not None and cached.until > now:
        return await cached.task

    if _pending >= QUEUE_LIMIT:
        raise PhotoQueueFull("Photo queue full")
    if len(_photo_cache) >= CACHE_LIMIT:
        _photo_cache.pop(next(iter(_photo_cache)))

    entry = _CacheEntry()
    entry.task = asyncio.create_task(_run(identifier, cap, entry))
    _photo_cache[key] = entry
    _pending += 1
    try:
        return await entry.task
    finally:
        _pending -= 1
