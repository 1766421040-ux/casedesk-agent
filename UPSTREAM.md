# 开源来源与贡献边界

CaseDesk 的工单、审批、模拟账本、审计、前端和合成测试均在本仓库实现，开发过程中使用了 AI 编程辅助。下表区分运行依赖、开发工具和设计参考。

| 上游 | 用途 | 许可 | 本仓库关系 |
|---|---|---|---|
| [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph) | 五个外层阶段的 StateGraph 编排、类型化状态 | MIT | 运行依赖。最终校验检查点由本仓库用 SQLite 实现，未配置 LangGraph checkpointer 或 interrupt |
| [fastapi/fastapi](https://github.com/fastapi/fastapi) | API、依赖注入、OpenAPI | MIT | 运行依赖 |
| [fastapi/full-stack-fastapi-template](https://github.com/fastapi/full-stack-fastapi-template) | API/前端分层、身份约束和测试组织 | MIT | 设计参考，未复制模板源码。CaseDesk 使用数据库会话和 SQLite |
| [dorianbrown/rank_bm25](https://github.com/dorianbrown/rank_bm25) | BM25 文本检索 | Apache-2.0 | 运行依赖，中文双字切分和业务路由由本仓库实现 |
| [facebook/react](https://github.com/facebook/react) | 前端组件与状态 | MIT | 运行依赖，工作台自行编写 |
| [lucide-icons/lucide](https://github.com/lucide-icons/lucide) | UI 图标 | ISC | 通过 lucide-react 导入图标 |
| [vitejs/vite](https://github.com/vitejs/vite) | 开发代理与打包 | MIT | 开发依赖 |
| [microsoft/playwright](https://github.com/microsoft/playwright) | 浏览器回归测试 | Apache-2.0 | 测试依赖 |

本仓库的 MIT 许可覆盖原创内容。依赖版本见锁文件，各依赖的许可见相应发行包。

## 业务边界与评测参考

- [τ²-bench 问题 #608](https://github.com/sierra-research/tau2-bench/issues/608) 讨论超时后业务操作可能已经发生的情形。CaseDesk 在本地提交前后注入超时或让进程退出，再查 SQLite 中的审批和账本。场景、输入和判定由本仓库编写，未运行 τ²-bench，也不采用其分数。
- [τ²-bench 零售政策](https://github.com/sierra-research/tau2-bench/blob/main/data/tau2/domains/retail/policy.md) 将客户确认列为执行变更前的要求。本工作台由客服录入工单、主管独立复核，有限的文本规则不能证明客户本人已经确认。
- [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence) 和 [LangChain 人工审核](https://docs.langchain.com/oss/python/langchain/human-in-the-loop) 提供了图执行和人工暂停机制的参照。CaseDesk 只在校验后提交业务结果时恢复，审批通过独立 API 处理。实现与限制见 [故障恢复与退款校验](docs/故障恢复与退款校验.md)。

## 平台和检索选型

工作台围绕工单编辑、提案和审批组织界面。开发时参考了 [assistant-ui](https://github.com/assistant-ui/assistant-ui) 展示工具状态的方式，未引入其组件。也考察过 [Dify](https://github.com/langgenius/dify) 和 [Open WebUI](https://github.com/open-webui/open-webui)，未复制或合并这两个项目的源码。

政策由主管直接发布文本，服务端按租户和版本取片段，再用 BM25 检索。当前没有文档解析集群或向量索引，未引入 [RAGFlow](https://github.com/infiniflow/ragflow)、[Haystack](https://github.com/deepset-ai/haystack) 和 [Qdrant](https://github.com/qdrant/qdrant)。

## 本仓库实现

- [工具调用](backend/app/agent_tools.py)和[工作流](backend/app/agent.py)检查调用编号、参数、权限、证据和执行预算。模型只能提交方案，主管通过独立 API 决定是否批准。
- [工作台](backend/workbench/db.py)在创建审批时保留工单快照。批准时，本地模拟退款和待对账记录一起提交。[主管登记](backend/workbench/reconcile.py)在另一个 SQLite 文件中写入模拟商家流水。
- [工作台实验](backend/assist_eval/deployment/README.md)分别记录系统检查和匿名答复复核。工单由 AI 助手独立编写，两组 AI 评审来自同一模型系列，没有真人客服标注。

本仓库不分发模型权重或私有客户数据。模型版本、运行环境与合成数据范围见[本地模型实验](backend/local_eval/README.md)。
