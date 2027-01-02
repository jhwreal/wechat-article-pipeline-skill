#!/usr/bin/env python3
from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import build_wechat_article_workbench as builder
from workbench_video import GIF_MAX_BYTES, preview_videos, video_url
import wechat_account_config as account_config
from atomic_files import locked_file, atomic_replace, atomic_write_bytes, atomic_write_text, fsync_directory


SAVE_ENDPOINT = "/__wechat_workbench/save"
ASSET_ENDPOINT = "/__wechat_workbench/assets"
STATUS_ENDPOINT = "/__wechat_workbench/status"
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_ASSET_BYTES = 10 * 1024 * 1024
MAX_ASSET_REQUEST_BYTES = 14 * 1024 * 1024
ALLOWED_PASTED_IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
SCRIPT_DIR = Path(__file__).resolve().parent
MAKE_MANIFEST = SCRIPT_DIR / "make_wechat_publish_manifest.py"
DEFAULT_ENV_FILE = SCRIPT_DIR.parent / ".env"
DEFAULT_STATE_RE = re.compile(r"const DEFAULT_WORKBENCH_STATE = .*?;", re.S)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SNAPSHOT_RETENTION = 5
MANIFEST_METADATA_READ_CHARS = 64 * 1024
COMPACT_MANIFEST_HEADER_RE = re.compile(
    r'\A\s*\{\s*"schema_version"\s*:\s*\d+\s*,\s*"workbench_refresh"\s*:',
    re.S,
)


@dataclass(frozen=True)
class ManifestRefreshRequest:
    revision: int
    job_snapshot: Path
    manifest_path: Path
    article_slug: str = ""
    env_file: Path | None = None
    account_selector: str | None = None
    author: str = ""
    preview_account: str = ""
    source_state: dict[str, Any] | None = None


def _visual_source_contexts(markdown: str) -> dict[str, str]:
    matches = list(builder.PLACEHOLDER_RE.finditer(markdown or ""))
    contexts: dict[str, str] = {}
    for index, match in enumerate(matches):
        name = match.group(1)
        previous_end = matches[index - 1].end() if index else 0
        next_start = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        if name == "cover":
            source = markdown[: match.start()] + "\n" + markdown[match.end() : next_start]
        else:
            source = markdown[previous_end : match.start()]
        source = builder.PLACEHOLDER_RE.sub(" ", source)
        source = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", source)
        contexts[name] = re.sub(r"\s+", " ", source).strip()
    return contexts


def _visual_asset_fingerprint(spec: Any, job_dir: Path) -> str | None:
    if not isinstance(spec, dict):
        return None
    try:
        if str(spec.get("path", "")).strip():
            raw_path = Path(str(spec["path"]))
            path = raw_path if raw_path.is_absolute() else (job_dir / raw_path).resolve()
            return file_sha256(path) if path.is_file() else None
        if str(spec.get("data_uri", "")).strip():
            payload, _mime_type = builder.decode_data_uri(str(spec["data_uri"]))
            return hashlib.sha256(payload).hexdigest()
        if str(spec.get("base64", "")).strip():
            payload = base64.b64decode(str(spec["base64"]), validate=True)
            return hashlib.sha256(payload).hexdigest() if payload else None
        if str(spec.get("url", "")).strip():
            return hashlib.sha256(("url:" + str(spec["url"]).strip()).encode("utf-8")).hexdigest()
    except (OSError, ValueError, TypeError, binascii.Error):
        return None
    return None


def inspect_visuals(markdown, visuals, *, job_dir, baselines=None):
    baselines = baselines if isinstance(baselines, dict) else {}
    stale: list[str] = []
    missing: list[str] = []
    updated: dict[str, dict[str, str | None]] = {}
    contexts = _visual_source_contexts(str(markdown or ""))
    if not isinstance(visuals, dict):
        return {
            "state": "failed",
            "staleVisuals": [],
            "missingVisuals": [],
            "baselines": {},
            "error": "job visuals must be an object",
        }
    article_fallback = re.sub(r"\s+", " ", str(markdown or "")).strip()
    for raw_name, spec in visuals.items():
        name = str(raw_name)
        source_context = contexts.get(name)
        if source_context is None and name == "cover":
            source_context = article_fallback[:800]
        source = source_context or f"visual:{name}"
        source_fingerprint = hashlib.sha256(source.encode("utf-8")).hexdigest()
        asset_fingerprint = _visual_asset_fingerprint(spec, Path(job_dir))
        old = baselines.get(name, {})
        old = old if isinstance(old, dict) else {}
        if asset_fingerprint is None:
            missing.append(name)
            if old.get("sourceFingerprint") or old.get("assetFingerprint"):
                updated[name] = {
                    "sourceFingerprint": old.get("sourceFingerprint"),
                    "assetFingerprint": old.get("assetFingerprint"),
                }
                continue
        elif (
            old.get("sourceFingerprint")
            and old.get("sourceFingerprint") != source_fingerprint
            and old.get("assetFingerprint") == asset_fingerprint
        ):
            stale.append(name)
            updated[name] = {
                "sourceFingerprint": old.get("sourceFingerprint"),
                "assetFingerprint": old.get("assetFingerprint"),
            }
            continue
        updated[name] = {
            "sourceFingerprint": source_fingerprint,
            "assetFingerprint": asset_fingerprint,
        }
    state = "missing" if missing else ("stale" if stale else "ready")
    return {
        "state": state,
        "staleVisuals": stale,
        "missingVisuals": missing,
        "baselines": updated,
    }


