# 知趣课堂 - 后端服务

> 模块化单体，FastAPI + SQLAlchemy 2.0 async

## MVP 服务模块

| 模块 | 目录 | 职责 |
|------|------|------|
| 用户 | `user_profile/` | 认证、用户管理、家长绑定 |
| 内容 | `content_engine/` | 教材上传、解析、知识点、向量化 |
| AI 辅导 | `ai_tutor/` | 对话管理、RAG 检索增强 |
| 学习 | `learning_core/` | 学习任务、进度记录 |
| 共享 | `shared/` | 基类、统一响应、JWT、异常处理 |

## 快速启动

```bash
# 安装依赖
pip install -r requirements.txt

# 数据库迁移
alembic upgrade head

# 启动
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

## 对话协议

升级依赖并备份数据库后运行 `alembic upgrade head`（版本 `e3bf43c49a57`），再启动新后端并发布前端。不要先发布依赖幂等回放的客户端。
旧配置默认 `chat_completions`、上游流式开启、超时 60 秒、最大重试 2 次。
回退应用保留新增表。降级到 `d2c3b571e830` 会删除工具验证和运行记录，仅用于可丢弃的测试库。

- `application/services/model_config_service.py` 按场景查询已提交配置，未绑定时使用 `__default__`。
- `infrastructure/external/llm_client.py` 对接 `/chat/completions` 和 `/responses`。Responses 使用 `store=false`，不默认传 temperature，仅在指定 max_tokens 时映射为 max_output_tokens。流式开启时，同步调用聚合响应事件后返回。关闭时，网页仍接收统一 SSE 格式的完整回复。
- `POST /api/v1/admin/model-config/configs/{config_id}/test` 使用已保存模型执行真实请求，需管理员身份。Trace 事件为 `model_call_completed` 和 `model_call_failed`。
- 在 services 目录执行 `python -m pytest -q tests/test_model_protocol.py`，测试不访问外部模型。

## 智能体只读试点

见[设计与进度](../docs/architecture/agent-runtime.md)。学生会话、消息、录音和反馈按登录身份过滤；客户端 context 只接受 [TutorContext](shared/tutor_context.py) 允许的字段。本人自主学习任务统计只取未删除的 learning_tasks；自报得分不计算掌握度。上述保护不依赖试点开关。

1. 使用管理员在[模型配置](../admin/README.md)验证已保存的模型和上游流式设置，检查 tutor_chat 场景绑定。New API 渠道或网关实现变化后调整 `AGENT_GATEWAY_VERSION`，重启并重新验证。配置版本变化或验证超过 7 天均需重验。
2. 确认 Trace 可投递并可查询后，在测试环境设置 `AGENT_PROGRESS_ENABLED=true` 和 `AGENT_PROGRESS_ALLOWLIST`（逗号分隔的学生用户 UUID），重启后端。默认关闭，空名单不放行。管理端聊天不代替学生查询。
3. 测试“我的自主学习任务完成了多少？”和“查找知识点：通分”。[试点入口](application/services/agent_pilot.py)复用同步、语音与 SSE。两个只读查询都由服务端绑定权限和参数，未准入或模型结果不符时使用本地查询结果。仅教材目录，最多 5 条；无明确年级不给出目录。
4. 管理员用 `GET /api/v1/admin/tutor/runs?trace_id=...` 查看执行和投递状态，按同一 traceId 在平台核验。启用试点时后台处理运行超过 5 分钟的记录；Trace 开启时终态事件以 runId 为 eventId 投递，失败退避重试，12 次失败标为 dead。accepted 仅代表接口回执，不代表平台可查。
5. 停用前先清空名单并保持开关开启，重启后确认没有 running、pending，排查 dead；再关闭开关重启。紧急停用直接关开关，待投递记录保留但暂停处理。

本地回归：在 services 下用 Python 3.11+ 安装 requirements.txt，设置 DATABASE_URL 与 ZQ_TEST_DATABASE_URL 指向同一个**临时** PostgreSQL + pgvector 库，执行 `alembic upgrade head` 和 `python -m pytest -q tests`。不设置后者会跳过数据库集成测试。外部模型、存储、语音和 Trace 使用模拟响应。

## 重试与语音

- 学生发送文本（SSE、sync）和语音均支持可选 HTTP 头 `Idempotency-Key`，8 至 96 个字母、数字、下划线或连字符。每次用户操作生成一个新键，网络失败重试复用原键。只在已验证本人且活跃的会话内生效。相同文本或相同音频字节回放已提交的消息；正在处理或同键不同内容返回 409。未带键的旧客户端不保证去重。
- [请求记录](application/services/tutor_requests.py)只保存内容摘要、归属、租约和消息引用，5 分钟后可接管无回执的请求。消息和回执同事务写入；崩溃前已发出的外部调用或已上传的临时音频不具备事务回滚保证。SSE 重放完整正文，不是逐事件断点续传。
- [语音服务](application/services/voice_service.py)明确向 Whisper 传 `language=auto`，对中文识别结果用 OpenCC 转为简体，非中文不翻译。响应不含识别文本时按上游异常处理，不把错误 JSON 传给模型。
- [Trace 投递](application/services/agent_delivery.py)对单条批次检查 HTTP 201、`ok=true` 和 `count=1`。核验时以 `GET /v1/traces/{traceId}?projectKey=zhiqu-classroom` 检查 logs 中的 meta.eventId。重试可能重投相同事件，不能假设平台自动去重。

## 代码约定

- 数据库主键: UUID v7
- 时间戳: UTC, `created_at` + `updated_at`
- 软删除: `deleted_at`
- API 路径: `/api/v1/{service}/{resource}`
- 统一响应: `{"code": 0, "message": "ok", "data": {...}}`
- 跨模块引用: UUID, 不建外键
