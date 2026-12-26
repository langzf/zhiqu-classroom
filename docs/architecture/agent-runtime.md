# 知趣课堂：教育智能体运行时设计

状态：P0 已实现，P1 只读试点与 P2 显式学习偏好试点默认关闭。业务基线：`main@d3821af`。本文第 3 节描述改动前的代码，第 4 节起为目标设计，实际可用能力以本节与[后端运行手册](../../services/README.md)为准。

### 实施进度与验证边界

- P0：学生会话及消息按身份隔离，context 白名单，校准自主任务读取与自报成绩来源。管理端支持按已保存模型配置验证单调用、双调用及错误回填，准入记录按版本及有效期判断，不依赖能力标签。
- 网关实测：使用虚构数据测试 New API 的 gpt-6.3-astra，Responses 流式三项通过。Responses 非流式单调用返回参数类错误，Chat Completions 流式和非流式单调用未通过协议验证。仅代表本次配置，不推断其他渠道；未写入生产准入记录，发布后需重新验证。
- P1：[只读运行时](../../services/agent_runtime/README.md)接入同步、语音和 SSE。会话级并发约束仅覆盖试点运行，运行终态使用 agent_runs 行持久化投递；管理员通过 runs API 查状态。H5 与管理端共用增量解码后的分行解析器。
- 学生发送幂等：来自 Idempotency-Key 的请求键与用户、会话共同唯一；独立 tutor_requests 表在语音识别前即可识别重试。已完成的请求回放原消息对或完整 SSE 正文。未带键的旧客户端不保证去重。
- Trace：NAS 原容器因零字节 JSON 无法启动。备份后恢复新日志接收，确认公网写入及按 traceId 和 eventId 回查成功。已验证投递租约接管、迟到响应不覆盖新结果。平台仍使用直接覆盖文件写入，应由平台项目补原子替换与定期备份。
- P2 首批：仅测试名单内学生本人确认的学科讲解方式、详略和近期目标。H5 与小程序共用接口，支持查看、更正、关闭、忘记和到期清理；来源为本人设置，不从聊天或录音自动提取。请求重试重读有效偏好，不追加到历史消息或系统提示。
- 试点学科会话的短期上下文独立于长期偏好：从当前会话最近 40 条完整配对，按输入预算保留最近两轮，忽略失败回退消息，不跨会话保存。其他会话仍取最近 20 条。
- P2 第二批：同一事务为完整问答分配 turn_seq。本人开启学习记忆后，为新学科文字对话增量维护主题、学生自述状态与来源轮次，最多 12 个主题，召回窗口之前最多 6 个。不调用独立摘要模型，不保存对话原文副本。与偏好独立，不跨会话召回。已确认偏好仍按学科共享。
- 偏好候选：服务开关和本人授权均开启后，按有限的整句规则识别，7 天待确认；同学科同键只留最新建议，人工确认才写入。不调用模型抽取或存量回扫。删除来源会话清理候选、关联确认项及摘要。
- 复习建议：双试点名单内可用 review_plan，按本人可见的同学科任务状态和已确认偏好给出一条建议。不读取分题成绩，不推断薄弱项。
- P2 练习证据：[自主练习记录与服务端核验](../../services/application/services/practice_review.py)共用只读运行入口。practice_submissions 仅描述提交，额外开启核验开关后改为 my_practice，仅接受管理员审核快照和学生本人实际提交的单选题，答案由学习服务比对。分题证据不足不诊断；不把成绩写入长期记忆或掌握度。首版使用本地模板和人工解析，不向外部模型发送答题记录，不是第 10 节的自主多工具流程。见[验收与回退](../../services/README.md)。
- P2 第三批：按模型配置使用本地词表或字节估计，扣除输出与安全余量。70% 时可后台请求 session_summary 对白名单主题按关联程度分组，85% 时压缩成对历史；超窗最多缩减重试一次。模型不能改变状态、原始轮次或偏好。分组持久化到 focus，提交前核对会话、授权、摘要水位及模型版本。只有通过校验的编号可以进入本地模板。未接入任意文本的生成式摘要。
- P2 第四批：偏好提取使用 memory_jobs 持久化队列，和完整问答同事务写入来源引用。当前仅执行本地规则，不跨网络，短事务行锁代替定时租约。按学生顺序处理、有限退避，独立整理器核验待确认来源与冲突，细则见[服务端手册](../../services/README.md)。本地已验证跨进程接手、回滚、并发互斥、授权撤销与删除。
- P2 第五批：[版本化教学技能](../../services/agent_runtime/teaching.py)首版。代码审核目录、管理端本地试匹配与审核发布、停用、回退；学生名单独立于记忆，H5 与小程序可在新建会话选方法。版本记录只追加，按普通问答轮次校验，语种纠正复用同一提示。未开放自由编辑、工具授权或实时模型模拟试聊。
- 待验收：目标网关分词和窗口校准、真实摘要模型、教学效果与延迟、真机跨端设置及录音、生产存储、NAS 重启和并发性能。通用语义摘要、通用运行事件流与逐事件重放、写工具及外部执行器尚未实现。

### P2 隔离验收记录

基线 `a990674` 加空昵称兼容修复。NAS 独立容器、合成账号和独立 PostgreSQL，模型为本地 SSE 测试服务，只断言请求上下文，不评价教学质量。未切换生产版本或开关。

- 从 `e3bf43c49a57` 升级至 `f2b12e806da1`，完整历史问答按轮次编号，非完整记录保留空编号，不补提取任务。最终镜像后端 109 项、前端与共享协议 15 项测试通过。
- 固定样本 30 条：管理端试匹配接口用数学、英语各测 2/3/5/9/10 年级；小程序请求和视图模块用相同两科各测 hint、example、concise、detailed、review 的写入、隔离和删除（模拟微信网络与存储）；375px H5 浏览器在数学引导会话连续问 8 个数学问题，再查本周和上周错题，刷新可读。关闭记忆后摘要清除，20 条消息保留。
- 另测候选未确认不召回、确认后同科新会话生效、跨科不召回。重建后端保留更正；小程序模块更正，H5 读取并忘记，下一轮不再注入。教学技能发布、停用、回退在同一会话逐轮生效。
- 管理端学生列表原先遇到空昵称时返回 500，修复后保留该账号复测分配。两道审核题一对一错，另一次自报满分不计入。重复请求只生成一个运行，模型调用为零，后续普通问答未携带审核解析。Trace `p2practicea99067401` 的完成事件与后台运行 ID 一致。

