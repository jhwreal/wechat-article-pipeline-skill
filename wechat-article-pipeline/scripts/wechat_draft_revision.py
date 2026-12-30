"""Bind a local revision to one successful WeChat draft receipt."""
from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any


def previous_draft(
    path: Path, manifest: Path, account: dict[str, str], markdown_path: str,
) -> dict[str, Any]:
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Cannot read previous draft receipt: {path}") from exc
    if not isinstance(receipt, dict) or receipt.get("status") != "success" or receipt.get("dry_run") is not False:
        raise SystemExit("Revision requires a successful live receipt. Reconcile any pending operation first.")
    stored = receipt.get("account") or {}
    if (not account.get("appid") or stored.get("appid") != account["appid"]
            or stored.get("alias") != account.get("alias", "")):
        raise SystemExit("Previous draft account does not match the selected AppID and alias.")
    if (receipt.get("manifest") != str(manifest.resolve()) or not markdown_path
            or (receipt.get("source_markdown") or {}).get("path") != markdown_path):
        raise SystemExit("Previous draft belongs to a different manifest or Markdown source.")
    if receipt.get("video_handoff"):
        raise SystemExit("Cannot replace a video handoff draft with static HTML.")
    summary = receipt.get("draft_payload_summary") or {}
    issue = (receipt.get("original_issue_policy") or {}).get("issue")
    media_id = receipt.get("draft_media_id")
    if (not isinstance(media_id, str) or not media_id.strip() or not summary.get("title")
            or not summary.get("thumb_media_id") or type(issue) is not int or issue < 1):
        raise SystemExit("Previous draft receipt lacks a valid media ID, title, cover or issue.")
    return receipt


def text_digest(content: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", "", content))
    return hashlib.sha256(re.sub(r"[\s\u200b\ufeff]+", "", text).encode()).hexdigest()


def draft_paragraphs(content: str) -> str:
    """Keep the editor from discarding an entire paragraph style on re-import."""
    def simplify(match: re.Match[str]) -> str:
        properties = {}
        for field in match[1].split(";"):
            key, _, value = field.partition(":")
            if not value or key == "word-break" or (key == "font-family" and "PingFang" in value):
                continue
            if key == "margin" and 1 <= len(values := value.split()) <= 4:
                top = values[0]
                right = values[1] if len(values) > 1 else top
                bottom = values[2] if len(values) > 2 else top
                left = values[3] if len(values) > 3 else right
                properties.update({"margin-top": top, "margin-bottom": bottom,
                                   "margin-left": left, "margin-right": right})
            else:
                properties[key] = value
        style = "".join(f"{k}:{v};" for k, v in properties.items())
        return f'<p style="{style}">'

    return re.sub(r'<p style="([^"]+)">', simplify, content)


def paragraph_layout(content: str) -> dict[str, int]:
    """Accept both CSS margin shorthand and individual edges on readback."""
    layout = {"centered_signatures": 0, "spaced_paragraphs": 0, "quotes": 0}
    for tag in re.findall(r"<p\b[^>]*>", content, re.I):
        css = re.sub(r"\s+", "", tag).lower()
        if "text-align:center" in css and re.search(r"margin(?:-top)?:21px", css):
            layout["centered_signatures"] += 1
        if "line-height:1.75" in css and re.search(r"margin(?:-top)?:16px", css):
            layout["spaced_paragraphs"] += 1
        if "border-left:" in css and "background" in css and "padding" in css:
            layout["quotes"] += 1
    return layout
