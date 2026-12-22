# 微信视频素材上传与草稿插回（Antigravity 内置浏览器）

发布前按 [自动检查与隐藏记录](pre-publish-check.md) 处理：用户未明确跳过且当前稿无有效检查时，自动检查并在对话中报告结果；无待决定的内容问题就继续本次授权流程，不询问是否开始检查。若工作区存在 `.local/writing-style-system.md`，先按 [style-learning.md](style-learning.md) 完成本篇写作差异复盘并追加日志，再执行任何平台写入。

## 适用范围与为什么采用混合链路

- **前置素材准备规范**：涉及外部或官方视频下载、最高清晰度优先与低画质提醒、正文视频优先排布、图注只写出处不写内部处理过程注释（W002），以及面向今日头条的同步视频转 GIF（≤ 10MB）工作台生成，统一遵循 [视频素材引入与多平台交付规范](video-materials.md)。
- **适用条件**：用户明确要求将含本地视频的文章导入微信公众号草稿箱，且当前 Agent 运行时具备**内置浏览器 / Browser Subagent**（如 Antigravity）。
- **两段式分工（官方 API + 内置浏览器）**：
  1. **正文、排版、静态图片、封面与原创篇号**仍严格通过微信官方 API 导入（[publishing.md](publishing.md)），不改走浏览器整篇粘贴，也不调用私有 `mp.weixin.qq.com` 后台 HTTP 接口。
  2. **本地 MP4 视频上传与插回草稿**由 Antigravity 内置浏览器完成。
- **技术原因**：
  - 微信官方永久素材接口（`add_material?type=video`）上传的视频带有 `apiv_` 前缀，不承诺进入图文视频素材的正常审核与编辑器选用流程；图文正式可用的 `wxv_` 视频素材需通过公众号网页后台「内容管理 → 素材库 → 视频」上传。
  - 外部 Chrome DevTools MCP 的 `upload_file` 强制校验 `workspace roots`，跨目录上传本地 MP4 易被拒绝；因此 **Antigravity 下统一使用内置浏览器（Browser Subagent）的专用上传暂存区**，不依赖外部 Chrome DevTools MCP。
- **无内置浏览器时的降级边界**：
  - 若当前运行时不具备可上传本地文件的内置浏览器，在阶段 1 完成官方 API 草稿后立即停止，明确交付草稿 `media_id`、本地 MP4 路径及每个视频的目标段落位置，由用户手工补传；不得静默丢弃视频，也不得将 GIF 静默转为静态图上传。
- **硬性安全限制**：
  - 全程只做到**保存视频素材**与**保存为草稿**；**严禁点击「保存并发表」「发表」「群发」**。
  - 严禁绕过微信扫码登录、安全验证或 CAPTCHA，严禁调用未公开私有接口、导出 Cookie 或重放 Token。

## 阶段 0：盘点视频与锚点契约

在生成微信 API 发布清单前，先核对文章对应的全部本地视频文件（按公众号正文限制，单篇不超过 **10 个**视频）：

- **常见形态 A（GIF 预览 + 源 MP4）**：源 Markdown 为兼容工作台预览或今日头条而引用 `.gif`（如 `../image/<slug>/demo.gif`），对应源视频存放在 `image/<slug>/source/*.mp4` 或文章素材目录中。
- **常见形态 B（显式 MP4 素材）**：用户直接指定一个或多个本地 `.mp4` 文件及其应插入的正文位置。

为每个视频固定以下锚点字段（按正文从上到下顺序）：

- `local_path`：本地 MP4 绝对路径（确认文件存在、非空，并检查时长与体积）
- `video_title`：清晰准确的素材标题（≤ 64 字，例如「东疆亲海公园现场实拍看海鸥」；避免保留无意义哈希文件名）
- `before_paragraph`：紧邻目标位置**上方**的唯一完整句或段落末尾句
- `after_paragraph`：紧邻目标位置**下方**的唯一完整句或段落开头句
- `replaces_gif`（如有）：在微信草稿中由该 MP4 替代的 Markdown GIF 相对路径

