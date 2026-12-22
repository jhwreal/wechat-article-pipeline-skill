"""Bind a static API draft and the Agy browser insertion receipt to one source."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from article_core import fenced_sections, image_matches, image_target


def anchor_text(value: str) -> str:
    # Browser receipts contain visible text. Keep punctuation, spacing and case exact.
    return re.sub(r"\*\*|==|\x60+", "", value).strip()


def anchor_lines(markdown: str) -> Iterator[tuple[int, int, str]]:
    offset = 0
    for literal, section in fenced_sections(markdown):
        if literal:
            offset += len(section)
            continue
        for line in section.splitlines(keepends=True):
            end = offset + len(line)
            if not line.lstrip().startswith("!["):
                yield offset, end, anchor_text(line)
            offset = end


def unique_anchor(lines: list[tuple[int, int, str]], value: str) -> tuple[int, int]:
    text = anchor_text(value)
    matches = [(start, end) for start, end, line in lines if text in line]
    if not text or len(matches) != 1 or sum(line.count(text) for _, _, line in lines) != 1:
        raise ValueError("Both video anchors must be unique in the article")
    return matches[0]


def video_digest(path: Path) -> str:
    if not path.is_absolute() or path.suffix.lower() != ".mp4" or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Expected a nonempty local MP4 with an absolute path: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_variant(markdown: str, plan: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    """Remove only standalone GIFs explicitly matched to ordered, unique anchors."""
    entries = plan.get("videos") if isinstance(plan, dict) else None
    if not isinstance(entries, list) or not 1 <= len(entries) <= 10:
        raise ValueError("A WeChat video plan must contain 1 to 10 videos")
    videos = []
    images = list(image_matches(markdown))
    lines = list(anchor_lines(markdown))
    previous_end = 0
    offset = 0
    parts = []
    for entry in entries:
        fields = ("local_path", "video_title", "before_paragraph", "after_paragraph")
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(key), str) or not entry[key].strip() for key in fields
        ):
            raise ValueError("Each MP4 needs a path, a title and two paragraph anchors")
        video = {key: entry[key].strip() for key in fields}
        if len(video["video_title"]) > 64:
            raise ValueError("Video title exceeds 64 characters")
        _, left = unique_anchor(lines, video["before_paragraph"])
        right, _ = unique_anchor(lines, video["after_paragraph"])
        if left <= previous_end or left > right:
            raise ValueError("Video anchors are out of order")
        previous_end = right
        gif = str(entry.get("replaces_gif") or "").strip()
        between = [m for m in images if left <= m.start() and m.end() <= right]
        if not gif and len(between) == 1 and markdown[left:right].strip() == between[0][0]:
            # Older Agy receipts omit replaces_gif. Only infer a standalone preview
            # that is the entire gap between the two verified paragraph anchors.
            target = image_target(between[0])
            if target.lower().endswith(".gif"):
                gif = target
        if gif:
            candidates = [m for m in between if image_target(m) == gif]
            if len(candidates) != 1 or not gif.lower().endswith(".gif"):
                raise ValueError("Expected exactly one matching GIF between the video anchors")
            match = candidates[0]
            start = markdown.rfind("\n", 0, match.start()) + 1
            end = markdown.find("\n", match.end())
            if end < 0 or markdown[start:end].strip() != match[0]:
                raise ValueError("Video preview GIF must occupy its own Markdown line")
            parts.append(markdown[offset:start])
            offset = end + 1
            video["replaces_gif"] = gif
        elif any(image_target(m).lower().endswith(".gif") for m in between):
            raise ValueError("Ambiguous video preview. Specify replaces_gif in the video plan.")
        video["sha256"] = video_digest(Path(video["local_path"]))
        videos.append(video)
    return "".join([*parts, markdown[offset:]]), videos


def validate_handoff(manifest: dict[str, Any], receipt: dict[str, Any]) -> None:
    handoff = manifest.get("video_handoff")
    if handoff is None:
        return
    if (not isinstance(handoff, dict) or not isinstance(handoff.get("videos"), list)
            or not 1 <= len(handoff["videos"]) <= 10 or not receipt.get("delivery_source_fingerprint")):
        raise ValueError("Video handoff lacks a bound source or a video plan")
    if handoff.get("api_content_sha256") != hashlib.sha256(manifest["content_html"].encode()).hexdigest():
        raise ValueError("Video handoff draft content changed")
    for item in handoff["videos"]:
        if (not isinstance(item, dict) or not isinstance(item.get("local_path"), str)
                or video_digest(Path(item["local_path"])) != item.get("sha256")):
            raise ValueError("Video changed after planning. Regenerate the handoff.")


def video_verified(api: dict[str, Any], browser: dict[str, Any]) -> bool:
    """Require the same saved draft, ordered MP4s, anchors and browser read-back."""
    account = api.get("account") or {}
    planned = (api.get("video_handoff") or {}).get("videos")
    actual = browser.get("videos")
    if not (
        isinstance(planned, list) and planned and isinstance(actual, list) and len(planned) == len(actual)
        and api.get("draft_media_id") and browser.get("draft_media_id") == api["draft_media_id"]
        and api.get("manifest_sha256") and browser.get("manifest_sha256") == api["manifest_sha256"]
        and browser.get("account_name") and browser["account_name"] in (account.get("name"), account.get("alias"))
        and browser.get("ui_driver") == "browser-subagent" and browser.get("browser_backend") == "built-in"
        and browser.get("draft_saved") is True and browser.get("draft_reopened") is True
        and not browser.get("error") and browser.get("status") not in {"failed", "unknown"}
        and browser.get("verified_screenshot")
    ):
        return False
    fields = ("local_path", "video_title", "before_paragraph", "after_paragraph")
    return all(
        isinstance(seen, dict) and isinstance(expected, dict) and seen.get("inserted") is True
        and all(expected.get(k) and seen.get(k) == expected[k] for k in fields)
        and video_digest(Path(expected["local_path"])) == expected["sha256"]
        for expected, seen in zip(planned, actual)
    )
