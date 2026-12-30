# WeChat Official API Publishing

发布前按 [自动检查与隐藏记录](pre-publish-check.md) 处理：用户未明确跳过且当前稿无有效检查时，自动检查并在对话中报告结果；无待决定的内容问题就继续本次授权流程，不询问是否开始检查。草稿、立即/定时发布均适用，同篇同版跨平台复用结果。

Use this reference only when the user explicitly asks to push a generated article package to the WeChat Official Account draft box. Sending preview is separate and must also be explicitly requested.

## Official API scope

Use only official WeChat server APIs for text, body images, cover material, and draft creation or updates. Do not use private `mp.weixin.qq.com` backend endpoints and do not use Computer Use for the public account backend in this workflow.

Exception for local MP4 videos under Antigravity: official `add_material?type=video` yields `apiv_` assets that do not reliably enter WeChat's article-video review/selection flow. When an article includes local MP4 videos and runs under Antigravity (built-in Browser Subagent), first create the text + static-image draft through official APIs, then follow [publishing-wechat-video-browser.md](publishing-wechat-video-browser.md) to upload MP4s to 素材库 (`wxv_`), insert them into the API-created draft at their exact paragraph anchors, and save the draft (never publish).

Relevant official docs:

- Stable access token: <https://developers.weixin.qq.com/doc/subscription/api/base/api_getstableaccesstoken.html>
- Draft switch: <https://developers.weixin.qq.com/doc/subscription/api/draftbox/draftmanage/api_draft_switch.html>
- Add draft: <https://developers.weixin.qq.com/doc/subscription/api/draftbox/draftmanage/api_draft_add.html>
- [Update a draft](https://developers.weixin.qq.com/doc/subscription/api/draftbox/draftmanage/api_draft_update.html)
- Upload article body image: <https://developers.weixin.qq.com/doc/subscription/api/notify/message/api_uploadimage.html>
- Upload permanent material: <https://developers.weixin.qq.com/doc/subscription/api/material/permanent/api_addmaterial.html>
- Preview message: <https://developers.weixin.qq.com/doc/subscription/api/notify/message/api_preview.html>

Known coverage:

- The API can create a draft with title, author, digest, HTML content, cover `thumb_media_id`, comments, and crop strings.
- Body images must be uploaded through `cgi-bin/media/uploadimg`; WeChat filters external image links in article content.
- Cover images should be uploaded as permanent material through `cgi-bin/material/add_material?type=image`.
- Preview uses `cgi-bin/message/mass/preview` with `msgtype=mpnews` and the created draft `media_id`.
- Article author is account-scoped local config, not a hardcoded default. For the default account use `WECHAT_AUTHOR`; for named accounts use `WECHAT_ACCOUNT_<ALIAS>_AUTHOR`. If the selected account has no author configured, ask the user for it and store it in the corresponding `.env` field before creating a draft.
- Draft creation opens comments by default with `need_open_comment=1` and `only_fans_can_comment=0`, which means all readers can comment.
- Original declaration, reward/赞赏, automatic selected-comments, reward account, and collection selection are not available in the public draft API fields used here. Do not claim they were set. The user handles those manually in the WeChat UI if needed.
- The official selected-comment API is a later moderation action, not a draft setting: it requires a published `msg_data_id` and a concrete `user_comment_id`.
- Final publishing is not part of the default flow.

## Local config

For a shared workspace, bind the existing publisher env file in `<workspace>/.local/wechat-publisher-env.path` (one absolute path or `~/…`, no credentials). Keep the binding out of Git. Store article assets in `<workspace>/files/`. When explicitly overriding the binding, use the same path for packaging, manifest creation and publishing. A missing binding target must be fixed before continuing.

Publisher defaults and Official API credentials live in a local `.env` copied from the skill-local `.env.example`. The installable skill includes that template; `.env` is ignored by Git and must never be committed.

```text
.env
```

Shape:

```dotenv
WECHAT_APPID=
WECHAT_APPSECRET=
WECHAT_ACCOUNT_NAME=
WECHAT_AUTHOR=
WECHAT_SIGNATURE_AUTHOR=
WECHAT_ORIGINAL_ISSUE=1
WECHAT_PREVIEW_ACCOUNT=
```

For multiple Official Accounts, keep the environment variable suffix as an ASCII alias and store the public account name in a separate `NAME` field. Match by that name when creating a draft:

```dotenv
WECHAT_ACCOUNT_JUZI_NAME=橘子
WECHAT_ACCOUNT_JUZI_APPID=
WECHAT_ACCOUNT_JUZI_APPSECRET=
WECHAT_ACCOUNT_JUZI_AUTHOR=
WECHAT_ACCOUNT_JUZI_SIGNATURE_AUTHOR=
WECHAT_ACCOUNT_JUZI_ORIGINAL_ISSUE=
WECHAT_ACCOUNT_JUZI_PREVIEW_ACCOUNT=
```

Keep `<ALIAS>` to uppercase ASCII letters, numbers, and underscores. Avoid aliases ending in `_SIGNATURE`, `_ORIGINAL`, or `_PREVIEW`, because those suffixes combine with reserved fields such as `AUTHOR`, `ISSUE`, and `ACCOUNT`.

`WECHAT_AUTHOR` and `WECHAT_ACCOUNT_<ALIAS>_AUTHOR` are only for the official draft API author field. The visible byline under the cover image is separate: use `WECHAT_SIGNATURE_AUTHOR` / `WECHAT_ORIGINAL_ISSUE` for the default account, or `WECHAT_ACCOUNT_<ALIAS>_SIGNATURE_AUTHOR` / `WECHAT_ACCOUNT_<ALIAS>_ORIGINAL_ISSUE` for named accounts. The workbench renders `<signature author>的第<issue>篇原创` as a centered theme-green label with 14px regular-weight white text below the cover image. Without a leading cover, place the label before the first body paragraph. Local packaging can display `1` if no counter exists. Both dry-run and draft creation require the actual counter. Packaging leaves `.env` unchanged by default.

Before packaging for an authorized import, check the article’s `*.publish-manifest.wechat-api-result.json` (or the original custom receipt). A local workbench save alone never authorizes a remote update.

- For a new article, package normally and use `--create-draft --verify-draft`. The signed manifest uses `counter_policy=consume_on_success`. The publisher checks the counter and advances it once after creation.
- For the same article and account, even in a later conversation, use `--same-session-revision` and `--update-draft`. The standard receipt restores the consumed issue even if the job was rebuilt. With a custom receipt, keep the original job signature and pass the same `--out` to both publisher commands. The manifest uses `counter_policy=reuse_previous`. The counter must be above that issue and stays unchanged.
- If the user requests a revision and the receipt is missing, incomplete or inconsistent, recover the original receipt or reconcile the pending operation. Never guess an ID from the title, decrement the counter or retry an update as a create. Use a separate slug for a deliberately independent new article.

`--increment-original-issue` remains accepted for compatibility but is unnecessary for a signed first-draft manifest and is rejected for a same-session revision manifest. Use the package script's explicit `--increment-original-issue` only in a workflow that will not subsequently create the draft from that same manifest.

The publisher checks the selected account, AppID, byline identity and counter key before upload. Use the account credentials for manifests bound to an AppID. An explicit access token cannot establish that identity. A named account uses its own preview target or an explicit one-off target.

Before `draft/add` the publisher reserves the counter in an adjacent `*.pending.lock` file. The receipt records the reservation. A successful draft consumes the issue before verification or preview, and an explicit rejection releases it. A timeout with no known draft ID keeps the reservation. Stop and reconcile the original operation with the operator before changing a pending reservation. Never replay `draft/add` on an uncertain outcome. With a stored draft ID, continue using `--resume --out <original-receipt>` and the original manifest.

`NAME` is the account selector. `AUTHOR` is only the official draft API author and must not be used to identify credentials or the visible article signature.

When no `--account` is provided, exactly one configured account (default or named) is selected automatically. If both the default account and any named account are configured, or multiple named accounts exist, ask which public account to use. Pass its name/alias with `--account`; use `--account default` to choose the unprefixed `WECHAT_*` fields explicitly.

If `.env` is missing or lacks credentials for the selected account, ask the user for the account name, AppID, and AppSecret, then generate the file locally with restrictive permissions. Do not echo AppSecret in final answers or logs.

Named accounts never inherit credentials from the default account's legacy JSON config, even when a valid cached token exists. Supply a complete selected profile or explicit one-off credentials. New receipts record the resolved AppID and require the same identity when resuming; an explicit access token remains a one-off override and is not proof of account ownership. Legacy default-account config and receipts without an AppID remain supported.

Access token cache is local-only and outside the repo:

```text
~/.codex/wechat-article-pipeline/wechat-token-cache.json
```

The `.codex` directory name is historical; the same local cache path is shared no matter which agent (Codex, Claude Code, or others) runs this skill.

Never commit `.env` or token cache files.

## 手工复制微信正文

点击“复制为微信格式”仅复制题图及其后正文，不复制 Markdown 第一个 H1 总标题；没有题图时，保留标题之后的完整内容。题图、原创篇号、正文小标题和动图按原顺序保留。工作台预览和 Markdown 仍保留总标题，API 发布清单的标题字段不受影响。

## Manifest

Local packaging skips the publish manifest by default. Pass `--publish-manifest` to write `<html-stem>.publish-manifest.json` for an explicitly requested API handoff. It contains title, author, digest, rendered HTML, text, embedded cover/body images, image candidates, source fingerprints, optional preview account, and safety flags. New packages capture the original Markdown path and SHA-256 before focus marking and image substitution. Before dry-run or draft creation, verification checks that source snapshot, the current job and image bytes, and the workbench revision. Receipts retain the verified submitted snapshot instead of relabeling an old payload with a later disk revision. External image URLs are rejected because WeChat filters them and the uploader only accepts embedded images. The manifest must not contain original declaration, reward account, or collection fields.

When an older package has no source snapshot, only a Markdown companion that can be reconciled with its job is accepted. If prior automatic formatting cannot be verified, rebuild from the latest confirmed Markdown. Standalone legacy manifests without live source bindings remain usable but do not attest a current local Markdown revision.

Do not publish external hyperlinks in WeChat article bodies. Source names may remain as plain text, but remove every external anchor from the final Markdown/workbench content before manifest creation. Before `draft/add`, verify that `content_html` contains no external `<a href>` values. This is separate from image handling: uploaded WeChat body-image URLs in `img src` are required and are not article hyperlinks.

`content_html` is generated as a draft-safe stream: ordinary blocks are paragraphs, while Markdown tables remain semantic `table` / `thead` / `tbody` / `tr` / `th` / `td` elements with inline styles. Do not wrap the article body in `section` / `div`, and do not use `blockquote`, `pre`, `ul`, or `ol` in the API manifest. The WeChat draft editor can normalize those tags into extra blank editable lines around badges and code blocks. Inline black code blocks keep their internal padding inside a styled `<p>`; fenced code blocks may contain blank lines, but the full fenced block must stay together before conversion so closing backticks never leak into draft-box body text.

The manifest separates the article hero image from WeChat platform cover crops:

- `cover.src` is the original article cover image and remains the image used in the body content.
- `wechat_cover.crop_values.pic_crop_235_1` and `wechat_cover.crop_values.pic_crop_1_1` are the crop coordinates sent to the draft API.
- `wechat_cover.crop_previews` points to generated preview assets such as `cover.wechat-235.png` and `cover.wechat-1x1.png`.

For no-body-image draft delivery, WeChat still requires a cover `thumb_media_id`. Use `postprocess_wechat_article.py --no-focus-marking --no-images --publish-manifest --cover-image <cover>` so the cover is uploaded for the draft payload but not inserted into `content_html`. In this mode `content_html` may contain zero body images; that is valid as long as `cover.src` is a data image.

If needed, regenerate it directly:

```bash
python3 scripts/make_wechat_publish_manifest.py output.job.json output.publish-manifest.json \
  --workbench-html output.html
```

For an in-place revision, rebuild through the main entry point to keep the visible signature and manifest policy aligned.

```bash
python3 scripts/postprocess_wechat_article.py article.md article.html --no-focus-marking \
  --workspace /path/to/workspace \
  --article-slug article-slug \
  --publish-manifest \
  --publisher-env-file /path/to/.env \
  --same-session-revision
```

## API flow

Local dry-run first; this is the default and makes no network calls:

```bash
python3 scripts/publish_wechat_api.py output.publish-manifest.json
```

Create the first draft with the selected account.

```bash
python3 scripts/publish_wechat_api.py output.publish-manifest.json \
  --create-draft \
  --env-file /path/to/.env \
  --account 橘子 \
  --remember \
  --check-draft-switch \
  --verify-draft
```

Omit `--account` only when `.env` contains exactly one configured credential profile in total. If default and named credentials coexist, select one explicitly; use `--account default` for the unprefixed pair.

### Update the original draft

Run the same dry-run first. For a revision it validates the existing receipt and writes a sibling `*.dry-run.json`. Pass the original live receipt to the update, never the dry-run file.

```bash
python3 scripts/publish_wechat_api.py article.publish-manifest.json --dry-run --account 橘子
python3 scripts/publish_wechat_api.py article.publish-manifest.json --update-draft --account 橘子
```

The publisher checks AppID, alias, manifest path, Markdown path and issue. Before uploading, it reads the original ID and checks for a single article with the previous title and cover. New verified receipts also protect the remote HTML against intervening edits. Older receipts without a content hash cannot detect body-only edits. Reconcile known manual changes first. Video handoffs and multi-article drafts are excluded.

Build the payload from the latest local HTML. Never resubmit HTML returned by WeChat. The publisher preserves paragraph spacing and signature alignment, reuses an unchanged permanent cover when its hash is known, backs up the previous receipt, then calls `draft/update` at index 0. Mandatory readback checks title, text, image and table counts, cover and paragraph layout. Report the account, updated ID and result path.

For body images, match SHA-256 of the original decoded bytes before compression against the same draft’s last successful receipt. Only reuse trusted WeChat image URLs. Keep local embedded sources in the manifest. Text edits, new captions, renames and reordering can reuse the same image URLs. Upload each new image once, even when it appears repeatedly. A missing fingerprint or unusable URL requires a fresh upload for that image.

The receipt retains one `body_uploads` entry per image occurrence in current article order, including duplicates. `body_image_count` counts placements, `body_upload_count` counts actual uploads and `body_reuse_count` counts reused placements. The cover uses a separate material ID.

After a confirmed update, resume a failed verification or preview with `--update-draft --resume --out <live-receipt>` and the unchanged manifest. An existing ID cannot confirm an interrupted write. If the write failed or its outcome is unknown, inspect WeChat and the saved `previous_receipt` before any retry.

### Optional preview

Send a preview only when explicitly requested:

```bash
python3 scripts/publish_wechat_api.py output.publish-manifest.json \
  --create-draft \
  --env-file /path/to/.env \
  --remember \
  --check-draft-switch \
  --verify-draft \
  --send-preview
```

If `manifest.preview.account` is empty, pass `--preview-account WECHAT_ID`. If an OpenID is available, pass `--preview-openid OPENID`.

The first import follows these steps.

1. Read the selected account credentials from `.env`, then obtain `access_token` from `cgi-bin/stable_token`, reusing a valid account-specific local cache when possible.
2. Optionally check the draft switch through `cgi-bin/draft/switch?checkonly=1`.
3. Upload each distinct body image once through `cgi-bin/media/uploadimg`.
4. Replace article image `src` values with WeChat image URLs.
5. Upload the cover through `cgi-bin/material/add_material?type=image`.
6. Build the `articles[0]` payload and call `cgi-bin/draft/add`.
7. Checkpoint the draft ID and consume a reserved issue. When requested, call `cgi-bin/draft/get` to check the title, nonempty body and expected number of tables.
8. For ordinary image drafts with an existing `workbench_html`, write the ordered uploaded body-image HTTPS URLs into that workbench's bootstrap data. The local Markdown and relative image paths stay unchanged; the open loopback workbench refreshes these URLs when Toutiao format is selected or copied, so no manual page reload is required. Xiaohongshu uses embedded image data already packaged in the workbench.
9. If and only if preview was explicitly requested, call `cgi-bin/message/mass/preview` with the created `media_id`.
10. Stop. Do not publish.

## Operational notes

- `stable_token` can return `40164` when the current IP is not in the official account IP whitelist. This is an immediate workflow-wide hard stop. As soon as the live command returns it, stop all remaining WeChat and cross-platform delivery work, do not retry, and immediately notify the user in the same turn. Quote the outbound IP parsed from `errmsg`, say clearly that no draft was created, and ask the user to add that IP in WeChat Official Account → Developer settings → IP whitelist. End the turn; retry only after the user explicitly confirms the whitelist was updated.
- `stable_token` can return `89503` when administrator confirmation is required. Stop and ask the user to confirm in WeChat.
- Preview is available only for certified accounts according to the official doc.
- `media/uploadimg` body images must be JPG or PNG and under 1 MB. The script targets 900 KiB when compression is needed, attempts to keep the best quality under that margin with Pillow when available, and otherwise stops with a clear message.
- Non-macOS image packaging and publishing workflows should have Pillow installed. macOS can use the system `sips` fallback for some cover-crop preview work, but Pillow is still recommended for pre-upload body-image compression.
- Cover permanent material supports larger image files, but it counts toward the official account material quota.
- Do not log AppSecret or access tokens in final answers.

## Safety

- Uploading generated images, creating a draft, and sending preview are allowed when the user requested this workflow and provided credentials.
- Reject draft submission when the rendered article body contains an external hyperlink. Remove the anchor while preserving its visible text, rebuild the manifest, and dry-run again.
- QR login and browser security prompts are not part of the API flow.
- Admin confirmation, IP whitelist, permission, and risk-control errors are user-handled.
- Final publish/group-send APIs are out of scope by default.

## GIF 与手工插入图片

正文中的相对路径图片必须在生成发布 manifest 时相对于 job 目录解析并内嵌，不能只处理 visual 占位符。GIF 不得静默转为首帧 JPEG；当前上传通道无法保留动画时必须明确阻断该上传，并保留工作台的手工原图复制能力。复制成功不代表目标编辑器已接收动画。

如果源 Markdown 中的 GIF 对应本地源 MP4 视频（例如 `image/<slug>/source/*.mp4`），且当前在 Antigravity 内置浏览器环境下导入微信草稿箱：保留源 Markdown 与主工作台中的 GIF 不变，先在支持目录生成去除该 GIF 行的微信 API 专用清单并调用官方 API 建草稿，再按 [publishing-wechat-video-browser.md](publishing-wechat-video-browser.md) 通过内置浏览器将 MP4 上传至素材库并插回草稿原位置后保存。
