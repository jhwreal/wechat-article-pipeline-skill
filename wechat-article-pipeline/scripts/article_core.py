from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from urllib.parse import unquote


TITLE_RE = re.compile(r"^ {0,3}#(?!#)\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
IMAGE_REFERENCE = re.compile(r"!\[([^\]\n]*)\]\(([^)\n]+)\)")
INLINE_CODE = re.compile(r"(`+)[^`\n]*\1")


def fenced_sections(markdown: str) -> Iterator[tuple[bool, str]]:
    """Yield contiguous text and literal code blocks without changing line endings."""
    fence = ""
    start = offset = 0
    for line in markdown.splitlines(keepends=True):
        marker = FENCE_RE.match(line)
        if marker and not fence:
            if start < offset:
                yield False, markdown[start:offset]
            start = offset
            fence = marker[1]
        elif marker and marker[1].startswith(fence) and not line[marker.end():].strip():
            start_next = offset + len(line)
            yield True, markdown[start:start_next]
            start = start_next
            fence = ""
        offset += len(line)
    if start < len(markdown):
        yield bool(fence), markdown[start:]


def image_matches(markdown: str) -> Iterator[re.Match[str]]:
    offset = 0
    for literal, block in fenced_sections(markdown):
        end = offset + len(block)
        if not literal:
            for span in INLINE_CODE.finditer(markdown, offset, end):
                yield from IMAGE_REFERENCE.finditer(markdown, offset, span.start())
                offset = span.end()
            yield from IMAGE_REFERENCE.finditer(markdown, offset, end)
        offset = end


def image_target(match: re.Match[str]) -> str:
    return re.sub(r"""[ \t]+["'][^"']*["']$""", "", match[2].strip()).strip("<>")


def replace_images(markdown: str, replace: Callable[[re.Match[str]], str]) -> str:
    result = []
    offset = 0
    for match in image_matches(markdown):
        result.extend((markdown[offset:match.start()], replace(match)))
        offset = match.end()
    return "".join([*result, markdown[offset:]])


def local_image_path(reference: str, directory: Path) -> Path:
    """Scope automatic Markdown reads to article files and the workspace image tree."""
    relative = Path(unquote(reference))
    if relative.is_absolute() or "\\" in str(relative):
        raise ValueError("Markdown images require local relative paths")
    directory = directory.resolve()
    target = (directory / relative).resolve()
    files = next((p for p in (directory, *directory.parents) if p.name == "files"), None)
    if target.is_relative_to(files or directory) or (
        files and target.is_relative_to(files.parent / "image")
    ):
        return target
    raise ValueError(f"Markdown image is outside article directories: {reference!r}")


def extract_title(markdown: str, fallback: str = "") -> str:
    """Return the first real Markdown H1, ignoring headings inside fenced code."""
    fence_char = ""
    fence_length = 0
    for line in markdown.splitlines():
        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            if not fence_char:
                fence_char = marker[0]
                fence_length = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_length:
                fence_char = ""
                fence_length = 0
            continue
        if fence_char:
            continue
        match = TITLE_RE.match(line)
        if match:
            return match.group(1).strip()
    return fallback


def require_title(markdown: str) -> str:
    title = extract_title(markdown)
    if not title:
        raise ValueError(
            "Article markdown must contain a level-1 heading (`# 标题`); "
            "the first H1 is the canonical article title."
        )
    return title
