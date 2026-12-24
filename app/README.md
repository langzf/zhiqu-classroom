# App（学生端）

学生课后学习入口：知识点学习、AI游戏、短视频、练习任务。

AI 助教从 [tutor.ts](src/api/tutor.ts) 请求学生会话流，与管理端共用 [TutorStream](../packages/shared/src/utils/tutor-stream.ts)。只读试点由[服务端](../services/README.md)控制；H5 不传学生身份参数或工具指令。收到完整的 `[DONE]` 才结束回复。

同页发送失败后，原文重试沿用 Idempotency-Key，成功后再发相同内容使用新键。每次 HTTP 请求使用独立 Trace 上下文，服务端回放已提交的正文，不重走工具调用。
