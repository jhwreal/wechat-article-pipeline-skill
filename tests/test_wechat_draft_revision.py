from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "wechat-article-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import publish_wechat_api as api  # noqa: E402


class DraftRevisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.article = root / "article.md"
        self.env = root / ".env"
        self.env.write_text("WECHAT_APPID=test\nWECHAT_APPSECRET=fake\nWECHAT_AUTHOR=作者\n"
                            "WECHAT_SIGNATURE_AUTHOR=署名\nWECHAT_ORIGINAL_ISSUE=7\n")
        self.cover = root / "cover.png"
        self.cover.write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADUlEQVR42mNk+M/wHwAF/gL+IpcQ3wAAAABJRU5ErkJggg=="))
        self.manifest = self.article.with_suffix(".publish-manifest.json")
        self.out = self.manifest.with_suffix(".wechat-api-result.json")
        self.calls = []
        self.remote = []
        self.patch("get_access_token", return_value="offline")
        self.patch("request_json", side_effect=AssertionError("unexpected network"))
        self.upload = self.patch("upload_cover", return_value={"thumb_media_id": "cover", "width": 9, "height": 4})
        self.post = self.patch("api_post_json", side_effect=self.wechat)
        self.package("初稿", revision=False)
        self.publish("--create-draft", "--verify-draft")
        self.initial = self.out.read_bytes()
        self.counter = self.env.read_bytes()
        self.assertIn("WECHAT_ORIGINAL_ISSUE=8", self.counter.decode())
        self.package("改稿")
        self.calls.clear()
        self.upload.reset_mock()

    def patch(self, name, **kwargs):
        patcher = mock.patch.object(api, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def package(self, title, revision=True):
        self.article.write_text(f"# {title}\n\n正文 {title}。\n\n> 引用。\n")
        subprocess.run([
            sys.executable, str(SCRIPTS / "postprocess_wechat_article.py"), str(self.article),
            str(self.article.with_suffix(".html")), "--no-images", "--no-focus-marking",
            "--cover-image", str(self.cover), "--publish-manifest", "--publisher-env-file", str(self.env),
            *(["--same-session-revision"] if revision else []),
        ], check=True, capture_output=True, text=True)

    def wechat(self, path, payload, token):
        action = path.split("/")[-1]
        self.calls.append(action)
        if action == "add":
            self.remote = payload["articles"]
            return {"media_id": "original"}
        self.assertEqual(payload["media_id"], "original")
        if action == "get":
            return {"news_item": self.remote}
        self.assertEqual(action, "update")
        self.assertEqual(payload["index"], 0)
        self.assertIsInstance(payload["articles"], dict)
        self.remote = [payload["articles"]]
        return {"errcode": 0}

    def publish(self, *flags):
        with mock.patch.object(sys, "argv", ["publisher", str(self.manifest), "--env-file", str(self.env), *flags]):
            api.main()

    def test_two_updates_keep_id_counter_and_local_layout(self):
        for title in ("改稿", "再改"):
            if title == "再改":
                self.package(title, revision=False)  # Simulate a fresh job picking up issue 8.
                self.package(title)
            before = self.out.read_bytes()
            self.publish("--dry-run")
            self.assertEqual(self.out.read_bytes(), before)
            self.assertEqual(self.calls, [])
            self.publish("--update-draft")
            self.assertEqual(self.calls, ["get", "update", "get"])
            self.upload.assert_not_called()
            self.calls.clear()
            result = json.loads(self.out.read_bytes())
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["draft_media_id"], "original")
            self.assertEqual(result["draft_payload_summary"]["title"], title)
            self.assertEqual(json.loads(Path(result["previous_receipt"]).read_bytes()), json.loads(before))
            self.assertEqual(set(result["operation_state"]), {"draft_update", "verify_draft"})
            self.assertEqual(self.env.read_bytes(), self.counter)
            content = self.remote[0]["content"]
            self.assertIn("署名的第7篇原创", content)
            self.assertIn("margin-top:21px", content)
            self.assertIn("text-align:center", content)
            self.assertIn("margin-bottom:16px", content)
            self.assertNotIn("PingFang", content)
            self.assertIn("border-left", content)

    def test_legacy_receipt_and_changed_images_use_local_html(self):
        old = json.loads(self.initial)
        for key in ("operation_state", "cover_upload", "draft_verification"):
            old.pop(key)
        self.out.write_text(json.dumps(old))
        payload = json.loads(self.manifest.read_bytes())
        image = payload["cover"]["src"]
        payload["content_html"] += f'<p><img src="{image}" alt="图" /></p>'
        self.manifest.write_text(json.dumps(payload))
        url = "https://mmbiz.qpic.cn/test/0"
        upload = self.patch("api_post_multipart", return_value={"url": url})
        self.publish("--update-draft")
        upload.assert_called_once()
        self.upload.assert_called_once()
        self.assertIn(url, self.remote[0]["content"])
        self.assertIn("正文 改稿", self.remote[0]["content"])
        self.assertNotIn("初稿", self.remote[0]["content"])
        self.assertEqual(json.loads(self.out.read_bytes())["draft_verification"]["image_count"], 1)

    def test_text_edits_reordering_replacement_and_duplicates(self):
        a = json.loads(self.manifest.read_bytes())["cover"]["src"]
        b = ("data:image/png;base64,"
             "iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAC0lEQVR4nGNgwAQAABQAAX3+Hu4AAAAASUVORK5CYII=")
        url_a = "http://mmbiz.qpic.cn/a/0?wx_fmt=png"
        url_b = "https://mmbiz.qpic.cn/b/0"
        upload = self.patch("api_post_multipart", side_effect=[{"url": url_a}, {"url": url_b}])
        normalize = self.patch("normalize_body_image", wraps=api.normalize_body_image)
        for text, sources, expected, calls in (
            ("旧文", [a, a], [url_a, url_a], 1),
            ("改字", [a, a], [url_a, url_a], 0),
            ("换图", [a, b], [url_a, url_b], 1),
            ("调序", [b, a], [url_b, url_a], 0),
            ("删图", [b], [url_b], 0),
        ):
            with self.subTest(text=text):
                self.package(text)
                payload = json.loads(self.manifest.read_bytes())
                payload["content_html"] += "".join(
                    f'<p><img alt="{text}-{i}" src="{src}" /></p>' for i, src in enumerate(sources))
                self.manifest.write_text(json.dumps(payload))
                upload.reset_mock()
                normalize.reset_mock()
                self.publish("--update-draft")
                self.assertEqual(upload.call_count, calls)
                self.assertEqual(normalize.call_count, calls)
                self.upload.assert_not_called()
                receipt = json.loads(self.out.read_bytes())
                self.assertEqual(receipt["body_upload_count"], calls)
                self.assertEqual(receipt["body_reuse_count"], len(sources) - calls)
                self.assertEqual(receipt["body_image_count"], len(sources))
                self.assertEqual([entry["url"] for entry in receipt["body_uploads"]], expected)
                self.assertEqual([entry["source_sha256"] for entry in receipt["body_uploads"]],
                                 [hashlib.sha256(base64.b64decode(src.split(",")[1])).hexdigest() for src in sources])
                content = self.remote[0]["content"]
                self.assertEqual([m[1] for m in api.IMG_SRC_RE.findall(content)], expected)
                self.assertIn(f'alt="{text}-0"', content)
                self.assertEqual(api.workbench_builder.platform_image_urls_from_wechat_result(receipt),
                                 [url.replace("http:", "https:") for url in expected])
                self.assertEqual(self.counter, self.env.read_bytes())

    def test_first_import_populates_reusable_image_hashes(self):
        image = json.loads(self.manifest.read_bytes())["cover"]["src"]
        html = f'<p><img src="{image}" /></p>'
        url = "https://mmbiz.qpic.cn/first/0"
        upload = self.patch("api_post_multipart", return_value={"url": url})
        original, entries = api.upload_body_images(html, "token")
        self.assertEqual(entries[0]["source_sha256"], hashlib.sha256(self.cover.read_bytes()).hexdigest())
        revised, reused = api.upload_body_images(html, "token", {"body_uploads": entries})
        self.assertEqual(original, revised)
        self.assertEqual(reused[0]["url"], url)
        upload.assert_called_once()

    def test_legacy_missing_invalid_or_untrusted_mapping_is_a_cache_miss(self):
        image = json.loads(self.manifest.read_bytes())["cover"]["src"]
        digest = hashlib.sha256(self.cover.read_bytes()).hexdigest()
        valid = {"kind": "body", "source_sha256": digest, "url": "https://mmbiz.qpic.cn/ok/0"}
        unsafe = [None, {}, {"kind": "body", "url": valid["url"]},
                  {**valid, "source_sha256": "bad"}, {**valid, "kind": "cover"},
                  {**valid, "url": "https://mmbiz.qpic.cn.evil.invalid/0"},
                  {**valid, "url": 'https://mmbiz.qpic.cn/x" onload="bad'}]
        upload = self.patch("api_post_multipart", return_value={"url": "https://mmbiz.qpic.cn/fresh/0"})
        html, _ = api.upload_body_images(f'<img src="{image}">', "token", {"body_uploads": unsafe})
        upload.assert_called_once()
        self.assertEqual(html, '<img src="https://mmbiz.qpic.cn/fresh/0">')

    def test_mismatch_or_missing_receipt_never_creates(self):
        for field, value in (("account", {"appid": "other"}), ("source_markdown", {"path": "/other"}),
                             ("status", "unknown"), ("original_issue_policy", {"issue": 6}),
                             ("video_handoff", {"video": True}), ("draft_media_id", "")):
            self.out.write_text(json.dumps({**json.loads(self.initial), field: value}))
            with self.subTest(field=field), self.assertRaises(SystemExit):
                self.publish("--update-draft")
        self.out.unlink()
        for flag in ("--update-draft", "--create-draft", "--dry-run"):
            with self.assertRaises(SystemExit):
                self.publish(flag)
        self.assertEqual(self.calls, [])
        self.upload.assert_not_called()

    def test_remote_edits_or_multiple_articles_block_before_upload(self):
        old = self.remote[0]
        for articles in ([old, old], [{**old, "content": "手工修改"}], [{**old, "thumb_media_id": "other"}]):
            self.remote = articles
            with self.assertRaises(SystemExit):
                self.publish("--update-draft")
        self.assertEqual(self.calls, ["get"] * 3)
        self.upload.assert_not_called()
        self.assertEqual(self.initial, self.out.read_bytes())

    def test_stripped_paragraph_styles_cannot_pass_readback(self):
        def stripped(path, payload, token):
            response = self.wechat(path, payload, token)
            if self.calls == ["get", "update", "get"]:
                body = self.remote[0]["content"].replace("text-align:center", "")
                return {"news_item": [{**self.remote[0], "content": body}]}
            return response
        self.post.side_effect = stripped
        with self.assertRaisesRegex(RuntimeError, "layout"):
            self.publish("--update-draft")
        self.assertEqual(json.loads(self.out.read_bytes())["status"], "partial_success")

    def test_unknown_update_is_not_resumed_using_old_id(self):
        self.post.side_effect = [{"news_item": self.remote}, TimeoutError("unknown")]
        with self.assertRaises(TimeoutError):
            self.publish("--update-draft")
        self.post.reset_mock()
        with self.assertRaisesRegex(SystemExit, "unconfirmed"):
            self.publish("--update-draft", "--resume", "--out", str(self.out))
        self.post.assert_not_called()
        self.assertEqual(json.loads(self.out.read_bytes())["status"], "unknown")
        self.assertEqual(self.env.read_bytes(), self.counter)

    def test_readback_mismatch_resumes_verification_only(self):
        def stale(path, payload, token):
            response = self.wechat(path, payload, token)
            if self.calls == ["get", "update", "get"]:
                return {"news_item": [{**self.remote[0], "content": "仍是旧稿"}]}
            return response
        self.post.side_effect = stale
        with self.assertRaisesRegex(RuntimeError, "verification failed"):
            self.publish("--update-draft")
        self.publish("--update-draft", "--resume", "--out", str(self.out))
        self.assertEqual(self.calls, ["get", "update", "get", "get"])
        self.assertEqual(json.loads(self.out.read_bytes())["status"], "success")
        self.assertEqual(self.env.read_bytes(), self.counter)