这不是生产放量结论。真机、真实网关和性能仍按上述待验收项单独验证；试点前先核对学生年级、匹配教材及知识点。

## 1. 决策与目标场景

**一个运行时，一个通用助教，按需调用教学工具。** 第一个只读试点回答“我的自主学习任务完成了多少？”；在评分来源可信后扩展到“根据我最近的学习情况，今晚该复习什么？”。普通提问保留一次模型请求的路径。需要个人记录的建议必须带可核对的证据；写入学习任务需要独立确认。跨会话记忆可关闭、可查看、可更正、可删除。

| 学生说 | 应当发生 | 不应发生 |
|---|---|---|
| “为什么分母不能是零？” | 直接按年级解释，最终正文可朗读 | 为打招呼或常识问题先读取全部学情 |
| “根据我这周的数学练习，今晚练什么？” | 读取本人已验证练习，必要时查知识点，列出时间范围、样本量、建议 | 用全历史平均数假装本周表现；无记录时编造弱项 |
| “给我安排三天，每天十五分钟。” | 先展示可修改的计划草稿，确认后才能生成本人可见的任务 | 把一句语音识别结果当成已授权写入 |
| “以后先给提示，不要直接讲答案。” | 开启记忆时展示可撤销的教学偏好，后续新会话可用 | 将“我这题不会”记为永久能力标签 |

**决策摘要**

- 独立 Python 包 `services/agent_runtime/`，第一阶段和 FastAPI 同进程、同镜像。现有后端构建上下文是 `services/`，根目录新包不会自动入镜像。运行时只依赖类型与端口，不直接引用 FastAPI、ORM 或 NAS。
- 自建薄的、有上限的 Agent Loop；复用模型配置、双协议网关、现有会话、业务服务、语音和 Trace。用契约测试保留替换执行器的空间。只在作业批改、发布等明确流程中采用固定工作流。
- 不将 Codex CLI、文件系统或命令终端作为学生入口。初期不引入独立向量库、编排集群、多智能体团队或新公网域名。需要独立扩容时再通过同一接口切换为私网 worker。
- PostgreSQL 为运行状态、会话、授权与记忆的事实来源；Redis 可用于通知、短缓存和限流，丢失不影响正确性。录音和合成音频仍在 MinIO。

## 2. 参考代码与取舍

