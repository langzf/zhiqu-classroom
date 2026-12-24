# 共享包 @zhiqu/shared

> 三端前端项目（学生端、家长端、管理后台）共享的 TypeScript 类型、工具函数和常量

## 目录结构

```
packages/shared/
├── src/
│   ├── types/            # 共享 TypeScript 类型
│   │   ├── api.ts        #   API 响应类型
│   │   ├── user.ts       #   用户模型
│   │   ├── task.ts       #   任务模型
│   │   ├── content.ts    #   教材/知识点模型
│   │   └── enums.ts      #   枚举（学科、年级、角色等）
│   ├── utils/            # 共享工具函数
│   │   ├── format.ts     #   日期/时间格式化
│   │   ├── validate.ts   #   手机号等校验
│   │   └── token.ts      #   JWT 解析（不含存储逻辑）
│   ├── constants/        # 共享常量
│   │   ├── subjects.ts   #   学科列表
│   │   └── grades.ts     #   年级列表
│   └── index.ts          # 统一导出
├── package.json
├── tsconfig.json
├── DEV-GUIDE.md
└── README.md
```

## 使用方式

```typescript
// 在 app / admin / miniapp 中引用
import { Subject, Grade, UserRole, type ApiResponse } from '@zhiqu/shared';
import { formatDate, isValidPhone } from '@zhiqu/shared/utils';
```

## 开发

H5 与管理端共用 [TutorStream](src/utils/tutor-stream.ts)，按知趣课堂的单行 JSON SSE 协议处理跨包数据、错误和结束标识。聊天页面从 `@zhiqu/shared/tutor-reply` 单独导入 [TutorReply](src/tutor-reply.tsx)，等待首字时显示思考状态，流式及历史回复共用 Markdown 渲染；用户原文不解析。仓库根目录用 Node 24 执行 `node --test packages/shared/tests/tutor-stream.test.mjs app/tests/tutor-reply.test.mjs`。

```bash
# 修改后会被 pnpm workspace 自动链接，无需手动构建
# 如需单独构建
pnpm --filter @zhiqu/shared build
```

## 发包规则

- 本包仅在 monorepo 内使用，不发布到 npm
- 通过 `workspace:*` 协议引用

---

*最后更新：2026-03-25*
