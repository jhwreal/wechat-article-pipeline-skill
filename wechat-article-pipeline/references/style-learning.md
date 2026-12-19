# 写作风格学习：规则与日志分离

本流程从“AI 初稿 → 用户终稿”的差异中学习作者偏好，用于写作、改稿和发布前复盘。个性化内容只存在工作区 `.local/`，不进入 skill 仓库或安装包；本文件只规定通用流程。

## 两个文件，两种用途

| 文件 | 用途 | 何时读 | 何时写 |
| --- | --- | --- | --- |
| `.local/writing-style-system.md` | 长期规则：总原则、语言硬规则、结构、分类型写法、不要误学 | 每次写作、改稿、检查前 | 仅在整体汇总或作者明确提出跨文章规则时 |
| `.local/writing-style-log.md` | 逐篇复盘证据，只追加 | 仅在整体汇总时 | 每篇发布前复盘后追加一条 |

- 写作时只读规则文件，不把日志塞进上下文。规则文件保持精简，目标 150 行以内。
- 工作区没有这两个文件时按普通写作流程执行，不擅自创建个性化规则。

## 每篇的复盘流程

逐篇档案放在 `.local/writing-comparisons/<slug>/`：

1. **交付工作台前**：保存 AI 初稿为 `assistant-baseline.md`。已有基线不得覆盖。
2. **用户要求发布或导入草稿前**：把最新已保存的 `files/<slug>.md` 存为 `user-final.md`，生成 `diff.patch`，写 `review.md`；完成后才调用任何平台写入。
3. **区分来源**：结合当前对话判断哪些改动是作者亲手改的、哪些是助手按口述执行的。只学作者亲笔改动和明确拍板的方向；助手代写的句子标注出来，不当作作者文风证据。缺基线时写“有限对比”，不拿当前稿冒充旧版本。
4. **追加日志**：一篇一条，写入日志末尾的“待汇总”：

   ```bash
   python3 <skill>/scripts/style_learning_log.py append --workspace <workspace> \
     --slug <slug> --text "<学到或印证了什么；哪些不学>（见本篇 review.md、diff.patch）"
   ```

5. **不改规则文件**，除非作者在对话中明确提出跨文章规则；此时立即写入规则，并在日志记一条。

## 不写进风格的内容

事实更新、错别字、大小写、日期、平台字数限制、单篇的一次性要求（粗口、特定结构、情绪取向）、助手代写的措辞，以及“据传”等事实限定词。

## 满 50 条提醒汇总

- `append` 和 `status` 会返回 `pending` 与 `consolidation_due`。待汇总达到 50 条时，在当次回复中提醒作者可以做一次整体汇总，不自动改规则：

  ```bash
  python3 <skill>/scripts/style_learning_log.py status --workspace <workspace>
  ```

- 作者同意汇总后：通读待汇总条目与现有规则；同类改法在至少两篇文章出现才升级为规则，单篇证据放“待继续验证的候选”；合并重复项、删除过时项，规则文件升一个小版本号并备份旧版（如 `writing-style-system.YYYYMMDD.md`）。
- 规则更新后归档日志段落：

  ```bash
  python3 <skill>/scripts/style_learning_log.py mark-consolidated --workspace <workspace> --version v1.1
  ```

## 规则文件建议结构

1. 总原则（内容定位、作者在场感、观点落地方式）
2. 语言与节奏硬规则
3. 结构与版式
4. 按内容类型的写法
5. 待继续验证的候选
6. 不要误学
7. 维护方式
