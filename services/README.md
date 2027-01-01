# 知趣课堂 - 后端服务

会话列表按 `scope=general|lesson` 分页，默认普通问答。仅服务端写入的 context.lesson_point 标记知识点答疑，响应公开 lesson_point_id，不暴露创建幂等键。学生列表与历史受本人、教材年级及知识点归属约束。答疑只加载该段消息，不读写普通学科偏好；后台不得向答疑会话发消息。

> 模块化单体，FastAPI + SQLAlchemy 2.0 async

## 知识点讲解与直问

步骤允许使用 [Board](interfaces/schemas/lesson.py)：campus 为校园人物指认、cards 为概念配对、counters 为计数动画。标签、讲解和线索以纯文本传递，禁止外部 URL 与 HTML。自动发布要求教材依据、独立复核及至少一组互动卡片，旧版纯文字仍可读。两节人工示例见 [天地人](examples/first_reading.json)，不会自动导入。个人练习、语音与发布权限不变。

- H5 章节列表和知识点详情返回 `preview`。有效管理员仅可通过详情 GET 预览简介和已发布的公开内容，不查询学生任务；自测提交、朗读和知识点会话仍限学生。回归见 [test_lessons.py](tests/test_lessons.py)。

- 发布前备份数据库，执行 `alembic upgrade head` 至 `a3c72df47b21`（在 `f2b12e806da1` 上增加发布版唯一索引）。先发后端，再发管理端、H5、小程序。回退应用可保留索引和数据，勿清理版本。下文旧版本号为历史功能基线。
- 配置管理员后台的 `lesson_generate` 与 `lesson_review` 两个独立场景，含 PDF 原页的点要求两者均带 vision。直问用 `tutor_chat`，无需先生成讲解。学生须为有效账号且档案年级匹配。发布后后台准备默认音色，个人音色按需缓存；音频异常不阻塞文本。
- [接口](interfaces/api/lessons.py)：后台教材下 GET/POST lessons，按知识点 ID 列表指定范围；任务按教材 metadata.lesson_batch 隔离，暂停/继续/取消/重试均传任务 ID。已确认版本与生成草稿存为 generated_resources.explanation，版本内容不可原地改写，来源变更停止展示。学生读取 /app/content/knowledge-points/{id}/lesson，提交版本和选项自测，不计分；GET conversation 只查本人最近会话，首次发送 POST conversation，重开传 restart 和新的 request_id。消息按需传 version、step 和 selected，不接受客户端教材正文。
- Trace：lesson_batch_queued、lesson_batch_control、lesson_batch_result、lesson_failed、lesson_publication、lesson_audio_failed、lesson_question。按 pointId、jobId、version 或 conversationId 排查。测试 [test_lessons.py](tests/test_lessons.py)，仅在隔离 PostgreSQL 运行；[完整设计及验收](../docs/architecture/knowledge-lessons.md)。

**本地隔离验收**：本地数据库不等于语音服务也在本地。启动带后台任务的 API 前，显式设置 `TTS_SERVICE_URL`、`STT_SERVICE_URL`、`OPENVOICE_SERVICE_URL` 为本地模拟服务，禁用 Trace 外发，测试容器使用 Docker internal 网络，禁止公网出站。仅配置 ZQ_TEST_DATABASE_URL 不会隔离网络。真实联调前单独确认授权；发布一版讲解将自动按步骤请求语音。

## MVP 服务模块

| 模块 | 目录 | 职责 |
|------|------|------|
| 用户 | `user_profile/` | 认证、用户管理、家长绑定 |
| 内容 | `application/services/content_service.py` | 教材目录、知识点、练习选题 |
| AI 辅导 | `ai_tutor/` | 对话管理、RAG 检索增强 |
| 学习 | `learning_core/` | 学习任务、进度记录 |
| 共享 | `shared/` | 基类、统一响应、JWT、异常处理 |

## 教材导入

