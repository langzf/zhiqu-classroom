# Admin（管理后台）

用于教材管理、知识点审核、内容发布与运营配置。

## 模型配置

「场景绑定」可单独选择 `session_summary`（会话摘要，仅脱敏主题）。未明确绑定或停用时不使用默认模型。主聊天的上下文窗口、输出预留和分词器在 `tutor_chat` 的参数覆盖中配置；试点开关与验收见[后端手册](../services/README.md)。

在「模型配置 → 模型配置 → 编辑」按模型选择 Chat Completions 或 Responses API。
模型名称必须与上游 ID 大小写一致，显示名称仅用于页面展示。供应商地址填写包含版本的 API 根地址，例如 `https://example.org/v1`。

New API 的 Codex 渠道示例：模型名称 `gpt-6.3-astra`，协议 Responses API，开启上游流式输出。
保存后点击操作列的插头图标测试。测试发送一条真实短对话，可能计费，使用模型默认参数，不含场景覆盖。再到「场景绑定」检查 `tutor_chat` 并进行实际对话。

工具验证独立于文本测试。点击实验图标「验证工具调用」，依次执行「单工具往返」「双调用逆序回填」「工具错误回填」，再点「查看验证状态」。每项最多两轮真实模型请求，可能计费；只使用虚构数据。当前配置三个场景在 7 天内全部通过才准入，勾选 function_calling 不能代替验证。

对应接口：`GET /api/v1/admin/model-config/configs/{id}/test-tools` 查询，POST 同一路径加 `?case=single`、`parallel` 或 `error` 验证。学生试点开关及运行查询见[后端 README](../services/README.md)。管理端与 H5 共用 [TutorStream](../packages/shared/src/utils/tutor-stream.ts)。
