"""Offline publishing, workbench and video handoff tests using disposable articles."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "wechat-article-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import article_identity as identity
import build_wechat_article_workbench as builder
import make_wechat_article_image_jobs as planner
import make_wechat_publish_manifest as manifest
import mark_wechat_article_focus as focus
import package_wechat_article_bundle as pack
import platform_delivery_state as delivery
import postprocess_wechat_article as post
import publish_wechat_api as api
import verify_wechat_article_package as verifier
import wechat_account_config as accounts
import wechat_video_handoff as video
from workbench_document import WorkbenchDocument


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAC0lEQVR4nGNgwAQAABQAAX3+Hu4AAAAASUVORK5CYII=")
GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAAh+QQBAAAAACwAAAAAAQABAAACAUQAOw==")
ARTICLE = "# 示例\n\n![题图]({{visual:cover}})\n\n第一段正文。\n\n第二段正文。\n"
PREVIEW = "../image/post/clip.gif"
MIXED = ARTICLE.replace("第二段正文。", f"![演示]({PREVIEW})\n\n第二段正文。")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def cli(module, *args):
    with patch.object(sys, "argv", [module.__name__, *map(str, args)]), contextlib.redirect_stdout(io.StringIO()):
        module.main()


class PipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.files = self.root / "files"
        self.images = self.root / "image" / "post"
        self.files.mkdir()
        self.images.mkdir(parents=True)
        (self.images / "cover.png").write_bytes(PNG)
        (self.images / "clip.gif").write_bytes(GIF)
        self.env = self.root / "accounts.env"
        self.config = self.root / "config.json"
        self.env.write_text("".join(
            f"WECHAT_ACCOUNT_{alias}_{key}={value}\n"
            for alias, issue in (("A", 23), ("B", 76))
            for key, value in [("NAME", f"账号{alias}"), ("AUTHOR", alias), ("APPID", f"demo-{alias}"),
                               ("APPSECRET", "unused"), ("SIGNATURE_AUTHOR", alias), ("ORIGINAL_ISSUE", issue)]
        ), encoding="utf-8")
        self.out = self.files / "receipt.json"
        self.md = self.files / "post.md"
        self.html = self.files / "post.html"
        self.job = self.files / "post.job.json"
        self.mf = self.files / "post.publish-manifest.json"
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {"HOME": str(self.root)}))
        self.mock("request_json", side_effect=AssertionError("unexpected network"))
        self.token = self.mock("get_access_token", side_effect=lambda args, cfg, profile: profile["alias"])
        self.upload = self.mock("upload_body_images", side_effect=lambda html, token: (html, []))
        self.mock("upload_cover", return_value={"thumb_media_id": "fake", "width": 3, "height": 2})
        self.draft = self.mock("create_draft", return_value="fake-draft")

    def mock(self, name, **kwargs):
        return self.stack.enter_context(patch.object(api, name, **kwargs))

    def bundle(self, text=ARTICLE, *options, publish=True, stem="post"):
        md = self.files / f"{stem}.md"
        md.write_bytes(text.encode())
        cli(pack, md, md.with_suffix(".html"), "--images-dir", self.images,
            "--publisher-env-file", self.env, "--publisher-config", self.config,
            "--publisher-account", "A", *(["--publish-manifest"] if publish else []), *options)
        return md.with_suffix(".publish-manifest.json")

    def submit(self, *args, account="A", mf=None, out=None, dry=False):
        result = out or self.out
        cli(api, mf or self.mf, "--env-file", self.env, "--config", self.config,
            "--dry-run" if dry else "--create-draft", "--account", account, "--out", result, *args)
        return read(result)

    def issue(self, alias="A"):
        return accounts.read_env_file(self.env)[f"WECHAT_ACCOUNT_{alias}_ORIGINAL_ISSUE"]

    def document(self):
        doc = WorkbenchDocument(html_path=self.html, workspace=self.root)
        self.addCleanup(doc.close)
        return doc

    def editor(self):
        return builder.read_bootstrap(self.html.read_text())["markdown"]

    def save(self, **updates):
        doc = self.document()
        result = doc.save({"markdown": self.editor(), **updates})
        self.assertTrue(result["saved"])
        worker = doc._manifest_thread
        if worker:
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
        doc.close()

    def test_account_and_issue_key_must_match_before_network(self):
        self.bundle()
        for dry in (True, False):
            with self.assertRaisesRegex(SystemExit, "account"):
                self.submit(account="B", dry=dry)
        with self.assertRaisesRegex(SystemExit, "AppID"):
            self.submit("--appid", "another-id")
        with self.assertRaisesRegex(SystemExit, "raw token"):
            self.submit("--access-token", "unverified")
        payload = read(self.mf)
        payload["article_signature"]["issue_env_key"] = "WECHAT_ACCOUNT_B_ORIGINAL_ISSUE"
        write(self.mf, payload)
        with self.assertRaisesRegex(SystemExit, "issue key"):
            self.submit()
        self.token.assert_not_called()
        self.assertEqual((self.issue(), self.issue("B")), ("23", "76"))

    def test_second_process_cannot_reserve_same_issue(self):
        self.bundle()
        # Try a different receipt in a fresh interpreter while draft/add is in flight.
        def interleave(payload, token):
            script = (
                "from pathlib import Path\nimport sys,json,publish_wechat_api as api\n"
                "mf,env,out=map(Path,sys.argv[1:])\n"
                "api.reserve_issue(json.loads(mf.read_text()),env,out,{'manifest_sha256':'other'})"
            )
            proc = subprocess.run(
                [sys.executable, "-c", script, self.mf, self.env, self.files / "other.json"],
                cwd=SCRIPTS, capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("reserved", proc.stderr)
            return "first"
        self.draft.side_effect = interleave
        self.submit()
        self.assertEqual(self.issue(), "24")
        self.assertFalse(list(self.root.glob("*.pending.lock")))

    def test_explicit_rejection_releases_reservation_without_consuming_issue(self):
        self.bundle()
        self.draft.side_effect = api.WeChatRejected("rejected")
        with self.assertRaises(api.WeChatRejected):
            self.submit()
        self.assertEqual(read(self.out)["status"], "failed")
        self.assertEqual(self.issue(), "23")
        self.assertFalse(list(self.root.glob("*.pending.lock")))

    def test_unknown_draft_add_blocks_other_articles(self):
        self.bundle()
        second = self.bundle(ARTICLE.replace("示例", "另一篇"), stem="other")
        self.draft.side_effect = TimeoutError("no response")
        with self.assertRaises(TimeoutError):
            self.submit()
        with self.assertRaisesRegex(SystemExit, "reserved"):
            self.submit(mf=second, out=self.files / "other.json")
        self.assertEqual(self.draft.call_count, 1)
        self.assertEqual(self.issue(), "23")

    def test_issue_settles_before_verify_and_resume_does_not_increment_again(self):
        self.bundle()
        self.mock("verify_draft", side_effect=[TimeoutError("read-back"), {"verified": True, "table_count": 0}])
        with self.assertRaises(TimeoutError):
            self.submit("--verify-draft")
        self.assertEqual(read(self.out)["status"], "partial_success")
        self.assertEqual(self.issue(), "24")
        self.assertEqual(self.submit("--resume")["status"], "success")
        self.assertEqual(self.issue(), "24")
        self.assertEqual(self.draft.call_count, 1)

    def test_no_false_empty_draft_verification(self):
        for body in ("", "<p>&nbsp;<br></p>", None):
            with patch.object(api, "api_post_json", return_value={"news_item": [{"title": "示例", "content": body}]}):
                with self.assertRaisesRegex(RuntimeError, "empty"):
                    api.verify_draft_preserves_tables("fake", "示例", "offline", 0)

    def test_no_global_preview_for_named_account(self):
        write(self.config, {"preview_account": "legacy"})
        self.bundle()
        self.assertEqual(read(self.mf)["preview"]["account"], "")
        self.bundle(ARTICLE, "--preview-account", "specific", "--remember-publisher-config")
        self.assertEqual(read(self.mf)["preview"]["account"], "specific")
        self.assertEqual(read(self.config)["preview_account"], "legacy")
        self.assertEqual(accounts.read_env_file(self.env)["WECHAT_ACCOUNT_A_PREVIEW_ACCOUNT"], "specific")

    def test_dry_run_refuses_missing_counter_and_overlapping_output(self):
        self.bundle()
        before = self.mf.read_bytes()
        with self.assertRaisesRegex(SystemExit, "must differ"):
            self.submit(out=self.mf, dry=True)
        self.assertEqual(self.mf.read_bytes(), before)
        self.env.write_text(self.env.read_text().replace("WECHAT_ACCOUNT_A_ORIGINAL_ISSUE=23", ""))
        self.bundle()
        with self.assertRaisesRegex(SystemExit, "missing"):
            self.submit(dry=True)
        self.token.assert_not_called()

    def test_gif_fails_before_upload_or_token(self):
        self.bundle(MIXED)
        for dry in (True, False):
            with self.assertRaisesRegex(SystemExit, "GIF"):
                self.submit(dry=dry)
        self.token.assert_not_called()
        self.upload.assert_not_called()

    def test_text_only_issue_and_first_screenshot(self):
        self.bundle("# 示例\n\n第一段正文。\n", "--no-images", "--cover-image", self.images / "cover.png")
        content = read(self.mf)["content_html"]
        self.assertLess(content.index("A的第23篇原创"), content.index("第一段"))
        self.assertNotIn("<img", content)
        screenshot = manifest.image_paragraph("截图", "sample")
        self.assertTrue(manifest.inject_signature_html(screenshot, "签名").endswith(screenshot))

    def test_api_strips_links_and_refuses_handwritten_external_anchor(self):
        self.bundle(ARTICLE + "\n[出处](https://example.invalid/abc)。\n")
        mf = read(self.mf)
        self.assertIn("出处", mf["content_html"])
        self.assertNotIn("href=", mf["content_html"])
        with self.assertRaisesRegex(SystemExit, "href"):
            api.validate_manifest(mf, '<p><a href="https://example.invalid">出处</a></p>')

    def test_plan_only_cannot_overwrite_html(self):
        self.md.write_text(ARTICLE)
        self.html.write_text("keep")
        with self.assertRaisesRegex(SystemExit, "--plan-only"):
            cli(post, self.md, self.html, "--no-images", "--plan-only")
        self.assertEqual(self.html.read_text(), "keep")
        self.assertFalse(self.job.exists())


    def test_custom_job_survives_workbench_save_and_revalidation(self):
        custom = self.files / "custom.job.json"
        self.bundle(ARTICLE, "--job-out", custom)
        identity.validate_source_freshness(read(self.mf))
        self.assertEqual(identity.delivery_source_fingerprint(self.md), read(self.mf)["delivery_source_fingerprint"])
        self.assertEqual(verifier.verify_package(self.html, require_manifest=True)["status"], "ok")
        self.save(markdown=self.editor() + "\n改稿。\n")
        self.assertFalse(self.job.exists())
        self.assertIn("改稿", read(custom)["article_markdown"])
        self.assertIn("改稿", read(self.mf)["content_html"])
        identity.validate_source_freshness(read(self.mf))

    def test_editor_keeps_original_front_matter_and_receipt(self):
        header = "---\r\nseries: 2026\r\neditor: 编辑甲\r\n---\r\n\r\n"
        self.bundle(header + ARTICLE)
        self.save(markdown=self.editor() + "\n改稿。\n")
        self.assertTrue(self.md.read_bytes().startswith(header.encode()))
        self.assertNotIn("editor:", read(self.job)["article_markdown"])
        identity.validate_source_freshness(read(self.mf))

    def test_saved_gif_can_be_copied_offline(self):
        self.bundle(publish=False)
        doc = self.document()
        info = doc.upload_asset({"mimeType": "image/gif", "base64": base64.b64encode(GIF).decode()})
        ref = info["markdownPath"]
        doc.save({"markdown": self.editor() + f"\n![演示]({ref})\n"})
        data = builder.clipboard_assets_path(self.html).read_text()
        self.assertIn(ref, data)
        self.assertIn(base64.b64encode(GIF).decode(), data)
        doc.save({"markdown": ARTICLE})
        self.assertNotIn(ref, builder.clipboard_assets_path(self.html).read_text())

    def test_verifier_rejects_missing_direct_asset_and_stale_source(self):
        self.bundle(MIXED.replace("clip.gif", "gone.gif"), publish=False)
        self.assertEqual(verifier.verify_package(self.html)["status"], "failed")
        self.bundle()
        self.md.write_text(ARTICLE + "外部修改。")
        self.assertEqual(verifier.verify_package(self.html, require_manifest=True)["status"], "failed")

    def test_only_strict_generation_queue_requires_three_to_two(self):
        text = ARTICLE + "\n![图]({{visual:body-1}})\n\n尾段。\n\n![尾图]({{visual:closing}})\n"
        jobs = planner.build_jobs(self.md, "post", text, 200, 120)
        jobpath = self.files / "post.image-jobs.json"
        write(jobpath, jobs)
        for name in ("body-1.png", "closing.png"):
            (self.images / name).write_bytes(PNG)
        self.bundle(text, "--plan-json", jobpath, publish=False)
        def status():
            return verifier.verify_package(self.html, images_dir=self.images, image_jobs_path=jobpath)["status"]
        self.assertEqual(status(), "ok")
        (self.images / "body-1.png").write_bytes(GIF)
        self.assertEqual(status(), "failed")
        jobs["generation_queue"][1]["generation_prompt"] = "用户指定的其他比例"
        write(jobpath, jobs)
        self.assertEqual(status(), "ok")

    def test_fenced_code_is_literal_in_focus_clipboard_and_manifest(self):
        fence = chr(96) * 3
        body = "真正重要的，是遇到问题之后能不能及时发现，能不能及时处理，能不能把结果重新核对一遍。"
        sample = (f"{fence}markdown\n![示例]({PREVIEW})\n\n{body}\n\n"
                  f"![示例](absent.png)\n{fence}\n")
        text = ARTICLE + "\n" + sample + "\n" + chr(96) + "![例](inline.png)" + chr(96)
        self.assertIn(sample, focus.mark_article(text, 300, 0))
        self.bundle(text)
        self.assertIn("absent.png", read(self.mf)["content_html"])
        self.assertNotIn(PREVIEW, builder.clipboard_assets_path(self.html).read_text())
        self.submit(dry=True)

    def test_manifest_only_embeds_scoped_real_bitmaps(self):
        (self.files / "notes").write_text("text")
        (self.images / "bad.png").write_text("text")
        (self.root / "outside.gif").write_bytes(GIF)
        (self.images / "alias.gif").symlink_to(self.root / "outside.gif")
        for target in ("notes", "../image/post/bad.png", "../outside.gif", "../image/post/alias.gif"):
            with self.subTest(target=target), self.assertRaises(SystemExit):
                manifest.embed_local_markdown_images(f"![图]({target})", self.files)
        (self.images / "test clip.gif").write_bytes(GIF)
        self.bundle(MIXED.replace("clip.gif", "test%20clip.gif"))
        self.assertIn("data:image/gif", read(self.mf)["content_html"])
        self.assertEqual(identity.delivery_source_fingerprint(self.md), read(self.mf)["delivery_source_fingerprint"])

    def test_shared_legacy_api_variant_is_never_replaced_by_main_save(self):
        self.bundle(MIXED, publish=False)
        folder = self.files / "support"
        folder.mkdir(exist_ok=True)
        src = folder / "wechat-api-source.md"
        src.write_text(ARTICLE)
        cli(pack, src, src.with_suffix(".html"), "--images-dir", self.images,
            "--publisher-env-file", self.env, "--publisher-config", self.config,
            "--publisher-account", "A", "--publish-manifest-out", self.mf)
        old = read(self.mf)
        old["workbench_refresh"].pop("workbench_html")
        write(self.mf, old)
        self.save(platformMode="toutiao")
        self.assertEqual(read(self.mf), old)

    def video_plan(self):
        mp4 = self.images / "source.mp4"
        mp4.write_bytes(b"offline video fixture")
        return {"videos": [{
            "local_path": str(mp4), "video_title": "现场演示",
            "before_paragraph": "第一段正文。", "after_paragraph": "第二段正文。", "replaces_gif": PREVIEW,
        }]}

    def video_manifest(self, plan, output):
        path = self.files / "video-plan.json"
        write(path, plan)
        cli(manifest, self.job, output, "--workbench-html", self.html, "--wechat-video-plan", path,
            "--account", "A", "--env-file", self.env, "--config", self.config)

    def test_video_variant_keeps_main_gif_and_requires_matching_browser_receipt(self):
        self.bundle(MIXED, publish=False)
        state = delivery.new_state("post", "示例", self.md)
        plan = self.video_plan()
        output = self.files / "support" / "post.wechat.json"
        (self.root / ".local").mkdir()
        (self.root / ".local" / "wechat-publisher-env.path").write_text(str(self.env))
        self.assertEqual(api.find_env_file(output, None), self.env)
        with self.assertRaisesRegex(SystemExit, "separate"):
            self.video_manifest(plan, self.mf)
        main = self.html.read_bytes()
        self.video_manifest(plan, output)
        self.assertEqual(self.html.read_bytes(), main)
        self.assertIn(PREVIEW, self.editor())
        self.assertNotIn("data:image/gif", read(output)["content_html"])
        self.assertIn("data:image/png", read(output)["content_html"])
        self.submit(mf=output, dry=True)
        self.mock("verify_draft", return_value={"verified": True, "table_count": 0})
        result = self.submit("--verify-draft", mf=output)
        self.assertEqual(result["delivery_source_fingerprint"], state["article"]["source_fingerprint"])
        self.assertEqual(result["platform_workbench_update"]["status"], "skipped")
        partial = delivery.record_result(state, "wechat", result, self.out)
        self.assertEqual(partial["platforms"]["wechat"]["status"], "ready")
        receipt = self.files / "post.wechat-video-result.json"
        browser = {
            "manifest_sha256": result["manifest_sha256"], "draft_media_id": "fake-draft",
            "account_name": "账号A", "ui_driver": "browser-subagent", "browser_backend": "built-in",
            "draft_saved": True, "draft_reopened": True, "verified_screenshot": "readback.png",
            "videos": [dict(plan["videos"][0], inserted=True)],
        }
        for change in ({"draft_media_id": "another"}, {"account_name": "账号B"},
                       {"draft_reopened": False}, {"videos": []},
                       {"videos": [dict(browser["videos"][0], before_paragraph="错误位置")]}):
            write(receipt, {**browser, **change})
            with self.assertRaises(ValueError):
                delivery.record_result(partial, "wechat", result, self.out, receipt)
        write(receipt, browser)
        final = delivery.record_result(partial, "wechat", result, self.out, receipt)
        self.assertEqual(final["platforms"]["wechat"]["status"], "verified")
        self.assertEqual(self.issue(), "24")
        self.assertEqual(self.draft.call_count, 1)
        self.save(platformMode="toutiao")
        self.assertNotIn("data:image/gif", read(output)["content_html"])

    def test_legacy_browser_anchors_match_visible_text_and_infer_only_an_isolated_gif(self):
        plan = self.video_plan()
        plan["videos"][0].pop("replaces_gif")
        literal = chr(96)
        mixed = MIXED.replace("第一段正文。", f"- **第一段**{literal}正文{literal}。")
        static, entries = video.prepare_variant(mixed, plan)
        self.assertEqual(entries[0]["replaces_gif"], PREVIEW)
        self.assertNotIn(PREVIEW, static)
        self.assertIn(f"**第一段**{literal}正文{literal}", static)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            video.prepare_variant(mixed.replace("![演示]", "还有一段正文。\n\n![演示]"), plan)
        with self.assertRaisesRegex(ValueError, "unique"):
            video.prepare_variant(mixed + "\n第一段正文。", plan)

    def test_multiple_videos_allow_an_explicit_mp4_and_preserve_order(self):
        plan = self.video_plan()
        second = self.images / "second.mp4"
        second.write_bytes(b"second fixture")
        plan["videos"].append({
            "local_path": str(second), "video_title": "第二条",
            "before_paragraph": "第二段正文。", "after_paragraph": "第三段正文。",
        })
        text = MIXED + "\n第三段正文。"
        static, ordered = video.prepare_variant(text, plan)
        self.assertNotIn(PREVIEW, static)
        self.assertIn("第三段正文。", static)
        self.assertEqual([item["video_title"] for item in ordered], ["现场演示", "第二条"])
        plan["videos"].reverse()
        with self.assertRaisesRegex(ValueError, "order"):
            video.prepare_variant(text, plan)

    def test_missing_ambiguous_and_changed_video_block_upload(self):
        self.bundle(MIXED, publish=False)
        plan = self.video_plan()
        output = self.files / "support" / "post.wechat.json"
        with self.assertRaisesRegex(ValueError, "unique"):
            video.prepare_variant(MIXED + "\n第一段正文。", plan)
        with self.assertRaisesRegex(ValueError, "matching GIF"):
            video.prepare_variant(ARTICLE, plan)
        self.video_manifest(plan, output)
        (self.images / "source.mp4").write_bytes(b"changed")
        with self.assertRaisesRegex(SystemExit, "Video changed"):
            self.submit(mf=output)
        self.token.assert_not_called()
        self.draft.assert_not_called()
