#!/usr/bin/env python3
"""Maintain the workspace writing-style review log.

The workspace keeps two private files under ``.local/``:

- ``writing-style-system.md``: short, long-lived style rules read before writing.
- ``writing-style-log.md``: append-only per-article review entries.

New entries go under the final ``## 待汇总`` heading. When the pending count
reaches the threshold (default 50), ``status`` and ``append`` report
``consolidation_due: true`` so the agent reminds the user to consolidate.
``mark-consolidated`` archives the pending section after the rules were updated.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path

from atomic_files import atomic_write_text, locked_file

DEFAULT_THRESHOLD = 50
PENDING_HEADING = "## 待汇总"
LOG_RELATIVE = Path(".local") / "writing-style-log.md"
RULES_RELATIVE = Path(".local") / "writing-style-system.md"

LOG_TEMPLATE = """# 写作风格复盘日志

> 本机个性化文件，不进 Git。只追加逐篇证据；长期规则见 `writing-style-system.md`。
> 新条目追加到文末“## 待汇总”下，一篇一条：`- YYYY-MM-DD｜slug｜学到/印证了什么；哪些不学（证据：review.md、diff.patch）`。
> “待汇总”满 50 条时提醒用户做一次整体汇总。

## 待汇总

"""


def log_path(workspace: Path, override: Path | None = None) -> Path:
    return override if override else workspace / LOG_RELATIVE


def _split(text: str) -> tuple[str, str]:
    """Return (text before pending heading, pending body)."""
    lines = text.splitlines(keepends=True)
    idx = None
    for i, line in enumerate(lines):
        if line.rstrip() == PENDING_HEADING:
            idx = i
    if idx is None:
        return text, ""
    body: list[str] = []
    for line in lines[idx + 1 :]:
        if line.startswith("## "):
            raise ValueError(f"'{PENDING_HEADING}' must be the last section of the log")
        body.append(line)
    return "".join(lines[: idx + 1]), "".join(body)


def count_entries(body: str) -> int:
    return sum(1 for line in body.splitlines() if line.startswith("- "))


def status(path: Path, threshold: int = DEFAULT_THRESHOLD) -> dict:
    if not path.exists():
        pending = 0
        exists = False
    else:
        exists = True
        _, body = _split(path.read_text(encoding="utf-8"))
        pending = count_entries(body)
    return {
        "log": str(path),
        "exists": exists,
        "pending": pending,
        "threshold": threshold,
        "consolidation_due": pending >= threshold,
    }


def append(path: Path, slug: str, text: str, *, date: str | None = None,
           threshold: int = DEFAULT_THRESHOLD) -> dict:
    with locked_file(path.with_suffix(path.suffix + ".lock")):
        return _append(path, slug, text, date, threshold)


def _append(path: Path, slug: str, text: str, date: str | None, threshold: int) -> dict:
    slug = slug.strip()
    text = " ".join(text.split())
    if not slug or not text:
        raise ValueError("slug and text are required")
    if "\n" in slug or "｜" in slug:
        raise ValueError("slug must be a single token")
    day = date or _dt.date.today().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError(f"invalid date: {day}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, LOG_TEMPLATE)
    current = path.read_text(encoding="utf-8")
    head, body = _split(current)
    if not head.rstrip().endswith(PENDING_HEADING):
        head = current.rstrip() + "\n\n" + PENDING_HEADING + "\n"
        body = ""
    entry = f"- {day}｜{slug}｜{text}\n"
    if entry.rstrip() in current.splitlines():
        return status(path, threshold)
    body = body.rstrip()
    new_text = head.rstrip("\n") + "\n\n" + (body + "\n\n" if body else "") + entry
    atomic_write_text(path, new_text)
    return status(path, threshold)


def mark_consolidated(path: Path, *, version: str, date: str | None = None) -> dict:
    with locked_file(path.with_suffix(path.suffix + ".lock")):
        return _mark_consolidated(path, version, date)


def _mark_consolidated(path: Path, version: str, date: str | None) -> dict:
    if not path.exists():
        raise FileNotFoundError(path)
    day = date or _dt.date.today().isoformat()
    head, body = _split(path.read_text(encoding="utf-8"))
    count = count_entries(body)
    if count == 0:
        raise ValueError("no pending entries to archive")
    archived_heading = f"## 已汇总 {day}（并入规则 {version}，{count} 条）"
    prefix = head.rstrip("\n")
    assert prefix.endswith(PENDING_HEADING)
    prefix = prefix[: -len(PENDING_HEADING)] + archived_heading
    new_text = prefix + "\n\n" + body.strip() + "\n\n" + PENDING_HEADING + "\n\n"
    atomic_write_text(path, new_text)
    result = status(path)
    result["archived"] = count
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--workspace", type=Path, default=Path.cwd())
        p.add_argument("--log", type=Path, default=None, help="override log path")

    p_status = sub.add_parser("status", help="count pending entries")
    common(p_status)
    p_status.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)

    p_append = sub.add_parser("append", help="append one per-article entry")
    common(p_append)
    p_append.add_argument("--slug", required=True)
    p_append.add_argument("--text", required=True)
    p_append.add_argument("--date")
    p_append.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)

    p_mark = sub.add_parser("mark-consolidated", help="archive pending entries after updating rules")
    common(p_mark)
    p_mark.add_argument("--version", required=True, help="rules version, e.g. v1.1")
    p_mark.add_argument("--date")

    args = parser.parse_args(argv)
    path = log_path(args.workspace, args.log)
    try:
        if args.command == "status":
            result = status(path, args.threshold)
        elif args.command == "append":
            result = append(path, args.slug, args.text, date=args.date, threshold=args.threshold)
        else:
            result = mark_consolidated(path, version=args.version, date=args.date)
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("consolidation_due"):
        print(f"提醒：待汇总复盘已有 {result['pending']} 条（阈值 {result['threshold']}），"
              "请提醒用户做一次整体汇总。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
