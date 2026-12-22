import { loadWorkbenchTemplate } from './workbench-template.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const template = loadWorkbenchTemplate();
function extract(name) {
  const start = template.search(new RegExp(`^    (?:async )?function ${name}\\(`, 'm'));
  assert.ok(start >= 0, name);
  const next = template.slice(start + 1).search(/^    (?:async )?function /m);
  return template.slice(start, start + 1 + next);
}
const helpers = ['escapeHtml', 'isSafeMarkdownUrl', 'inlineFormat', 'getMarkdownBlocks',
  'previewBlockAttributes', 'measureCellVisualWidth', 'computeTableColumnWidths',
  'formatTableCell', 'statusTableGroups', 'parseTable', 'blockquoteToHtml', 'markdownToHtml'];
const context = {};
vm.createContext(context);
vm.runInContext(helpers.map(extract).join('\n'), context);
const cases = JSON.parse(fs.readFileSync('tests/fixtures/markdown-semantics.json', 'utf8'));
test('title and first paragraph have separate editable ranges without a blank line', () => {
  const html = context.markdownToHtml('# 标题\n首段。\n\n第二段。');
  assert.match(html, /<h1 [^>]*>标题<\/h1>\s*<p [^>]*data-source-line="2"[^>]*>首段。<\/p>/);
  assert.match(html.replace(/<h1\b[\s\S]*?<\/h1>/, ''), /首段。/);
});
for (const example of cases) {
  test(`shared Markdown semantics: ${example.name}`, () => {
    const rendered = context.markdownToHtml(example.markdown);
    const plain = rendered.replace(/<[^>]+>/g, '');
    let cursor = 0;
    for (const fragment of example.text) {
      const at = plain.indexOf(fragment, cursor);
      assert.ok(at >= 0, fragment);
      cursor = at + fragment.length;
    }
    const positions = (example.images || []).map(name => rendered.indexOf(name));
    assert.ok(positions.every(position => position >= 0));
    assert.deepEqual(positions, [...positions].sort((a, b) => a - b));
  });
}

test('escaped punctuation stays literal and inline code is not formatted', () => {
  assert.equal(context.inlineFormat(context.escapeHtml(String.raw`And f\*\*k Sam Altman.`)), 'And f&#42;&#42;k Sam Altman.');
  assert.equal(context.inlineFormat('And f**k Sam Altman.'), 'And f**k Sam Altman.');
  assert.equal(context.inlineFormat(context.escapeHtml(String.raw`\[plain\] \<tag\> C:\temp`)), '&#91;plain&#93; &lt;tag&gt; C:\\temp');
  assert.equal(context.inlineFormat(context.escapeHtml(String.raw`\`literal\``)), '&#96;literal&#96;');
  assert.equal(context.inlineFormat(context.escapeHtml(String.raw`\*literal\* **bold**`)), '&#42;literal&#42; <strong>bold</strong>');
  assert.equal(context.inlineFormat(context.escapeHtml('`f\\*\\*k **bold** [x](https://example.com)`')), '<code>f\\*\\*k **bold** [x](https://example.com)</code>');
});

test('compact tables distribute widths and preserve alignment and line breaks', () => {
  const rendered = context.markdownToHtml('| A | 说明 |\n| :---: | ---: |\n| 1 | 示例<br>第二行 |');
  assert.match(rendered, /data-align="center"/);
  assert.match(rendered, /data-align="right"/);
  assert.match(rendered, /示例<br>第二行/);
  const widths = [...rendered.matchAll(/<th .*?data-col-width="(\d+)%"/g)].map(m => Number(m[1]));
  assert.equal(widths[0] + widths[1], 100);
  assert.ok(widths[1] > widths[0]);
});

test('grouped tables share widths, source mapping and complete descriptions', () => {
  const source = cases.find(c => c.name === 'status-groups').markdown;
  const rendered = context.markdownToHtml(source);
  assert.equal(rendered.match(/data-source-block=/g).length, 1);
  assert.equal(rendered.match(/<table /g).length, 2);
  assert.equal(rendered.match(/<td /g).length, 8);
  assert.match(rendered, /生产电池<br>仅限储能/);
  const widths = [...rendered.matchAll(/<th .*?data-col-width="(\d+)%"/g)].map(m => Number(m[1]));
  assert.deepEqual(widths.slice(0, 2), widths.slice(2));
  assert.equal(widths[0] + widths[1], 100);
  for (const input of [source.replace('状态', '评分'), source.replace('保留', ''), source.replace('保留', '[保留](ref)')]) {
    assert.equal(context.markdownToHtml(input).match(/<td /g).length, 12);
  }
});

test('short labels get space beside long text and wide tables retain fallback', () => {
  const widths = context.computeTableColumnWidths;
  assert.deepEqual([...widths(['公司', '业务', '备注'], [['六个字公司名', '简介'.repeat(30), '年内调出']])], [30, 49, 21]);
  assert.deepEqual([...widths(['公司', '业务'], [['六个字公司名-W', '业务'.repeat(15)]])], [39, 61]);
  assert.deepEqual([...widths(['甲', '乙', '丙', '丁'], [])], [25, 25, 25, 25]);
  assert.equal(widths(['甲', '乙', '丙', '丁', '戊'], []), null);
});
