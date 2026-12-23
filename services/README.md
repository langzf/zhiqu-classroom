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

升级依赖后在目标数据库运行 `alembic upgrade head`（版本 `d2c3b571e830`），再启动新后端并发布管理端。
旧配置默认 `chat_completions`、上游流式开启、超时 60 秒、最大重试 2 次。
回滚前先回退应用，再执行 `alembic downgrade a8d6e2f4c901`，降级将丢弃新增协议配置。

- `application/services/model_config_service.py` 按场景查询已提交配置，未绑定时使用 `__default__`。
- `infrastructure/external/llm_client.py` 对接 `/chat/completions` 和 `/responses`。Responses 使用 `store=false`，不默认传 temperature，仅在指定 max_tokens 时映射为 max_output_tokens。流式开启时，同步调用聚合响应事件后返回。关闭时，网页仍接收统一 SSE 格式的完整回复。
- `POST /api/v1/admin/model-config/configs/{config_id}/test` 使用已保存模型执行真实请求，需管理员身份。Trace 事件为 `model_call_completed` 和 `model_call_failed`。
- 在 services 目录执行 `python -m pytest -q tests/test_model_protocol.py`，测试不访问外部模型。

## 代码约定

- 数据库主键: UUID v7
- 时间戳: UTC, `created_at` + `updated_at`
- 软删除: `deleted_at`
- API 路径: `/api/v1/{service}/{resource}`
- 统一响应: `{"code": 0, "message": "ok", "data": {...}}`
- 跨模块引用: UUID, 不建外键
