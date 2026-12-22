import { loadWorkbenchTemplate } from './workbench-template.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const template = loadWorkbenchTemplate();
const adapterRegistry = JSON.parse(fs.readFileSync(
  new URL('../wechat-article-pipeline/references/platform-adapters.json', import.meta.url),
  'utf8',
));
delete adapterRegistry.schema_version;

function extractFunction(name) {
  const marker = `function ${name}(`;
  const start = template.indexOf(marker);
  assert.notEqual(start, -1, `${name} must exist in the workbench template`);
  const bodyStart = template.indexOf(') {', start) + 2;
  let depth = 0;
  for (let index = bodyStart; index < template.length; index += 1) {
    if (template[index] === '{') depth += 1;
    if (template[index] === '}') depth -= 1;
    if (depth === 0) return template.slice(start, index + 1);
  }
  throw new Error(`Could not extract ${name}`);
}

const platformHelpers = new Function('PLATFORM_ADAPTERS', [
  extractFunction('platformAdapter'),
  extractFunction('platformHeadingTag'),
  extractFunction('platformClipboardImagePolicy'),
  extractFunction('platformUsesNativeSelection'),
  'return { platformHeadingTag, platformClipboardImagePolicy, platformUsesNativeSelection };',
].join('\n'))(adapterRegistry);

test('platform heading adapters preserve each editor schema', () => {
  assert.equal(platformHelpers.platformHeadingTag('wechat', 'H2'), 'H2');
  assert.equal(platformHelpers.platformHeadingTag('toutiao', 'H2'), 'H1');
  assert.equal(platformHelpers.platformHeadingTag('toutiao', 'H5'), 'H1');
  assert.equal(platformHelpers.platformHeadingTag('xiaohongshu', 'H2'), 'H1');
  assert.equal(platformHelpers.platformHeadingTag('xiaohongshu', 'H3'), 'H2');
  assert.equal(platformHelpers.platformHeadingTag('xiaohongshu', 'H6'), 'H2');
});

test('platform copy uses the image representation accepted by each editor', () => {
  assert.equal(platformHelpers.platformClipboardImagePolicy('wechat', 6, 6), 'embedded-data');
  assert.equal(platformHelpers.platformClipboardImagePolicy('toutiao', 6, 6), 'hosted-url');
  assert.equal(platformHelpers.platformClipboardImagePolicy('toutiao', 6, 5), 'embedded-data');
  assert.equal(platformHelpers.platformClipboardImagePolicy('xiaohongshu', 6, 6), 'embedded-data');
  assert.equal(platformHelpers.platformClipboardImagePolicy('xiaohongshu', 6, 0), 'embedded-data');
  assert.equal(platformHelpers.platformUsesNativeSelection('wechat'), false);
  assert.equal(platformHelpers.platformUsesNativeSelection('toutiao'), true);
  assert.equal(platformHelpers.platformUsesNativeSelection('xiaohongshu'), true);
});

test('platform preview selector precedes typography and drives one semantic source', () => {
  assert.ok(template.indexOf('id="platformMode"') < template.indexOf('id="fontFamily"'));
  assert.match(template, /<option value="wechat" selected>微信格式<\/option>/);
  assert.match(template, /<option value="toutiao">头条格式<\/option>/);
  assert.match(template, /<option value="xiaohongshu">小红书格式<\/option>/);
  assert.equal((template.match(/id="copyCurrentPlatform"/g) || []).length, 1);
  assert.doesNotMatch(template, /id="copy(?:Wechat|Toutiao|Xiaohongshu)"/);
  assert.match(template, /preview\.innerHTML = buildPlatformPreviewHtml\(activePlatform\)/);
  assert.doesNotMatch(extractFunction('setPreviewEditingEnabled'), /activePlatform/);
});

