"""Media services: archived screenshots and ru09 listing photos."""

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
TTL_EMPTY = 60 * 60
TTL_ERROR = 60
REQUEST_TIMEOUT = 9.0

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


def find_screenshot(identifier: str, source: str = 'ru09') -> Path | None:
    """Canonical current image, with read compatibility for older archives."""
    if source not in ('ru09', 'cian', 'avito') or not re.fullmatch(r'[0-9]{1,100}', identifier):
        return None
    folder = Path(settings.media_dir) / source / identifier[-2:].zfill(2)
    versions = sorted((folder / identifier).glob('screenshot-price-*.png'), reverse=True)
    for candidate in (folder / identifier / "screenshot.png", *versions, folder / f"{identifier}-live.png", folder / f"{identifier}.png"):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def read_screenshot(identifier: str, source: str = 'ru09') -> bytes | None:
    path = find_screenshot(identifier, source)
    if path is None:
        return None
    try:
        return path.read_bytes()
    except OSError:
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


def _manifest_photos(identifier: str, source: str = 'ru09') -> list[str]:
    path = (
        Path(settings.media_dir)
        / source
        / identifier[-2:].zfill(2)
        / identifier
        / "manifest.json"
    )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []

    photos: list[str] = []
    for item in data.get("photos") or []:
        filename = item.get('file') if isinstance(item, dict) else None
        if isinstance(filename, str) and re.fullmatch(r'photo-[0-9]{2}\.webp', filename) and (path.parent / filename).is_file():
            photos.append(f'/media/{source}/{identifier[-2:].zfill(2)}/{identifier}/{filename}')
            if len(photos) >= PHOTO_LIMIT:
                break
            continue
        url = item.get("url") if isinstance(item, dict) else item
        if not isinstance(url, str):
            continue
        if not re.match(r"^https?://", url, re.IGNORECASE):
            continue
        if url not in photos:
            photos.append(url)
        if len(photos) >= PHOTO_LIMIT:
            break
    return photos


async def _remote_photos(identifier: str) -> list[str]:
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
    return [RU09_ORIGIN + path for path in found[:PHOTO_LIMIT]]


async def _fetch_photos(identifier: str, source: str = 'ru09') -> list[str]:
    local = _manifest_photos(identifier, source)
    if local:
        return local
    return await _remote_photos(identifier) if source == 'ru09' else []


@dataclass
class _CacheEntry:
    task: asyncio.Task[list[str]] | None = None
    until: float = float("inf")


_photo_cache: dict[str, _CacheEntry] = {}
_photo_semaphore = asyncio.Semaphore(CONCURRENCY)
_pending = 0


class PhotoQueueFull(Exception):
    pass


async def _run(identifier: str, entry: _CacheEntry, source: str = 'ru09') -> list[str]:
    async with _photo_semaphore:
        try:
            photos = await _fetch_photos(identifier, source)
        except Exception:
            entry.until = time.monotonic() + TTL_ERROR
            raise
        entry.until = time.monotonic() + (
            TTL_WITH_PHOTOS if photos else TTL_EMPTY
        )
        return photos


async def listing_photos(identifier: str, source: str = 'ru09') -> list[str]:
    """Return up to ten local photo URLs; ru09 has a remote fallback."""
    global _pending

    now = time.monotonic()
    key = source + ':' + identifier
    cached = _photo_cache.get(key)
    if cached is not None and cached.task is not None and cached.until > now:
        return await cached.task

    if _pending >= QUEUE_LIMIT:
        raise PhotoQueueFull("Photo queue full")
    if len(_photo_cache) >= CACHE_LIMIT:
        _photo_cache.pop(next(iter(_photo_cache)))

    entry = _CacheEntry()
    entry.task = asyncio.create_task(_run(identifier, entry, source))
    _photo_cache[key] = entry
    _pending += 1
    try:
        return await entry.task
    finally:
        _pending -= 1
