# 用 AGY 写文章

用户明确指定 AGY 写稿时，Codex 负责完整文章流程，Gemini 只负责文字。已经在 AGY 中收到纯写作任务时，直接执行下一节，跳过 CLI 调用。

## AGY 写稿

先读项目根目录的 `AGENTS.md`、项目内的 `.local/writing-style-system.md`（如有）、本技能的 [SKILL.md](../SKILL.md) 和 [写作禁忌](writing-donts.md)。

遵循作者明确要求，自主完成标题、摘要、结构和正文。只返回 Markdown，不改文件、不再调用 AGY、不启动文章流水线、不生图或发布。原始口述中提到的配图、工作台等任务由 Codex 执行。

## Codex 调用

在包含项目 `AGENTS.md` 的工作区根目录启动 AGY CLI，使用 Gemini Neon（Medium）。

```bash
agy --model gemini-4-neon-medium --effort medium --print "$prompt"
```

`$prompt` 只包含下面这段指令和紧随其后的作者原始口述及写作要求。

> 先阅读当前目录的 AGENTS.md，按其指引读完项目写作规则和禁忌。你只负责文字创作，只返回 Markdown。以下是作者的原始口述和要求，请直接据此创作。

完整保留原文、顺序和语气，不总结、不润色、不改成提纲，不额外指定篇幅、结构、语气或免责声明。不传递账号凭据或 token。

调用失败先排查并重试。仍不可用时告知用户，未经同意不更换模型或自行代写。

## Codex 接手

核对事实和格式，保留 Gemini 的文风。事实疑点单独告知作者，不擅自在正文添加防御性解释。需要实质性改写时交回同一模型修订。

按常规流程完成配图计划、内置生图、图片入库、排版、首次交付基线保存和[可编辑工作台交付](delivery.md)。草稿箱导入和发布仍需用户明确要求。
