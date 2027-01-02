"""Generate an animated preview from the beginning of a local video."""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from atomic_files import atomic_replace
from workbench_video import GIF_MAX_BYTES


# Quantize each frame as it arrives so a long source need not be buffered.
FILTER = (
    "[0:v:0]fps=12,scale=w='min(640,iw)':h='min(640,ih)':"
    "force_original_aspect_ratio=decrease:flags=lanczos,split[colors][frames];"
    "[colors]palettegen=stats_mode=single:reserve_transparent=0[palette];"
    "[frames][palette]paletteuse=new=1:dither=bayer:bayer_scale=3"
)


def encode(source: Path, target: Path, budget: int) -> None:
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y", "-i", str(source),
        "-an", "-filter_complex", FILTER, "-loop", "0", "-flush_packets", "1",
        "-fs", str(budget), str(target),
    ], check=True)


def inspect_gif(path: Path) -> dict:
    info = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,nb_frames:format=duration", "-of", "json", str(path),
    ])
    metadata = json.loads(info)
    stream = metadata["streams"][0]
    frames = int(stream.get("nb_frames") or 0)
    if frames < 2:
        raise ValueError("视频太短，无法生成至少两帧的 GIF")
    return {"bytes": path.stat().st_size, "seconds": float(metadata["format"]["duration"]),
            "width": stream["width"], "height": stream["height"], "frames": frames}


def make_preview(source: Path, output: Path, *, replace: bool = False) -> dict:
    source = source.resolve(strict=True)
    if not source.is_file() or output.suffix.lower() != ".gif" or output.resolve() == source:
        raise ValueError("请指定源视频和独立的 .gif 输出路径")
    if output.is_symlink() or (output.exists() and not replace):
        raise ValueError(f"输出已存在或为符号链接，请核对路径 {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent.resolve()) as tmp:
        candidate = Path(tmp) / "preview.gif"
        # FFmpeg finishes whole packets after reaching -fs. Retry with extra
        # headroom only when the finished file actually exceeds the limit.
        budget = GIF_MAX_BYTES
        for _ in range(3):
            encode(source, candidate, budget)
            size = candidate.stat().st_size
            if size <= GIF_MAX_BYTES:
                result = inspect_gif(candidate)
                if replace:
                    atomic_replace(candidate, output, preserve_target_mode=True)
                else:
                    # Publish only a complete file, without racing another writer.
                    output.hardlink_to(candidate)
                return result
            budget -= size - GIF_MAX_BYTES + 300_000
    raise ValueError("GIF 超过 10 MB，生成失败")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replace", action="store_true", help="Replace an existing generated GIF")
    args = parser.parse_args()
    try:
        result = make_preview(args.source, args.output, replace=args.replace)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(json.dumps({"gif": str(args.output), **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
