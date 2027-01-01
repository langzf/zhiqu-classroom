# 知趣课堂微信小程序

[互动课堂](pages/lessons/index.js)通过原生组件演示字卡、数量与校园插图，切换步骤及离开页面停止计时器。校园图与 Web 使用相同构图，替换时同步校对五个指向位置。发布需重新上传小程序。

[会话](pages/chat/index.js)按普通问答和知识点答疑分页。点历史记录按 ID 续聊，点教材中的问 AI 续聊最近一段。知识点答疑不触发偏好建议。

学习 → [教材与知识点](pages/lessons/index.js) → 章节 → 问 AI / 分步讲解。复用文字及语音会话，按知识点续聊；自测只即时反馈，关联练习仅展示本人已分配的审核题。需先更新后端，管理员设置学生年级。运行 `node --test scripts/tests/miniapp-lessons.test.cjs scripts/tests/miniapp-send.test.cjs`。真机检查录音、切换步骤停止播放、返回时保留进度、与 H5 续聊。

「学习 → 单选练习」使用与 H5 相同的答题接口，仅提交选项序号，提交后可查看答案与解析。页面逻辑回归：`node --test scripts/tests/miniapp-practice.test.cjs`。发布前用真机核对多行题干、重复点击及重新进入已答题。

[会话列表](pages/chat/index.js)对所有学生展示可用教学方法。数学引导自动指定数学，受限版本需选年级；重新选择自动匹配会清除方法和年级。独立于学习记忆，无可用方法时保持原新建流程。

这是一个独立的微信小程序前端项目，默认复用现有后端：

- API: `https://zqback.yueying.cloud/api/v1`
- Trace 日志平台: `https://trace.yueying.cloud`
- 登录: 微信小程序 `wx.login` 一键登录，后端用 code2Session 绑定 openid
- 核心能力: 学习首页、AI 会话、语音输入、语音播报、音色设置

## 学习记忆

[我的](pages/profile/index.js) 从[服务端](../services/README.md)读取本人确认的偏好和目标，按学科管理，更正和删除需再次确认。与 H5 仅按已绑定的学生账号共享。[新对话](pages/chat/index.js) 只取学科列表；自由问答不使用跨会话偏好。小程序用 PUT 更新，关闭后仍可忘记条目。仓库根目录执行 `node --test scripts/tests/miniapp-memory.test.cjs`，真机另验账号切换、弹窗取消和跨端更新。

开启「从聊天中建议偏好」后，发送“以后先给提示”等明确文字偏好，[聊天页](pages/conversation/detail.js)在回复后提示确认，点“稍后”可从个人页继续处理。待确认项不参与跨会话召回；录音不产生候选。替换冲突、忽略和关闭开关需在微信真机回归。

仅当 processing 包含当前会话时，聊天页才等待异步候选，最多重查 5 次。发送新消息或离开页面后不再为旧请求弹窗。个人页重进可检查延迟生成的候选。

## 消息重试

[对话页](pages/conversation/detail.js)按住话筒录音，松开发送语音消息。最长 60 秒，短于半秒、触摸取消或录音时切到后台均不发送。首次授权时若已松手，需重新按住。

发送失败的录音保留在当前会话页，可点「重试」再次发送原文件；离开页面不保留失败草稿。文本发送失败后原文重试复用请求键，修改正文或成功后重新发送用新键。需先发布支持 Idempotency-Key 的后端。旧端不自动重发。

仓库根目录执行 `node --test scripts/tests/miniapp-send.test.cjs` 检查模拟断网、语音重试和退出页面。真机验收仍需检查录音授权、网络中断、重试、自动播放和历史消息播放。

## 导入方式

1. 打开微信开发者工具。
2. 选择导入项目。
3. 项目目录选择 `miniapp/`。
4. AppID 当前已绑定为 `wx7b118547fd1ed80c`。

## 域名配置

开发者工具本地调试已在 `project.config.json` 中关闭 URL 校验：

- `setting.urlCheck = false`

这只能用于本地调试。体验版、真机调试和正式发布必须在微信公众平台配置服务器域名，否则手机端会报：

- `request:fail url not in domain list`

操作路径：

1. 微信公众平台进入当前小程序。
2. 进入 `开发管理`。
3. 打开 `开发设置`。
4. 在 `服务器域名` 中配置以下域名。

需要配置：

- request 合法域名: `https://zqback.yueying.cloud`
- request 合法域名: `https://trace.yueying.cloud`
- uploadFile 合法域名: `https://zqback.yueying.cloud`
- downloadFile 合法域名: `https://zqback.yueying.cloud`

注意：微信后台域名只填协议和域名，不要填写 `/api/v1`、`/v1/logs/batch` 等路径。

## Trace 日志

小程序请求会自动：

- 注入 `x-trace-id`
- 注入 `x-parent-span-id`
- 注入 `x-client-app: zhiqu-miniapp`
- 上报请求成功、请求失败、上传失败、全局运行时错误到 `trace.yueying.cloud`

日志上报必须 fail-open，任何日志失败都不能影响登录和聊天。

## 后端配置

后端需要配置真实小程序凭据：

- `WECHAT_MINIAPP_APPID`
- `WECHAT_MINIAPP_SECRET`
