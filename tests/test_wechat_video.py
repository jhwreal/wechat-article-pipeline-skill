import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "wechat-article-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import article_identity as identity
import make_wechat_publish_manifest as builder
import publish_wechat_api as api
import wechat_video as video

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADUlEQVR42mNk+M/wHwAF/gL+IpcQ3wAAAABJRU5ErkJggg=="
MP4 = b"\x00\x00\x00\x20ftypisom0000"
POSTER = "http://mmbiz.qpic.cn/mmbiz_png/demo/0?from=appmsg"


class VideoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "演示.mp4"
        self.path.write_bytes(MP4)
        self.env = self.root / "test.env"
        self.env.write_text("WECHAT_ORIGINAL_ISSUE=1\n")
        self.manifest = self.root / "test.json"
        self.out = self.root / "receipt.json"
        self.source = "开头。\n\n!video[演示](演示.mp4)\n\n中间。\n\n!video[再次](演示.mp4)\n\n结束。"
        self.clips = []
        self.html = builder.markdown_to_wechat_html(self.source, video_dir=self.root, videos=self.clips)
        self.payload = dict(title="标题", digest="摘要", author="作者", content_html=self.html,
                            videos=self.clips, cover={"src": "data:image/png;base64," + PNG})
        self.manifest.write_text(json.dumps(self.payload))
        self.saved = ""
        self.posts = []
        self.vid = "apiv_123"
        self.filtered = False

    def test_position_fingerprint_and_size(self):
        video.validate_slots(self.html, self.clips)
        self.assertNotIn("演示.mp4", self.html)
        self.assertEqual(builder.extract_digest("!video[演示](演示.mp4)\n\n内容", "标题"), "内容")
        job = {"article_markdown": self.source}
        before = identity.compute_source_fingerprint(job, self.root)
        self.path.write_bytes(MP4 + b"changed")
        self.assertNotEqual(identity.compute_source_fingerprint(job, self.root), before)
        with patch.object(video, "MAX_BYTES", 16), self.assertRaisesRegex(ValueError, "10 MB"):
            video.read_clip(self.root, self.path.name)
        self.assertEqual(video.decode(self.clips[0]), MP4)
        with self.assertRaises(ValueError):
            video.validate_slots(self.html, self.clips[:1])
        with self.assertRaises(ValueError):
            video.decode({**self.clips[0], "sha256": "invalid"})

    def test_local_only_and_literal_code(self):
        for source in ("https://example.org/a.mp4", "../演示.mp4", str(self.path), "missing.mp4"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                video.read_clip(self.root, source)
        folder = self.root / "sub"
        folder.mkdir()
        (folder / "link.mp4").symlink_to(self.path)
        with self.assertRaises(ValueError):
            video.read_clip(folder, "link.mp4")
        literal = "```md\n!video[演示](demo.mp4)\n```"
        self.assertFalse(list(video.sources(literal)))
        self.assertNotIn("wechat-video:", builder.markdown_to_wechat_html(literal))
        with self.assertRaises(ValueError):
            builder.markdown_to_wechat_html("前文\n!video[演示](演示.mp4)", video_dir=self.root, videos=[])
        with self.assertRaises(SystemExit):
            api.validate_manifest(self.payload, self.html + '<iframe src="https://example.org"></iframe>')

    def test_native_template_and_mismatched_fields(self):
        item = dict(vid="wxv_234", width=960, height=540, poster=POSTER)
        html = video.player(item)
        self.assertIn('<section nodeleaf=""><iframe class="video_iframe rich_pages"', html)
        self.assertIn("http%3A%2F%2Fmmbiz.qpic.cn", html)
        video.verify(html, ["wxv_234"])
        with self.assertRaises(RuntimeError):
            video.verify(html, ["apiv_123"])
        with self.assertRaises(ValueError):
            video.verify(html.replace("vid=wxv_234", "vid=wxv_777"), ["wxv_234"])
        for invalid in ({"vid": 'apiv_1" src="bad'}, {"poster": "https://mmbiz.qpic.cn.example.com/x"}):
            with self.assertRaises(ValueError):
                video.player({**item, **invalid})

    def fake_multipart(self, path, fields, files, token):
        self.posts.append(path)
        if path.endswith("uploadimg"):
            return {"url": POSTER}
        self.assertEqual(path, "/cgi-bin/material/add_material?type=video")
        self.assertEqual(files["media"].mime, "video/mp4")
        self.assertEqual(files["media"].path.read_bytes(), MP4)
        self.assertEqual(json.loads(fields["description"])["title"], "演示")
        return {"media_id": "video-id"}

    def fake_json(self, path, payload, token):
        self.posts.append(path)
        if path.endswith("get_material"):
            self.assertEqual(payload["media_id"], "video-id")
            return {"vid": self.vid, "down_url": "not-for-receipt"}
        if path.endswith("draft/add"):
            self.saved = payload["articles"][0]["content"]
            return {"media_id": "draft-id"}
        self.assertEqual((path, payload["media_id"]), ("/cgi-bin/draft/get", "draft-id"))
        return {"news_item": [{"title": "标题", "content": "filtered" if self.filtered else self.saved}]}

    def invoke(self, *args):
        def frame(path, poster):
            poster.write_bytes(base64.b64decode(PNG))
            return 960, 540
        argv = ["publish", str(self.manifest), "--env-file", str(self.env), "--out", str(self.out), *args]
        with (patch.object(sys, "argv", argv),
              patch.object(video, "extract_frame", side_effect=frame),
              patch.object(api, "api_post_multipart", side_effect=self.fake_multipart),
              patch.object(api, "api_post_json", side_effect=self.fake_json),
              patch.object(api, "request_json", side_effect=AssertionError("real network")),
              patch.object(api, "upload_cover", return_value=dict(thumb_media_id="cover", width=960, height=540))):
            api.main()
        return json.loads(self.out.read_text())

    def test_dry_run_does_not_upload(self):
        result = self.invoke("--include-payload")
        self.assertEqual(self.posts, [])
        self.assertEqual(result["validation"]["video_count"], 2)
        self.assertEqual(result["draft_payload"]["articles"][0]["content"].count("<iframe"), 2)

    def test_upload_once_reuse_verify_and_resume(self):
        self.filtered = True
        with self.assertRaisesRegex(RuntimeError, "视频缺失"):
            self.invoke("--create-draft", "--access-token", "fake-token")
        self.assertEqual(self.posts, ["/cgi-bin/media/uploadimg", "/cgi-bin/material/add_material?type=video",
                                      "/cgi-bin/material/get_material", "/cgi-bin/draft/add", "/cgi-bin/draft/get"])
        self.assertEqual(self.saved.count("<iframe"), 2)
        self.assertLess(self.saved.index("<iframe"), self.saved.index("中间"))
        self.assertLess(self.saved.index("中间"), self.saved.rindex("<iframe"))
        self.assertNotIn("{{wechat-video:", self.saved)
        self.assertNotIn("not-for-receipt", self.out.read_text())
        self.assertEqual(json.loads(self.out.read_text())["status"], "partial_success")
        self.filtered = False
        self.posts.clear()
        result = self.invoke("--create-draft", "--access-token", "fake-token", "--resume")
        self.assertEqual(self.posts, ["/cgi-bin/draft/get"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["draft_verification"]["video_count"], 2)

    def test_missing_vid_keeps_receipt_but_stops_before_draft(self):
        self.vid = None
        with self.assertRaisesRegex(SystemExit, "vid"):
            self.invoke("--create-draft", "--access-token", "fake-token")
        self.assertNotIn("/cgi-bin/draft/add", self.posts)
        self.assertEqual(json.loads(self.out.read_text())["video_uploads"][0]["media_id"], "video-id")
