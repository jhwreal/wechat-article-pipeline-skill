#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import re
from pathlib import Path
from typing import Any

import build_wechat_article_workbench as builder
import wechat_account_config as account_config
from article_core import extract_title, require_title, image_matches, image_target, replace_images
from article_identity import compute_source_fingerprint, source_markdown_receipt
from wechat_video_handoff import prepare_variant
from atomic_files import atomic_write_json


DEFAULT_CONFIG = Path.home() / ".codex" / "wechat-article-pipeline" / "publisher-config.json"
DEFAULT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
DEFAULT_TOKEN_CACHE = Path.home() / ".codex" / "wechat-article-pipeline" / "wechat-token-cache.json"
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
BASE_TEXT_STYLE = "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;font-size:16px;line-height:1.75;color:#222;word-break:break-word"
PARAGRAPH_STYLE = BASE_TEXT_STYLE + ";margin:16px 8px"
IMAGE_PARAGRAPH_STYLE = BASE_TEXT_STYLE + ";margin:22px 8px;text-align:center"
IMAGE_STYLE = "max-width:100%;display:block;margin:0 auto;border-radius:8px"
STRONG_STYLE = "font-weight:700;color:#17b394"
ACCENT_STYLE = "color:#d14d72;font-weight:700"
LINK_STYLE = "color:#17b394;text-decoration:none;border-bottom:1px solid rgba(23,179,148,.35)"
CODE_STYLE = "background:#f2f4f7;border:1px solid #eaecf0;border-radius:6px;padding:.12em .38em;font-size:.92em;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:#d14d72;font-weight:700"
CODE_BLOCK_STYLE = "font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:14px;line-height:1.7;color:#e5e7eb;background:#111827;border-radius:10px;margin:16px 8px;padding:14px 16px;box-sizing:border-box;word-break:break-word;overflow-wrap:anywhere"
TABLE_STYLE = "width:100%;border-collapse:collapse;table-layout:fixed;margin:18px 0;border:1px solid #dfe3e8"
TABLE_HEADER_STYLE = "padding:8px 4px;border:1px solid #dfe3e8;background:#f7f8fa;color:#111827;font-size:13px;line-height:1.5;font-weight:700;vertical-align:middle;word-break:break-word"
TABLE_CELL_STYLE = "padding:8px 4px;border:1px solid #dfe3e8;color:#222;font-size:13px;line-height:1.5;vertical-align:middle;word-break:break-word"
SIGNATURE_STYLE = BASE_TEXT_STYLE + ";margin:21px 8px;color:#fff;font-size:14px;line-height:1.45;font-weight:400;text-align:center"
SIGNATURE_TEXT_STYLE = "display:inline;padding:1px 5px 2px;background:#17b394;color:#fff;font-size:14px;line-height:1.45;font-weight:400"
DATA_IMAGE_PREFIX = "data:image/"