- [管理端接口](interfaces/api/admin/content.py)：管理员以 multipart POST `/api/v1/admin/content/textbooks/upload`，传 file、title、subject、grade_range（grade_1 至 grade_12）。PDF / DOCX 单本最大 512 MiB。单次请求受反向代理限制，大文件使用下方分片接口。以文件流写入 MinIO，再保存 pending 记录。无需新增表或独立队列。
- 管理端使用同路径追加 `/{transfer_id}/{index}` 的 POST 分片接口。transfer_id 为每次选文件新建的 UUID，index 从 0 开始，chunk_bytes 默认为 512 KiB，超过 50 MiB 的教材管理端传 4194304（4 MiB），同一次传输保持固定片长（末片可更小），附带 size（总字节）、extension、title、subject、grade_range。按 received 确认下一片，收到 book 才代表入库。单进程 API 私有临时目录每 5 分钟清理超过 1 小时的残片；容器重建或过期后客户端根据偏移重新发送。按管理员和上传编号去重，失败排查在 Trace 中搜索包含相同上传编号的请求路径。
- [后台任务](application/services/textbook_import.py) 随 API 启停，行锁领取任务；超过 5 分钟的 parsing 可重新领取，以 attempt 防止旧任务覆盖。章节和 completed 同一事务提交。失败保留原件，POST `/api/v1/admin/content/textbooks/{id}/parse` 重试。Trace 按 textbookId 和上传或重试的 traceId 查 textbook_parse_failed、stage 和 exceptionType。
- [本地解析](infrastructure/external/textbook_parser.py)：PDF 优先书签、印刷目录，分栏目录须按印刷页码逐一匹配正文标题，否则按原有目录、标题或页拆分。仅新解析生效，不改已入库章节；导入允许纯扫描 PDF。DOCX 读取标题、段落和表格，解压后非媒体部分最多 150 MiB、总量最多 662 MiB，最多 3000 个条目。解析前分块下载到临时文件，容器须为未完成的分片及解析临时文件保留磁盘空间。上传不调用模型。管理员请求章节候选才调用独立绑定的 knowledge_extract；候选不自动入库。回归测试见 [test_textbook_import.py](tests/test_textbook_import.py)，只使用独立测试库。

### PDF 图文输入

- [页码和渲染](application/services/textbook_vision.py)：新 PDF 在 metadata.page_spans 保存章节 ID 到物理页码闭区间（从 1 开始）。旧版按页比对正文或重建目录核对标题、正文，保留已有章节 ID。单进程缓存一份临时 PDF，按需渲染长边 1600 像素的 JPEG，不持久化截图。仅管理员可 GET `/api/v1/admin/content/chapters/{id}/pages/{page}`，校验所属章节，禁止缓存。
- 模型带 vision 标签时，PDF 章节预览、批量提取和复核每组最多 6 页、10000 字，Responses 使用 input_image，Chat Completions 使用 image_url。提取和复核传同一组图；核验页码、原文引文或图示描述，tags 保存 source_page、evidence_type 和 evidence。图示内容由模型审校，不等于程序验证了图像语义。批量任务在每次模型请求前核验执行权并续期 240 秒，整章提交。图片定位、加载、模型错误不自动降级；排查 Trace 的 textbook_page_failed、knowledge_review_failed、model_call_failed。DOCX 和非视觉模型仅传文字。
- 出题使用 exercise_gen 的能力配置，按知识点来源页取图，同批相同页去重。旧知识点无来源时按标题匹配，未命中参考章节首页；reference_page 只表示出题参考。题干须独立可答。测试见 [test_textbook_vision.py](tests/test_textbook_vision.py)。

### 整书知识点复核

[批量任务](application/services/knowledge_review.py) 由管理员显式 POST `/api/v1/admin/content/textbooks/{id}/knowledge-review`，正文为本书章节 UUID 数组。GET 同路径查询。上传、重启和查看详情不启动新任务。沿用 knowledge_extract 分两次调用：候选提取、按原文复核修订。核验引文、下标、难度和重复标题后写入，通过即学生可见。独立封面、版权、目录等可识别的非教学页标记 skipped，不调用模型；提取返回 [] 标记 empty，省略复核。纯文字模式无正文、超过 10000 字或复核无合格结果转人工；引文匹配不能保证语义完全正确。

