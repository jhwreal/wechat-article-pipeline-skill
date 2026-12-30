---
name: wechat-article-pipeline
description: Use when producing Chinese WeChat/公众号 article packages, checking articles on "检查" or "检查一下", editable workbenches, image planning, WeChat draft API delivery, Toutiao/Xiaohongshu Chrome sync, three-platform drafts, or explicit "打开秘书模式" requests.
---

# WeChat Article Pipeline

Create/check local articles. Create external drafts or publish only when requested.

## Core Decisions

- When the user explicitly requests AGY drafting (“用 AGY 写一篇文章” or “write an article with AGY”), or when acting as the AGY writer, follow the [AGY drafting guide](references/agy.md). Skip this guide for other tasks.
- If AGY drafting encounters a permission or approval block, pause and ask the user directly in chat. Explain what access is needed and what would be shared with whom. Wait for explicit authorization before requesting the same operation again. Never change the workflow to get past a block.
- For article "检查" or "检查一下", read [Check Mode](references/article-check.md) before drafting. Report findings and improvements; edit only when requested. Respect narrower checks.
- When the user asks to annotate a term, follow [annotations.md](references/annotations.md): use “（注1）” in the text and numbered explanations in a final appendix.
- Read [writing-donts.md](references/writing-donts.md) before drafting or revising; check articles against it before delivery, repackaging, or publishing, preserving its contextual scope and user-text rules.
- If the workspace has `.local/writing-style-system.md`, read only that rules file before drafting or revising. Before platform writes, finish the per-article style review and log entry in [style-learning.md](references/style-learning.md); remind the user when pending entries reach 50.
- Select sparse pull quotes while drafting; follow [Focus Review](references/style-guide.md#focus-review) for full checks and delivery, including missing-quote suggestions.
- Require the first Markdown H1 as the sole title; rename there.
- Enable secretary mode only on explicit "打开秘书模式", for this request; read [style-guide.md](references/style-guide.md). Do not mention it unless asked.
- Infer briefs from rough ideas. Integrate additions and corrections as reader-facing prose per [workflow.md](references/workflow.md), preserving explicit verbatim instructions and quotations.
- For "不配图", "只排版", or "直接格式化", use the no-image path. If image generation is unavailable, follow the capability fallback in [image-production.md](references/image-production.md); do not silently drop requested images.
- For articles that need video materials, follow [video-materials.md](references/video-materials.md): auto-download the highest available quality (warn the user if quality is low), place videos first in suitable positions, cite only the source in prose/captions without internal processing notes (W002), and when a GIF-converted workbench is requested for Toutiao, keep each GIF <= 10 MB.
- For 补图, continuation, or missing assets, use the missing-image path; preserve finished images.
- If the user asks to导入草稿箱, create the WeChat text/image draft through official APIs only (never private `mp.weixin.qq.com` endpoints). When the article includes local MP4 videos under Antigravity (built-in Browser Subagent), follow [publishing-wechat-video-browser.md](references/publishing-wechat-video-browser.md) after API draft creation to upload videos to 素材库, insert them at their target paragraphs, and save the draft.
- Toutiao: with native foreground Chrome Computer Use, follow [publishing-toutiao.md](references/publishing-toutiao.md) exclusively. Otherwise use the Antigravity [Browser Subagent handoff](references/publishing-toutiao-browser.md) when available, without mixing drivers. Hand off the workbench for manual copy if neither is available.
- Toutiao publish authorization: a user-authored instruction to “发头条”, “发布头条”, or schedule a Toutiao post is already the confirmation to submit that same content to Toutiao at the stated time. Do not ask for a second publish confirmation in the same workflow; pause only when a material choice is missing or changed, or for CAPTCHA, authentication, or a platform hard blocker.
- Xiaohongshu: use [Chrome inspection and Computer Use clipboard](references/publishing-xiaohongshu.md) when available. Antigravity without native Computer Use follows [its browser handoff](references/publishing-xiaohongshu-browser.md). If inspection or rich paste is unavailable, report the missing verification and hand off the workbench.
- Three-platform sync: read [publishing-three-platform.md](references/publishing-three-platform.md), initialize its state, then create WeChat → Toutiao → Xiaohongshu drafts.

## Workspace Contract

Keep artifacts in the workspace unless directed otherwise:

- markdown: `<workspace>/files/<slug>.md`
- check report: `<workspace>/files/<slug>.check.md`
- optional heuristic output: `<workspace>/files/<slug>.focused.md`
- image jobs: `<workspace>/files/<slug>.image-jobs.json`
- HTML workbench: `<workspace>/files/<slug>.html`
- job: `<workspace>/files/<slug>.job.json`
- optional publish manifest: `<workspace>/files/<slug>.publish-manifest.json`
- images: `<workspace>/image/<slug>/cover.png`, `body-*.png`, `closing.png`

Never leave final assets in temp or `$CODEX_HOME/generated_images`.

## Default Article Path

1. Inspect `files/` and `image/` before choosing a slug.
2. Draft and select focus marks in Markdown using [workflow.md](references/workflow.md) and [style-guide.md](references/style-guide.md).
3. Place visual placeholders in the markdown only when images are desired: `cover`, `body-1`, `body-2`, ..., `closing`.
4. Plan once:

```bash
python3 <skill>/scripts/postprocess_wechat_article.py \
  <workspace>/files/<slug>.md \
  <workspace>/files/<slug>.html \
  --workspace <workspace> \
  --article-slug <slug> \
  --jobs-out <workspace>/files/<slug>.image-jobs.json \
  --no-focus-marking \
  --support-dir <workspace>/files/wechat-article-pipeline/<slug> \
  --plan-only
```

5. Follow [image-production.md](references/image-production.md): single-pass queue, currently available worker slots, strict 3:2 visuals.
6. Rerun without `--plan-only` to build the package. Add `--publish-manifest` only for requested API draft handoff.
7. Run `verify_wechat_article_package.py <workspace>/files/<slug>.html`; fix failures and complete Focus Review.
8. Follow [delivery.md](references/delivery.md): editable delivery needs verified URL then HTML; static delivery needs files.

WeChat clipboard output excludes the first Markdown H1 (article title), starting at the cover when present; keep the signature and body headings. Preview and source retain the title.

Mount only the active platform preview from the sole Markdown source. Cache semantic HTML; embed images only while copying.

## Fast Paths

No-image formatting:

```bash
python3 <skill>/scripts/postprocess_wechat_article.py \
  <workspace>/files/<slug>.md \
  <workspace>/files/<slug>.html \
  --no-images \
  --no-focus-marking \
  --support-dir <workspace>/files/wechat-article-pipeline/<slug>
```

No-body-image draft delivery:

```bash
python3 <skill>/scripts/postprocess_wechat_article.py \
  <workspace>/files/<slug>.md \
  <workspace>/files/<slug>.html \
  --no-images \
  --no-focus-marking \
  --publish-manifest \
  --cover-image <workspace>/image/<slug>/cover.png
```

No-image WeChat drafts still need one cover for `thumb_media_id`; keep it out of the body.

Missing-image jobs only:

```bash
python3 <skill>/scripts/postprocess_wechat_article.py \
  <workspace>/files/<slug>.md \
  <workspace>/files/<slug>.html \
  --workspace <workspace> \
  --article-slug <slug> \
  --jobs-out <workspace>/files/<slug>.image-jobs.json \
  --no-focus-marking \
  --missing-only \
  --plan-only
```

Generate listed images; package without `--missing-only`.

## Publishing Path

Before platform writes, follow [pre-publish-check.md](references/pre-publish-check.md): automatically check unchecked articles unless explicitly skipped. Report findings; continue authorized delivery without pending content decisions. Do not ask permission to check. Record only completed checks.

Read [publishing.md](references/publishing.md) before WeChat API calls. Dry-run first. First draft consumes its issue. Re-imports across sessions require a matching receipt, `--same-session-revision` and `--update-draft`. Same ID, no advance. Stop on conflicts. Never auto-create duplicates or publish/group-send by default.

Inspect every live WeChat API result immediately. On `40164` or an IP-allowlist error, stop the entire delivery chain: do not retry, upload, package, or continue to Toutiao/Xiaohongshu. Report the outbound IP, ask the user to allowlist it, end the turn, and resume only after acknowledgment.

For Toutiao and Xiaohongshu, load their publishing reference before the first browser write. Follow each platform’s handoff, verification, submission latch, and recovery limits. Never repeat a possible final submission.

## Safety Rules

- Overwrite existing packages only when requested for that slug/file.
- Delete Markdown, images, jobs, manifests, or support files only with explicit permission.
- Do not install dependencies, modify agent config, switch accounts, or edit `.env` credentials unless the user explicitly approves that action.
- No nested agent runtimes or custom API runners for normal images.
- Keep `cover.png`; crop previews never replace it.
- Enable Toutiao `头条首发` only with confirmed eligibility.
- Do not use Xiaohongshu creator-platform private APIs, Cookie export, localStorage export, token extraction, or request replay for delivery.
- Publish no external hyperlinks in WeChat, Toutiao, or Xiaohongshu bodies. Keep source names plain; evidence links go in reports/support files.

## Acceptance Checklist

Confirm:

- artifacts stay under the workspace, share one slug, contain every requested 3:2 visual, and leave no unresolved `{{visual:*}}`
- `verify_wechat_article_package.py` reports `status: ok`; delivery matches [delivery.md](references/delivery.md), including a reachable server for editable workbenches
- Markdown uses relative image paths; all previews derive from it and preserve semantic headings and image positions
- Toutiao manual copy must not require a WeChat draft: use complete HTTPS receipts when available, otherwise embed all original images (including GIF), never loopback image URLs. Verify target-editor uploads before claiming delivery; Xiaohongshu embeds images during copy
- Record the actual UI driver. Keep Toutiao foreground automation exclusive to Computer Use on that route. Xiaohongshu uses its documented Chrome inspection and a single rich paste. Reopen the saved draft to verify it. Stop on failed checks.
- delivery reports result paths, status, verified structure/images, and any public URL; platform bodies contain no external links
- added or revised prose stands alone for readers without chat residue, respecting requested verbatim text and quotations

## References

- Drafting: [workflow.md](references/workflow.md), [style-guide.md](references/style-guide.md), [style-learning.md](references/style-learning.md).
- Images & Video: [image-production.md](references/image-production.md), [image-rules.json](references/image-rules.json), [video-materials.md](references/video-materials.md).
- Contracts: [job-schema.md](references/job-schema.md).
- Delivery: [publishing.md](references/publishing.md), [publishing-wechat-video-browser.md](references/publishing-wechat-video-browser.md), [publishing-three-platform.md](references/publishing-three-platform.md), [publishing-toutiao.md](references/publishing-toutiao.md), [publishing-toutiao-browser.md](references/publishing-toutiao-browser.md), [publishing-xiaohongshu.md](references/publishing-xiaohongshu.md), [publishing-xiaohongshu-browser.md](references/publishing-xiaohongshu-browser.md).
- Debug workbench rendering only: [wechat-md-workbench.template.v3.html](assets/templates/wechat-md-workbench.template.v3.html).
- Read [.env.example](.env.example) only for requested API setup.
