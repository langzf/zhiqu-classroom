# App（学生端）

[对话页](src/pages/ConversationPage.tsx)按住话筒说话，松开后识别并追加到输入框，确认后点发送。键盘聚焦话筒后可按住空格或回车。单次最长 60 秒，不足半秒、切到后台或取消触摸会丢弃本次录音。首次授权时若已松手，请重新按住。浏览器需要 HTTPS 或 localhost。

已发布的知识点从「进入课堂」打开。与管理端共享[互动演示](../packages/shared/src/lesson-board.tsx)，支持校园插画指认、计数动画和配对挑战。未发布时明确标注简介。配对不写分，正式自测调用后端。

[会话列表](src/pages/ChatPage.tsx)分普通问答与知识点答疑。历史按会话 ID 打开，教材入口默认续聊最近一段。知识点对话不读写跨会话偏好。

管理员从 H5 进入知识点时为只读预览：可阅读简介、当前已发布讲解和自测题面。问 AI、朗读、答题和个人练习请使用匹配年级的学生账号。加载异常可在当前页重试。

[知识点列表](src/pages/ChapterDetailPage.tsx) 直接点「问 AI」，无需先生成讲解；[讲解页](src/pages/LessonPage.tsx) 按步骤阅读、听讲、自测及查看本人的关联练习。/point/:pointId/ask 复用会话页，首次发送创建会话；年级不匹配时请联系管理员。发布前用手机宽度验证从自测进入问答、返回原步骤、未生成讲解时的直接提问。

「学习 → [教材详情](src/pages/TextbookDetailPage.tsx) → [章节](src/pages/ChapterDetailPage.tsx)」显示已解析教材的目录及管理员确认的知识点。教材详情使用 `/textbook/:id`，章节使用 `/chapter/:id`，不展示模型候选。

「学习 → 单选练习」展示本人已分配的审核题，与教师任务分栏。提交后查看标准答案和解析。接口与评分规则见[后端手册](../services/README.md)。

[新建会话](src/pages/ChatPage.tsx)对所有学生展示可用教学方法；受限方法需要先选年级。只提交方法 ID、适用学科及年级，不指定版本，不依赖记忆授权。接口不可用时仍可普通提问。

学生课后学习入口：知识点学习、AI游戏、短视频、练习任务。

学习记忆：[我的 → 学习记忆](src/components/MemorySettings.tsx) 管理学科偏好、到期时间和近期目标；[新对话](src/pages/ChatPage.tsx) 默认为自由问答，选择学科才带入 `context.subject`。偏好仅保存在[服务端](../services/README.md)，不写入浏览器存储或聊天正文。

学科会话无法在上下文预算内保留必要内容时，流式错误会提示缩短问题或新建对话，并恢复原输入。错误不作为 AI 回复保存。

开启「从聊天中建议偏好」后，在[学科会话](src/pages/ConversationPage.tsx)输入“以后先给提示”。SSE 完成后可确认或忽略候选，尚未处理的条目也可在个人页查看。H5 转写使用 `input_source=transcript`，不生成候选。个人授权与旧客户端限制见服务端手册。

服务端异步提取。当前会话在 processing 中时，[确认卡](src/components/MemorySettings.tsx)最多重查 5 次，不显示尚未更新的旧卡。超时后可在个人页重新查看。

AI 助教从 [tutor.ts](src/api/tutor.ts) 请求学生会话流，与管理端共用 [TutorStream](../packages/shared/src/utils/tutor-stream.ts)。只读查询由[服务端](../services/README.md)控制；H5 不传学生身份参数或工具指令。收到完整的 `[DONE]` 才结束回复。

同页发送失败后，原文重试沿用 Idempotency-Key，成功后再发相同内容使用新键。每次 HTTP 请求使用独立 Trace 上下文，服务端回放已提交的正文，不重走工具调用。