- 任务记录保存在教材 metadata.knowledge_review，领取加行锁，模型调用在事务外。已保存任一知识点的章节不补写，确认前再锁章节复查。重复提交返回原进度。单章写入与进度同事务；超 5 分钟可重新领取，旧 attempt 不可提交。中断后模型调用可能重放，不承诺供应商只计费一次。
- POST 同路径追加 `/pause`、`/resume` 或 `/cancel`，传 `{"job_id":"进度接口返回的当前标识"}`。手动暂停使当前 attempt 失效，继续从中断章节重做，自动暂停还会重试所选章节中的失败项。取消只释放本次未完成项。继续后使用新标识，旧页面操作返回 409。
- POST `/api/v1/admin/content/textbooks/{id}/reparse` 使用原件排队重建，独立于失败重试 /parse。提交和替换时均锁定教材和章节，拒绝已有关联知识点、跨书子章节或未结束任务。原目录和进度在成功时同事务替换；失败仍为 completed 并通过 parse_error 返回原因。不会创建模型任务。
- 连续 3 章异常暂停，正常跳过和空数组不计失败。Trace 的 knowledge_review_failed 记录 stage、reason、异常类型和可用的响应结构（类型、字符数、数组长度），不记录模型原文或教材正文。检查配置后显式重试（同路径 ?retry=true）。PATCH `/api/v1/admin/content/knowledge-points/{id}` 订正原记录，标题或说明变化时清除旧向量。测试见 [test_knowledge_review.py](tests/test_knowledge_review.py)。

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

升级依赖并备份数据库后运行 `alembic upgrade head`（版本 `f2b12e806da1`），再启动新后端并发布前端。本次只新增 reviewed_choices，不给历史答题补分。存在审核记录时禁止降级删表，保留当前后端及迁移。若从更早版本升级，`c71f04e8b812` 会扫描 messages，按 (created_at, id) 为严格交替、完整的旧会话补轮次；其他旧会话保留空编号。安排维护窗口，暂停消息写入，避免新旧后端混写。生产回退保留新增字段和表；降到 `fa02e451e853` 丢弃时区与提交时间，降到 `e431d67ba099` 删除教学发布历史，降到 `d721a6ea71c1` 会丢弃排队作业，降到 `f42a9bcde104` 还会删除来源关联的偏好、摘要和候选。
旧配置默认 `chat_completions`、上游流式开启、超时 60 秒、最大重试 2 次。
回退应用保留新增表。降级到 `d2c3b571e830` 会删除工具验证和运行记录，仅用于可丢弃的测试库。

- `application/services/model_config_service.py` 按场景查询已提交配置，未绑定时使用 `__default__`。
- `infrastructure/external/llm_client.py` 对接 `/chat/completions` 和 `/responses`。Responses 使用 `store=false`，不默认传 temperature，仅在指定 max_tokens 时映射为 max_output_tokens。流式开启时，同步调用聚合响应事件后返回。关闭时，网页仍接收统一 SSE 格式的完整回复。
- `POST /api/v1/admin/model-config/configs/{config_id}/test` 使用已保存模型执行真实请求，需管理员身份。Trace 事件为 `model_call_completed` 和 `model_call_failed`。
- 在 services 目录执行 `python -m pytest -q tests/test_model_protocol.py`，测试不访问外部模型。

## 智能体只读查询

见[设计与进度](../docs/architecture/agent-runtime.md)。学生会话、消息、录音和反馈按登录身份过滤；客户端 context 只接受 [TutorContext](shared/tutor_context.py) 允许的字段。本人自主学习任务统计只取未删除的 learning_tasks；自报得分不计算掌握度。

1. 使用管理员在[模型配置](../admin/README.md)验证已保存的模型和上游流式设置，检查 tutor_chat 场景绑定。New API 渠道或网关实现变化后调整 `AGENT_GATEWAY_VERSION`，重启并重新验证。配置版本变化或验证超过 7 天均需重验。
2. 全部已登录学生（包括新注册学生）均可使用只读查询、学习记忆设置及教学方法，无需配置账号名单或服务开关。旧部署可移除 `AGENT_*_ENABLED` 和 `AGENT_*_ALLOWLIST` 环境变量。管理端聊天不代替学生查询。
3. 测试“我的自主学习任务完成了多少？”和“查找知识点：通分”。[查询入口](application/services/agent_pilot.py)复用同步、语音与 SSE。两个只读查询都由服务端绑定权限和参数，未准入或模型结果不符时使用本地查询结果。仅教材目录，最多 5 条；无明确年级不给出目录。
4. 管理员用 `GET /api/v1/admin/tutor/runs?trace_id=...` 查看执行和投递状态，按同一 traceId 在平台核验。后台处理运行超过 5 分钟的记录；Trace 开启时终态事件以 runId 为 eventId 投递，失败退避重试，12 次失败标为 dead。accepted 仅代表接口回执，不代表平台可查。

