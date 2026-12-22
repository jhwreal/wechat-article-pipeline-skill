# 三平台草稿同步与恢复

发布前按 [自动检查与隐藏记录](pre-publish-check.md) 处理：用户未明确跳过且当前稿无有效检查时，自动检查并在对话中报告结果；无待决定的内容问题就继续本次授权流程，不询问是否开始检查。草稿、立即/定时发布均适用，同篇同版跨平台复用结果。

仅在用户明确要求同步三个平台时使用。三平台同步默认只创建或保存草稿，不等于公开发布。

## 单一内容源

- 最终 Markdown 是唯一正文源；微信、头条和小红书只是平台适配视图。
- 复制前在工作台下拉框选择目标格式，再点击唯一的“复制为当前平台格式”按钮。
- 微信使用官方 API；头条和小红书按当前 Agent 运行时能力选择单一 UI 驱动：具备真实前台应用 Computer Use 时走已登录真实 Chrome + macOS 系统剪贴板（[publishing-toutiao.md](publishing-toutiao.md) / [publishing-xiaohongshu.md](publishing-xiaohongshu.md)），无 Computer Use 但具备内置 Browser Subagent 时走独立浏览器路径（[publishing-toutiao-browser.md](publishing-toutiao-browser.md) / [publishing-xiaohongshu-browser.md](publishing-xiaohongshu-browser.md)），并在平台结果中记录 `ui_driver`；两者严禁混用。
- 正常顺序是微信 → 头条 → 小红书。头条可以复用与当前文章、图片版本一致的微信上传回执；没有有效回执时复制原图内嵌内容，不要求先创建微信草稿。

## 可恢复状态

开始写入任何平台前创建状态文件：

```bash
python3 <skill>/scripts/platform_delivery_state.py init \
  <workspace>/files/<slug>.three-platform-result.json \
  --slug <slug> \
  --markdown <workspace>/files/<slug>.md
```

状态文件的文章标题由 `--markdown` 中的第一个 H1 自动读取，不接受另一份独立标题。

初始化会计算正文及本地图片的版本指纹。正文、图片或标题变化后再次运行 `init`，会把上一轮完整记录保存在 `history`，再建立新的待同步状态；存在未确认的提交时会停止，先核实原提交结果。`summary` 返回 `stale` 时必须重新初始化，不能沿用旧的 `verified`。

每个平台完成、失败或结果未知后，先写它自己的结果文件，再合并到总状态：

平台结果必须带上本轮总状态 `article.source_fingerprint`，字段名为 `delivery_source_fingerprint`（也兼容 `source_fingerprint`）。在开始平台操作前固定此值，不能在操作后补上另一个版本的指纹。微信 API 回执在有关联 Markdown 时自动记录该字段；头条和小红书由本轮执行者连同核验结果记录。

```bash
python3 <skill>/scripts/platform_delivery_state.py record \
  <workspace>/files/<slug>.three-platform-result.json \
  wechat|toutiao|xiaohongshu \
  <workspace>/files/<slug>.<platform>-result.json
```

需要恢复时先运行 `summary`，只继续 `pending`、`ready` 或已经明确失败且允许重试的平台。`verified` 平台不得重复创建草稿；`submission_maybe_sent=true` 是单向锁，不能通过重启任务或重写结果文件恢复为 `false`。

## 顺序与门槛

1. 本地包验证通过，保存最终 Markdown 指纹。
2. 微信 API dry-run 通过后创建并验证草稿。普通图文草稿会把正文 HTTPS 图片地址写回工作台。含视频的专用清单保留主稿指纹，使用独立的 `--wechat-video-plan` 和 `--video-result`，工作台继续使用原图与 GIF，避免静态图错位。若文章包含本地 MP4 视频且当前运行在 Antigravity 内置浏览器环境，立即按 [publishing-wechat-video-browser.md](publishing-wechat-video-browser.md) 上传 MP4 到公众号素材库并插回该草稿原位置后保存复核，再继续后续平台。
3. 工作台选择头条格式。复制前检查必须显示可复制；缺少匹配当前正文和图片的完整托管回执时，工作台回退到原图内嵌复制。按本轮所选头条驱动一次复制和粘贴，只读核验后保存草稿。
4. 工作台选择小红书格式。按本轮所选小红书驱动一次复制和粘贴，核验 H1/H2 和托管图片，暂存后从列表重新打开核实正文与图片。
5. 三个结果都为 `verified` 后，总状态才是 `verified`。任何 `failed` 形成 `partial_failure`；任何可能已经提交但无法确认的结果形成 `unknown`，此时冻结写操作。

为公开或定时提交的每次操作分配固定的 `submission_id`，写入首次提交和后续只读核验记录。发生 `unknown` 后，只有同一平台、同一操作类型 `mode`、同一 `submission_id` 的实际回读才能确认。核对作品管理页、标题、时间和作品标识后才可填 `submission_verified=true`。保留 `submission_maybe_sent=true`。草稿重开成功不能解除公开提交的未知状态。缺少历史操作标识时需先人工核实，禁止推测或自动重发。

## 统一结果字段

总状态记录每个平台的：`status`、`mode`、`result_file`、预期/实测图片数、H1/H2 数、`clipboard_strategy`、`draft_verified`、`submission_maybe_sent`、`public_url`、错误信息和更新时间。平台专属字段继续保留在各自结果文件中。

微信创建成功不等于验证成功，合并为 `verified` 需要草稿 ID 和成功的 `draft_verification`。头条需要图片、H1 的预期与实测计数，小红书还需要 H2；这些字段应是非负整数，没有图片或对应标题时填 0。缺失或不一致不能通过验证。小红书 Browser Subagent 的草稿回执还需带上重开核验成功的 `draft_reopened=true`。历史 `submission_maybe_sent` 标记会保留；只有实际完成的回读核验才能把状态从未知变为已验证。