def is_data_image_uri(value: str) -> bool:
    return value[: len(DATA_IMAGE_PREFIX)].lower() == DATA_IMAGE_PREFIX


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a WeChat Official Account publishing manifest from a rendered article job."
    )
    parser.add_argument("job", type=Path, help="Rendered or source job JSON from package_wechat_article_bundle.py.")
    parser.add_argument("out", type=Path, help="Path to write <html-stem>.publish-manifest.json.")
    parser.add_argument("--workbench-html", type=Path, help="Path to the generated HTML workbench.")
    parser.add_argument("--wechat-video-plan", type=Path, help="JSON video anchors for an isolated Agy API draft.")
    parser.add_argument("--source-directory", type=Path, help="Original job directory when rendering an internal snapshot.")
    parser.add_argument("--live-job", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--article-slug", help="Optional article slug override.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Local publisher config path.")
    parser.add_argument("--env-file", type=Path, help="Local .env with publisher defaults.")
    parser.add_argument(
        "--account",
        help=(
            "Official Account selector for publisher defaults. Matches WECHAT_ACCOUNT_<ALIAS>_NAME first, then <ALIAS>."
        ),
    )
    parser.add_argument("--author", help="Author override. Also used for this manifest without persisting.")
    parser.add_argument("--preview-account", help="Preview WeChat account override without persisting.")
    parser.add_argument(
        "--source-state-json",
        help="Internal workbench source-state JSON to embed without a second manifest rewrite.",
    )
    parser.add_argument("--remember", action="store_true", help="Persist provided author/preview values to config.")
    return parser.parse_args()


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_source_state_json(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    try:
        source_state = json.loads(value)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid --source-state-json: {exc}") from exc
    if not isinstance(source_state, dict):
        raise SystemExit("--source-state-json must decode to a JSON object.")
    return source_state


def read_config(path: Path) -> dict[str, str]:
    if not path.exists():
        return {"author": "", "preview_account": ""}
    data = read_json(path)
    return {
        "author": str(data.get("author", "")).strip(),
        "preview_account": str(data.get("preview_account", "")).strip(),
    }


def write_config(path: Path, config: dict[str, str]) -> None:
    atomic_write_json(path, config, mode=0o600)


def author_env_key(account: dict[str, str]) -> str:
    alias = account.get("alias", "").strip()
    return f"WECHAT_ACCOUNT_{alias}_AUTHOR" if alias else "WECHAT_AUTHOR"


def resolve_author(args: argparse.Namespace, env_file: Path, account: dict[str, str]) -> str:
    if args.author is not None:
        author = args.author.strip()
        if not author:
            raise SystemExit("Author is empty. Provide a non-empty --author value.")
        if args.remember:
            account_config.write_env_value(env_file, author_env_key(account), author)
        return author
    if account.get("author"):
        return account["author"].strip()
    key = author_env_key(account)
    selector = account.get("selector") or account.get("name") or account.get("alias") or "default account"
    raise SystemExit(
        f"Missing WeChat article author for {selector}. Ask the user for the author, then store it in {env_file} as {key}=<author>."
    )


def strip_markdown(text: str) -> str:
    text = IMAGE_RE.sub("", text)
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"==([^=\n]+)==", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"_([^_]+)_", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"^\s{0,3}>\s?", "", text, flags=re.M)
    text = re.sub(r"^\s{0,3}[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s{0,3}\d+[.)]\s+", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def extract_digest(markdown: str, title: str, limit: int = 120) -> str:
    blocks = [strip_markdown(block) for block in re.split(r"\n\s*\n", markdown)]
    for block in blocks:
        if block and block != title:
            return block[:limit]
    return ""


def markdown_for_draft_body(markdown: str, title: str) -> str:
    match = re.match(
        r"^(?P<prefix>(?:\s*!\[[^\]]*\]\([^)]+\)\s*)*)#\s+(?P<title>[^\n]+)\s*(?:\n+|$)",
        markdown,
    )
    if not match:
        return markdown
    if strip_markdown(match.group("title")) != title.strip():
        return markdown
    prefix = match.group("prefix").strip()
    body = markdown[match.end() :].lstrip("\n")
    if not prefix:
        return body
    return f"{prefix}\n\n{body}"


def image_candidates(markdown: str, visuals: dict[str, Any]) -> list[dict[str, str]]:
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for match in image_matches(markdown):
        alt = match.group(1).strip()
        src = match.group(2).strip()
        name = ""
        for visual_name, spec in visuals.items():
            if isinstance(spec, dict) and str(spec.get("path", "")).strip() == src:
                name = visual_name
                break
        if not name:
            if "cover" in alt.lower() or "题图" in alt:
                name = "cover"
            elif "尾图" in alt:
                name = "closing"
            else:
                name = f"image-{len(candidates) + 1}"
        key = f"{name}:{src}"
        if key in seen:
            continue
        seen.add(key)
        candidates.append({"name": name, "alt": alt, "src": src})
    return candidates


def embed_local_markdown_images(markdown: str, job_dir: Path) -> str:
    """Resolve authored/pasted local images just like planned visual assets."""
    def replace(match: re.Match[str]) -> str:
        src = image_target(match)
        if is_data_image_uri(src) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", src) or src.startswith("//"):
            return match.group(0)
        uri = builder.markdown_clipboard_image(src, (job_dir,))
        if not uri:
            raise SystemExit(f"Missing, unsupported or out-of-scope Markdown image: {src!r}")
        return f"![{match.group(1)}]({uri})"
    return replace_images(markdown, replace)


def validate_publish_image_sources(markdown: str, cover: dict[str, str]) -> None:
    for match in image_matches(markdown):
        source = match.group(2).strip()
        if not is_data_image_uri(source):
            raise SystemExit(
                "Publish manifest body images must resolve to embedded data:image URIs; "
                f"unsupported source: {source!r}. Use a local path/data URI or omit publish-manifest generation."
            )
    cover_source = str(cover.get("src", "")).strip()
    if cover_source and not is_data_image_uri(cover_source):
        raise SystemExit(
            "Publish manifest cover must resolve to an embedded data:image URI; "
            f"unsupported source: {cover_source!r}."
        )


def visual_candidate(name: str, spec: Any, job_dir: Path, alt: str) -> dict[str, str]:
    if not isinstance(spec, dict):
        return {}
    src, _audit = builder.resolve_image_asset(spec, job_dir)
    return {"name": name, "alt": alt, "src": src}


def select_cover_candidate(
    markdown: str,
    visuals: dict[str, Any],
    job_dir: Path,
) -> tuple[dict[str, str], list[dict[str, str]]]:
    candidates = image_candidates(markdown, visuals)
    cover = next((item for item in candidates if item["name"] == "cover"), {})
    if cover:
        return cover, candidates

    explicit_cover = visual_candidate("cover", visuals.get("cover"), job_dir, "题图")
    if explicit_cover:
        candidates.insert(0, explicit_cover)
        return explicit_cover, candidates

    return (candidates[0] if candidates else {}), candidates


def build_wechat_cover_manifest(job: dict[str, Any], cover: dict[str, str], job_dir: Path) -> dict[str, Any]:
    source = job.get("wechat_cover") if isinstance(job.get("wechat_cover"), dict) else {}
    crops = source.get("crops") if isinstance(source.get("crops"), dict) else {}
    crop_previews: dict[str, dict[str, str]] = {}
    crop_values: dict[str, str] = {}
    for name, spec in crops.items():
        if not isinstance(spec, dict):
            continue
        crop = str(spec.get("crop", "")).strip()
        if crop:
            crop_values[str(name)] = crop
        path = str(spec.get("path", "")).strip()
        if path:
            try:
                asset_uri, _audit = builder.resolve_image_asset({"path": path}, job_dir)
            except Exception:
                asset_uri = ""
            crop_previews[str(name)] = {
                "src": asset_uri,
                "path": path,
                "width": str(spec.get("width", "")),
                "height": str(spec.get("height", "")),
                "crop": crop,
            }
    return {
        "source_visual": str(source.get("source_visual", "cover")),
        "src": cover.get("src", ""),
        "alt": cover.get("alt", ""),
        "crop_values": crop_values,
        "crop_previews": crop_previews,
    }


def inline_format(text: str) -> str:
    escaped = html.escape(text, quote=True)
    code_spans: list[str] = []

    def code_token(index: int) -> str:
        return f"\x00INLINE_CODE_{index}\x00"

    def protect_code(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            literal = match.group(1)
            return literal if literal.startswith("&") else f"&#{ord(literal)};"
        code_spans.append(f'<code style="{CODE_STYLE}">{match.group(2)}</code>')
        return code_token(len(code_spans) - 1)

    escaped = re.sub(
        r"\\(&amp;|&lt;|&gt;|&quot;|&#x27;|[!-/:-@\[-`{-~])|`([^`]+)`",
        protect_code,
        escaped,
    )
    def safe_url(value: str, *, image: bool) -> bool:
        candidate = html.unescape(value).strip()
        scheme_probe = re.sub(r"[\x00-\x20\x7f]+", "", candidate).lower()
        scheme_match = re.match(r"^([a-z][a-z0-9+.-]*):", scheme_probe)
        if not scheme_match:
            return True
        scheme = scheme_match.group(1)
        if scheme in {"http", "https"}:
            return True
        if not image and scheme == "mailto":
            return True
        return image and scheme == "data" and scheme_probe.startswith("data:image/")

    def replace_image(match: re.Match[str]) -> str:
        alt, url = match.groups()
        if not safe_url(url, image=True):
            return alt
        return f'<img alt="{alt}" src="{url}" style="{IMAGE_STYLE}" />'

    def replace_link(match: re.Match[str]) -> str:
        return match.group(1)  # Keep source names as plain text in the platform body.

    escaped = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", replace_image, escaped)
    escaped = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace_link, escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", rf'<strong style="{STRONG_STYLE}">\1</strong>', escaped)
    escaped = re.sub(r"==([^=\n]+)==", rf'<span style="{ACCENT_STYLE}">\1</span>', escaped)
    escaped = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", escaped)
    for index, value in enumerate(code_spans):
        escaped = escaped.replace(code_token(index), value)
    return escaped


def image_paragraph(alt: str, src: str) -> str:
    return f'<p style="{IMAGE_PARAGRAPH_STYLE}"><img alt="{html.escape(alt, quote=True)}" src="{html.escape(src, quote=True)}" style="{IMAGE_STYLE}" /></p>'


def paragraph(content: str, style: str = PARAGRAPH_STYLE) -> str:
    return f'<p style="{style}">{content}</p>'


def format_text_lines(lines: list[str]) -> str:
    return "<br>".join(inline_format(line.strip()) for line in lines)


def _measure_cell_visual_width(raw_cell: str) -> int:
    plain = re.sub(r"\*\*|==|`", "", raw_cell or "")
    plain = re.sub(r"(^|\s)\*|\*(\s|$)", r"\1\2", plain).strip()
    parts = [part.strip() for part in re.split(r"<br\s*/?>", plain, flags=re.I) if part.strip()]
    if not parts:
        return 2
    widths = [sum(2 if ord(ch) > 255 else 1 for ch in part) for part in parts]
    max_line = max(widths)
    if len(parts) > 1:
        return max(4, int(max_line * 1.15 + 0.5))
    return max(2, widths[0])


def _compute_table_column_widths(raw_header: list[str], raw_body: list[list[str]]) -> list[int] | None:
    col_count = len(raw_header)
    if col_count < 2 or col_count > 4:
        return None
    # Typical phone table width. Two-column lists have room to protect names on smaller screens.
    reference_width = 288 if col_count == 2 else 320
    minimum, limit = {2: (24, 15), 3: (13, 12), 4: (16, 8)}[col_count]
    demands: list[float] = []
    floors: list[int] = []
    for col in range(col_count):
        header_w = _measure_cell_visual_width(raw_header[col])
        body_ws = sorted(_measure_cell_visual_width(row[col]) for row in raw_body)
        p85 = body_ws[min(len(body_ws) - 1, int((len(body_ws) - 1) * 0.85))] if body_ws else header_w
        typical = max(header_w, p85, 4)
        demands.append(typical ** 0.65)
        longest = max(typical, body_ws[-1] if body_ws else 0)
        label = longest if longest <= limit else typical
        label_pct = math.ceil((label * 7 + (14 if col_count == 2 else 10)) * 100 / reference_width)
        floors.append(max(minimum, label_pct) if label <= limit else minimum)
    locked = [False] * col_count
    pcts = [0.0] * col_count
    remaining = 100.0
    changed = True
    while changed:
        changed = False
        free_sum = sum(demands[i] for i in range(col_count) if not locked[i]) or 1
        for i in range(col_count):
            if locked[i]:
                continue
            share = (demands[i] / free_sum) * remaining
            if share < floors[i]:
                pcts[i] = float(floors[i])
                locked[i] = True
                remaining -= floors[i]
                changed = True
                break
    free_indices = [i for i in range(col_count) if not locked[i]]
    free_sum = sum(demands[i] for i in free_indices) or 1
    for i in free_indices:
        pcts[i] = (demands[i] / free_sum) * remaining
    rounded = [int(v + 0.5) for v in pcts]
    diff = 100 - sum(rounded)
    if diff:
        max_idx = max(free_indices, key=lambda i: rounded[i])
        rounded[max_idx] += diff
    return rounded


def _status_table_groups(header: list[str], rows: list[list[str]]) -> dict[str, list[list[str]]] | None:
    """Fold repeated trailing statuses only when the source order stays intact."""
    if len(header) != 3 or header[2] not in {"状态", "调整状态"} or len(rows) < 4:
        return None
    groups: dict[str, list[list[str]]] = {}
    previous = ""
    for row in rows:
        status = re.sub(r"^\*\*([一-鿿]{1,6})\*\*$", r"\1", row[2])
        if not row[0] or not re.fullmatch(r"[一-鿿]{1,6}", status):
            return None
        if status != previous:
            if status in groups or len(groups) == 4:
                return None
            groups[status] = []
            previous = status
        groups[status].append(row[:2])
    return groups if len(groups) * 2 <= len(rows) else None


def markdown_table_html(block: str) -> str | None:
    lines = [line.strip() for line in block.strip().splitlines() if line.strip()]
    if len(lines) < 2:
        return None

    raw_rows = [
        line.removeprefix("|").removesuffix("|").split("|")
        for line in lines
    ]
    delimiters = [cell.strip() for cell in raw_rows[1]]
    looks_like_table = (
        "|" in lines[0]
        and "|" in lines[1]
        and bool(delimiters)
        and all(re.fullmatch(r":?-{3,}:?", cell) for cell in delimiters)
    )
    if not looks_like_table:
        return None

    expected_columns = len(raw_rows[0])
    malformed_row_index = next(
        (
            index
            for index, row in enumerate(raw_rows[1:], start=2)
            if len(row) != expected_columns
        ),
        None,
    )
    if expected_columns == 0 or malformed_row_index is not None:
        offending_index = malformed_row_index or 1
        offending_row = lines[offending_index - 1]
        raise SystemExit(
            "Malformed Markdown table in the WeChat publish body: "
            f"row {offending_index} has "
            f"{len(raw_rows[offending_index - 1])} columns; expected {expected_columns}. "
            f"Offending row: {offending_row!r}. "
            "Do not wrap a whole row as **| ... |**; bold the individual cell contents instead, "
            "for example: | **label** | **value** |. Draft creation is blocked until the table is fixed."
        )

    alignments: list[str] = []
    for delimiter in delimiters:
        if delimiter.startswith(":") and delimiter.endswith(":"):
            alignments.append("center")
        elif delimiter.endswith(":"):
            alignments.append("right")
        else:
            alignments.append("left")

    headings = [cell.strip() for cell in raw_rows[0]]
    rows = [[cell.strip() for cell in row] for row in raw_rows[2:]]
    groups = _status_table_groups(headings, rows)
    if groups:
        headings = headings[:2]
    col_widths = _compute_table_column_widths(headings, rows)
    # Keep widths inline: the draft sanitizer rejects colgroup and col.
    def format_cell(raw_cell: str) -> str:
        return re.sub(r"&lt;br\s*/?&gt;", "<br>", inline_format(raw_cell.strip()), flags=re.I)

    def render_row(cells: list[str], tag: str, base_style: str) -> str:
        rendered: list[str] = []
        for index, cell in enumerate(cells):
            width_part = f";width:{col_widths[index]}%" if col_widths else ""
            style = base_style
            if groups:
                style = "box-sizing:border-box;line-height:1.55;padding:9px 3px;overflow-wrap:anywhere;vertical-align:middle"
                if tag == "th":
                    style += ";background:#f0f5f4;color:#4c6260;font-weight:600;font-size:13px"
                else:
                    style += ";border-bottom:1px solid #e3eae8;font-size:14px"
                    style += ";color:#273331" if index else ";color:#087e68;font-weight:600"
            style += f"{width_part};text-align:{alignments[index]}"
            rendered.append(f'<{tag} style="{style}">{format_cell(cell)}</{tag}>')
        return "<tr>" + "".join(rendered) + "</tr>"

    header = render_row(headings, "th", TABLE_HEADER_STYLE)

    def render_table(body_rows: list[list[str]], style: str) -> str:
        body = "".join(render_row(row, "td", TABLE_CELL_STYLE) for row in body_rows)
        return f'<table style="{style}"><thead>{header}</thead><tbody>{body}</tbody></table>'

    if not groups:
        return render_table(rows, TABLE_STYLE)
    unit = "家" if re.fullmatch(r"(公司|企业)(名称|简称)?", headings[0]) else "项"
    title_style = "font-size:17px;font-weight:700;line-height:1.3;color:#087e68;border-left:4px solid #087e68;padding-left:9px;margin:24px 0 12px"
    table_style = "width:100%;border-collapse:collapse;table-layout:fixed;margin:0;border:0;letter-spacing:0"
    return "".join(
        paragraph(f"{html.escape(status)} · {len(group)} {unit}", title_style) + render_table(group, table_style)
        for status, group in groups.items()
    )


def split_markdown_blocks(markdown: str) -> list[str]:
    blocks: list[str] = []
    normal_lines: list[str] = []
    code_lines: list[str] = []
    in_code = False

    def flush_normal() -> None:
        if normal_lines:
            block = "\n".join(normal_lines).strip()
            if block:
                blocks.append(block)
            normal_lines.clear()

    for line in markdown.splitlines():
        if in_code:
            code_lines.append(line)
            if re.match(r"^```\s*$", line):
                blocks.append("\n".join(code_lines))
                code_lines.clear()
                in_code = False
            continue

        if re.match(r"^```", line):
            flush_normal()
            code_lines = [line]
            in_code = True
            continue

        if not line.strip():
            flush_normal()
            continue

        normal_lines.append(line)

    if in_code and code_lines:
        blocks.append("\n".join(code_lines))
    flush_normal()
    return blocks


def markdown_to_wechat_html(markdown: str) -> str:
    color = "#17b394"
    blocks = split_markdown_blocks(markdown)
    html_blocks: list[str] = []
    for block in blocks:
        table_html = markdown_table_html(block)
        if table_html:
            html_blocks.append(table_html)
            continue
        image_only = re.fullmatch(r"!\[([^\]]*)\]\(([^)]+)\)", block.strip())
        if image_only:
            html_blocks.append(image_paragraph(image_only.group(1).strip(), image_only.group(2).strip()))
            continue
        if block.startswith("```"):
            code = re.sub(r"^```[^\n]*\n?", "", block)
            code = re.sub(r"\n?```\s*$", "", code)
            lines = [
                html.escape(line).replace(" ", "&nbsp;") or "&nbsp;"
                for line in code.rstrip("\n").split("\n")
            ]
            html_blocks.append(paragraph("<br>".join(lines), CODE_BLOCK_STYLE))
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", block)
        if heading:
            level = len(heading.group(1))
            text = inline_format(heading.group(2))
            if level == 1:
                style = BASE_TEXT_STYLE + f";margin:26px 8px 16px;font-size:19px;line-height:1.75;font-weight:700;color:#111827;padding-bottom:8px;border-bottom:2px solid {color};text-align:center"
            elif level == 2:
                outer_style = BASE_TEXT_STYLE + ";margin:30px 8px 18px;text-align:center"
                badge_style = f"display:inline-block;max-width:100%;box-sizing:border-box;font-size:19px;line-height:1.6;font-weight:700;color:#fff;background:{color};padding:8px 20px;border-radius:7px;box-shadow:0 4px 10px rgba(15,23,42,.16);text-align:center"
                html_blocks.append(paragraph(f'<span style="{badge_style}">{text}</span>', outer_style))
                continue
            elif level == 3:
                style = BASE_TEXT_STYLE + f";margin:24px 8px 14px;font-size:17px;line-height:1.75;font-weight:700;color:#111827;padding:0 0 3px 10px;border-left:4px solid {color};border-bottom:1px dashed {color}"
            else:
                style = BASE_TEXT_STYLE + f";margin:18px 8px 10px;font-size:16px;line-height:1.75;font-weight:700;color:{color}"
            html_blocks.append(paragraph(text, style))
            continue
        if block.startswith(">"):
            quote = "<br>".join(inline_format(line.lstrip("> ").strip()) for line in block.splitlines())
            style = BASE_TEXT_STYLE + f";margin:18px 8px;padding:14px 16px;background:#f7f8fa;border-left:4px solid {color};color:#3b4552;font-size:16px;line-height:1.75;border-radius:8px"
            html_blocks.append(paragraph(quote, style))
            continue
        if re.match(r"^(?:[-*+]|\d+\.)\s+", block):
            items = []
            for line in block.splitlines():
                match = re.match(r"^(\s*)([-*+]|\d+\.)\s+(.*)$", line)
                indentation = len(line) - len(line.lstrip())
                prefix = "&#160;" * indentation
                if match:
                    marker = "•" if match[2] in {"-", "*", "+"} else match[2]
                    items.append(prefix + marker + " " + inline_format(match[3]))
                else:
                    items.append(prefix + inline_format(line.strip()))
            html_blocks.append(paragraph("<br>".join(items)))
            continue
        html_blocks.append(paragraph(format_text_lines(block.splitlines())))

    return "".join(html_blocks)


def signature_label(job: dict[str, Any]) -> str:
    signature = job.get("article_signature") if isinstance(job.get("article_signature"), dict) else {}
    author = str(signature.get("author", "")).strip()
    issue = str(signature.get("issue", "")).strip()
    return f"{author}的第{issue}篇原创" if author and issue else ""


def inject_signature_html(content_html: str, label: str) -> str:
    if not label:
        return content_html
    signature_html = (
        f'<p style="{SIGNATURE_STYLE}">'
        f'<span style="{SIGNATURE_TEXT_STYLE}">{html.escape(label)}</span>'
        "</p>"
    )
    cover = re.match(
        r'^\s*<p\b[^>]*>\s*<img\b[^>]*\balt="[^"]*(?:题图|封面|cover)[^"]*"[^>]*>\s*</p>',
        content_html, re.I,
    )
    position = cover.end() if cover else 0
    return content_html[:position] + signature_html + content_html[position:]


def main() -> None:
    args = parse_args()
    if args.wechat_video_plan:
        if not args.workbench_html or args.out.resolve().parent == args.workbench_html.resolve().parent:
            raise SystemExit("Video drafts need --workbench-html and a separate manifest in the support directory.")
        if args.out.resolve() in {p.resolve() for p in (args.job, args.workbench_html, args.wechat_video_plan)}:
            raise SystemExit("Video manifest output must not overwrite its inputs.")
    job = read_json(args.job.resolve())
    job_dir = (args.source_directory or args.job.resolve().parent).resolve()
    fallback_markdown = (args.workbench_html.resolve().with_suffix(".md") if args.workbench_html
                         else args.job.resolve().with_name(args.job.name.removesuffix(".job.json") + ".md"))
    try:
        source_receipt = source_markdown_receipt(job, job_dir, fallback_markdown)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    config = read_config(args.config.expanduser())
    args.env_file = (
        args.env_file or account_config.workspace_publisher_env(args.workbench_html or args.job) or DEFAULT_ENV_FILE
    ).expanduser().resolve()
    env = account_config.read_env_file(args.env_file)
    account = account_config.find_account_profile(env, args.account, include_credentials=True)
    if account.get("alias") or account.get("preview_account"):
        config["preview_account"] = account["preview_account"]

    overrides = {
        "preview_account": args.preview_account,
    }
    for key, value in overrides.items():
        if value is not None:
            config[key] = value.strip()
    author = resolve_author(args, args.env_file, account)

    if args.remember and account.get("alias"):
        if args.preview_account is not None:
            key = f"WECHAT_ACCOUNT_{account['alias']}_PREVIEW_ACCOUNT"
            account_config.write_env_value(args.env_file, key, config["preview_account"])
    elif args.remember:
        write_config(args.config.expanduser(), config)

    markdown = str(job.get("article_markdown", ""))
    videos = []
    if args.wechat_video_plan:
        if not source_receipt.get("delivery_source_fingerprint"):
            raise SystemExit("Build the main article package before preparing a video draft.")
        source = Path(source_receipt["source_markdown"]["path"])
        bootstrap = builder.read_bootstrap(args.workbench_html.read_text(encoding="utf-8"))
        if args.out.resolve() == source or bootstrap.get("sourceJobFingerprint") != builder.job_fingerprint(job):
            raise SystemExit("Use the matching main workbench, job and a separate video manifest output.")
        try:
            markdown, videos = prepare_variant(markdown, read_json(args.wechat_video_plan))
        except (ValueError, OSError) as exc:
            raise SystemExit(str(exc)) from exc
    rendered_visuals: dict[str, str] = {}
    for name, visual_spec in (job.get("visuals", {}) or {}).items():
        if not isinstance(visual_spec, dict):
            continue
        asset_uri, _ = builder.resolve_image_asset(visual_spec, job_dir)
        rendered_visuals[str(name)] = asset_uri
    if rendered_visuals:
        markdown, missing = builder.replace_visual_placeholders(markdown, rendered_visuals)
        if missing:
            names = ", ".join(sorted(set(missing)))
            raise SystemExit(f"Missing visual assets for publish manifest placeholders: {names}")

    try:
        title = require_title(markdown)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    markdown = embed_local_markdown_images(markdown, job_dir)
    draft_markdown = markdown_for_draft_body(markdown, title)
    visuals = job.get("visuals", {}) if isinstance(job.get("visuals"), dict) else {}
    cover, candidates = select_cover_candidate(markdown, visuals, job_dir)
    validate_publish_image_sources(markdown, cover)
    wechat_cover = build_wechat_cover_manifest(job, cover, job_dir)
    article_slug = args.article_slug or str(job.get("article_slug", "")).strip() or args.job.stem
    account_manifest = {
        "selector": account.get("selector", ""),
        "alias": account.get("alias", ""),
        "name": account.get("name", ""),
        "appid": account.get("appid", ""),
    }
    preview_manifest = {
        "method": "message/mass/preview",
        "account": config.get("preview_account", ""),
    }
    env_file_manifest = str(args.env_file.expanduser())

    content_html = inject_signature_html(
        markdown_to_wechat_html(draft_markdown),
        signature_label(job),
    )
    manifest = {
        "schema_version": 1,
        "workbench_refresh": {
            "workbench_html": str(args.workbench_html.resolve()) if args.workbench_html else "",
            "article_slug": article_slug,
            "author": author,
            "env_file": env_file_manifest,
            "account": account_manifest,
            "preview": {"account": preview_manifest["account"]},
        },
        "article_slug": article_slug,
        "title": title,
        "author": author,
        "digest": extract_digest(markdown, title),
        "content_html": content_html,
        "content_text": strip_markdown(draft_markdown),
        "source_fingerprint": compute_source_fingerprint(
            job,
            job_dir,
            rendered_visuals,
        ),
        "source_job": str((args.live_job or args.job).resolve()),
        "workbench_html": str(args.workbench_html.resolve()) if args.workbench_html else "",
        "article_signature": job.get("article_signature", {}) if isinstance(job.get("article_signature"), dict) else {},
        "account": account_manifest,
        "cover": cover,
        "wechat_cover": wechat_cover,
        "image_candidates": candidates,
        "comment": {
            "need_open_comment": 1,
            "only_fans_can_comment": 0,
            "scope": "all",
            "auto_elect": False,
            "auto_elect_note": "The draft/add API can open comments for everyone, but it does not expose an automatic selected-comments switch.",
        },
        "unsupported_by_draft_api": {
            "original_declaration": "Not present in the official draft/add article fields.",
            "reward": "Not present in the official draft/add article fields.",
            "auto_selected_comments": "The official mark-elect comment API requires a published msg_data_id and a concrete user_comment_id, so it cannot be configured at draft creation.",
        },
        "preview": preview_manifest,
        "env_file": env_file_manifest,
        "token_cache_path": str(account_config.account_token_cache_path(DEFAULT_TOKEN_CACHE, account)),
        "safety": {
            "use_official_api_only": True,
            "avoid_computer_use_on_mp_backend": True,
            "never_click_publish": True,
            "never_call_publish_api_by_default": True,
        },
    }

    source_state = parse_source_state_json(args.source_state_json)
    if videos:
        manifest["video_handoff"] = {
            "api_content_sha256": hashlib.sha256(content_html.encode()).hexdigest(),
            "videos": videos,
        }
    if source_state is not None:
        manifest["source_state"] = source_state
    # The delivery fingerprint belongs to the validated input snapshot, never
    # to a newer file read after rendering or uploading has started.
    try:
        if source_markdown_receipt(job, job_dir, fallback_markdown) != source_receipt:
            raise ValueError("Source Markdown changed while creating the publish manifest; rebuild it.")
        if compute_source_fingerprint(job, job_dir) != manifest["source_fingerprint"]:
            raise ValueError("Source images changed while creating the publish manifest; rebuild it.")
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
    manifest.update(source_receipt)
    atomic_write_json(args.out, manifest)
    print(f"Wrote {args.out.resolve()}")


if __name__ == "__main__":
    main()