本地回归：在 services 下用 Python 3.11+ 安装 requirements.txt，设置 DATABASE_URL 与 ZQ_TEST_DATABASE_URL 指向同一个**临时** PostgreSQL + pgvector 库，执行 `alembic upgrade head` 和 `python -m pytest -q tests`。不设置后者会跳过数据库集成测试。外部模型、存储、语音和 Trace 使用模拟响应。

## 练习题库

管理员 GET `/api/v1/admin/content/exercises` 按教材、章节、知识点、题型、难度、批次和题干或知识点关键词组合查询。来源从知识点关联到当前教材，排除软删除教材。创建时间范围 `[since, until)` 传带时区的 ISO 时间，排序 `order=newest|oldest`，同一时间按 ID 排序。分页 `total` 包含题型条件，`type_counts` 按其他条件跨页汇总。见[接口测试](tests/test_exercise_library.py)。

## 批量出题

[后台出题服务](application/services/exercise_batch.py)：管理员通过 GET `/api/v1/admin/content/exercise-books` 和 `/api/v1/admin/content/textbooks/{id}/exercise-topics` 读取目录，同教材下 POST `exercise-batch` 提交范围 book/chapter/point、ids、题型、难度、数量单位 total/chapter/point、count、expected_total 和 request_id。总量模式 1–100 题，按章或知识点每项 1–20 题，单次最多 2000 题。旧单知识点接口保持兼容。

批量接口省略题型或传 `exercise_types: null` 时，模型依据学科、年级、章节和知识点逐题决定。数组限制可选题型（choice、fill_blank、true_false、short_answer），不能为空或重复。旧请求可单独传 `exercise_type`。实际题型按题写入 content_json，任务 `type_counts` 只统计已提交的批次，重试沿用原范围。

同一教材保留最近一次任务，GET `exercise-batch` 查询，POST `exercise-batch/{job_id}/retry` 继续失败批次。按教材加锁，校验归属和题量，最近请求号防重。每批最多 5 题，按 slot 校验归属、检查任务内重复题干，生成资源与进度同事务提交。跟踪 Trace 的 exercise_batch_failed 及 offset。任务中断超过 5 分钟可重新领取，模型调用可能重复。参见[测试](tests/test_exercise_batch.py)。

## 单选题核验

1. 前置：学生账号有效、student_profiles.grade 为 grade_1 至 grade_12，教材已解析、未删除且年级范围匹配，知识点已关联章节和教材。缺少有效年级不允许分配。备份并迁移数据库后，先发后端，再更新管理端、H5、小程序。
2. [练习题管理](../admin/src/pages/exercises/ChoiceReview.tsx)手动录入或选择模型生成的单选题，管理员逐题确认答案和解析。POST `/api/v1/admin/learning/choices` 保存一条自主学习任务与私有快照，模型输出及未审核题库资源不作为判分依据。重复分配会产生新任务；分配超时请先核对任务列表。
3. 本人 GET `/api/v1/app/learning/choices` 分页获取试题，POST `/api/v1/app/learning/choices/{task_id}/submit` 仅收从 0 开始的 selected_index。未提交不返回答案和解析。服务端行锁下按快照判 0/100 分，重发相同选择返回原结果，不同选择返回 409。旧提交和管理员改分不能覆盖审核题。判分不写 mastery_records。Trace 事件 choice_assigned、choice_graded 不含正文和成绩。
4. 助教查询：问练习情况、表现或错题，按本人本周或上周查询。运行类型 my_practice，本地判读，模型调用为 0。按核验总量统计，最多列 5 项、错题优先；拒绝将自报、旧成绩、未答和教师进度混入。不要用不识别审核题的旧后端继续接收写入。
5. 验收：在独立迁移测试库运行 `pytest -q tests/test_practice.py`；并发测试使用独立连接并提交事务。参考“一道答错、一道答对、另有一条自报满分”，问“我本周的数学练习错在哪？”应仅统计两道，显示错题所选项、正确项及审核解析，不猜测个人动机或长期能力。

