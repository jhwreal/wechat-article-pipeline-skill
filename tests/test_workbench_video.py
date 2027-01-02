from __future__ import annotations

import base64
import functools
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

SCRIPTS = Path(__file__).resolve().parents[1] / "wechat-article-pipeline/scripts"
sys.path.insert(0, str(SCRIPTS))
import build_wechat_article_workbench as builder
import make_video_gif
import package_wechat_article_bundle as bundle
import serve_wechat_workbench as server
from workbench_document import validate_pasted_image
from workbench_video import preview_videos


class WorkbenchVideoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.html = self.root / "files/article.html"
        self.html.parent.mkdir()
        self.folder = self.root / "image/article"
        self.folder.mkdir(parents=True)
        self.gif = self.folder / "战斗.gif"
        self.gif.write_bytes(base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAAh+QQBAAAAACwAAAAAAQABAAACAUQAOw=="))
        self.movie = self.gif.with_suffix(".mp4")
        self.data = b"\x00\x00\x00\x18ftypisom" + bytes(range(128))
        self.movie.write_bytes(self.data)
        self.ref = "../image/article/战斗.gif"
        self.url = "../image/article/%E6%88%98%E6%96%97.mp4"
        self.markdown = f"# 标题\n\n前文\n\n![第一关]({self.ref})\n\n后文"

    def build(self, markdown):
        job = {"article_markdown": markdown, "visuals": {}, "storage_key": "article"}
        job_path = self.html.with_suffix(".job.json")
        job_path.write_text(json.dumps(job))
        self.html.with_suffix(".md").write_text(markdown)
        bundle.render_html(job, job_path, self.html, builder.DEFAULT_TEMPLATE, None)
        doc = server.WorkbenchDocument(self.html, self.root)
        self.addCleanup(doc.close)
        return doc

    def test_preview_and_save_keep_gif_clipboard_and_source(self):
        doc = self.build(self.markdown)
        updated = self.markdown.replace("前文", "修改前文")
        doc.save({"markdown": updated})
        self.assertEqual(self.html.with_suffix(".md").read_text(), updated)
        self.assertEqual(json.loads(doc.job_path.read_text())["article_markdown"], updated)
        for page in (self.html.read_text(), doc.served_html().decode()):
            boot = builder.read_bootstrap(page)
            self.assertEqual(boot["previewVideos"], {self.ref: self.url})
            self.assertEqual(boot["markdown"], updated)
            self.assertEqual(page.count("function mountPreviewVideos("), 1)
            self.assertNotIn(str(self.movie), page)
        self.assertIn("data:image/gif;base64,", doc.clipboard_path.read_text())
        self.assertNotIn(".mp4", doc.clipboard_path.read_text())

    def test_gif_limit_applies_per_file_before_packaging_and_paste(self):
        payload = self.gif.read_bytes()
        with self.gif.open("ab") as stream:
            stream.truncate(10_000_000)
        builder.validate_gif_sizes(self.markdown, {}, self.html.parent, self.html)
        self.assertEqual(validate_pasted_image(self.gif.read_bytes(), "image/gif"), ".gif")
        with self.gif.open("ab") as stream:
            stream.write(b"x")
        with self.assertRaisesRegex(ValueError, "10 MB"):
            validate_pasted_image(self.gif.read_bytes(), "image/gif")
        with self.assertRaisesRegex(ValueError, "10,000,001"):
            builder.write_clipboard_assets(self.html, {}, {}, self.html.parent, self.markdown)
        self.assertFalse(builder.clipboard_assets_path(self.html).exists())
        with self.assertRaisesRegex(ValueError, "10 MB"):
            builder.validate_gif_sizes("", {"clip": {"path": self.ref}}, self.html.parent, self.html)
        builder.validate_gif_sizes(f"```\n{self.markdown}\n```", {}, self.html.parent, self.html)
        with patch.object(builder, "GIF_MAX_BYTES", len(payload) - 1):
            uri = builder.ensure_data_uri(payload, "image/gif")
            with self.assertRaisesRegex(ValueError, "10 MB"):
                builder.validate_gif_sizes(f"![图]({uri})", {}, self.html.parent, self.html)

    def test_encoder_retries_packet_overshoot_and_protects_existing_files(self):
        original = self.gif.read_bytes()
        budgets = []

        def encode(source, target, budget):
            self.assertEqual(source, self.movie)
            budgets.append(budget)
            with target.open("wb") as output:
                output.truncate(10_000_001 if len(budgets) == 1 else 9_900_000)

        with patch.object(make_video_gif, "encode", side_effect=encode), \
                patch.object(make_video_gif, "inspect_gif", return_value={"frames": 12}):
            with self.assertRaises(ValueError):
                make_video_gif.make_preview(self.movie, self.gif)
            self.assertEqual(self.gif.read_bytes(), original)
            make_video_gif.make_preview(self.movie, self.gif, replace=True)
        self.assertEqual(len(budgets), 2)
        self.assertLess(budgets[1], budgets[0])
        self.assertEqual(self.gif.stat().st_size, 9_900_000)
        self.assertEqual(self.movie.read_bytes(), self.data)

    def test_failed_encode_preserves_previous_preview(self):
        original = self.gif.read_bytes()
        with patch.object(make_video_gif, "encode", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                make_video_gif.make_preview(self.movie, self.gif, replace=True)
        self.assertEqual(self.gif.read_bytes(), original)

    def test_late_pair_and_deleted_reference(self):
        doc = self.build("# 标题")
        self.assertNotIn("function mountPreviewVideos(", self.html.read_text())
        doc.save({"markdown": self.markdown})
        self.assertIn("function mountPreviewVideos(", self.html.read_text())
        self.assertTrue(doc.allows_video(self.movie))
        doc.save({"markdown": "# 标题"})
        self.assertNotIn("previewVideos", builder.read_bootstrap(doc.served_html().decode()))
        self.assertFalse(doc.allows_video(self.movie))

    def test_source_folder_and_explicit_pair(self):
        source = self.folder / "source"
        source.mkdir()
        original = self.movie.rename(source / self.movie.name)
        self.assertEqual(preview_videos(self.html, self.markdown)[self.ref],
                         self.url.replace("article/", "article/source/"))
        named = original.rename(source / "take 1.mp4")
        plan = self.html.parent / "support/article/video-plan.json"
        plan.parent.mkdir(parents=True)
        plan.write_text(json.dumps({"videos": [{"replaces_gif": self.ref, "local_path": str(named)}]}))
        self.assertEqual(preview_videos(self.html, self.markdown),
                         {self.ref: "../image/article/source/take%201.mp4"})

    def test_ignores_literals_remote_files_broken_media_and_escapes(self):
        for md in (f"`{self.markdown.splitlines()[4]}`", f"```\n{self.markdown}\n```",
                   "![远程](https://example.com/a.gif)", f"inline ![图]({self.ref})"):
            self.assertEqual(preview_videos(self.html, md), {})
        self.movie.write_bytes(b"not a video")
        self.assertEqual(preview_videos(self.html, self.markdown), {})
        outside = self.movie.rename(self.folder.parent / "another.mp4")
        outside.write_bytes(self.data)
        self.movie.symlink_to(outside)
        self.assertEqual(preview_videos(self.html, self.markdown), {})

    def test_range_playback_only_serves_bound_movies(self):
        doc = self.build(self.markdown)
        handler = functools.partial(server.make_handler(doc), directory=str(self.root))
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        origin = f"http://127.0.0.1:{httpd.server_port}/"
        url = origin + self.url[3:]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(url, method="HEAD")) as response:
            self.assertEqual(response.headers["Content-Type"], "video/mp4")
            self.assertEqual(response.headers["Accept-Ranges"], "bytes")
            self.assertEqual(int(response.headers["Content-Length"]), len(self.data))
            self.assertEqual(response.read(), b"")
        with opener.open(url) as response:
            self.assertEqual(response.read(), self.data)
        for byte_range, start, end in [("0-1", 0, 1), ("6-", 6, 139), ("-5", 135, 139), ("130-200", 130, 139)]:
            req = urllib.request.Request(url, headers={"Range": "bytes=" + byte_range})
            with opener.open(req) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.headers["Content-Range"], f"bytes {start}-{end}/140")
                self.assertEqual(response.read(), self.data[start:end + 1])
        for bad in ("140-", "4-1", "-", "-0", "0-1,5-6"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                opener.open(urllib.request.Request(url, headers={"Range": "bytes=" + bad}))
            self.assertEqual(error.exception.code, 416)
            self.assertEqual(error.exception.headers["Content-Range"], "bytes */140")
        (self.folder / "private.mp4").write_bytes(self.data)
        for path in ("image/article/private.mp4", "image/another/private.mp4"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                opener.open(origin + path)
            self.assertEqual(error.exception.code, 404)
