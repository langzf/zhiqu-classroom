# Admin（管理后台）

用于教材管理、知识点审核、内容发布与运营配置。

## 教材管理

[上传教材](src/pages/textbooks/TextbookList.tsx) 选择 PDF 或 DOCX（不超过 50 MiB），核对教材名、科目和年级。列表自动刷新，失败可查看原因并重试。纯扫描版请先 OCR，再上传新文件。

[详情](src/pages/textbooks/TextbookDetail.tsx) 选择章节，可手动添加知识点。使用「提取候选」前在模型配置的场景绑定中单独配置「教材知识点提取」，确认后才发送本章文字。逐条审核并确认保存，随后可在练习题管理选用。用户管理可设置学生年级，影响练习分配和助教目录匹配。见[后端手册](../services/README.md#教材导入)。

## 教学技能

「模型配置 → 教学技能」展开检查正文、关键词和样例。选择方法（同一方法版本互斥），按场景、学科、年级试匹配，核对模型与变更清单后审核发布。试匹配不请求模型。审核人与版本一并记录，没有独立双人审批。停用、回退均生成新版本，页面显示最近 50 条。模型或技能变更导致版本失配时，刷新后重新审核；409 不自动覆盖。

[管理接口](src/api/teaching.ts)：GET `/api/v1/admin/tutor/skills`，POST 子路径 `/preview`、`/releases`。绑定 tutor_chat 后，首次发布前所有学生使用内置教学方法；管理员可直接停用。后续以最新发布记录为准，见[服务端手册](../services/README.md)。

## 单选题审核

「练习题管理 → 录入单选题」，或从生成的单选题点「审核分配」。选已设置年级的学生和对应教材知识点，检查题干与 2 至 6 个选项，明确选择正确项并填写解析。修改选项需重选答案。每次审核生成一份独立任务，题库变动不改变原审核快照。[验收条件](../services/README.md)

## 模型配置

「场景绑定」可单独选择 `session_summary`（会话摘要，仅脱敏主题）。未明确绑定或停用时不使用默认模型。主聊天的上下文窗口、输出预留和分词器在 `tutor_chat` 的参数覆盖中配置；配置与验收见[后端手册](../services/README.md)。

在「模型配置 → 模型配置 → 编辑」按模型选择 Chat Completions 或 Responses API。
模型名称必须与上游 ID 大小写一致，显示名称仅用于页面展示。供应商地址填写包含版本的 API 根地址，例如 `https://example.org/v1`。

New API 的 Codex 渠道示例：模型名称 `gpt-6.3-astra`，协议 Responses API，开启上游流式输出。
保存后点击操作列的插头图标测试。测试发送一条真实短对话，可能计费，使用模型默认参数，不含场景覆盖。再到「场景绑定」检查 `tutor_chat` 并进行实际对话。

工具验证独立于文本测试。点击实验图标「验证工具调用」，依次执行「单工具往返」「双调用逆序回填」「工具错误回填」，再点「查看验证状态」。每项最多两轮真实模型请求，可能计费；只使用虚构数据。当前配置三个场景在 7 天内全部通过才准入，勾选 function_calling 不能代替验证。

对应接口：`GET /api/v1/admin/model-config/configs/{id}/test-tools` 查询，POST 同一路径加 `?case=single`、`parallel` 或 `error` 验证。学生运行查询见[后端 README](../services/README.md)。管理端与 H5 共用 [TutorStream](../packages/shared/src/utils/tutor-stream.ts)。