## 阶段 1：官方 API 先建正文与静态图草稿

1. **保留主稿、主工作台和 GIF**
   - 先保存工作台编辑，确认同名 `.md`、`.job.json` 和 `.html` 对应同一版本。保留主稿里的 GIF 和混排预览。不要在正文添加临时占位文字。
   - 将阶段 0 的锚点按文中顺序放进 `files/support/<slug>/video-plan.json` 的 `videos` 数组。每项包含上述四个必填字段。若视频替换 GIF，填写 `replaces_gif` 并使 GIF 独占一行。两个锚点须能在 job 正文中原样唯一匹配。直接提供 MP4 时可省略 `replaces_gif`。
2. **生成独立的微信专用清单并执行官方 API 导入**
   - 在工作区执行下列命令，将 `<skill>`、`<slug>` 和 `<account>` 换成实际路径和目标账号。沿用工作区绑定的权威 `.env`。

     ```bash
     python3 <skill>/scripts/make_wechat_publish_manifest.py \
       files/<slug>.job.json files/support/<slug>/wechat.publish-manifest.json \
       --workbench-html files/<slug>.html --account <account> \
       --wechat-video-plan files/support/<slug>/video-plan.json
     ```

   - 脚本在内存中移除锚点之间已匹配的 GIF，记录主稿指纹、静态正文校验值、视频校验值和插入顺序。清单与主工作台分目录保存。若有未映射的 GIF，预检会中止，需先核实对应 MP4。主稿、图片或视频改动后重新生成清单。
   - 按 [publishing.md](publishing.md) 先执行本地 dry-run，再执行实网 `--create-draft --check-draft-switch --verify-draft`。
   - **IP 白名单硬熔断**：若返回 `40164` / `WECHAT_IP_WHITELIST_BLOCKED`，立即停止整条流程（不得继续上传视频或跨平台同步），回报出口 IP，待用户加白确认后再重试。
   - 成功后立即从 API 回执复制 `draft_media_id` 和 `manifest_sha256`，连同文章标题、目标公众号名称、原创篇号（如有）及 `video_handoff.videos` 原顺序写入本次视频回执，再进入阶段 2。

## 阶段 2：内置浏览器上传视频至公众号素材库

1. **暂存视频文件到上传目录**：
   - 在启动或恢复 Browser Subagent 前，将每个待上传的本地 MP4 复制为单段干净文件名（如 `<video-slug>.mp4`）放到当前会话 `<Artifact Directory Path>/browser_sandbox/uploads/<filename>`，并向子代理传入裸文件名。
   - `browser_sandbox/uploads/` 在跨站导航或子代理单轮结束后会自动清空。若子代理因扫码登录暂停，在用户登录完成、通过 `send_message` 恢复同一子代理前，**必须重新复制 MP4 到 `browser_sandbox/uploads/`**。
2. **在公众号网页后台上传并保存素材**：
   - 打开 `https://mp.weixin.qq.com/`，确认当前登录账号与阶段 1 导入草稿的公众号一致。若停在扫码登录或安全验证页，立即暂停请用户在内置浏览器窗格手动完成登录，完成后继续复用同一子代理会话。
   - 进入 **内容管理 → 素材库 → 视频**，点击 **添加** 打开「添加视频」页面。
   - 通过原生文件选择器（`setInputFiles` / `fileChooser.setFiles`）上传暂存的 MP4，等待上传完成且推荐封面加载完毕。
   - 选定封面，填入预先确定的 `video_title`（≤ 64 字），勾选 `我已阅读并同意《公众平台视频上传服务规则》`。
   - 点击 **保存**（如有弹窗确认则点「继续提交」；**严禁点击「保存并发表」**）。
   - 确认视频已出现在素材库列表中，记录初始状态（`转码中` / `审核中` / `已通过`）。多视频按正文顺序逐个上传保存。