def is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def restore_visual_placeholders(markdown: str, job: dict[str, Any], html_path: Path) -> str:
    restored = markdown
    html_path = html_path.resolve()
    for name, spec in (job.get("visuals") or {}).items():
        if not isinstance(spec, dict) or not str(spec.get("path", "")).strip():
            continue
        raw_path = Path(str(spec["path"]))
        asset_path = (raw_path if raw_path.is_absolute() else (html_path.parent / raw_path)).resolve()
        relative_path = Path(os.path.relpath(asset_path, start=html_path.parent)).as_posix()
        candidates = {relative_path, str(asset_path), asset_path.as_uri()}
        placeholder = f"{{{{visual:{name}}}}}"
        for candidate in candidates:
            restored = restored.replace(f"]({candidate})", f"]({placeholder})")
            restored = restored.replace(f"](<{candidate}>)", f"]({placeholder})")
    return restored


def replace_default_workbench_state(html_text: str, state: dict[str, str]) -> str:
    payload = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    replacement = f"const DEFAULT_WORKBENCH_STATE = {payload};"
    if DEFAULT_STATE_RE.search(html_text):
        return DEFAULT_STATE_RE.sub(lambda _match: replacement, html_text, count=1)
    return html_text


class RevisionConflict(Exception):
    def __init__(self, current_status: dict[str, Any]):
        self.current_status = current_status


class RecoveryRequired(Exception):
    def __init__(self, current_status: dict[str, Any]):
        self.current_status = current_status


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_allowed_host(host: str, port: int) -> bool:
    normalized = host.strip().lower()
    return normalized in (f"localhost:{port}", f"127.0.0.1:{port}")


def validate_pasted_image(payload: bytes, mime_type: str) -> str:
    extension = ALLOWED_PASTED_IMAGE_TYPES.get(mime_type)
    if extension is None:
        raise ValueError("unsupported image type; use PNG, JPEG, WebP, or GIF")
    if not payload:
        raise ValueError("pasted image is empty")
    limit = GIF_MAX_BYTES if mime_type == "image/gif" else MAX_ASSET_BYTES
    if len(payload) > limit:
        raise ValueError("pasted image exceeds the 10 MB limit")

    signatures = {
        "image/png": payload.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": payload.startswith(b"\xff\xd8\xff"),
        "image/gif": payload.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": len(payload) >= 12
        and payload.startswith(b"RIFF")
        and payload[8:12] == b"WEBP",
    }
    if not signatures[mime_type]:
        raise ValueError("pasted image content does not match its MIME type")
    return extension


def manifest_refresh_metadata(manifest: dict[str, Any]) -> dict[str, Any]:
    compact = manifest.get("workbench_refresh")
    source = compact if isinstance(compact, dict) else manifest
    metadata: dict[str, Any] = {}
    for key in ("article_slug", "author", "env_file", "workbench_html"):
        if key in source:
            metadata[key] = source[key]
    account = source.get("account")
    if isinstance(account, dict):
        metadata["account"] = {
            key: account[key]
            for key in ("selector", "alias", "name")
            if key in account
        }
    preview = source.get("preview")
    if isinstance(preview, dict) and "account" in preview:
        metadata["preview"] = {"account": preview["account"]}
    return metadata


def load_manifest_refresh_metadata(path: Path, *, require_owner: bool = False) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        prefix = handle.read(MANIFEST_METADATA_READ_CHARS)
    match = COMPACT_MANIFEST_HEADER_RE.match(prefix)
    if match:
        try:
            compact, _end = json.JSONDecoder().raw_decode(prefix[match.end() :].lstrip())
        except json.JSONDecodeError:
            compact = None
        if isinstance(compact, dict) and (not require_owner or "workbench_html" in compact):
            return manifest_refresh_metadata({"workbench_refresh": compact})
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("publish manifest must be a JSON object")
    metadata = manifest_refresh_metadata(manifest)
    if "workbench_html" in manifest:
        metadata["workbench_html"] = manifest["workbench_html"]
    return metadata


