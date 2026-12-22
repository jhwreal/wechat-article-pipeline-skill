import importlib.util
import sys
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'wechat-article-pipeline/scripts/style_learning_log.py'
sys.path.insert(0, str(SCRIPT.parent))
spec = importlib.util.spec_from_file_location('style_learning_log', SCRIPT)
log = importlib.util.module_from_spec(spec)
spec.loader.exec_module(log)


class StyleLearningLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name)
        self.path = log.log_path(self.workspace)

    def test_missing_log_has_zero_pending(self):
        result = log.status(self.path)
        self.assertFalse(result['exists'])
        self.assertEqual(result['pending'], 0)
        self.assertFalse(result['consolidation_due'])

    def test_append_creates_log_and_counts_entries(self):
        log.append(self.path, 'a-slug', '印证 真实体验\n优先', date='2026-12-19')
        result = log.append(self.path, 'b-slug', '删冗余', date='2026-12-20')
        self.assertEqual(result['pending'], 2)
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('- 2026-12-19｜a-slug｜印证 真实体验 优先\n', text)
        self.assertTrue(text.rstrip().endswith('- 2026-12-20｜b-slug｜删冗余'))

    def test_threshold_triggers_reminder(self):
        for i in range(3):
            result = log.append(self.path, f's{i}', 'x', date='2026-12-19', threshold=3)
        self.assertTrue(result['consolidation_due'])
        self.assertFalse(log.status(self.path, threshold=4)['consolidation_due'])

    def test_retry_of_identical_append_counts_only_once(self):
        for _ in range(2):
            result = log.append(self.path, 'post', '真实经历', date='2026-12-22')
        self.assertEqual(result['pending'], 1)
        self.assertEqual(log.append(self.path, 'post', '新证据', date='2026-12-22')['pending'], 2)

    def test_archived_entries_do_not_count(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            '# 日志\n\n## 已汇总 2026-12-19（并入规则 v1.0，2 条）\n\n- old1\n- old2\n\n## 待汇总\n\n',
            encoding='utf-8')
        self.assertEqual(log.status(self.path)['pending'], 0)
        self.assertEqual(log.append(self.path, 'new', 'y', date='2026-12-21')['pending'], 1)

    def test_mark_consolidated_archives_pending(self):
        log.append(self.path, 'a', 'x', date='2026-12-19')
        log.append(self.path, 'b', 'y', date='2026-12-19')
        result = log.mark_consolidated(self.path, version='v1.1', date='2026-12-30')
        self.assertEqual(result['archived'], 2)
        self.assertEqual(result['pending'], 0)
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('## 已汇总 2026-12-30（并入规则 v1.1，2 条）', text)
        self.assertTrue(text.rstrip().endswith('## 待汇总'))
        self.assertEqual(log.append(self.path, 'c', 'z', date='2026-12-31')['pending'], 1)

    def test_mark_consolidated_rejects_empty(self):
        log.append(self.path, 'a', 'x', date='2026-12-19')
        log.mark_consolidated(self.path, version='v1.1', date='2026-12-30')
        with self.assertRaises(ValueError):
            log.mark_consolidated(self.path, version='v1.2')

    def test_pending_must_be_last_section(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text('# 日志\n\n## 待汇总\n\n- a\n\n## 其他\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            log.status(self.path)


if __name__ == '__main__':
    unittest.main()