## 阶段 3：打开草稿、按锚点插回视频并保存复核

1. **打开阶段 1 创建的草稿**：
   - 首次插入和中断恢复都要先核对当前公众号和阶段 1 的建稿回执。进入 **内容管理 → 草稿箱**，用完整标题筛选候选稿，禁止仅按标题或更新时间选稿。
   - 若界面显示可与 `draft_media_id` 直接比对的标识，必须一致。核对原创篇号（如有）、正文和每个视频的前后锚点，确认锚点成对、顺序正确且位置唯一。遇到同名草稿无法唯一确认、标识不符或正文已变更时，停止写入并请用户确认目标稿件。
2. **按锚点逐个插入视频**：
   - 恢复时先查看各锚点之间已有的视频。已确认插入的同一视频直接跳过，遇到不明视频或素材身份不确定时停止写入。不得仅凭本地记录重复插入。
   - 在正文编辑器中定位 `before_paragraph` 与 `after_paragraph`，将光标放到两段之间的独立空行上（不得改写原正文文字，不得破坏前后段落格式）。
   - 点击工具栏 **视频**，从素材库视频选择器中按 `video_title`、时长和上传时间选中刚上传的视频，点击 **确定** 插入视频播放器卡片。
   - 若视频刚保存仍处于短暂 `转码中` 状态尚不可选，稍等片刻刷新选择器列表；若平台明确限制未过审视频不可选用或报错，如实停止并回报状态，不得误选其他视频凑数。
   - 若读回正式视频 ID（如 `wxv_...`），如实记录。
3. **保存草稿并视觉验收**：
   - 全部视频插入完毕后，点击 **保存为草稿**（**严禁点击「发表」**）。
   - 验证以下四项后才可判定完成：
     1. 出现保存成功反馈（绿色「已保存」提示或底部状态栏显示最新 `HH:mm 已保存` 与正文字数）。
     2. 左侧「历史版本」出现本次 `网页版 · 手动保存` 记录。
     3. 按上述规则重新打开同一草稿，核对视频数量，滚动编辑器使每个已插入的视频播放器与前后锚点段落完整同屏可见，并留存截图。
     4. 主 Agent 必须亲自读取宿主返回的最终截图核验排版与视频位置，不得仅凭子代理文字汇报宣称成功。

## 可审计结果记录与中断恢复

在 `<workspace>/files/<slug>.wechat-video-result.json` 中记录本次视频上传与插稿回执。每次保存素材、保存草稿和重新打开核验后更新回执，未核验的字段保持待确认。

- `ui_driver`: 固定为 `browser-subagent`
- `browser_backend`: 固定为 `built-in`
- `account_name`、`draft_media_id`、`title`、`original_issue`（如有）
- `videos`: 数组，每项包含 `local_path`、`video_title`、`vid`（如 `wxv_...`）、`before_paragraph`、`after_paragraph`、`inserted`（`true`/`false`）
- `manifest_sha256` 取自本次 API 回执。`account_name` 填入同一回执中的账号名称或别名。
- `draft_saved` 和 `draft_reopened` 分别表示保存与重开核验是否完成。保留 `saved_at` 和 `verified_screenshot`。截图须由执行者实际查看，脚本只能核对记录。
- 三平台同步时使用 `platform_delivery_state.py record <总状态> wechat <本次API回执> --video-result <视频回执>`。仅有 API 回执时状态为 `ready`，继续向原草稿插入视频并复核。只有完整匹配后才能计为 `verified`。严禁改写旧回执的版本指纹。

**中断恢复规则**：

- 一旦阶段 1 已成功创建草稿并消耗原创篇号，若阶段 2 或阶段 3 因登录过期、转码延迟或页面异常中断，恢复时**只继续未完成的视频上传或向同一草稿插入视频**，严禁重复执行 `draft/add` 创建重复草稿，严禁二次消耗原创篇号。