class WorkbenchDocument:
    def __init__(self, html_path: Path, workspace: Path):
        self.workspace = workspace.resolve()
        self.html_path = html_path.resolve()
        if not is_relative_to(self.html_path, self.workspace):
            raise ValueError("Workbench HTML must be inside the workspace.")
        if not self.html_path.exists():
            raise ValueError(f"Workbench HTML does not exist: {self.html_path}")
        self.markdown_path = self.html_path.with_suffix(".md").resolve()
        self.job_path = builder.companion_job_path(self.html_path, self.workspace).resolve()
        self.clipboard_path = builder.clipboard_assets_path(self.html_path)
        self.manifest_path = self.html_path.with_suffix(".publish-manifest.json").resolve()
        for path in (self.markdown_path, self.job_path, self.manifest_path):
            if not is_relative_to(path, self.workspace):
                raise ValueError(f"Workbench companion path escapes the workspace: {path}")
        self.image_dir = (self.workspace / "image" / self.html_path.stem).resolve()
        if not is_relative_to(self.image_dir, self.workspace):
            raise ValueError("Workbench image directory must be inside the workspace.")
        self.support_dir = (self.html_path.parent / "support").resolve()
        if not is_relative_to(self.support_dir, self.workspace):
            raise ValueError("Workbench support directory must be inside the workspace.")
        self.transaction_root = (self.support_dir / ".txn").resolve()
        if not is_relative_to(self.transaction_root, self.support_dir):
            raise ValueError("Workbench transaction directory must be inside support/.")
        self.sidecar = self.support_dir / (self.html_path.stem + ".workbench-state.json")
        self.journal = self.support_dir / (self.html_path.stem + ".transaction.json")
        self._allowed_transaction_targets = frozenset(
            (self.html_path, self.markdown_path, self.job_path, self.clipboard_path)
        )
        self._manifest_enabled = self.manifest_path.exists()
        self._manifest_meta: dict[str, Any] = {}
        if self._manifest_enabled:
            try:
                self._manifest_meta = load_manifest_refresh_metadata(self.manifest_path, require_owner=True)
                if not self._owns_manifest(self._manifest_meta):
                    self._manifest_enabled = False
                    self._manifest_meta = {}
            except (OSError, ValueError, json.JSONDecodeError):
                self._manifest_meta = {}
        self._lock = threading.RLock()
        self._guard_depth = 0
        self.document_id = hashlib.sha256(str(self.html_path).encode()).hexdigest()
        self.document_path = "/" + self.html_path.relative_to(self.workspace).as_posix()
        self.token = secrets.token_urlsafe(32)
        self._manifest_thread = None
        self._manifest_pending = None
        self._closed = False
        with self._guard():
            self._state = self._load_state()
            self._refresh_source_baseline()
            self._prune_job_snapshots()
            self._refresh_assets_from_job()
            self._resume_pending_manifest_refresh()

    def _owns_manifest(self, metadata: dict[str, Any]) -> bool:
        owner = metadata.get("workbench_html")
        return not owner or Path(owner).resolve() == self.html_path

    def upload_asset(self, payload: dict[str, Any]) -> dict[str, Any]:
        mime_type = str(payload.get("mimeType") or "").strip().lower()
        encoded = payload.get("base64")
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("base64 image data is required")
        try:
            image_bytes = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("invalid base64 image data") from exc
        extension = validate_pasted_image(image_bytes, mime_type)

        with self._guard():
            if self._state.get("recovery_required"):
                raise RecoveryRequired(self.status())
            self.image_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            for _attempt in range(20):
                filename = f"pasted-{timestamp}-{secrets.token_hex(4)}{extension}"
                image_path = (self.image_dir / filename).resolve()
                if not is_relative_to(image_path, self.image_dir):
                    raise ValueError("pasted image path escapes the article image directory")
                if not image_path.exists():
                    break
            else:
                raise OSError("could not allocate a unique pasted image filename")
            atomic_write_bytes(image_path, image_bytes)

        markdown_path = Path(
            os.path.relpath(image_path, start=self.html_path.parent)
        ).as_posix()
        url_path = "/" + quote(
            image_path.relative_to(self.workspace).as_posix(), safe="/"
        )
        return {
            "saved": True,
            "filename": filename,
            "mimeType": mime_type,
            "bytes": len(image_bytes),
            "markdownPath": markdown_path,
            "url": url_path,
        }

    def _default_state(self) -> dict[str, Any]:
        manifest_state = "ready" if self._manifest_enabled else "not_configured"
        return {
            "coreRevision": 0,
            "manifest": {"state": manifest_state, "targetRevision": 0},
            "assets": {
                "state": "ready",
                "staleVisuals": [],
                "missingVisuals": [],
                "baselines": {},
            },
        }

    def _normalize_state(self, state: dict[str, Any]) -> dict[str, Any]:
        normalized = self._default_state()
        normalized.update(state)
        core_revision = normalized.get("coreRevision", 0)
        if isinstance(core_revision, bool):
            raise ValueError("coreRevision must be a non-negative integer")
        normalized["coreRevision"] = int(core_revision)
        if normalized["coreRevision"] < 0:
            raise ValueError("coreRevision must be a non-negative integer")

        manifest = normalized.get("manifest")
        manifest = dict(manifest) if isinstance(manifest, dict) else {}
        manifest["state"] = str(
            manifest.get("state")
            or ("ready" if self._manifest_enabled else "not_configured")
        )
        if not self._manifest_enabled:
            manifest["state"] = "not_configured"
        try:
            manifest["targetRevision"] = int(
                manifest.get("targetRevision", normalized["coreRevision"])
            )
        except (TypeError, ValueError):
            manifest["targetRevision"] = normalized["coreRevision"]
        normalized["manifest"] = manifest

        assets = normalized.get("assets")
        assets = dict(assets) if isinstance(assets, dict) else {}
        assets["state"] = str(assets.get("state") or "ready")
        for key in ("staleVisuals", "missingVisuals"):
            values = assets.get(key, [])
            assets[key] = [str(value) for value in values] if isinstance(values, list) else []
        if not isinstance(assets.get("baselines"), dict):
            assets["baselines"] = {}
        normalized["assets"] = assets
        return normalized

    def _read_sidecar(self) -> dict[str, Any]:
        if not self.sidecar.exists():
            return self._default_state()
        data = json.loads(self.sidecar.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("workbench state must be a JSON object")
        return self._normalize_state(data)

    def _write_state(self, state: dict[str, Any]) -> None:
        atomic_write_text(
            self.sidecar,
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        )

    def _recovery_state(self, error: Exception | str) -> dict[str, Any]:
        try:
            state = self._read_sidecar()
        except (OSError, ValueError, json.JSONDecodeError):
            state = self._default_state()
        state["recovery_required"] = True
        state["recovery_error"] = str(error)[:300]
        return state

    def _validate_journal_entries(
        self, raw_entries: Any
    ) -> list[tuple[Path, Path, str]]:
        if not isinstance(raw_entries, list) or not raw_entries:
            raise ValueError("transaction journal has no file entries")
        validated: list[tuple[Path, Path, str]] = []
        seen_targets: set[Path] = set()
        for entry in raw_entries:
            if not isinstance(entry, dict):
                raise ValueError("transaction entry must be an object")
            if set(entry) != {"target", "staged", "hash"}:
                raise ValueError("transaction entry keys must be target/staged/hash")
            raw_target = entry.get("target")
            raw_staged = entry.get("staged")
            expected_hash = entry.get("hash")
            if not all(isinstance(value, str) for value in (raw_target, raw_staged, expected_hash)):
                raise ValueError("transaction entry fields must be strings")
            if not Path(raw_target).is_absolute() or not Path(raw_staged).is_absolute():
                raise ValueError("transaction paths must be absolute")
            target = Path(raw_target).resolve()
            staged = Path(raw_staged).resolve()
            if target not in self._allowed_transaction_targets:
                raise ValueError(f"transaction target is not allowed: {target}")
            if target in seen_targets:
                raise ValueError(f"duplicate transaction target: {target}")
            if not is_relative_to(staged, self.transaction_root) or staged == self.transaction_root:
                raise ValueError("staged transaction file escapes support/.txn")
            if staged.name != target.name:
                raise ValueError("staged transaction filename does not match its target")
            if not SHA256_RE.fullmatch(expected_hash):
                raise ValueError("transaction hash must be lowercase SHA-256")
            seen_targets.add(target)
            validated.append((target, staged, expected_hash))
        target_set = frozenset(seen_targets)
        valid_target_sets = {
            frozenset({self.html_path}),
            frozenset({self.html_path, self.markdown_path, self.job_path}),
            self._allowed_transaction_targets,
        }
        if target_set not in valid_target_sets:
            raise ValueError("transaction target set is incomplete or unsupported")
        return validated

    def _cleanup_empty_transaction_dirs(self, paths: list[Path]) -> None:
        for path in sorted({item.parent for item in paths}, key=lambda item: len(item.parts), reverse=True):
            current = path
            while is_relative_to(current, self.transaction_root):
                try:
                    current.rmdir()
                except OSError:
                    break
                if current == self.transaction_root:
                    break
                current = current.parent

    def _load_state(self) -> dict[str, Any]:
        if not self.journal.exists():
            try:
                return self._read_sidecar()
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                return self._recovery_state(exc)

        try:
            journal_data = json.loads(self.journal.read_text(encoding="utf-8"))
            if not isinstance(journal_data, dict):
                raise ValueError("transaction journal must be a JSON object")
            if set(journal_data) != {"version", "revision", "files"}:
                raise ValueError("transaction journal keys must be version/revision/files")
            if journal_data.get("version") != 1:
                raise ValueError("unsupported transaction journal version")
            entries = self._validate_journal_entries(journal_data.get("files"))
            raw_revision = journal_data.get("revision")
            if isinstance(raw_revision, bool) or not isinstance(raw_revision, int):
                raise ValueError("transaction revision must be an integer")
            revision = raw_revision
            if revision < 1:
                raise ValueError("transaction revision must be positive")

            sidecar_valid = self.sidecar.exists()
            try:
                state = self._read_sidecar()
            except (OSError, ValueError, json.JSONDecodeError):
                state = self._default_state()
                sidecar_valid = False
            current_revision = int(state.get("coreRevision", 0))
            if sidecar_valid and revision not in {current_revision, current_revision + 1}:
                raise ValueError(
                    "transaction revision is stale or skips the current workbench revision"
                )
            if sidecar_valid and revision == current_revision:
                for target, _staged, expected_hash in entries:
                    if not target.is_file() or file_sha256(target) != expected_hash:
                        raise ValueError(
                            "recorded transaction revision does not match committed files"
                        )

            for target, staged, expected_hash in entries:
                if target.is_file() and file_sha256(target) == expected_hash:
                    if staged.exists():
                        staged.unlink()
                    continue
                if not staged.is_file():
                    raise ValueError(f"staged transaction file is missing: {staged}")
                if file_sha256(staged) != expected_hash:
                    raise ValueError(f"staged transaction hash mismatch: {staged}")
                atomic_replace(staged, target, preserve_target_mode=True)

            # The journal is authoritative for the committed file set and can
            # rebuild a damaged status sidecar after every file hash is checked.
            state["coreRevision"] = revision
            state.pop("recovery_required", None)
            state.pop("recovery_error", None)
            state["manifest"] = {
                "state": "pending" if self._manifest_enabled else "not_configured",
                "targetRevision": revision,
            }
            state["sourceFiles"] = self._source_file_snapshot()
            self._write_state(state)
            self.journal.unlink()
            fsync_directory(self.support_dir)
            self._cleanup_empty_transaction_dirs([entry[1] for entry in entries])
            return state
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return self._recovery_state(exc)

    @contextmanager
    def _guard(self):
        """Serialize document transactions across threads and server processes."""
        with self._lock:
            if self._guard_depth:
                yield
                return
            self.support_dir.mkdir(parents=True, exist_ok=True)
            lock_path = self.sidecar.with_suffix(".lock")
            with locked_file(lock_path):
                self._guard_depth = 1
                try:
                    if hasattr(self, "_state"):
                        self._state = self._load_state()
                        self._refresh_source_baseline()
                    yield
                finally:
                    self._guard_depth = 0

    def content_fingerprint(self) -> str:
        source = self.html_path.read_text(encoding="utf-8")
        try:
            markdown = str(builder.read_bootstrap(source).get("markdown", ""))
        except ValueError:
            # Older workbenches have JavaScript template literals instead of JSON.
            markdown = self.markdown_path.read_text(encoding="utf-8") if self.markdown_path.is_file() else source
        return hashlib.sha256(markdown.encode()).hexdigest()

    def _source_file_snapshot(self) -> dict[str, str | None]:
        """Track each representation independently; source and rendered text differ."""
        html_source = self.html_path.read_text(encoding="utf-8")
        rendered_source = html_source
        package_source = html_source
        if builder.BOOTSTRAP_RE.search(html_source):
            try:
                bootstrap = builder.read_bootstrap(html_source)
                rendered_source = str(bootstrap.get("markdown", ""))
                package_source = json.dumps(
                    {key: value for key, value in bootstrap.items() if key not in {
                        "platformImageUrls", "platformImageSource", "documentId", "documentPath",
                        "baseRevision", "baseFingerprint",
                    }},
                    ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                )
            except ValueError:
                pass
        return {
            "htmlMarkdown": hashlib.sha256(rendered_source.encode("utf-8")).hexdigest(),
            "htmlPackage": hashlib.sha256(package_source.encode("utf-8")).hexdigest(),
            "markdown": file_sha256(self.markdown_path) if self.markdown_path.is_file() else None,
            "job": file_sha256(self.job_path) if self.job_path.is_file() else None,
        }

    def _packaged_source_hash(self) -> str | None:
        if self.job_path.is_file():
            try:
                job = json.loads(self.job_path.read_text(encoding="utf-8"))
                source = job.get("source_markdown") if isinstance(job, dict) else None
                if isinstance(source, dict) and isinstance(source.get("path"), str):
                    source_path = Path(source["path"])
                    if not source_path.is_absolute():
                        source_path = self.job_path.parent / source_path
                    expected = source.get("sha256")
                    if (
                        source_path.resolve() == self.markdown_path
                        and isinstance(expected, str)
                        and SHA256_RE.fullmatch(expected)
                    ):
                        return expected
            except (OSError, ValueError, TypeError):
                pass
        return None

    def _refresh_source_baseline(self) -> None:
        if self._state.get("recovery_required"):
            return
        current = self._source_file_snapshot()
        baseline = self._state.get("sourceFiles")
        if isinstance(baseline, dict) and baseline.get("htmlPackage") == current["htmlPackage"]:
            return
        # A rebuilt HTML article/presentation establishes a new package; receipt
        # metadata is excluded above and must never authorize a companion edit.
        # Legacy packages can contain original/focused/placeholder representations,
        # so do not compare those Markdown strings with one another.
        expected_source = self._packaged_source_hash()
        actual_source = current["markdown"]
        source_verified = expected_source is not None and expected_source == actual_source
        if (
            isinstance(baseline, dict)
            and baseline.get("htmlMarkdown") == current["htmlMarkdown"]
            and baseline.get("markdown") != current["markdown"]
            and not source_verified
        ):
            # A presentation-only rebuild cannot explain a changed source file
            # unless the package explicitly records that exact source snapshot.
            return
        if expected_source is not None and not source_verified:
            current["markdown"] = expected_source
        self._state["sourceFiles"] = current
        self._persist()

    def _source_conflict_files(self) -> list[str]:
        baseline = self._state.get("sourceFiles")
        if not isinstance(baseline, dict):
            return []
        current = self._source_file_snapshot()
        conflicts = [
            path.relative_to(self.workspace).as_posix()
            for key, path in (("markdown", self.markdown_path), ("job", self.job_path))
            if baseline.get(key) != current[key]
        ]
        # A job changed after packaging must remain blocked, even on first open
        # or when an unrelated HTML change establishes a new baseline.
        html_source = self.html_path.read_text(encoding="utf-8")
        bootstrap = builder.read_bootstrap(html_source) if builder.BOOTSTRAP_RE.search(html_source) else {}
        expected_job = bootstrap.get("sourceJobFingerprint")
        if expected_job is not None and (self.job_path.exists() or baseline.get("job") is not None):
            try:
                job = json.loads(self.job_path.read_text(encoding="utf-8"))
                matches = isinstance(job, dict) and builder.job_fingerprint(job) == expected_job
            except (OSError, ValueError):
                matches = False
            job_name = self.job_path.relative_to(self.workspace).as_posix()
            if not matches and job_name not in conflicts:
                conflicts.append(job_name)
        return conflicts

    def _assert_source_files_current(self) -> None:
        if self._source_conflict_files():
            status = self.status()
            status.update(saved=False, error="article source files changed externally; rebuild the workbench from the latest Markdown")
            raise RevisionConflict(status)

    def status(self) -> dict[str, Any]:
        with self._guard():
            out = dict(self._state)
            out.setdefault("coreRevision", 0)
            out.update(available=True, token=self.token, documentId=self.document_id,
                       documentPath=self.document_path, contentFingerprint=self.content_fingerprint())
            source_conflicts = self._source_conflict_files()
            out.update(sourceConflict=bool(source_conflicts), sourceConflictFiles=source_conflicts)
            return out

    def allows_video(self, target: Path) -> bool:
        if not target.is_relative_to(self.image_dir):
            return False
        with self._guard():
            source = self.html_path.read_text(encoding="utf-8")
            markdown = builder.read_bootstrap(source)["markdown"]
            return video_url(self.html_path, target) in preview_videos(self.html_path, markdown).values()

    def served_html(self) -> bytes:
        with self._guard():
            source = self.html_path.read_text(encoding="utf-8")
            urls, receipt = [], ""
            if self.job_path.is_file():
                job = json.loads(self.job_path.read_text(encoding="utf-8"))
                urls, receipt = builder.discover_platform_image_urls(job, self.job_path)
            markdown = builder.read_bootstrap(source)["markdown"]
            source = builder.replace_bootstrap(source, {
                "previewVideos": preview_videos(self.html_path, markdown) or None,
                "platformImageUrls": urls, "platformImageSource": receipt,
                "documentId": self.document_id, "documentPath": self.document_path,
                "baseRevision": self._state.get("coreRevision", 0),
                "baseFingerprint": self.content_fingerprint(),
            })
            return source.encode("utf-8")

    def _persist(self) -> None:
        self._write_state(self._state)

    def _prune_job_snapshots(self) -> None:
        snapshots: list[tuple[int, Path]] = []
        pattern = re.compile(rf"^{re.escape(self.html_path.stem)}\.job\.r(\d+)\.json$")
        if not self.support_dir.exists():
            return
        for path in self.support_dir.glob(f"{self.html_path.stem}.job.r*.json"):
            match = pattern.fullmatch(path.name)
            if match:
                snapshots.append((int(match.group(1)), path))
        snapshots.sort(reverse=True)
        for _, path in snapshots[SNAPSHOT_RETENTION:]:
            path.unlink(missing_ok=True)

    def _refresh_assets_from_job(self) -> None:
        if self._state.get("recovery_required") or not self.job_path.is_file():
            return
        try:
            job = json.loads(self.job_path.read_text(encoding="utf-8"))
            if not isinstance(job, dict):
                raise ValueError("rendered job must be a JSON object")
            markdown = str(job.get("article_markdown", ""))
            assets = inspect_visuals(
                markdown,
                job.get("visuals", {}),
                job_dir=self.job_path.parent,
                baselines=(self._state.get("assets") or {}).get("baselines", {}),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            assets = {
                "state": "failed",
                "staleVisuals": [],
                "missingVisuals": [],
                "baselines": {},
                "error": str(exc)[:240],
            }
        self._state["assets"] = assets
        source_state = self._state.get("source_state")
        source_state = dict(source_state) if isinstance(source_state, dict) else {}
        source_state.update(
            {
                "core_revision": int(self._state.get("coreRevision", 0)),
                "asset_state": assets["state"],
                "stale_visuals": assets.get("staleVisuals", []),
                "missing_visuals": assets.get("missingVisuals", []),
            }
        )
        self._state["source_state"] = source_state
        self._persist()

    def _manifest_snapshot_text(self, job_text: str) -> str:
        job = json.loads(job_text)
        if not isinstance(job, dict):
            raise ValueError("rendered job must be a JSON object")
        visuals = job.get("visuals", {}) or {}
        if not isinstance(visuals, dict):
            raise ValueError("rendered job visuals must be an object")
        for spec in visuals.values():
            if not isinstance(spec, dict) or not str(spec.get("path", "")).strip():
                continue
            raw_path = Path(str(spec["path"]))
            if not raw_path.is_absolute():
                spec["path"] = str((self.job_path.parent / raw_path).resolve())
        return json.dumps(job, ensure_ascii=False, indent=2) + "\n"

    def _manifest_refresh_request(
        self,
        revision: int,
        snapshot: Path,
        source_state: dict[str, Any] | None,
    ) -> ManifestRefreshRequest:
        meta = self._manifest_meta
        if meta.get("env_file"):
            env_file = Path(meta["env_file"]).expanduser()
        else:
            env_file = account_config.workspace_publisher_env(self.html_path) or DEFAULT_ENV_FILE
        if not env_file.is_absolute():
            env_file = (self.html_path.parent / env_file).resolve()
        account_meta = meta.get("account") if isinstance(meta.get("account"), dict) else None
        account: str | None = None
        if account_meta is not None:
            account = str(account_meta.get("selector") or account_meta.get("alias") or "default")
        preview_meta = meta.get("preview") if isinstance(meta.get("preview"), dict) else {}
        return ManifestRefreshRequest(
            revision=revision,
            job_snapshot=snapshot,
            manifest_path=self.manifest_path,
            article_slug=str(meta.get("article_slug") or self.html_path.stem),
            env_file=env_file,
            account_selector=account,
            author=str(meta.get("author") or "").strip(),
            preview_account=str(preview_meta.get("account") or "").strip(),
            source_state=source_state,
        )

    def _resume_pending_manifest_refresh(self) -> None:
        manifest = self._state.get("manifest")
        if (
            not self._manifest_enabled
            or not isinstance(manifest, dict)
            or manifest.get("state") != "pending"
        ):
            return
        revision = int(self._state.get("coreRevision", 0))
        if revision < 1 or not self.job_path.is_file():
            manifest.update(
                {
                    "state": "failed",
                    "targetRevision": revision,
                    "error": "cannot resume manifest refresh without a committed rendered job",
                }
            )
            self._persist()
            return
        self.support_dir.mkdir(parents=True, exist_ok=True)
        snapshot = self.support_dir / f"{self.html_path.stem}.job.r{revision}.json"
        try:
            atomic_write_text(
                snapshot,
                self._manifest_snapshot_text(
                    self.job_path.read_text(encoding="utf-8")
                ),
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            manifest.update(
                {
                    "state": "failed",
                    "targetRevision": revision,
                    "error": f"cannot prepare manifest snapshot: {exc}"[:240],
                }
            )
            self._persist()
            return
        request = self._manifest_refresh_request(
            revision,
            snapshot,
            self._state.get("source_state"),
        )
        with self._guard():
            self._queue_manifest_refresh(request)

    def _refresh_manifest(self, req: ManifestRefreshRequest) -> tuple[bool, str]:
        if self._closed: return False, 'closed'
        if not req.job_snapshot.exists() or not req.env_file:
            with self._guard():
                if req.revision != self._state.get("coreRevision"):
                    return False, "stale-candidate"
                self._state['manifest']={
                    'state':'failed',
                    'targetRevision':req.revision,
                    'error':'manifest refresh input is missing',
                }
                self._persist()
            return False, "missing-input"
        # Render into a revision-specific candidate; never let an old worker
        # overwrite the public manifest while a newer save is committed.
        candidate = req.manifest_path.with_name(req.manifest_path.name + f".r{req.revision}.{self.token[:12]}.candidate")
        command = [
            sys.executable,
            str(MAKE_MANIFEST),
            str(req.job_snapshot), str(candidate),
            "--source-directory", str(self.job_path.parent),
            "--live-job", str(self.job_path),
            "--workbench-html",
            str(self.html_path),
            "--env-file",
            str(req.env_file),
        ]
        if req.article_slug: command += ["--article-slug", req.article_slug]
        if req.account_selector: command += ["--account", req.account_selector]
        if req.author: command += ["--author", req.author]
        if req.preview_account: command += ["--preview-account", req.preview_account]
        if req.source_state:
            source_state = dict(req.source_state)
            source_state["manifest_revision"] = req.revision
            command += [
                "--source-state-json",
                json.dumps(source_state, ensure_ascii=False, separators=(",", ":")),
            ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        if result.returncode == 0:
            with self._guard():
                if self._closed or req.revision != self._state.get('coreRevision'):
                    candidate.unlink(missing_ok=True)
                    return False, 'stale-candidate'
                try:
                    if not candidate.is_file() or candidate.stat().st_size <= 0:
                        raise ValueError("manifest helper did not produce a candidate")
                    if req.manifest_path.exists() and not self._owns_manifest(
                        load_manifest_refresh_metadata(req.manifest_path, require_owner=True)
                    ):
                        candidate.unlink(missing_ok=True)
                        raise ValueError("Refusing to overwrite another workbench's manifest")
                    atomic_replace(
                        candidate,
                        req.manifest_path,
                        preserve_target_mode=True,
                    )
                except Exception as exc:
                    candidate.unlink(missing_ok=True)
                    self._state['manifest']={'state':'failed','targetRevision':req.revision,'error':str(exc)[:240]}; self._persist()
                    return False, 'candidate-invalid'
                self._state['manifest']={'state':'ready','targetRevision':req.revision}; self._persist()
            return True, "ok"
        candidate.unlink(missing_ok=True)
        message = (result.stderr or result.stdout or "manifest refresh failed").strip().splitlines()[-1]
        with self._guard():
            if req.revision != self._state.get("coreRevision"):
                return False, "stale-candidate"
            self._state['manifest']={'state':'failed','targetRevision':req.revision,'error':message[:240]}; self._persist()
        return False, message[:240]

    def _queue_manifest_refresh(self, request: ManifestRefreshRequest) -> None:
        """Queue the newest manifest refresh. Caller must hold ``self._lock``."""
        self._manifest_pending = request
        if self._manifest_thread is not None:
            return

        def worker() -> None:
            while True:
                with self._guard():
                    current = self._manifest_pending
                    self._manifest_pending = None
                    if current is None:
                        self._manifest_thread = None
                        break
                try:
                    self._refresh_manifest(current)
                except Exception as exc:
                    # A timeout or local process failure must not strand the
                    # worker handle and prevent future saves from retrying.
                    current.manifest_path.with_name(
                        current.manifest_path.name + f".r{current.revision}.{self.token[:12]}.candidate"
                    ).unlink(missing_ok=True)
                    with self._guard():
                        if (
                            not self._closed
                            and current.revision == self._state.get("coreRevision")
                        ):
                            self._state["manifest"] = {
                                "state": "failed",
                                "targetRevision": current.revision,
                                "error": f"{type(exc).__name__}: {exc}"[:240],
                            }
                            try:
                                self._persist()
                            except OSError:
                                pass
            self._prune_job_snapshots()

        self._manifest_thread = threading.Thread(target=worker, daemon=True)
        self._manifest_thread.start()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        save_started = time.perf_counter()
        markdown = payload.get("markdown")
        if not isinstance(markdown, str):
            raise ValueError("markdown must be a string")
        if len(markdown.encode("utf-8")) > MAX_REQUEST_BYTES:
            raise ValueError("markdown is too large")
        platform_mode = str(payload.get("platformMode") or "wechat")
        if platform_mode not in {"wechat", "toutiao", "xiaohongshu"}:
            platform_mode = "wechat"
        state = {
            "platformMode": platform_mode,
            "themeColor": str(payload.get("themeColor") or "#17b394"),
            "fontSize": str(payload.get("fontSize") or "16"),
            "fontFamily": str(payload.get("fontFamily") or "-apple-system, BlinkMacSystemFont, sans-serif"),
        }

        with self._guard():
            if self._state.get("recovery_required"):
                raise RecoveryRequired(self.status())
            if self._closed:
                raise ValueError("document is closed")
            self._assert_source_files_current()
            if payload.get("documentId", self.document_id) != self.document_id:
                raise ValueError("save belongs to a different article")
            if payload.get("baseFingerprint", self.content_fingerprint()) != self.content_fingerprint():
                raise RevisionConflict(self.status())
            current_revision = int(self._state.get("coreRevision", 0))
            base = payload.get("baseRevision", current_revision)
            if int(base) != current_revision:
                raise RevisionConflict(self.status())
            html_text = self.html_path.read_text(encoding="utf-8")
            try:
                bootstrap_matches = list(builder.BOOTSTRAP_RE.finditer(html_text))
                if len(bootstrap_matches) > 1:
                    raise ValueError("duplicate wechat-bootstrap nodes")
                if bootstrap_matches:
                    updated_html = builder.replace_bootstrap(
                        html_text, {
                            "markdown": markdown,
                            "workbenchState": state,
                            "previewVideos": preview_videos(self.html_path, markdown) or None,
                        }
                    )
                else:
                    updated_html = builder.replace_default_markdown(html_text, markdown)
                    updated_html = replace_default_workbench_state(updated_html, state)
            except (ValueError, json.JSONDecodeError):
                updated_html = builder.replace_default_markdown(html_text, markdown)
                updated_html = replace_default_workbench_state(updated_html, state)
            updated_html, canonical_title = builder.replace_workbench_title(updated_html, markdown)

            source_markdown = markdown
            job: dict[str, Any] | None = None
            assets = self._state.get("assets", self._default_state()["assets"])
            source_state = self._state.get("source_state")
            if self.job_path.exists():
                job = json.loads(self.job_path.read_text(encoding="utf-8"))
                if not isinstance(job, dict):
                    raise ValueError("rendered job must be a JSON object")
                source_markdown = restore_visual_placeholders(markdown, job, self.html_path)
                job["article_markdown"] = source_markdown
                disk_markdown = builder.with_original_header(source_markdown, self.markdown_path)
                job["source_markdown"] = {
                    "path": str(self.markdown_path),
                    "sha256": hashlib.sha256(disk_markdown.encode("utf-8")).hexdigest(),
                }
                updated_html = builder.replace_bootstrap(updated_html, {"sourceMarkdown": job["source_markdown"]})
                job["page_title"] = canonical_title
                job["brand_title"] = f"{canonical_title}工作台" if canonical_title else "未命名文章工作台"
                job["theme_color"] = state["themeColor"]
                updated_html = builder.replace_bootstrap(
                    updated_html, {"sourceJobFingerprint": builder.job_fingerprint(job)}
                )
                assets = inspect_visuals(
                    source_markdown,
                    job.get("visuals", {}),
                    job_dir=self.job_path.parent,
                    baselines=assets.get("baselines", {}),
                )
                source_state = {
                    "core_revision": current_revision + 1,
                    "asset_state": assets["state"],
                    "stale_visuals": assets.get("staleVisuals", []),
                    "missing_visuals": assets.get("missingVisuals", []),
                }

            files: dict[Path, str] = {self.html_path: updated_html}
            if job is not None:
                files[self.markdown_path] = disk_markdown
                files[self.job_path] = json.dumps(job, ensure_ascii=False, indent=2) + "\n"
                if bootstrap_matches:
                    old = builder.read_bootstrap(html_text)
                    def refs(text: str) -> list[str]:
                        return [builder.image_target(m) for m in builder.image_matches(text)]

                    if refs(markdown) != refs(old["markdown"]) or (
                        old.get("clipboardAssetsScript") and not self.clipboard_path.is_file()
                    ):
                        if self.clipboard_path.is_symlink():
                            raise ValueError("Refusing to replace a symlinked clipboard script")
                        mapping = {
                            name: Path(os.path.relpath(self.job_path.parent / spec["path"], self.html_path.parent)).as_posix()
                            for name, spec in job.get("visuals", {}).items() if spec.get("path")
                        }
                        content = builder.clipboard_assets_text(
                            self.html_path, mapping, job.get("visuals", {}), self.job_path.parent, markdown,
                        )
                        files[self.clipboard_path] = content or "window.WECHAT_CLIPBOARD_IMAGE_DATA = {};\n"
                        files[self.html_path] = builder.replace_bootstrap(updated_html, {
                            "clipboardAssetsScript": self.clipboard_path.name if content else "",
                        })
            files_unchanged = all(
                target.is_file() and target.read_bytes() == value.encode("utf-8")
                for target, value in files.items()
            )
            assets_unchanged = assets == self._state.get("assets")
            if files_unchanged and assets_unchanged:
                return {
                    "saved": True,
                    "unchanged": True,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "html": str(self.html_path),
                    "markdown": str(self.markdown_path) if job is not None else "",
                    "job": str(self.job_path) if job is not None else "",
                    "revision": current_revision,
                    "clientMutationId": payload.get("clientMutationId"),
                    "documentId": self.document_id,
                    "contentFingerprint": hashlib.sha256(markdown.encode()).hexdigest(),
                    "manifest": self._state["manifest"],
                    "assets": self._state["assets"],
                    "duration_ms": round((time.perf_counter() - save_started) * 1000, 2),
                }
            self.support_dir.mkdir(parents=True, exist_ok=True)
            revision = current_revision + 1
            transaction_dir = (self.transaction_root / str(revision)).resolve()
            if not is_relative_to(transaction_dir, self.transaction_root):
                raise ValueError("transaction directory escapes support/.txn")
            transaction_dir.mkdir(parents=True, exist_ok=True)
            entries: list[dict[str, str]] = []
            staged_paths: list[Path] = []
            journal_written = False
            try:
                for target, value in files.items():
                    staged = (transaction_dir / target.name).resolve()
                    if not is_relative_to(staged, self.transaction_root):
                        raise ValueError("staged file escapes support/.txn")
                    atomic_write_text(staged, value)
                    staged_paths.append(staged)
                    entries.append(
                        {
                            "target": str(target),
                            "staged": str(staged),
                            "hash": hashlib.sha256(value.encode("utf-8")).hexdigest(),
                        }
                    )
                # Also check after staging: an editor outside the cooperative
                # file lock may have changed a companion while files were built.
                self._assert_source_files_current()
                atomic_write_text(
                    self.journal,
                    json.dumps(
                        {"version": 1, "revision": revision, "files": entries},
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                )
                journal_written = True
                for entry in entries:
                    atomic_replace(
                        Path(entry["staged"]),
                        Path(entry["target"]),
                        preserve_target_mode=True,
                    )

                if self._manifest_enabled and job is None:
                    manifest_state: dict[str, Any] = {
                        "state": "failed",
                        "targetRevision": revision,
                        "error": "rendered job is missing",
                    }
                else:
                    manifest_state = {
                        "state": "pending" if self._manifest_enabled else "not_configured",
                        "targetRevision": revision,
                    }
                next_state = dict(self._state)
                next_state.update(
                    {
                        "coreRevision": revision,
                        "manifest": manifest_state,
                        "assets": assets,
                        "sourceFiles": self._source_file_snapshot(),
                    }
                )
                if source_state is not None:
                    next_state["source_state"] = source_state
                next_state.pop("recovery_required", None)
                next_state.pop("recovery_error", None)
                self._state = self._normalize_state(next_state)
                self._persist()
                self.journal.unlink()
                fsync_directory(self.support_dir)
                self._cleanup_empty_transaction_dirs(staged_paths)
            except Exception as exc:
                if journal_written:
                    self._state["recovery_required"] = True
                    self._state["recovery_error"] = str(exc)[:300]
                else:
                    for staged in staged_paths:
                        staged.unlink(missing_ok=True)
                    self._cleanup_empty_transaction_dirs(staged_paths)
                raise

            if self._manifest_enabled and job is not None:
                try:
                    snapshot = self.support_dir / f"{self.html_path.stem}.job.r{revision}.json"
                    atomic_write_text(
                        snapshot,
                        self._manifest_snapshot_text(files[self.job_path]),
                    )
                    self._queue_manifest_refresh(
                        self._manifest_refresh_request(revision, snapshot, source_state)
                    )
                except OSError as exc:
                    self._state["manifest"] = {
                        "state": "failed",
                        "targetRevision": revision,
                        "error": str(exc)[:240],
                    }
                    self._persist()

        return {
            "saved": True,
            "unchanged": False,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "html": str(self.html_path),
            "markdown": str(self.markdown_path) if job is not None else "",
            "job": str(self.job_path) if job is not None else "",
            "revision": revision,
            "clientMutationId": payload.get("clientMutationId"),
                    "documentId": self.document_id,
                    "contentFingerprint": hashlib.sha256(markdown.encode()).hexdigest(),
            "manifest": self._state["manifest"],
            "assets": self._state["assets"],
            "duration_ms": round((time.perf_counter() - save_started) * 1000, 2),
        }

    def close(self):
        with self._guard():
            self._closed = True
            self._manifest_pending = None
            thread = self._manifest_thread
        if thread and thread.is_alive():
            thread.join(timeout=1)