## 自主练习提交记录

仅学生本人、明确学科和本周/上周查询，不依赖记忆或模型配置。不是核验评分工具，不写掌握度。

1. 测试账号的 student_profiles.grade 需匹配当前已解析、未删除教材。可选 time_zone 为 IANA 时区名，空值或无效时按北京时间。周一 00:00 为边界，前闭后开，本周截止查询时。未配置年级则不提供统计。
2. 用已有管理接口为测试账号创建 exercise 类型 learning_task，指定该教材中的单个知识点。本人调用 POST `/api/v1/app/learning/learning-tasks/{id}/submit` 后，服务端记录 submitted_at。自报分、答案快照、管理员标记完成、历史状态、教师任务进度均不是可信评分。没有 submitted_at 时不计入。一次提交不等于一次有效作答。
3. 在学生聊天问“根据我本周的数学练习记录，今天只给我一个复习建议”。按[学习服务](application/services/learning_core_service.py)查询本人可核对的记录；E1 至 E5 对应助教消息 metadata.source_task_ids 顺序。没有记录或证据不足时不得断言错因。聊天记录保留，标记 local_query 的轮次不投影到记忆，也不进入后续模型历史。
4. 按 Trace ID 查询 runs，工具标识 practice_submissions，模型轮数 0。使用已迁移的可丢弃 PostgreSQL 执行 `pytest -q tests/test_practice.py`。检查跨学生隔离、跨周边界、删除教材、无年级和重试。真实语音与 Trace 需另行联调。

## 教学技能

1. 在[管理端](../admin/README.md)显式绑定启用的 tutor_chat 模型，检查网关与场景参数。管理端可预览、测试规则及审核发布。仅回退到默认模型不满足技能准入。
2. 首次发布前使用内置技能（教学版本 0）：数学引导 v2、作业提示、错因分析、复习规划。管理端发布或停用后只按最新记录执行，失配不回退内置。学生 GET `/api/v1/app/tutor/skills` 查看可用方法、学科和年级范围。
3. 在 H5 或小程序选「数学引导」、4 年级，新建会话并问「为什么需要通分」。测试同步、语音与 SSE；检查助教消息 metadata 的 teaching_version、teaching_skills 和 Trace 事件 teaching_selected。切换版本后下一轮重新取配置，已完成的请求重放不重算。普通聊天不额外调用模型，工具查询和管理端聊天不加载教学方法。
4. [发布服务](application/services/teaching_releases.py)固定技能摘要、模型配置及场景参数，不保存密钥或提示正文。模型、网关版本、参数或技能内容变化后不再匹配时，仅停用教学增强，需重新审核。排查 teaching_version_stale、teaching_binding_error、teaching_skipped；发布查 teaching_release 并以数据库历史为准。紧急停用可在管理端操作。仅可回退兼容版本，不回滚模型或历史聊天。
5. 仅在独立空测试库运行 `pytest -q tests/test_teaching.py`，并发测试会提交独立事务。发布前另核验真实模型回答、语音、Trace 可查性及延迟，规则预览不能替代真实问答。

## 学习记忆

1. 迁移新增 `memory_settings`、`student_memories`，不导入历史问答。学生个人授权默认关闭，服务端不代为开启。
2. 测试学生在 H5 或小程序「我的 → 学习记忆」确认开启，设置数学讲解方式。换端使用同一已绑定账号，新建数学对话检查偏好；换英语、自由问答、其他账号或管理端应不带入。旧会话无学科时不推断。
3. 更正后再次问答，关闭后验证不再召回、不能新增但仍能删除。清空不影响聊天记录。偏好按确认时间保留 90 天、目标 30 天，到期即不读，后台每小时清理。

[学生接口](interfaces/api/app/memory.py) 前缀 `/api/v1/app/tutor/memory`：GET 读取本人设置、选项与条目；GET `/subjects` 只返回可选学科。PATCH/PUT `/settings` 设置开关，POST 新增，PATCH/PUT `/{id}` 更正，DELETE `/{id}` 或 DELETE 根路径删除。写请求携带最新 `epoch`（删除放在查询参数），更正另传 `version`；409 后重新获取并由本人确认，不能自动覆盖。

