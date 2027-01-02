"""Bind local MP4 previews to standalone GIFs in one article."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from article_core import image_matches, image_target, local_image_path

GIF_MAX_BYTES = 10_000_000


def planned_videos(html: Path) -> dict[str, Path]:
    """A publishing plan can pair differently named files. Never expose absolute paths."""
    plan = html.parent / "support" / html.stem / "video-plan.json"
    try:
        if not plan.is_file() or plan.resolve() != plan:
            return {}
        data = json.loads(plan.read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return {}
    entries = data.get("videos") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return {}
    videos = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        gif, path = entry.get("replaces_gif"), entry.get("local_path")
        if isinstance(gif, str) and isinstance(path, str) and gif and path:
            videos[gif] = Path(path)
    return videos


def video_url(html: Path, movie: Path) -> str:
    return quote(Path(os.path.relpath(movie, html.parent)).as_posix())


def preview_videos(html: Path, markdown: str) -> dict[str, str]:
    """Return portable URLs for the current article's GIF/MP4 pairs only."""
    if ".gif" not in markdown.lower():
        return {}
    html = html.resolve()
    files = next((p for p in html.parents if p.name == "files"), None)
    if not files:
        return {}
    folder = files.parent / "image" / html.stem
    if not folder.is_dir() or folder.resolve() != folder:
        return {}
    planned = planned_videos(html)
    result = {}
    for match in image_matches(markdown):
        ref = image_target(match)
        if not ref.lower().endswith(".gif") or ref in result:
            continue
        start = markdown.rfind("\n", 0, match.start()) + 1
        end = markdown.find("\n", match.end())
        if markdown[start:end if end >= 0 else None].strip() != match[0]:
            continue
        try:
            gif = local_image_path(ref, html.parent)
            if not gif.is_relative_to(folder) or not gif.is_file():
                continue
            movie = gif.with_suffix(".mp4")
            if ref in planned:
                movie = planned[ref]
            elif not movie.exists():
                movie = folder / "source" / movie.name
            if (movie.suffix.lower() != ".mp4" or not movie.is_relative_to(folder)
                    or movie.resolve() != movie or not movie.is_file()):
                continue
            with movie.open("rb") as stream:
                if stream.read(12)[4:8] != b"ftyp":
                    continue
            result[ref] = video_url(html, movie)
        except (OSError, RuntimeError, ValueError):
            continue
    return result


def byte_range(header: str, size: int) -> tuple[int, int]:
    """Resolve a single HTTP byte range, including open-ended and suffix requests."""
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.I)
    if not match or not any(match.groups()):
        raise ValueError("Expected one byte range")
    first, last = match.groups()
    start = int(first) if first else max(0, size - int(last))
    end = min(size - 1, int(last)) if first and last else size - 1
    if not 0 <= start <= end < size:
        raise ValueError("Range outside video")
    return start, end
