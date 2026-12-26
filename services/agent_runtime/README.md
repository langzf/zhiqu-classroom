# AI 助教只读运行时

这里包含 P1 只读工具、P2 的本地记忆规则与[教学方法目录](teaching.py)，不是通用工具执行器。配置和验收见[服务端手册](../README.md)与[设计](../../docs/architecture/agent-runtime.md)。

教学方法变更需增加新版本并保留旧定义以支持回退，按技能 ID 限制每次发布只选一个版本。适用学科和年级先过滤，显式选择、关键词、会话场景依次匹配，最多两个正文。目录只允许代码审核过的文本，不执行脚本，不授权工具。新增 ID 时同步更新 TutorContext、请求数量限制及样例测试。

[记忆作业](../application/services/memory_jobs.py)在完整问答提交后独立核验来源，只生成候选。整理器不能覆盖用户确认的值。涉及异步消费、重试、并发或撤销时，使用可丢弃 PostgreSQL 运行[跨连接测试](../tests/test_memory_jobs.py)。

- [memory_rules.py](memory_rules.py)：受限的按学科摘要、明确偏好整句匹配。新增规则须验证引用、否定、转写不会直接成为长期偏好。写入和删除见 [memory_turns.py](../application/services/memory_turns.py)。
- [context_budget.py](context_budget.py)：按完整问答裁剪上下文，优先保留当前问题和最近两轮。可选[摘要分组](../application/services/session_summary.py)只能返回已有主题编号的排列。失败回退本地摘要，未解问题优先。预算和开关见[运行手册](../README.md)。
- [review_coach.py](../application/services/review_coach.py)：仅匹配明确复习建议，校验两组试点资格，通过 review_plan 记录本地查询，不向外部模型发送任务数据。
- [practice.py](practice.py)：限定本周、上周和学科；[练习查询](../application/services/practice_review.py)区分普通提交与核验单选题。仅额外开启核验开关才走 my_practice，读取本人已答审核题并引用审核解析，不写成绩或掌握度。

- 入口：[agent_pilot.py](../application/services/agent_pilot.py) 在学生身份、开关和名单均通过后匹配意图。普通聊天沿用原链路，不额外调用模型。
- [progress.py](progress.py)：只允许一次预定的无参工具调用与一次续答，两次模型调用各限 26 秒，本地读取限 3 秒。模型只看到合成指令和汇总数字，学生 ID、查询词和教材名称留在服务端。最终展示由本地数据生成；不通过准入时跳过模型。时间范围统计暂不支持。
- [catalog.py](catalog.py)：按本人年级检索已解析、未删除教材的知识点目录，不提供教材正文或原文件。目录访问规则在 [ContentService.student_directory](../application/services/content_service.py)。
- [agent_delivery.py](../application/services/agent_delivery.py)：终态投递带稳定事件 ID，数据库锁只用于领取任务；远程失败不应阻塞正常聊天。当前只投递试点终态，不能代替所有业务日志。
- 回归测试：[双协议与工具校验](../tests/test_tool_turn.py)、[身份隔离、跨入口查询和投递恢复](../tests/test_agent_access.py)、[流式中断与事务](../tests/test_model_protocol.py)。
- 专项测试：[投递租约及回执](../tests/test_agent_delivery.py)、[语音语种与响应契约](../tests/test_voice_language.py)。临时测试用户应有 3 条自主任务，2 条已完成，另建他人和已删除任务验证隔离。

## 联调记录

使用本地临时数据库、模拟身份、内存音频存储和预设通过的准入状态，模型请求经 NAS 转发至真实 New API，TTS、Whisper 和 Trace 使用真实接口。合成中文“我的自主学习任务完成了多少？”返回“你的自主学习任务共 3 条，已完成 2 条。”，运行结果 verified、两轮调用、预生成音频可下载，重传同一请求回放原消息，Trace 按 eventId 查到对应记录。单次请求约 41.8 秒，含 SSH 转发，不能作为线上性能基准。

发布前需在目标环境完成真实配置的三项工具验证。再用白名单测试账号在微信真机录音，确认存储、播放、自动播放、同键重试和跨页面操作，并核验 H5 流式结果。测试时分别记录首字、回复完成、音频可播耗时。客户端切离、容器重启和并发压力测试不能由以上合成样例替代。