[召回服务](application/services/student_memory.py) 只把固定选项作为用户上下文，每次模型请求重新查询，超时 150 ms 或出错跳过。Trace 事件 `tutor_memory_recall` 仅带数量和耗时；`tutor_memory_skipped`、`tutor_memory_storage_failed`、`tutor_memory_cleanup_failed` 仅带异常类型。测试使用独立迁移后的 PostgreSQL，设置 `ZQ_TEST_DATABASE_URL` 后运行 `pytest -q tests/test_agent_access.py tests/test_model_protocol.py`。

### 学科对话与记忆建议

- [消息保存](application/services/tutor_service.py) 在会话行上递增轮次。同学科上下文**仅限同一会话**，不把其他聊天拼入历史。启用学习记忆后，[本地规则](agent_runtime/memory_rules.py)只记录白名单主题、学生表述的状态和轮次，不保存摘要原文。仅补充滑出历史窗口的主题。测试：在数学会话说“通分我还没懂”，继续超过 20 轮，再检查模型请求；新会话不带该摘要。
- 学生自主打开「从聊天中建议偏好」。试发“以后先给提示”，在聊天或个人页确认，随后换端检查。只处理新学科文字消息，不处理录音、带 `input_source=transcript` 的 H5 转写或历史重放。旧 H5 不标记转写来源，测试时请强制刷新。
- PUT `/suggestions` 接收 enabled、epoch，POST `/candidates/{id}` 接收 accept、epoch。候选只保留 7 天，同学科同字段只留最新一条，不能直接参与召回。忽略、冲突替换、手动更正、删除来源会话、清空和停用均需回归；关闭建议不删除已确认项。删除来源会话使对应确认项失效；主动在设置更正后改为独立手动来源。
- 在数学对话问“今晚该复习什么？”。[本地复习建议](application/services/review_coach.py) 统计本学科非过期状态的自主任务和已发布且本人有进度的任务。关闭个人偏好后仍可问任务，但不再使用偏好。没有对应学科记录时提示补充章节，不根据自报分数诊断。Trace 运行类型 `review_plan`，模型调用次数 0。
- [投影逻辑](application/services/memory_turns.py) 在消息事务的保存点内生成摘要和任务引用。入队本身失败时跳过该轮增强，排查 `memory_epoch_unavailable`、`tutor_memory_projection_skipped`。摘要不是知识掌握记录。清空或关闭学习记忆时清除摘要，聊天消息保留。

### 异步提取与整理

- [消费者](application/services/memory_jobs.py)随 API 生命周期启动，不需要额外容器。新文字消息只对带明确长期意图前缀的短句入队，队列不复制正文。消费者校验授权代次、账号状态、学科、完整轮次、文本来源，用本地规则提取，不调用外部模型。学生修改设置时旧代次作业失效。删除会话会删除来源关联任务。
- 以来源消息唯一去重，按学生串行。PostgreSQL 短事务行锁在进程退出时自动释放，任务与候选同事务更新。失败间隔 2/4/8/16 秒，最多 5 次，随后标记 failed，不自动重放。按原请求 Trace 查询 `memory_job_processed`、`memory_job_retry`、`memory_job_failed`；循环故障查 `memory_worker_error`。检查积压：`SELECT status, count(*), min(created_at) FROM memory_jobs GROUP BY status;`。排障后由本人重新表达偏好，不手工重置过期记录。任务及候选按入队时间最多保留 7 天，每小时清理。
- GET 学习记忆返回 processing（本人待处理会话 ID 列表）。有待处理作业时确认/忽略旧卡返回 409，稍后重新加载。两端最多间隔 500 ms 重查 5 次，聊天可继续，延迟结果到个人页查看。
- 整理准入：首次整理或距上次整理至少 24 小时、有待确认项，并且至少 5 个不同的会话有新完成的学科问答（可属于同一学科）。仅删除过期、重复或证据失效的建议，不改已确认偏好。检查 `memory_organized`。使用专用空测试库执行 `pytest -q tests/test_memory_jobs.py`，测试会提交多个独立连接的事务，严禁指向业务库。