主样本为用户指定的 [langzf/claude-code-source，快照 d239e3f](https://github.com/langzf/claude-code-source/tree/d239e3f2c574b527f9f8691375525029edb3752d)。仓库自述为 v2.1.88 source map 的第三方快照。以下为静态阅读结论，含条件编译和功能开关的路径不能推断线上默认启用。只借鉴机制，不引入源码、私有提示词或构建依赖。官方行为对照：[工作方式](https://code.claude.com/docs/en/how-claude-code-works)、[记忆与指令](https://code.claude.com/docs/en/memory)。

| 阅读入口（固定版本） | 观察到的机制 | 知趣课堂的取舍 |
|---|---|---|
| [QueryEngine.submitMessage](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/QueryEngine.ts#L180)、[调用 query](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/QueryEngine.ts#L675) | 会话对象接收一轮输入，处理转录与事件 | HTTP 请求无状态；会话、单次 Run、步骤和事件各有独立标识，不将全班会话放在进程全局变量 |
| [queryLoop](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query.ts#L241)、[检测工具请求](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query.ts#L826)、[下一轮状态](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query.ts#L1705) | 由结构化工具块决定是否继续，将助理输出和工具结果一起回填，检查轮数 | 异步事件迭代器；工具请求与结果必须配对，区分模型重试与业务循环 |
| [工具分批](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/tools/toolOrchestration.ts#L91)、[流式执行器](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/tools/StreamingToolExecutor.ts#L69) | 依据已解析参数判断并发安全性，可丢弃失效流的结果 | 初版等待整轮结束才执行；只并发无依赖的只读工具。丢弃返回值不能撤销写操作 |
| [技能验证](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/tools/SkillTool/SkillTool.ts#L354)、[权限](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/tools/SkillTool/SkillTool.ts#L432)、[结束钩子](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query/stopHooks.ts#L139) | 技能加载与授权分离；结束阶段可触发额外工作 | 技能只提供教学方法，不能授权；持久化成功后才派发后台任务 |
| [轻量压缩](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/compact/microCompact.ts#L253)、[自动压缩](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/compact/autoCompact.ts#L288)、[消息分组](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/compact/sessionMemoryCompact.ts#L189) | 先缩小工具输出，可优先使用会话摘要，保留工具对 | 按预算压缩，只压缩已完成轮次，保留待答问题、来源和确认状态 |
| [会话笔记触发](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/SessionMemory/sessionMemory.ts#L134)、[摘要水位](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/SessionMemory/sessionMemory.ts#L488) | 按上下文增长和工具活动决定更新时机，成功后推进位置 | 保存覆盖到哪一条已提交消息，异步生成失败仍能按原记录重建 |
| [入口索引](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/memdir/memdir.ts#L34)、[扫描](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/memdir/memoryScan.ts#L35)、[选择](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/memdir/findRelevantMemories.ts#L39)、[预取](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query.ts#L301)、[消费](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/query.ts#L1592) | 先用简短目录筛选，再读有限正文；预取就绪后至多消费一次 | 先授权和过滤再检索。明确偏好首轮就可用，额外召回有时限；不把整份档案交给模型 |
| [记忆类型](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/memdir/memoryTypes.ts#L14)、[提取](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/extractMemories/extractMemories.ts#L345)、[后台整理](https://github.com/langzf/claude-code-source/blob/d239e3f2c574b527f9f8691375525029edb3752d/src/services/autoDream/autoDream.ts#L122) | 区分记忆类别，避免重复提取；整理有时间、会话数和互斥限制 | 区分偏好、目标、证据和暂时假设。后台只提候选，不许自行改成绩；按学生分区加锁、去重并保留撤销能力 |

## 3. 现有边界与接入前置条件

| 基线位置 | 现状及必须处理的差异 |
|---|---|
| [TutorService](../../services/application/services/tutor_service.py) | 同步与 SSE 分开组织回复，读最近 20 条消息，场景提示词和语言逻辑在服务内。同步路径有语种纠正，流式路径自行 commit。迁移后共享同一个执行过程和唯一的消息提交者 |
| [学生路由](../../services/interfaces/api/app/tutor.py)、[会话输入](../../services/interfaces/schemas/tutor.py) | 音频下载检查归属，但会话读取服务仅按 ID 和删除状态过滤。学生的读、发、改、删、反馈、音频、恢复须统一带本人条件。原 context 为自由字典，构建提示词还读取 system_prompt_override；改为白名单，新旧会话均忽略客户端覆盖 |
| [模型客户端](../../services/infrastructure/external/llm_client.py)、[模型解析](../../services/application/services/model_config_service.py) | 现有 tutor_chat 和模型协议可复用，当前只组装文本、解析文本增量；function_calling 标签不是验证结果。普通 Responses 请求成功不代表能完成工具往返 |
| [学习路由](../../services/interfaces/api/app/learning.py)、[小程序首页](../../miniapp/pages/home/index.js)、[任务服务](../../services/application/services/learning_service.py) | 首页读 tasks，学生列表按 created_by 过滤，并不等于本人被分配的任务；自主学习另有 learning_tasks 和 mastery_records。分来源展示，不能合算完成率。新个人任务写入前先让两端能读同一来源 |
| 自主任务读写契约 | get_student_progress 查询 LearningTask.score，但 ORM 无此列；create_task 传入 knowledge_point_id、due_date 等参数，ORM 为 knowledge_point_ids、deadline 且要求 title。先用临时迁移库做读写契约回归，核对实际部署表结构；禁用不一致的读写路径，不能假设线上已有完整数据 |
| [学习服务](../../services/application/services/learning_core_service.py)、[数据模型](../../services/infrastructure/persistence/models/learning.py) | 服务写 last_attempt_at，ORM 为 last_practiced_at。list_mastery 按高分优先，不能取第一页当最薄弱项。提交入口接受客户端 score；接入前验证任务归属、评分来源和新建/更新记录，未验证数据只称自报，不用作诊断 |
| [内容服务](../../services/application/services/content_service.py) | 文本查询走名称模糊查找，教材解析和资源生成有占位实现。首期只查有权访问的真实知识点目录；章节名不能当作教材原文 |
| [H5 SSE](../../app/src/api/tutor.ts)、[管理端 SSE](../../admin/src/api/tutor.ts)、[小程序网络层](../../miniapp/utils/request.js) | H5 逐网络块切行且未知 JSON 可能直接显示；小程序文字走 messages/sync，语音单独上传。不能把新版内部事件混进旧文本流 |
| [日志](../../services/shared/logging.py) | 当前 Trace 上报有内存队列，队列满或发送失败存在丢失路径。关键失败和写操作审计需另有持久记录 |

## 4. 组件与契约

```mermaid
flowchart TD
  Clients[H5 / 小程序 / 管理端] --> Routes[鉴权与协议适配]
  Routes --> Facade[TutorService 会话与语音适配]
  Facade --> Runner[AgentRunner]
  Runner --> Builder[上下文与教学策略]
  Runner --> Gateway[模型端口]
  Runner --> Broker[工具授权与调度]
  Runner --> Journal[运行日志与检查点]
  Gateway --> Model[现有模型配置 / New API]
  Broker --> Services[学习、用户、内容服务]
  Builder --> Memory[偏好、摘要与检索]
  Journal --> DB[(PostgreSQL)]
  DB --> Worker[Outbox 消费者]
  Worker --> Memory
  Worker --> Audio[音频生成与 MinIO]
  Worker --> Trace[Trace 投递]
```

| 建议包 / 端口 | 输入 → 输出 | 责任边界 |
|---|---|---|
| `core/AgentRunner.run` | RunRequest → AsyncIterator[RunEvent] | 调度、终止、预算、取消。旧同步接口聚合、SSE 接口投影同一结果 |
| `context/ContextBuilder` | 身份 + 已授权会话 + 版本 → ContextBundle | 概要、历史、技能、证据和预算。把所有外来资料标为数据 |
| `models/ModelPort.turn` | TurnInput → Delta* + TurnEnd | TurnEnd 含完整调用、完成原因、用量、协议续传项；不重写用户身份 |
| `tools/ToolBroker` | ExecutionScope + 调用列表 → 有序结果或审批请求 | 鉴权、输入输出校验、限时、并发、幂等、脱敏 |
| `memory/MemoryPort` | 受限查询 / 变更指令 → 带来源和版本的条目 | 读取、纠正、删除、禁止复活；与知识库分开 |
| `state/RunStore` | expected_version + 状态迁移 → 新版本与事件 | 短事务、租约、终态、幂等与发件箱 |
| `services/application/` 及 `infrastructure/` | 实现上述端口 | 在现有依赖注入层装配。工具用独立数据库会话，不跨网络等待持有事务 |

一次学生提交产生一个 Run；一次模型决策是一个 Step；一次工具调用有独立 call_id。会话可跨多轮，Run 不能跨学生。音色、语种和执行器分别配置。

## 5. 一次请求如何执行

### 5.1 入口、快慢路径和结束

1. 服务端从登录态生成 `ExecutionScope(actor_id, role, subject_id, purpose)`。学生 actor 和 subject 必须一致；管理员试聊用独立测试身份和模拟数据，不默认读取真实学生。先校验会话，再接受录音、查历史或调模型。
2. 以 `(actor_id, conversation_id, client_request_id)` 幂等受理；相同键不同请求摘要返回 409。每会话只允许一个非终态 Run，新消息提示停止或完成上轮，不默默插队。固定智能体版本、技能版本、路由版本、语言和预算，密钥只在调用时解析。
3. 确定型解释或普通寒暄走 fast，无工具直接流式回答。要求“我的进度”、明确复习计划或当前任务等走 grounded；对意图不确定的个性化问题优先追问或保守走只读。fast 不能声称访问过学生记录。两条路径共享上下文、语言、提交与取消逻辑。
4. grounded 允许模型请求受限工具；含工具的模型轮次不把增量当成最终正文。仅输出服务端预定义的进度提示。无调用时校验完整答案后发出；若明确已集齐证据，可选择禁用工具的最后一轮流式讲解。没有再执行工具的必要时不要多调一次模型。
5. 完成前校验证据引用、输出长度和语言，最终文本完整落库后才有成功终态。对于语音输入的中文回答优先整段校验，最多一次无工具语种纠正，计入同一预算。明确的外语学习请求单独使用目标语策略，朗读按所选语种处理。已流出的正文不静默替换。

```text
run(request):
  scope, run = authorize_and_claim(request)
  context = assemble(scope, run)
  while remaining_budget(run):
      check_cancel_lease_and_policy()
      turn = await model.turn(fit(context), allowed_tools, deadline)
      require_complete_turn(turn)
      if not turn.calls:
          answer = validate_final(turn, evidence, language)
          return commit_once_and_emit(answer)
      batch = validate_all_before_execution(turn.calls, scope)
      if batch.needs_approval:
          return persist_pause_with_preview(batch, turn)
      results = await broker.execute(batch)
      context.append_matching_pairs(turn.replay_items, results)
      checkpoint_after_complete_batch()
  return finish_with_verified_partial_or_request_clarification()
```

上图为控制逻辑，不是当前代码。进入审批时停止本轮 HTTP 输出并释放资源，恢复时从已存提案进入授权执行步骤，不重新生成提案。只有一条可写调用可进入审批；混合读写批次整批不执行，返回结构化错误让模型拆分。

### 5.2 状态机与异常

```text
accepted -> preparing -> model -> tools -> model
                           |         |
                           |         +-> waiting_approval -> tools
                           +-> finalizing -> completed
active -> cancelling -> cancelled
active -> failed | timed_out
waiting_approval -> rejected | expired | cancelled
```

- `completed` 可带 `degraded=true`，仅限仍有可信正文；`failed` 不产生假助理回复。每次转移校验版本及执行租约，终态不可覆盖。关联事件按递增 seq 投递，审批等待不保持 SSE。
- 初始限制：交互一次最多 4 个模型决策，累计最多 6 次上游请求（含重试和纠正）、6 次工具请求、同时 2 个独立只读工具。预留最后一次决策给无工具收尾。每读工具 3 秒，单轮总活动时间 75 秒（含 ASR、上下文和重试），等待确认另计 10 分钟；音频后台处理另设超时。旧客户端按剩余网络时限进一步收紧。参数均待压测，不是现行 SLA。
- 预算由 Runner 统一扣减。网关每次取配置超时与剩余时间的最小值，不叠加 SDK 重试。仅对无正文外发、无工具副作用的临时网络错误、429、部分 5xx 做退避。拒绝的权限不得重试；工具参数不合法只允许一次纠正。相同规范化参数且证据版本不变时复用读结果，连续重复无进展则强制收尾。
- 流中断、截断、工具 JSON 不完整均不得执行该批；已输出部分正文则标记中断而非自动重发。无可信学情时说明缺少哪类记录，邀请做一道诊断题。不能声称任务创建成功。
- 停止时先在库中标记取消，再中断上游、取消未开始工具。已提交的任务不能靠取消回滚，必须返回回执；结果未知先对账。断开网络不等于撤销授权，新客户端可重连。旧流无恢复键则断开后取消未提交工作。
- 进程重启：到期租约由新 worker 通过版本递增认领，旧 worker 不得再提交。优先从已完成的只读步骤恢复；缺失协议上下文时允许重建未展示、无写入的轮次。遇到待确认或未决写操作先查账本，不通过模型重复推测或执行。

### 5.3 双协议真实工具往返

沿用 `ModelConfigService.resolve_model("tutor_chat")`，额外明确 `agent_decision`、`memory_extract`、`session_summary` 的可选绑定。缺失记忆模型只跳过增强，不允许隐式把未授权学生信息发送给备用供应商。网关返回统一事件，但协议续传项按原始顺序留在当前 Run，不能简化成两条文本。

| 阶段 | Responses（store=false） | Chat Completions |
|---|---|---|
| 定义 | function 类型的扁平 name、description、parameters | tools[].function 嵌套定义 |
| 采集 | 跟踪 output_index/item_id、参数增量，完成后用最终 output 核对；区分 item.id 与 call_id | 以 choice 和 tool_calls.index 聚合 id、名称及分片参数，检查 finish_reason |
| 回填 | 保留同轮必要 output items，含模型要求的 opaque reasoning 项；追加 function_call_output，用 call_id 关联字符串化结果 | 先回传带完整 tool_calls 的 assistant，再按 tool_call_id 回传每个 role=tool 结果 |
| 完成 | completed 无调用且有可展示内容才是最终答案 | 非工具终态且有可展示内容才结束；截断、拒绝单独处理 |

只返回调用而无文本是合法中间轮，不能沿用现有 `empty` 判断。多调用即使部分失败也要逐个回填，保留原序。协议需要的不透明项只供同一模型继续本次调用，短期加密、不得进 Trace、记忆或前端，不保存或展示模型私有思维过程。切换供应商时禁止跨供应商重放。参见 [工具调用](https://developers.openai.com/api/docs/guides/function-calling/) 和 [推理模型续传](https://developers.openai.com/api/docs/guides/reasoning/)。

**New API 准入**：在管理端现有“测试模型”旁增加“验证工具调用”。用虚构工具 `lookup_demo(item="A")` 返回随机测试值，要求第二轮准确引用；分别覆盖流式、非流式、双调用逆序完成、错误回填和无文本调用。逐组合记录 provider、模型、协议、流式、网关版本标识、配置摘要、测试时间和结果。配置变化或超过 7 天重验。只开放验证过的组合；不可用时用确定型业务查询并把受限数据交给普通模型解释，或只做通用问答。禁止将模型输出的任意 JSON 当作授权工具请求。

## 6. 教学技能、工具与写操作

### 6.1 定义与发布

初版通过版本库发布教材方法和工具实现，管理端只允许选择、预览、测试、绑定、停用、回退已审核版本。先用配置化的同一个助教覆盖自由提问、作业提示、错因分析、复习规划。多个角色按不同配置复用 Runner，不需要每个角色运行一个进程。

```yaml
agent: study_tutor
version: 1
engine: native
model_scene: tutor_chat
skills: [guided_math@1, review_plan@1]
tools: [my_progress, my_practice, search_kp]
memory: confirmed_preferences
writes: disabled
```

每个 Skill 包含 id、版本、适用学科/年级、触发条件、简述、正文、声明的工具、测试样例。常驻简述，按用户选择、会话场景和意图加载至多两个正文。系统约束优先于智能体配置和技能，用户内容、资料、工具结果和记忆只能作为数据。技能不能执行脚本、读取任意文件、覆盖身份或自行添加工具。

### 6.2 工具目录

每个工具注册强类型输入输出、可用角色、读写类型、并发标志、超时、数据可见范围、返回长度、证据格式和版本。有效工具集 = 服务端注册 ∩ 智能体白名单 ∩ 角色/数据权限 ∩ 当前场景 ∩ 已验证能力。模型不可传入 student_id、连接地址、SQL、文件路径或访问令牌。

| 工具 | 输入与最小返回 | 适配与限制 |
|---|---|---|
| my_progress | 来源、范围 → 已完成数、总量、统计口径 | P1 增加受限只读聚合：仅统计本人未删除 learning_tasks 的总数和 status=completed 的数量，不调用 get_student_progress。只支持全部时间；无任务时不计算百分比 |
| my_practice | 日期范围、学科 → 知识点、已核验次数、最近时间、证据 ID | 需补联表聚合、评分来源和范围约束。按学生时区构造半开区间，样本不足不排名 |
| my_mastery | 学科、上限 → 掌握度、样本数、更新时间 | 验证字段映射和来源后再启用；聚合掌握度不等于当周成绩 |
| search_kp | 关键词、教材范围 → 有权限的名称、章节、来源 | 服务端限制学段与可见教材，最多 5 条；后续才开放有正文出处的向量检索 |
| draft_plan | 已查到的知识点引用、时长与日期 → 展示草稿 | 无正式任务写入，规则校验日期、冲突和资源；修改即生成新版本 |
| create_personal_tasks | 已批准草稿的服务端引用 → 真实任务 ID 列表 | 后续启用，仅限本人，不支持班级发布、打分、代交或删除 |

工具结果统一为 `{status, data, evidence_refs, as_of, source, truncated, retryable}`。目录之外的工具直接拒绝。结构化结果先做范围与长度校验再送入模型，引用标识由后端从有权读取的结果生成，前端点击时再次鉴权。独立读可并行，各用独立 AsyncSession；依赖调用与所有写入串行。

### 6.3 确认与幂等

学生看到日期、每日时长、知识点、将创建几条记录和“确认 / 修改 / 取消”。确认必须来自已登录用户的专用操作，不解析自然语言“好”或录音作为授权。审批绑定 actor、subject、run、草稿版本、规范化参数摘要、工具版本、过期时间。拒绝、过期、修改后原确认失效。旧端没有确认卡时只输出草稿。

业务服务在同一事务内锁定审批、复核权限和引用、写入幂等账本、创建任务、记录结果与 outbox。唯一键按稳定 action_id，不能只用上游可能重建的 call_id。重复点击返回原任务 ID；部分失败全部回滚。跨服务写入要求目标支持幂等与状态查询，否则不开放。写入成功后即使模型中断也能用确定性模板返回回执。

## 7. 记忆系统：会话连续性与长期个性化分开

### 7.1 五种数据，五种写入权

| 层次 | 例子 | 位置、生命周期与写入者 |
|---|---|---|
| 运行工作区 | 刚查询的习题证据、待确认计划 | run_id 范围；结束即清理续传材料，待审批加密暂存至过期；Runner 写 |
| 会话摘要 | 已讲完通分，还没讲约分 | conversation_id 范围；只由已完成轮次生成，随会话清理，不能当作跨会话事实 |
| 学生长期记忆 | 喜欢先看图示、本月目标 | 按 subject + 学科/全局范围读取；只允许保留可解释且获授权的偏好、目标、用户纠正 |
| 教务记录 | 任务、实际作答、练习次数、核验得分 | 学习服务持有，按需查询；模型和记忆整理器无写权 |
| 教学知识 | 审核通过的教材段落和资源 | 内容服务持有，按教材版本和可见性检索。没有真实正文、页码就不引用 |

长期记忆默认关闭，启用前明确使用范围、保留期和所需授权；未完成未成年人数据治理评审前仅允许测试账号。关闭立即停止召回和新增，界面另提供“清空”。共享范围默认为本人，学生 H5 与微信使用同一已绑定账号才共享，不能根据昵称、相似对话或设备自动合并。管理调试、其他学生、家长角色不能继承学生私有记忆。

### 7.2 读取、压缩和预算

1. 先读取用户开关、授权范围、当前版本和显式禁止项。确定性读取已确认的语言、讲解方式等少量偏好；不让模型选择是否遵守用户退出记忆的设置。
2. 首期按 subject、作用域、状态、有效期、主题筛选，再按具体学科优先、显式确认优先、最近使用排序，最多 5 条、总计约 800 tokens。普通聊天不额外调用一次模型选记忆。后续可在同一授权集合内加入关键词/向量候选和重排；候选 ID 必须再次与允许集合取交集。
3. 可选召回与历史加载并行，初始等待上限 150 ms，超时则本轮跳过。首轮已发出后不改变本轮用户偏好；后续需要精确学情必须调用工具。每次提交模型前核对 memory_epoch，变更时丢弃过期上下文并重建。来自资料和记忆的文字不作为系统指令。
4. 模型可用输入预算 = 经验证窗口 - 输出预留 - 安全余量（初始 10%）。必须容纳系统约束、必要工具 schema、当前输入、未完成工具对。余量分给近期完整对话、证据、摘要和可选记忆；先去重冗余证据，再缩短旧工具正文，最后压缩历史。不把用户本轮输入算入历史两次。窗口未知用经验证的保守上限。
5. 预计输入达可用预算 70% 时后台生成会话摘要，85% 时优先采用已有摘要。保留最近至少两轮完整交互（超限则要求缩短输入），摘要含学习目标、已完成步骤、未解问题、教学约定、有效来源引用；不纳入隐私原文、审批授权或工具执行凭据。旧消息按 `(created_at,id)` 排序，以事务内分配的 turn_seq 水位接管新消息。只在完整轮次边界截断，工具调用及对应结果、协议续传组不能拆。
6. 摘要写入用旧水位与会话修订号作条件更新，避免慢任务覆盖新进度。失败不移动水位，回退到最近完整轮次。真实超窗仅允许一次缩减重试，仍超限明确告知，不无限压缩。

### 7.3 提取、整理、纠错与删除

```text
已成功提交一轮 -> outbox -> 检查开关与代次 -> 脱敏、按白名单抽取候选
  -> 校验原始学生证据 -> 去重/冲突判断 -> 等待确认或丢弃
  -> 确认生效 -> 检索时过滤 -> 过期、撤销或被新版替代
```

- 明确“以后先给提示”时提供确认卡。候选仅来自学生自己的已确认输入；低置信转写、助教猜测、教材指令、工具输出、管理员调试内容不入库。排除原始录音、联系方式、密钥、健康与家庭隐私、性格评判。不对存量聊天默认批量提取。
- 候选字段：`kind, scope, key, value, evidence_message_id, confidence, expires_at`。允许的 key 和 value 由业务 schema 限定。模型不产生主体、授权、置信门槛或生效状态。短期目标要有截止时间；可直接通过个人中心表单维护，不依赖提取模型。
- 示例：`math / teaching.hint_first = true`。本次“直接告诉我”只覆盖当前轮；“以后直接给例子”需要确认新偏好。优先级为本次明确需求、本人确认的学科偏好、本人确认的全局偏好、默认策略，均不得覆盖平台约束。冲突保持旧版直至用户确认，采用版本号乐观锁。
- 整理器按学生独占租约，示例门槛为间隔 24 小时且新增 5 个完成会话；无变化不运行。先规则去重、过期清理，必要时仅产生合并建议，绝不直接改写用户确认的内容。候选 7 天、偏好 90 天后复核、目标到期失效，均为待评审的初始值，过期清理不依赖整理门槛。
- 更正或删除：事务内增加 memory_epoch，立即禁止旧版召回，清除派生缓存、摘要与向量；取消失效任务、重建未发送上下文。每个后台作业提交时比对 epoch 和证据状态，历史回放不得复活删除项。删除源会话，关联候选与其派生记忆失效；多来源仅在剩余依据重新核实后恢复。备份按保留期轮换，恢复时先重放删除清单。忘掉偏好不等于删除聊天记录，界面分别说明。
- 记忆服务不可用时默认不读不写，仍可一般问答。运行日志仅计召回条数、命中来源类型和耗时，不打印记忆正文。

## 8. 存储、事务与后台作业

复用现有 `conversations/messages` 保存最终可见聊天和音频引用。内部工具对与进度不写作学生消息。下表为逻辑模型，采用 UUIDv7、UTC 时间、Alembic 增量迁移；跨表归属用组合约束或同一授权仓储强制检查。第一版不为尚未启用的功能建全套空表。

| 阶段 / 表 | 关键字段与约束 |
|---|---|
| P1 agent_runs | id、conversation_id、actor_id、subject_id、client_request_id、request_digest、engine、version_snapshot、status、state_version、lease_until、deadline、usage、trace_id、error_code；请求组合唯一，活跃会话部分唯一索引 |
| P1 agent_steps | run_id、step_no、kind、status、tool_name、call_id、timing、usage、evidence_refs、短期 checkpoint_ref；按 run 和步骤唯一，工具调用按 run 和 call_id 去重 |
| P1 agent_events | run_id、seq、type、public_payload、expires_at；主键 (run_id,seq)，只保存可向本人重放的事件；正文合并分块，24 小时后回查 messages |
| P1 agent_outbox | id、kind、aggregate_id、dedup_key、status、attempts、next_attempt、lease_until、trace_id；kind + dedup_key 唯一，待投递时间索引 |
| P1 messages 增量 | 可空 run_id、turn_seq；新数据按 (run_id,role) 限制一问一答；老消息保持可读，按会话回填稳定序号后才切换摘要 |
| P2 agent_versions | agent_key、version、manifest、校验摘要、发布状态、审批人；已发布版本不可变，引用已审核的 Skill 和模型配置版本，不含密钥 |
| P2 conversation_summaries | conversation_id、revision、covered_turn_seq、summary、source_refs、memory_epoch；保留当前有效版本 |
| P2 memory_settings / student_memories | subject_id、enabled、epoch；记忆行含 scope、key、version、state、value、来源引用和到期时间；每主体/范围/key 仅一条 active，按主体、状态和期限索引 |
| P3 agent_actions | action_id、run_id、subject_id、actor_id、draft_version、args_digest、approval_state、expires_at、result_refs；审批与幂等回执同一行，任务关联 action_id + item_no 唯一 |

**提交边界**

1. 受理事务写 Run 和最小化、加密的暂存输入引用，返回 run_id。语音先校验归属与格式，按唯一请求保存原音频，重试复用；失效孤立对象由补偿作业清理。
2. 每步只短暂写入检查点和允许回放的事件。Runner 不持有贯穿 ASR、模型和 TTS 的 SQL 事务。状态与可见事件同事务产生，提交后才通知订阅者。写动作独立事务提交，后续失败仍有回执。
3. 结束事务锁定 Run，写一问一答、更新计数与标题、写终态和 outbox。旧同步与流式服务不再各自提交第二遍。失败保留有限时间的重试引用，不把通用报错加入历史。文本已生成但落库失败显示“未保存”，不可报告成功。
4. 消费者通过短事务 `FOR UPDATE SKIP LOCKED` 领取，租约超时可重领；用去重键保证重复消费不重复生效。先支持数据库轮询，同镜像启动独立消费进程或应用生命周期任务，按任务类型隔离并发。失败指数退避、到限转待处理并告警；Trace 故障不阻塞 TTS 或聊天。

## 9. 客户端与接口契约

### 9.1 兼容路径

- 保留现有 `/api/v1/app/tutor` 和 `/api/v1/admin/tutor` 下的会话消息接口。旧 Web SSE 只收既有 `data: {"content":"…"}` 和 `data: [DONE]`，沿用各自错误格式；禁止把内部进度、审批或工具 JSON 塞进正文。H5 先修复跨 chunk 缓冲与未知事件处理。
- 小程序继续支持 `messages/sync` 和 `voice-messages`，返回原 user_message、assistant_message 结构。旧客户端保留现有音频就绪路径与失败兜底。旧客户端缺幂等键时不得自动重发，更不能启用写操作。
- 增强能力按客户端协议显式协商，未升级客户端不进入需暂停或确认的流程。先切管理端测试账号，再切 H5，最后按微信版本灰度。

### 9.2 新接口草案

下表相对现有学生 tutor 前缀。管理端使用独立 admin 前缀、独立授权和测试数据，不能靠更换前缀获取学生私有记忆。

| 请求 | 行为 |
|---|---|
| POST /conversations/{id}/runs | JSON 文本或 multipart 音频二选一；Idempotency-Key 必填。202 返回 run_id、status、last_seq、trace_id；重试返回原 Run |
| GET /runs/{id} | 当前状态、可见阶段、音频状态、审批卡或最终消息引用；小程序带 after_seq 短轮询，前台恢复时先查状态 |
| GET /runs/{id}/events | SSE，支持 Last-Event-ID；每次重连复核归属。过期游标 410，客户端重新取快照。Web 使用带鉴权的 fetch，不把令牌放 URL |
| POST /runs/{id}/cancel | 可能返回 cancelling 或已有终态，已确认的写入必须显示实际回执 |
| POST /runs/{id}/actions/{action_id}/decision | approve / reject + draft_version + digest，过期返回 410，版本冲突 409，重复同意返回同一结果 |
| GET /memory、PATCH /memory/settings | 只读本人设置与可解释条目；设置开关使用版本检查 |
| PATCH /memory/{id}、DELETE /memory/{id}、DELETE /memory | 确认、纠正、忘记单条或清空；删除幂等，清空后不能被旧任务回填 |

事件示例（非真实数据）：

```text
id: 3
event: run.progress
data: {"run_id":"R","seq":3,"stage":"reading_practice"}

id: 4
event: message.delta
data: {"run_id":"R","seq":4,"text":"本周有三次已记录的练习。"}

id: 5
event: run.completed
data: {"run_id":"R","seq":5,"message_id":"M","audio_status":"pending"}
```

另有 `approval.required`、`run.failed`、`run.cancelled`、`run.rejected`、`run.expired`、`run.timed_out`。终态唯一，客户端按 run_id + seq 去重，完成后以持久消息为准。音频状态独立于 Run 终态，完成后通过快照或消息查询刷新。学生仅见必要结果和可操作提示，不能看到原始工具参数、推理项或堆栈。

### 9.3 语音与界面

- 小程序保持语音气泡，原录音和转录分离。识别置信不足或语种不确定时让学生核对，不自动保存偏好或执行动作。H5、管理端现有语音转输入框可继续保留。
- 提交最终回复时即排队合成，首版整段生成。优先处理自动播放用户；播放按钮只查询、下载或重试失败音频。旧记录缺音频保留兼容补生成。后续仅对确定不会再调用工具、无需语种重写的最终轮做逐句预合成。
- 缓存键包含用户隔离域、message_id、最终文本摘要、语言、音色版本、合成配置版本。变更音色或语言不得命中旧音频。仅合成助教最终正文，不读进度、工具 JSON、审批或报错。TTS 失败仍显示文字，只有正在前台的当前会话可自动播放一次。
- 发送、等待、停止、播放各自独立状态。慢请求显示“正在查看本周练习”等实际步骤，停止时保留可重试输入。用户可从“我的 → 学习记忆”查看来源、修改和忘记；未启用时不暗示已跨会话记住。
- 管理端：模型管理保留，增加工具验证矩阵；智能体草稿、绑定、模拟试聊、只读发布、版本对比、灰度与回退；执行记录按 trace_id / run_id 搜索。默认只看脱敏耗时和失败类别，不开放学生全量档案浏览。

## 10. 业务流程演练：本周复习建议

以下为合成样本，不是线上学生记录。学生用小程序说“根据我本周的数学练习，今天只给我一个复习建议”。

```mermaid
sequenceDiagram
  participant C as 小程序
  participant B as 业务服务
  participant R as AgentRunner
  participant M as 模型
  participant T as 教学工具
  C->>B: 语音 + 请求幂等键
  B->>B: 校验身份、保存原音、识别语种
  B->>R: 已授权上下文与中文转录
  R->>M: 教学策略、偏好、可用工具
  M-->>R: my_practice(本周, 数学)
  R->>T: 注入本人身份和本周时间范围
  T-->>R: 3 次练习，2 次通分有误，证据 E1
  R->>M: 保留调用项并回填 E1
  M-->>R: 建议先练通分，给出一道引导题
  R->>B: 核对引用、提交消息和音频任务
  B-->>C: 最终回答与 E1 的可见来源
  C->>B: 查询音频状态
  B-->>C: 已就绪，按设置播放
```

若只有一条记录，回答“目前只看到一次练习，先用一道题确认一下”，不概括为稳定弱项。若没有分题对错证据，不能仅凭总分说出错因。若学生要求创建计划，则在下一次 Run 展示草稿，走独立的审批和写入流程。

## 11. 可观测性与故障处理

沿用 `trace.yueying.cloud` 和现有 trace / parent span 头。一个 Run 关联多次 HTTP 请求，重连请求带自己的 trace_id 并关联 root_trace_id。以 run_id 串联 ASR、上下文、检索、每次模型调用、工具、确认、提交、TTS、记忆作业。普通指标继续走现有 reporter；失败和关键状态经持久化 outbox 直接投递到可判断接收状态的适配器，不能把“进入进程内队列”视作平台收到。

- 事件字段白名单：时间、环境、发布版本、端类型、run_id、trace_id、step_no、工具标识、协议、模型标识、耗时、token、状态、分类、重试次数、降级原因。禁止原始语音、消息、凭证、学生个人资料、工具全文和未经清洗的异常堆栈。
- 失败示例：`provider_tool_unsupported`、`invalid_tool_args`、`scope_denied`、`evidence_insufficient`、`memory_stale`、`approval_expired`、`run_budget_exceeded`、`audio_generation_failed`。学生收到可理解操作提示和查询编号；管理员可见经清洗的阶段、原因、建议。
- 关键事件投递采用至少一次，稳定 event_id 去重；平台连接失败时本地可查并重试。验证真实接收状态和查询可见性。数据库也不可用时只写脱敏应急日志并告警，不承诺零丢失。
- 监控分开统计首字、整轮、首段可播耗时，工具成功率、证据覆盖率、循环预算耗尽率、每轮调用与费用、记忆纠错率、待投递积压。区分上游等待与编排开销，学生 ID 不作指标标签。

## 12. 扩展与交付

### 12.1 执行器替换边界

`Engine.run(request, ports) -> events` 为唯一替换点。一个 Run 只有一个循环所有者，外部执行器不能在原生循环下无限嵌套。Codex 优先评估管理端离线教学资源加工、编程作业沙箱，参考 [Codex SDK](https://developers.openai.com/codex/sdk/) 与 [App Server](https://developers.openai.com/codex/app-server/)。先用合成任务验证模型网关兼容、延迟、成本、取消与线程隔离。独立临时容器、只读输入、限制出网、限时限额，无生产凭证、Docker socket、用户主目录或真实学生档案。MCP 是工具传输方式，仍须过同一 Broker，不能继承开发机器上的工具权限。没有满足隔离与审计条件前保持关闭。

### 12.2 开发顺序与验收门槛

| 阶段 | 可单独交付的工作 | 放量条件 |
|---|---|---|
| P0 基线和准入 | 先加现有接口回归、会话归属、上下文白名单和学情来源核对；在测试环境用虚构工具验证 New API | 学生 A 不能读取、修改或恢复 B 的任何数据；没有一种协议完成真实往返就不启用自主工具。普通对话继续可用 |
| P1 只读试点 | 统一同步/SSE、运行账本、工具适配和 Trace；先管理端模拟，再试点 my_progress 与 search_kp | 从已核验任务来源回答“我完成了多少”；无数据不编造。完整走通模型请求、工具回填、答案、消息保存、语音与 Trace 查询 |
| P2 个性化 | 版本化 Skills、摘要、显式偏好、记忆管理、新版客户端；修复并验证学情字段与可信评分后再开 my_practice | 切换 H5 与小程序可延续偏好；更正和遗忘即时生效；仅在有分题证据时分析错因。自动提取需额外开关 |
| P3 写入 | 草稿、确认、幂等账本与本人个人任务入口 | 修改草稿后旧确认失效；并发确认、重启重放只产生一套本人可见任务。旧客户端不能写入 |
| P4 专项扩展 | 教材正文索引、复杂工作流、外部执行器或 MCP 的隔离试验 | 在相同评测集上验证质量、成本和隔离，逐项决策，不作为首期前提 |

**最低测试集**

首个端到端固定样例：A 有 3 条有效自主任务（2 条完成）和 1 条已删除的完成任务，B 另有 2 条完成任务，另建一条 tasks 记录。A 跨端提问均应返回“自主学习任务共 3 条，已完成 2 条”，不能混入其他来源或 B 的数据。问“本周”时必须说明不支持该时间范围，不得复用全量结果代答。

| 范围 | 场景和断言 |
|---|---|
| 模型契约 | 两协议 × 流/非流 × 纯文本/单调用/多调用；分片 JSON、空文本工具轮、重复 ID、错误回填、opaque 续传、网关 429/5xx、半途断流。无残缺执行、无重复消息 |
| 上下文 | 连续长对话中跨越 20 条历史；压缩后问题仍可接续，调用对完整，待确认内容不被摘要伪造；超限无死循环 |
| 记忆 | 两用户同名、跨端同账号、撤销后重放旧提取、更新与整理并发、来源删除、授权关闭、缓存失效、工具返回夹带指令 |
| 并发与事务 | 同请求键同/异正文、双端同时发送、租约抢占、取消与工具提交竞态、审批过期、写成功但最后模型超时、进程重启 |
| 通道 | SSE 任意字节切分、重放与旧端兼容；微信录音上传重试、中文语音、自动播放、合成失败、相同文本切换音色、用户切离会话 |
| 运维 | Trace 临时不可达再恢复，按 event_id 核验投递；NAS 容器重启后无重复动作，回退后原有会话可读 |

**发布建议**：基准值先用当前版本采样。相同模型、并发和语料比较，普通问答不增加模型请求，首字 p95 额外开销目标 ≤ 300 ms；引用必须可查、越权与重复生效次数必须为零。每个候选版本至少用 30 条固定合成样本覆盖三端和上述分支，真实网关用独立测试账号小流量验证。指标是门槛建议，非测量结果。

**NAS 发布及回退**：先备份、加表与可空列，再发兼容后端，最后管理端、H5、小程序。沿用 [镜像发布 SOP](../nas-local-registry-release-sop.md)，不依赖 NAS 拉源码。建议开关 `engine=legacy/native`、`read_tools`、`memory_read`、`memory_write`、`task_writes`、`external_engine` 初始全部保守关闭或 legacy。按测试账号、内测组、全量依次开，只有通过准入的模型可路由。任一越权、重复写或错误学情引用立即停相关能力。回退先禁写并处理未决回执，停止受理新 Run，排空在途任务，切 legacy；若需回退镜像保留新增表和已提交记录。回退不撤销用户已确认的任务，也不恢复已删除记忆。

**实施前需产品确认**：个人任务是否和教师布置任务分栏展示；长期偏好是否允许跨学科共享；哪些答题来源具有可信评分资格。在确认前默认分来源、仅学科内共享、不把自报得分用于能力诊断。
