# Admin（管理后台）

用于教材管理、知识点审核、内容发布与运营配置。

## 模型配置

在「模型配置 → 模型配置 → 编辑」按模型选择 Chat Completions 或 Responses API。
模型名称必须与上游 ID 大小写一致，显示名称仅用于页面展示。供应商地址填写包含版本的 API 根地址，例如 `https://example.org/v1`。

New API 的 Codex 渠道示例：模型名称 `gpt-6.3-astra`，协议 Responses API，开启上游流式输出。
保存后点击操作列的插头图标测试。测试发送一条真实短对话，可能计费，使用模型默认参数，不含场景覆盖。再到「场景绑定」检查 `tutor_chat` 并进行实际对话。