### 上下文预算与可选摘要模型

1. [上下文预算](agent_runtime/context_budget.py)用于学生学科对话。根据已验证的上游窗口在 tutor_chat 场景「参数覆盖」配置，例如 `{"context_window":32768,"max_tokens":2048,"tokenizer":"o200k_base"}`。未指定有效窗口时采用 16384 的本地估算值，不是网关能力证明。窗口扣除 10% 和输出预留（默认 2048），包含系统提示、当前问题、完整历史和可选记忆。到 85% 后历史缩至约 70%，至少保留最近两轮；必要输入放不下则提示缩短问题。上游明确报超窗且未输出正文时，仅在请求确有缩减时额外重试一次。
2. 支持 cl100k_base、o200k_base；仅当已确认模型对应词表时配置。镜像构建时由 tiktoken 预取两份词表；本地开发设置可写的 `TIKTOKEN_CACHE_DIR` 后运行 `python -c "import tiktoken; [tiktoken.get_encoding(n) for n in ('cl100k_base','o200k_base')]"`。未指定或缺少词表时按 UTF-8 字节数保守估算。协议包装开销仍是估值。观察 Trace `tutor_context_budget` 的 counter、pressurePct、inputEstimate、inputLimit、pairs、compact。
3. 可选：[摘要处理](application/services/session_summary.py)仅在本人授权记忆且显式绑定 session_summary 模型时调用，不需要开启偏好提取。压力达 70% 且有至少两个主题才尝试后台分组，不回退默认模型。仅发送白名单主题、状态和临时编号；不发送聊天原文、账号、会话标识或偏好。不输出自由文本摘要。每进程至多 2 个作业，单会话限 1 个，12 秒超时；进程退出放弃在途作业，不保证跨进程只调用一次。
4. 在已授权的学科会话提到至少两个知识点后继续长聊。检查 `session_summary_finished`（stored、stale、unbound、disabled）或 `session_summary_skipped`，仅使用通过完整性校验、仍匹配会话及授权版本的分组。下一次召回只补充窗口外主题，生成失败仍用本地规则。解除模型绑定可停止新的模型分组。测试覆盖见 `tests/test_context_budget.py`、`tests/test_model_protocol.py`、`tests/test_agent_access.py`。

## 重试与语音

- 学生发送文本（SSE、sync）和语音均支持可选 HTTP 头 `Idempotency-Key`，8 至 96 个字母、数字、下划线或连字符。每次用户操作生成一个新键，网络失败重试复用原键。只在已验证本人且活跃的会话内生效。相同文本或相同音频字节回放已提交的消息；正在处理或同键不同内容返回 409。未带键的旧客户端不保证去重。
- [请求记录](application/services/tutor_requests.py)只保存内容摘要、归属、租约和消息引用，5 分钟后可接管无回执的请求。消息和回执同事务写入；崩溃前已发出的外部调用或已上传的临时音频不具备事务回滚保证。SSE 重放完整正文，不是逐事件断点续传。
- [语音服务](application/services/voice_service.py)用 [PyAV 转码](application/services/voice_audio.py)读取实际音频格式，将浏览器 MP4/WebM 和小程序 MP3 转为 16 kHz 单声道 16 位 PCM WAV 后提交给 Whisper。部署时更新 `requirements.txt` 中的依赖。语音消息仍用原文件回放。转码上限为 16 MiB 和 120 秒。保留 `language=auto` 和 OpenCC 简体转换。无法解码、空文本或仅有 `[BLANK_AUDIO]` 时返回 422，异常的上游响应返回 502。
- [Trace 投递](application/services/agent_delivery.py)对单条批次检查 HTTP 201、`ok=true` 和 `count=1`。核验时以 `GET /v1/traces/{traceId}?projectKey=zhiqu-classroom` 检查 logs 中的 meta.eventId。重试可能重投相同事件，不能假设平台自动去重。

## 代码约定

- 数据库主键: UUID v7
- 时间戳: UTC, `created_at` + `updated_at`
- 软删除: `deleted_at`
- API 路径: `/api/v1/{service}/{resource}`
- 统一响应: `{"code": 0, "message": "ok", "data": {...}}`
- 跨模块引用: UUID, 不建外键