test('Toutiao and Xiaohongshu copy from semantic HTML instead of flattened WeChat HTML', () => {
  const createClipboardBox = extractFunction('createClipboardBox');
  assert.match(createClipboardBox, /target === 'wechat'/);
  assert.match(createClipboardBox, /buildInlineWechatHtml\(true\)/);
  assert.match(createClipboardBox, /createSemanticArticleRoot\(target, \{ forClipboard: true \}\)/);
  assert.doesNotMatch(template, /data-xhs-image-marker|\[\[XHS_IMAGE_/);
  assert.match(template, /applyHostedImagesForClipboard/);
  assert.doesNotMatch(template, /wrapXiaohongshuImagesForClipboard/);
  assert.match(template, /platformAdapter\(target\)\.imagePolicy/);
  assert.match(template, /将内嵌原图复制/);
  assert.match(template, /张图片未准备完成，已停止复制/);
  assert.match(template, /ensureClipboardAssetsLoaded/);
  assert.match(template, /releaseClipboardAssets/);
  assert.match(extractFunction('buildInlineWechatHtml'), /removePlatformExternalLinks\(root\)/);
});

test('WeChat clipboard starts at cover and retains signature, GIF and body headings', () => {
  const normalize = new Function([
    extractFunction('removeWechatClipboardTitle'),
    extractFunction('normalizePlatformArticleRoot'),
    'return normalizePlatformArticleRoot;',
  ].join('\n'))();
  const makeRoot = entries => {
    const root = {
      children: entries.map(([tagName, content]) => ({ tagName, content })),
      querySelector(selector) {
        return this.children.find(node => node.tagName.toLowerCase() === selector) || null;
      },
    };
    root.children.forEach(node => { node.remove = () => root.children.splice(root.children.indexOf(node), 1); });
    return root;
  };
  const body = [['IMG', 'cover.png'], ['P', '原创第359篇'], ['H2', '正文标题'],
    ['IMG', 'action.gif'], ['H1', '后续正文一级标题']];
  const root = makeRoot([['H1', '<strong>文章总标题</strong>'], ...body]);
  normalize(root, 'wechat');
  assert.equal(root.children.length, 6, 'preview must retain the title');
  normalize(root, 'wechat', { forClipboard: true });
  assert.deepEqual(root.children.map(({ tagName, content }) => [tagName, content]), body);

  const noCover = makeRoot([['H1', '文章总标题'], ['P', '开篇文字'], ['H2', '正文标题']]);
  normalize(noCover, 'wechat', { forClipboard: true });
  assert.deepEqual(noCover.children.map(node => node.content), ['开篇文字', '正文标题']);
  const noTitle = makeRoot([['P', '正文'], ['H2', '小标题']]);
  normalize(noTitle, 'wechat', { forClipboard: true });
  assert.equal(noTitle.children.length, 2);

  const inline = extractFunction('buildInlineWechatHtml');
  assert.match(inline, /forClipboard = false/);
  assert.match(inline, /if \(forClipboard\) removeWechatClipboardTitle\(root\)/);
  assert.ok(inline.indexOf('removeWechatClipboardTitle(root)') < inline.indexOf("setStyle('h1'"),
    'remove the title before heading conversion');
  assert.match(template, /content_html: buildInlineWechatHtml\(\)/,
    'API export must keep its existing default');
});

test('Toutiao refreshes WeChat-hosted image receipts without a manual page reload', () => {
  const refresh = extractFunction('refreshPlatformImagesFromWorkbench');
  const copy = extractFunction('copyPlatformContent');
  assert.match(refresh, /fetch\(location\.pathname, \{ cache: 'no-store' \}\)/);
  assert.match(refresh, /latest\.platformImageUrls/);
  assert.match(refresh, /PLATFORM_IMAGE_URLS = urls/);
  assert.match(copy, /target === 'toutiao'[^;]*await refreshPlatformImagesFromWorkbench\(\)/);
});

test('Toutiao manual copy does not require a WeChat draft', () => {
  assert.equal(platformHelpers.platformClipboardImagePolicy('toutiao', 2, 0), 'embedded-data');
  assert.equal(platformHelpers.platformClipboardImagePolicy('toutiao', 2, 1), 'embedded-data');
  assert.equal(platformHelpers.platformClipboardImagePolicy('toutiao', 2, 2), 'hosted-url');
  assert.doesNotMatch(extractFunction('evaluatePlatformReadiness'), /blockers.push.*公众号 HTTPS/);
});

test('manual Toutiao copy embeds every image and refuses incomplete preparation', async () => {
  const images = [{ src: '../a.gif' }, { src: '../b.png' }];
  const box = { querySelectorAll: selector => selector === 'img' ? images : [] };
  let copied = 0, removed = 0, released = 0, fail = false;
  const copy = new Function('evaluatePlatformReadiness', 'createClipboardBox', 'document',
    'platformClipboardImagePolicy', 'PLATFORM_IMAGE_URLS', 'inlineImagesForClipboard',
    'applyHostedImagesForClipboard', 'absolutizeImagesForClipboard', 'platformUsesNativeSelection',
    'copyBoxBySelection', 'writeClipboardHtml', 'releaseClipboardAssets',
    `return ${template.match(/async function copyRichHtmlForPlatform[\s\S]*?(?=\n    function )/)[0]};`)(
    () => ({ blockers: [] }), () => box,
    { body: { appendChild() {}, removeChild() { removed++; } } },
    platformHelpers.platformClipboardImagePolicy, [],
    async () => {
      if (fail) return { converted: 1, failed: 1 };
      images[0].src = 'data:image/gif;base64,R0lGODlh';
      images[1].src = 'data:image/png;base64,iVBORw0KGgo=';
      return { converted: 2, failed: 0 };
    },
    () => { throw Error('must not use incomplete hosted receipts'); },
    () => { throw Error('must not copy local URLs'); },
    () => true, () => { copied++; return true; }, async () => {}, () => { released++; },
  );
  const result = await copy('toutiao');
  assert.equal(result.imagePolicy, 'embedded-data');
  assert.equal(result.structure.images, 2);
  assert.match(images[0].src, /^data:image\/gif;/);
  assert.equal(copied, 1);
  fail = true;
  await assert.rejects(copy('toutiao'), /图片未准备完成/);
  await assert.rejects(copy('wechat'), /图片未准备完成/);
  assert.equal(copied, 1);
  assert.equal(removed, 3);
  assert.equal(released, 3);
});

test('a successful zero-image copy reports 无正文图片 on both browser handoffs', async () => {
  for (const target of ['xiaohongshu', 'toutiao']) {
    const saveStatus = {};
    const copy = new Function('activePlatform', 'platformAdapter', 'saveStatus', 'refreshPlatformImagesFromWorkbench',
      'updatePlatformReadiness', 'copyWarning', 'copyRichHtmlForPlatform',
      'let lastPlatformCopyResult; return async ' + extractFunction('copyPlatformContent'))(
      target, name => adapterRegistry[name], saveStatus, async () => {},
      () => ({ warnings: [], blockers: [] }), {},
      async () => ({ structure: { images: 0, h1: 1, h2: 1 }, strategy: 'native-selection' }),
    );
    assert.equal((await copy(target)).structure.images, 0);
    assert.match(saveStatus.textContent, /^已复制.*无正文图片/);
  }
});
