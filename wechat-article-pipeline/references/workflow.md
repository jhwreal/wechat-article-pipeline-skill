# Workflow

Use this file for article structure and interaction choices. Use `style-guide.md` for prose style and visual language. Use `publishing.md` only for official WeChat API delivery.

For article requests saying “检查” or “检查一下”, use [article-check.md](article-check.md) before the drafting path. A check-only request produces findings and suggestions; an explicit request to check and edit also uses the revision rules below.

## Default Structure

For ordinary WeChat or Toutiao-style explanatory posts:

1. Open with the reader's concrete confusion, pressure, or gap.
2. State the core claim in plain Chinese.
3. Explain the concept or mechanism with familiar examples.
4. Show why it matters in daily work, life, or decision-making.
5. Give one usable model, comparison, or next action.
6. End with a memorable takeaway, not a slogan.

Default assumptions:

- reader: general Chinese readers, not specialists
- length: about 1000 Chinese characters, under 2000 unless requested
- tone: clear, direct, thoughtful, friend-like
- stance: practical cognition gain, not report prose or empty attitude

## Interaction Rules

- If the user gives only a topic, infer the brief and write.
- Do not ask for a brief-confirmation round by default.
- Ask before continuing only when the missing answer changes the thesis, target reader, risk level, account choice, or delivery destination.
- When editing an existing article package, preserve the existing slug and asset relationship unless the user asks for a new package.
- When the task is title/body/image/package-only, handle only that layer instead of rerunning the whole path.

## Reader-Facing Revision Gate

Apply this hard gate to article prose written when adding, correcting, comparing, verifying, or expanding material in an existing article. Check-only findings stay in the separate report and do not authorize article edits.

- Treat follow-ups as editing briefs and evidence; integrate additions as reader-facing prose. Preserve text the user explicitly asks to keep verbatim and clearly marked quotations.
- Apply the following checks to agent-written prose; explicit verbatim text and quotations keep their wording. Make each generated insertion understandable without the assistant-user conversation.
- Remove request narration and editing meta-talk such as `你问到的`, `按你的要求`, `刚才提到`, `我查了一下`, `这里补充一下`, and `回答你的问题`. Also never write internal media-processing notes (such as `已去除平台标志`, `保留高清原片画质`, `高清原片已留存`) in prose or captions; keep only clean source attribution (see W002 in [writing-donts.md](writing-donts.md)).
- Integrate corrections as facts. Write `腾讯的表中列出的是 Claude Opus 5，并未包含 Claude Fable 5`, not `你问到的 Claude Fable 5，其实不在腾讯这张表里`.
- Direct address to the article reader is allowed when it belongs to the intended voice; references to what the user asked in chat are not.
- First-person language is allowed only for the author's real experience or stance, never for the assistant's research or editing process.
- Read each inserted paragraph in isolation before packaging. If it depends on the conversation or describes the request, rewrite it. Do not deliver until every insertion passes.

## Markdown Rules

- Use exactly one `#` title. Its first occurrence is the complete article title and the sole title source for the workbench, image plan, and every publishing target; rename the article by editing this H1, never by adding separate title metadata.
- Use `##` headings when the article has real internal turns.
- Use short paragraphs.
- Add visual placeholders only when images are wanted: `cover`, `body-1`, `body-2`, ..., `closing`. When the article needs video materials, follow [video-materials.md](references/video-materials.md) (highest-quality auto-download with low-quality warnings, video-first placement, source-only captions, and optional <=10 MB GIF-converted Toutiao workbench).
- For technical, tool, coding, workflow, or tutorial articles, wrap concrete names in backticks: project names, repositories, paths, commands, environment variables, API names, scripts, config keys, and literal UI/control names.
- Keep inline-code formatting separate from reading-focus marks.

## Focus Marking

Select and write focus marks into the source Markdown while drafting, following [Focus Marks and Focus Review](style-guide.md#focus-marks). Before delivery, review their meaning, density, and placement; if no sentence merits a pull quote, report the gap with structural and sentence suggestions.

Pass `--no-focus-marking` to `postprocess_wechat_article.py` in the normal skill workflow, including planning, final packaging, and incremental repairs, to preserve these editorial choices. The CLI still runs the legacy `mark_wechat_article_focus.py` heuristic when that flag is omitted; this compatibility behavior is not the skill's editorial default. If deliberately using it for candidate discovery, inspect its output, accept or reject each suggestion in the source Markdown, then package with `--no-focus-marking`. Never treat keyword scores or generated quote counts as editorial approval.

## Execution Choices

- Full package with images: use the default `postprocess_wechat_article.py --no-focus-marking --plan-only`, generate listed images, then rerun without `--plan-only`.
- Image production: use `image-production.md`; generate one image per slot from `generation_queue[].generation_prompt`, save directly to the final output, and let the user request regeneration if needed.
- Local handoff and saving: follow [delivery.md](delivery.md) for editable workbench URLs, static-file delivery, and service failures.
- No generated images: use `postprocess_wechat_article.py --no-focus-marking --no-images`.
- No body images + API draft delivery: still provide one cover image and use `postprocess_wechat_article.py --no-focus-marking --no-images --publish-manifest --cover-image <cover>`.
- Missing images only: use `postprocess_wechat_article.py --no-focus-marking --missing-only --plan-only`, generate only listed files, then rerun the normal package command.
- Verification: run `verify_wechat_article_package.py <html>` before delivery.
- API draft delivery: run publish dry-run first; add `--create-draft` only after the user explicitly asks for草稿箱. Do not use browser automation.

## Completion

Follow [delivery.md](delivery.md) for output order, service verification, and reporting unfinished work.
