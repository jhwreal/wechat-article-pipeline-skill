import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wechat-article-pipeline/scripts'))
import build_wechat_article_workbench as builder
import make_wechat_publish_manifest as manifest
import package_wechat_article_bundle as packager
import publish_wechat_api as publisher


# Two frames so a still-image conversion cannot pass the byte comparison.
GIF_BYTES = base64.b64decode(
    'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAAh+QQBAAAAACwAAAAAAQABAAACAUQAOw=='
)


class ManualImagesTest(unittest.TestCase):
    def test_relative_gif_is_embedded_without_changing_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'files').mkdir()
            (root/'image').mkdir()
            (root/'image/a.gif').write_bytes(GIF_BYTES)
            result = manifest.embed_local_markdown_images('![动画](../image/a.gif)', root/'files')
            self.assertIn('data:image/gif;base64,' + base64.b64encode(GIF_BYTES).decode(), result)
            manifest.validate_publish_image_sources(result, {})

    def test_workbench_clipboard_assets_bundles_relative_gif_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'files').mkdir()
            (root/'image').mkdir()
            (root/'image/clip.gif').write_bytes(GIF_BYTES)
            png = base64.b64decode(
                'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADUlEQVR42mNk+M/wHwAF/gL+IpcQ3wAAAABJRU5ErkJggg=='
            )
            (root/'files/still image.png').write_bytes(png)
            out_html = root/'files/post-toutiao-gif.html'
            script_rel = builder.write_clipboard_assets(
                out_html,
                {},
                {},
                root/'files',
                markdown='![演示](../image/clip.gif)\n\n![图](still%20image.png)',
            )
            self.assertEqual(script_rel, 'post-toutiao-gif.clipboard-assets.js')
            payload = (root/'files/post-toutiao-gif.clipboard-assets.js').read_text(encoding='utf-8')
            prefix = 'window.WECHAT_CLIPBOARD_IMAGE_DATA = '
            self.assertTrue(payload.startswith(prefix))
            mapping = json.loads(payload[len(prefix):].rstrip(';\n'))
            self.assertEqual(builder.decode_data_uri(mapping['../image/clip.gif']), (GIF_BYTES, 'image/gif'))
            self.assertEqual(builder.decode_data_uri(mapping['still%20image.png']), (png, 'image/png'))

    def test_clipboard_skips_unscoped_paths_and_non_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            files = root / 'project' / 'files'
            images = root / 'project' / 'image'
            files.mkdir(parents=True)
            images.mkdir()
            (files / 'notes').write_text('plain text', encoding='utf-8')
            (images / 'bad.png').write_text('plain text', encoding='utf-8')
            (images / 'wrong.jpg').write_bytes(GIF_BYTES)
            (root / 'outside.gif').write_bytes(GIF_BYTES)
            (images / 'link.gif').symlink_to(root / 'outside.gif')
            (images / 'local.gif').write_bytes(GIF_BYTES)
            references = [
                'notes', '../image/bad.png', '../image/wrong.jpg',
                '../../outside.gif', '../image/link.gif', str(images / 'local.gif'),
                'https://example.com/clip.gif', '//example.com/clip.gif',
            ]
            out = files / 'post.html'
            markdown = '\n\n'.join(f'![图]({ref})' for ref in references)
            self.assertEqual(builder.write_clipboard_assets(out, {}, {}, files, markdown), '')
            self.assertFalse(builder.clipboard_assets_path(out).exists())

    def test_both_builders_preserve_gif_bytes_and_matching_image_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            files, images = root / 'files', root / 'image' / 'post'
            files.mkdir()
            images.mkdir(parents=True)
            (images / 'clip.gif').write_bytes(GIF_BYTES)
            reference = '../image/post/clip.gif'
            job = {'article_markdown': f'# 标题\n\n![演示]({reference})', 'visuals': {}}
            job_path = files / 'post.job.json'
            job_path.write_text(json.dumps(job), encoding='utf-8')
            url = 'https://example.com/clip.gif'
            receipt = {
                'status': 'success',
                'source_fingerprint': manifest.compute_source_fingerprint(job, files),
                'body_uploads': [{'kind': 'body', 'url': url}],
            }
            builder.platform_image_result_path(job_path).write_text(json.dumps(receipt), encoding='utf-8')
            for entry in ('cli', 'bundle'):
                with self.subTest(entry=entry):
                    out = files / f'{entry}.html'
                    if entry == 'cli':
                        with patch.object(sys, 'argv', ['builder', str(job_path), str(out)]):
                            builder.main()
                    else:
                        packager.render_html(job.copy(), job_path, out, builder.DEFAULT_TEMPLATE, None)
                    data = builder.read_bootstrap(out.read_text(encoding='utf-8'))
                    script = (files / data['clipboardAssetsScript']).read_text(encoding='utf-8')
                    mapping = json.loads(script.split(' = ', 1)[1].rstrip(';\n'))
                    self.assertEqual(builder.decode_data_uri(mapping[reference]), (GIF_BYTES, 'image/gif'))
                    self.assertEqual(data['platformImageUrls'], [url])

    def test_remote_urls_remain_rejected(self):
        source = '![x](https://example.com/x.png)'
        self.assertEqual(manifest.embed_local_markdown_images(source, Path('.')), source)
        with self.assertRaises(SystemExit):
            manifest.validate_publish_image_sources(source, {})

    def test_gif_never_silently_becomes_jpeg(self):
        image = publisher.LocalImage(Path('/nonexistent.gif'), 'image/gif', 720, 405)
        with patch.object(publisher, 'normalize_body_image_with_sips') as fallback:
            with self.assertRaisesRegex(SystemExit, '未转换为静态图'):
                publisher.normalize_body_image(image)
            fallback.assert_not_called()
