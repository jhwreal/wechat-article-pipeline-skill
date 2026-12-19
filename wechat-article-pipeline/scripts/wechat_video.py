"""Local Markdown video slots, immutable MP4 snapshots and WeChat native players."""
from __future__ import annotations

import base64
import hashlib
import re
import struct
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlsplit

MAX_BYTES = 10 * 1024 * 1024
BLOCK = re.compile(r"!video\[([^\]\n]+)\]\(([^\n]+)\)")
SLOT = re.compile(r"<p>\{\{wechat-video:(\d+)\}\}</p>")
VID = re.compile(r"(?:wxv|apiv)_[0-9]+")
PLAYER = "https://mp.weixin.qq.com/mp/readtemplate"


def read_clip(directory: Path, source: str) -> bytes:
    path = Path(source)
    target = (directory / path).resolve()
    if (path.is_absolute() or ".." in path.parts or re.search(r"[\\:?#%\x00-\x1f]", source)
            or not target.is_relative_to(directory.resolve()) or target.suffix.lower() != ".mp4"
            or not target.is_file()):
        raise ValueError(f"视频须为文章目录或子目录内的相对 MP4 路径：{source}")
    with target.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    check_mp4(data)
    return data


def check_mp4(data: bytes) -> None:
    if len(data) > MAX_BYTES:
        raise ValueError("微信永久视频素材不能超过 10 MB，请先压缩 MP4。")
    if len(data) < 16 or data[4:8] != b"ftyp":
        raise ValueError("视频缺少 MP4 文件头，请检查格式。")


def sources(markdown: str):
    """Keep fenced examples inert, including when computing the source identity."""
    fenced = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            if not fenced or line.strip() == "```":
                fenced = not fenced
            continue
        if not fenced and (match := BLOCK.fullmatch(line.strip())):
            yield match[2].strip()


def snapshot(block: str, directory: Path, clips: list[dict]) -> str:
    match = BLOCK.fullmatch(block)
    if not match or not match[1].strip():
        raise ValueError("视频请独立成段并留空行，例如 !video[实机演示](demo.mp4)")
    data = read_clip(directory, match[2].strip())
    index = len(clips)
    clips.append({
        "title": match[1].strip(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "mp4": base64.b64encode(data).decode("ascii"),
    })
    return f"<p>{{{{wechat-video:{index}}}}}</p>"


def decode(clip: dict) -> bytes:
    encoded = clip.get("mp4")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        raise ValueError("视频数据缺失或超过 10 MB")
    data = base64.b64decode(encoded, validate=True)
    check_mp4(data)
    if hashlib.sha256(data).hexdigest() != clip.get("sha256"):
        raise ValueError("视频校验失败，请重新打包")
    return data


def validate_slots(content: str, clips: list[dict]) -> None:
    if not isinstance(clips, list) or any(not isinstance(c, dict) for c in clips):
        raise ValueError("Invalid video list")
    if SLOT.findall(content) != [str(i) for i in range(len(clips))] or "{{wechat-video:" in SLOT.sub("", content):
        raise ValueError("正文视频位置与清单不匹配，请重新打包")
    for clip in clips:
        if not isinstance(clip.get("title"), str) or not clip["title"].strip():
            raise ValueError("视频缺少标题")
        decode(clip)


def extract_frame(video: Path, poster: Path) -> tuple[int, int]:
    # Decode the first displayed frame, including rotation metadata. No URL inputs.
    try:
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
            "-f", "mov", "-i", str(video), "-map", "0:V:0", "-frames:v", "1",
            "-an", "-y", str(poster),
        ], timeout=45, check=True, capture_output=True)
        with poster.open("rb") as stream:
            header = stream.read(24)
        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError("无法提取视频首帧")
        return struct.unpack(">II", header[16:24])
    except FileNotFoundError as exc:
        if exc.filename == "ffmpeg":
            raise ValueError("公众号视频需要 ffmpeg，请先确认已安装并加入 PATH") from exc
        raise ValueError("没有可解码的视频画面") from exc
    except subprocess.SubprocessError as exc:
        raise ValueError("视频首帧提取失败，请检查 MP4 编码") from exc


def poster_url(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or url.netloc != "mmbiz.qpic.cn"
            or not url.path.strip("/") or url.fragment):
        raise ValueError("无效的微信视频封面 URL")
    return value


def player(item: dict) -> str:
    vid = item["vid"]
    if not VID.fullmatch(vid):
        raise ValueError("无效的微信视频 vid")
    width, height = item["width"], item["height"]
    if type(width) is not int or type(height) is not int or min(width, height) <= 0:
        raise ValueError("无效的视频尺寸")
    poster = quote(poster_url(item["poster"]), safe="")
    src = f"{PLAYER}?t=pages/video_player_tmpl&amp;action=mpvideo&amp;auto=0&amp;vid={vid}"
    return (f'<section nodeleaf=""><iframe class="video_iframe rich_pages" '
            f'data-src="{src}" data-mpvid="{vid}" data-vidtype="2" '
            f'data-cover="{poster}" data-ratio="{width / height}" data-w="{width}">'
            '</iframe></section>')


def render(
    content: str, clips: list[dict],
    upload: Callable[[Path, Path, str, list[dict]], None] | None = None,
) -> tuple[str, list[dict]]:
    """Only inject generated players after the ordinary HTML safety check. None = dry run."""
    records: list[dict[str, Any]] = []
    reused = {}
    with tempfile.TemporaryDirectory(prefix="wechat-video-") as temp:
        root = Path(temp)
        prepared = {}
        # Decode every distinct input before the first video upload.
        for index, clip in enumerate(clips):
            key = clip["sha256"]
            if key in prepared:
                continue
            path, poster = root / f"clip-{index}.mp4", root / f"poster-{index}.png"
            path.write_bytes(decode(clip))
            width, height = extract_frame(path, poster)
            prepared[key] = (path, poster, width, height)

        for index, clip in enumerate(clips):
            key = clip["sha256"]
            if key in reused:
                records.append(dict(reused[key]))
                continue
            path, poster, width, height = prepared[key]
            item = dict(sha256=key, width=width, height=height)
            records.append(item)
            if upload is None:
                item.update(vid=f"apiv_{index}", poster="https://mmbiz.qpic.cn/dry-run/0")
            else:
                upload(path, poster, clip["title"], records)
            reused[key] = item
    return SLOT.sub(lambda m: player(records[int(m[1])]), content), records


class PlayerParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        if tag != "iframe":
            return
        values = dict(attrs)
        src = urlsplit(values.get("data-src") or "")
        query = parse_qs(src.query)
        vid = values.get("data-mpvid") or ""
        if (not VID.fullmatch(vid) or query.get("vid") != [vid]
                or query.get("action") != ["mpvideo"] or query.get("t") != ["pages/video_player_tmpl"]
                or src._replace(query="", fragment="").geturl() != PLAYER
                or values.get("data-vidtype") != "2"
                or "video_iframe" not in (values.get("class") or "").split()):
            raise ValueError("微信草稿中的视频播放器属性不完整")
        poster_url(unquote(values.get("data-cover") or ""))
        self.ids.append(vid)


def verify(content: str, expected: list[str]) -> None:
    parser = PlayerParser()
    parser.feed(content)
    parser.close()
    if parser.ids != expected:
        raise RuntimeError("微信草稿视频缺失、顺序或 ID 不符，已停止后续操作，请检查草稿。")
