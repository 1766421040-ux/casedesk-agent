# CaseDesk 后端运行与接口

工单从 FastAPI 进入 LangGraph，运行步骤、政策版本、审批和模拟退款保存在 SQLite。默认 `demo` 在本地执行。连接真实模型需要单独配置。安装依赖见[根 README](../README.md)。

## 独立启动与配置

按根 README 安装依赖后，在仓库根目录启动后端。

```bash
.venv/bin/python -m uvicorn workbench:app --app-dir backend --host 127.0.0.1 --port 8000
```

[工作台入口](workbench/__init__.py)复用原来的工单流程，在提案、重启恢复和审批阶段使用同一套[申请核验规则](assist/amount.py)。历史入口 `app.main:app` 供旧版回归和对照实验使用。请将旧版实验和当前工作台分开建库，不要交替操作同一份数据。

**只使用一个 Uvicorn worker。** 启动时会检查遗留的 `running` 记录。最后一次校验快照已保存且当前依据仍有效时，服务会在本地完成提交。其余情况标为失败。多个应用进程可能把彼此的运行误当成遗留任务。详见 [故障恢复与退款校验](../docs/故障恢复与退款校验.md)。

在 Windows PowerShell 中，从仓库根目录安装依赖并启动后端。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-lock.txt
npm --prefix frontend ci
$env:CASEDESK_PROVIDER = "demo"
.\.venv\Scripts\python.exe -m uvicorn workbench:app --app-dir backend --host 127.0.0.1 --port 8000
```

保持该终端运行，在另一个 PowerShell 终端进入仓库根目录执行 `npm --prefix frontend run dev -- --port 5173 --strictPort`，访问 `http://127.0.0.1:5173`。各平台的实际测试范围见[验收记录](../docs/验收记录.md)。

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `CASEDESK_DATABASE_PATH` | `backend/data/casedesk.sqlite3` 的绝对路径 | 建议覆盖时也使用绝对路径；父目录自动创建 |
| `CASEDESK_PROVIDER` | `demo` | `demo` 或 `openai-compatible` |
| `CASEDESK_MODEL_BASE_URL` | `https://api.openai.com/v1` | 程序追加 `/chat/completions`；只由服务端配置 |
| `CASEDESK_MODEL_NAME` | 空 | 真实模型模式必须指定 |
| `CASEDESK_MODEL_API_KEY` | 空 | 供应商凭据；本地无鉴权兼容端点可保持空值 |
| `CASEDESK_MODEL_TIMEOUT` | `20` | HTTP 阶段超时秒数；同时参与运行时间预算计算 |
| `CASEDESK_DEMO_SEED` | `true` | 空租户库初始化合成账户、政策、订单和工单；已有数据不覆盖 |

shell 用 `export`（PowerShell 用 `$env:`）设置环境变量。`scripts/dev.sh` 不自动加载 `.env`；Compose 使用根目录 `.env`。`CASEDESK_DEMO_SEED=false` 也不会删除已有数据；全新空库此时没有可登录账号，当前没有用户创建 API。

数据库使用 WAL、外键、写事务与增量 schema 迁移。v2 为旧库增加工单版本、工单事件、政策历史和签收时间；迁移保留既有业务数据。旧订单按迁移当时的 `delivery_days` 一次性推导 `delivered_at`；之后随日期计算窗口，不在每次重启时重置。政策迁移保留的是升级时可见的版本，不能重建此前未保存的历史。升级前先停止服务，备份工单库、已创建的模拟商家库及相关 WAL/SHM 文件。

## 身份与通用约定

在 [OpenAPI](http://127.0.0.1:8000/docs) 查看请求字段和参数限制。除 `/api/health` 和 `/api/auth/login` 外，调用接口时需带上登录令牌。

```http
Authorization: Bearer <login 返回的 token>
```

- 账号见根 README；密码经 PBKDF2 存储，会话随机 token 只保存 SHA-256 哈希，默认 12 小时过期。
- 租户来自当前用户记录，不接受请求或工具参数覆盖。跨租户资源返回 404。
- JSON 字段采用 camelCase，金额单位为整数分；未知字段被拒绝，写请求体上限为 32 KiB。
- 失败格式为 `{"error":{"code":"VERSION_CONFLICT","message":"工单已被更新，请刷新后重试"}}`；字段校验错误可带 `details`。

## API 导航

| 方法与路径 | 作用 | 条件 |
|---|---|---|
| `POST /api/auth/login` / `POST /api/auth/logout` | 创建 / 注销会话 | 登录失败有进程内节流 |
| `GET /api/me` | 当前身份 | 已登录 |
| `GET /api/health` / `/api/stats` / `/api/orders` | 健康状态 / 租户统计 / 租户订单 | health 公开，其余需会话 |
| `GET /api/tickets` | 工单检索、状态筛选、分页 | 当前租户 |
| `POST /api/tickets` | 新建工单 | 关联订单必须属于当前租户 |
| `GET /api/tickets/{id}` | 工单、历史 run、审批与事件 | 当前租户 |
| `PATCH /api/tickets/{id}` | 编辑或补充资料 | 版本匹配、`open`、无运行和待审批 |
| `POST /api/tickets/{id}/transition` | 结案 / 重开 | 版本匹配、合法状态、无运行和待审批 |
| `POST /api/tickets/{id}/runs` | 生成处理方案 | `open`、无另一运行；支持幂等键 |
| `GET /api/runs/{id}` | 读取轨迹与结果 | 不重放工具或业务动作 |
| `GET /api/tickets/{id}/preview` | 读取本单与当前政策，返回带时间和工单版本的核对结果 | 不运行模型，不写审批或账本 |
| `GET /api/approvals` | 旧版审批列表 | 当前租户，最多返回最近 500 条 |
| `GET /api/spot-checks`、`GET /api/spot-checks/{id}` | 当前可抽数量和本人最近或指定批次 | 仅主管，同租户 |
| `POST /api/spot-checks` | 生成一批未建审批的运行快照 | 仅主管，同时一批在审 |
| `POST /api/spot-checks/{id}/labels` | 提交整批判断，返回命中数和可能范围 | 仅本人，同判可重试，异判冲突 |
| `GET /api/reviews` | 申请时的工单快照、引用、原订单与商家对账状态 | 当前租户，分页读取 |
| `POST /api/approvals/{id}/reconcile` | 登记模拟商家流水，或按历史流水重新核对 | reviewer，须有对应退款任务 |
| `POST /api/approvals/{id}/decision` | 批准 / 拒绝 | 独立 reviewer；事务中重新校验 |
| `GET /api/knowledge` | 当前政策与片段 | 当前租户 |
| `GET /api/knowledge/{id}/history` | 政策历史版本 | 当前租户 |
| `POST /api/knowledge/{id}/publish` | 发布新版本 | reviewer、版本匹配、内容确有变化 |
| `GET /api/audit` | 审计检索、动作筛选、分页 | 当前租户 |

客服和主管（`reviewer`）都能创建、编辑和变更工单。只有主管能审批、发布政策和登记商家流水。主管不能审批自己生成的提案。API 按当前会话校验这些权限。

演示库每个租户只有一位 reviewer，工作台只允许客服发起运行。直接从 API 使用唯一的 reviewer 建立退款申请，会因为缺少另一位独立审批人而无法批准或拒绝。演示退款流程请用客服身份发起。

### 列表分页

```http
GET /api/tickets?q=耳机&status=open&limit=20&offset=0
GET /api/audit?q=退款&status=approved&limit=20&offset=0
```

两者返回 `{items,total,limit,offset}`；默认 `limit=50`，范围 1–100，`offset` 范围 0–100000。工单状态为 `open / awaiting_approval / resolved / rejected`。审计的 `status` 匹配动作后缀，例如 `approved` 对应 `approval.approved`。搜索将 `%` 和 `_` 作为普通字符处理。

### 客服核对与运行草稿

点「核对当前资料」时，`GET /api/tickets/{id}/preview` 在同一只读事务内查询工单、订单和政策，返回建议 `preview`、工单版本 `ticketVersion` 和时间 `checkedAt`。它不调用模型，也不创建运行或审批。再次查询时，余额和可用预算可能已有变化。

点「运行 Agent」会保存本次运行。默认的[本地工作流](workbench/replies.py)在初次检索缺少所需类别时，最多再调用一次 `search_policies`，记录中的调用编号为 `topic_search`。只有本次检索返回的编号和文字都对得上[已核对的政策](assist/catalog.py)，才采用对应的中文回复。比如工单问“这笔订单还在配送吗？”，同一句话绑定 AURORA-1004 和 AURORA-1002，答复分别是运输途中和已签收。

政策已改且检索到了新版时，保留新版摘录供人工核对。资料没有说明能否开纸质发票时，转人工，不推断开票形式。草稿在 `submit_proposal` 之前生成，仍要经过工具和最终校验。它只能处理已有的普通回复候选，不能把咨询改成退款申请。真实模型使用下面的工具协议，更新前保存的历史运行保持原样。

### 审批与模拟商家

创建待审记录时，[数据库触发器](workbench/db.py)把工单标题、描述、客户名和订单号一并存入 `approval_inputs`。描述包含已追加的 `note`，可能有客服转述。`archived=true` 表示有当时的工单快照，不能据此认定客户本人确认过金额。旧记录没有快照时，只有待审批项会显示当前工单内容，并标记 `archived=false`。

`GET /api/reviews?q=AURORA-1001&status=unmatched&limit=8&offset=0` 搜索已保存的申请标题、客户、原订单及工单、审批、退款编号。可省略状态或指定 `pending / approved / rejected / unmatched`。最后一类包括未登记、回执待确认和存在冲突的记录。每页默认 8 条，范围 1–24。完整运行轨迹仍通过 `GET /api/runs/{id}` 读取。

在审批卡提交 `POST /api/approvals/{id}/reconcile` 时只传 `{"refundId":"退款编号"}`。首次登记前服务端校验原审批、订单与金额。已登记后再次核对时，服务端会向模拟商家回查原流水，不会再次写入商家账本。商家数据保存在主库文件路径后追加 `.merchant.sqlite3` 的第二个文件中，备份时应一并保留。[测试步骤与异常处理](../docs/审批原文与商家对账.md)说明商家已经登记但本地尚未收到回执时如何恢复。

### 漏单抽查

主管打开[抽查窗口](../docs/漏单抽查.md)时才会请求 `GET /api/spot-checks`。响应中的 `eligible` 是本租户当前可抽的数量，`batch` 是本人最近的批次，第一次为 `null`。工单须处于待处理状态，最近一次运行成功且没有提交审批，运行后工单未再变更。这次运行一旦抽过就不再重复。

向 `POST /api/spot-checks` 提交 `{"previous":null,"slots":8,"reserve":2}`。再次开批时换成上一批的编号。每批 1–24 张，随机名额包含在总数内。上批没结束、批号已过期或可抽张数不足时返回 409。

交卷时向 `POST /api/spot-checks/{id}/labels` 提交 `{"labels":[{"runId":"运行编号","label":"yes"}]}`。示例是一张，实际列表必须完整覆盖本批，每个编号只出现一次。选项 `yes`、`no`、`unsure` 分别表示明确要求现在申请、没有要求、无法判断。按批次号和运行编号核对，顺序不限。未交卷时不返回每条的组别和判断。提交后 `estimatedTotal` 返回精确的分子、分母，无法估计时为 `null`。有未确定的判断或没查完又没留随机名额时，只给出可能范围。

### 编辑与状态变更

每次先读取详情，取最新 `ticket.version`。编辑只提交需要改变的字段：

```json
{
  "expectedVersion": 1,
  "note": "客户补充：包装完好，商品未使用。"
}
```

`subject`、`description` 和 `orderId` 也可修改；`orderId: null` 解除关联。`note` 附加到描述，并记录前后变更，合并后描述不能超过 8000 字符。没有实际变化返回 `422 NO_CHANGES`。旧版本返回 `409 VERSION_CONFLICT`，客户端应刷新并重新核对后提交。

结案 / 重开请求：

```json
{
  "expectedVersion": 2,
  "action": "reopen",
  "reason": "客户已补充订单信息，需要重新处理。"
}
```

`open → resolved` 使用 `resolve`；`resolved/rejected → open` 使用 `reopen`。有待审批时需先由独立 reviewer 决策，不能通过编辑、结案或重开跳过。重开不撤销已执行的模拟退款，也不删除历史审批。

同一工单和订单已经退过款时，即使还有余额，重开后再次申请也会转人工（`ticket_already_refunded`）。同一订单确有新申请时需另建工单，跨工单是否重复需人工核实。

若重开后改绑其他订单，工作台会[核对同一工单上已退款的申请](assist/reuse.py)。仅改绑订单、改标题或追加“已确认，谢谢。”会转人工（`refund_request_reused`）。历史退款缺少工单快照时转人工（`refund_source_unavailable`）。新描述能识别出另一笔订单的新申请时，金额可以与上次相同，见[换绑与补充信息测试](tests/test_current_request.py)。

### 规则版本发布

```json
{
  "expectedVersion": 1,
  "title": "物流与配送说明",
  "body": "物流 shipping 配送 delivery：正常配送时效为 4–6 个工作日。具体送达日期由客服人工核实。",
  "reason": "演示物流政策更新，将正常时效调整为 4–6 个工作日。"
}
```

用于 `POST /api/knowledge/aurora-shipping/publish`。服务端按空行和每段最多 600 字符分片，最多 32 片；版本、片段与审计原子写入。新版本立即成为当前检索版本；旧片段与历史 run 保留。并发发布旧 `expectedVersion` 返回 409。

退款文档返回 `bodyEditable: false`：正文受服务端金额、资格和审批策略保护，只允许改标题发布新版本。尝试修改正文返回 `422 REFUND_POLICY_SERVER_CONTROLLED`。策略本身需要代码、测试和文档一起修改，避免正文与执行规则分离。

## 模型工具协议

真实模式使用 [provider.py](app/provider.py) 发起 Chat Completions 请求，带 `tools`、`tool_choice: auto`、`temperature: 0`、`max_tokens: 1800`。不依赖 `response_format`。模型可以返回函数调用；工具输出以 `role: tool` 与对应 `tool_call_id` 回传。最终需单独调用 `submit_proposal`，也兼容返回相同 schema 的 JSON 文本，仍通过同一校验边界。

| 工具 | 参数 | 服务端限制 |
|---|---|---|
| `search_policies` | `query`；可选 `category`、`limit` | 当前租户和当前文档版本；`limit` 为 1–4；查询最长 1000 字符 |
| `lookup_order` | `orderId` | 仅当前工单绑定订单；同租户其他订单也拒绝 |
| `submit_proposal` | `answer` + `proposal` | 单独调用；校验 schema、引用、动作、金额、政策版本；只产生建议 |

最终 schema：

```json
{
  "answer": "客户申请退差价 55.50 元，需主管复核。[aurora-refund:v1:1] [aurora-refund:v1:2]",
  "proposal": {
    "action": "refund",
    "amountCents": 5550,
    "reason": "订单符合退货条件，待独立审批人复核。",
    "citations": ["aurora-refund:v1:1", "aurora-refund:v1:2"]
  }
}
```

本例假定工单写明只退 55.50 元，订单与政策允许，本次运行读到了这两段证据。动作只有 `refund / reply / abstain`；金额严格为整数，不能用浮点数、字符串或布尔值。`reply/abstain` 的金额必须为 0。回答中的引用 ID 与 `proposal.citations` 一致，均来自此次证据；退款至少引用退款类别证据。

模型输入中 `refundRequest` 与 `maxRefundCents` 分开提供。`mode=exact` 要求提案等于 `requestedCents`，`full` 要求覆盖完整剩余余额，`request` 允许可退上限内的正整数分。`none / declined / inquiry / unclear` 均不允许退款。无法确认的部分金额及超限申请会在调用模型前转人工，轨迹里的 `providerCalls` 可能为 0。

服务端为新的退款方案和涉及退款的模型回复生成状态摘要。标有 `responseSource=server_refund_summary` 时，`run.answer`、`run.proposal.reason` 和审批说明由业务层生成。模型原文在 `toolCalls` 的 `submit_proposal.arguments` 及已接受的 `policy_guard` 步骤中，供核查误导性话术。查看历史时应以审批结果和模拟账本判断后来是否退款。

外层 `retrieve` 与 `order_lookup` 经同一个工具执行边界获取初始上下文；模型可以补充调用。当前限制为最多 **6 次模型请求、10 次工具执行（含初始调用与最终提交）**，上下文证据最多 8 片。预算不是环境变量；修改常量需同步测试。

非法工具、重复调用 ID、额外参数、重复 JSON 键、非有限数值、越界订单和非法提案会停止自动建议，留下拒绝原因并转人工。最终提交不能与其他工具在同一批调用；每批工具的协议结构先校验后执行。HTTP 错误或超时保存为失败 run，不自动重试。

### 运行指标与时间预算

`GET /api/runs/{id}` 返回：

- `steps`：五个外层节点的输入摘要、输出、状态及时间。
- `toolCalls`：`id/name/source/round/status/startedAt/completedAt/arguments/output`；`source` 区分 `bootstrap`、`demo`、`model`。
- `metrics`：`providerCalls/toolCalls/durationMs/tokenUsage/usageReportedCalls/maxRounds/maxToolCalls`。
- `terminationReason`：如 `proposal_submitted`、`final_response`、`insufficient_evidence` 或具体拒绝原因。
- `refundRequest` 在最后校验时保存。更早中断可查看 `intake` 步骤。
- `recovery` 仅在实际补交时出现。`trigger` 取 `restart` 或 `write_retry`，另附 `guardId` 和 `recoveredAt`。已提交的结果被直接读回时不会新增恢复事件。重启恢复时 `durationMs` 记录到保存校验快照为止的耗时。

`tokenUsage` 只汇总供应商实际提供的 `prompt_tokens/completion_tokens/total_tokens`；未报告时为 `null`，若仅部分请求有 usage，则结合 `usageReportedCalls` 解读。不估算费用。demo 的模型调用数为 0，但会记录初始读工具和确定性提案提交。

运行预算为 `min(45, max(5, model_timeout + 5))` 秒；默认超时 20 秒时预算为 25 秒。在节点、工具、模型循环边界及响应读取时检查；响应体限制 128000 字节。HTTP 的读等待、数据库锁等待仍可能增加实际墙钟耗时，因此不是硬实时终止。模型请求不跟随重定向、不自动读取系统代理设置，也不重试失败响应。

## 审批与数据一致性

批准时，服务端在 `BEGIN IMMEDIATE` 事务内重查签收时间、退货资格、剩余金额、单笔 50000 分上限、租户累计 100000 分预算和引用的政策版本。订单、模拟退款、待对账记录、审批、工单状态、幂等响应及审计一起提交，失败则回滚。主管随后登记的商家流水在另一份数据库中独立提交。

批准还会核对审批与原工单、原运行、工具返回和原申请人之间的关联，重新解析客户意愿和指定金额。`APPROVAL_SOURCE_MISMATCH`、`REFUND_REQUEST_MISMATCH`、`TICKET_ALREADY_REFUNDED` 都返回 HTTP 409，原提案可由独立主管拒绝。

运行幂等键绑定租户、工单与申请人；审批幂等键绑定审批对象、决定、理由与执行人。同 key 同请求回放已保存结果，不同请求复用 key 返回 409。同运行 key 在工单修改后仍返回原 run，重新生成需使用新 key。已决定的审批不再修改；需要补充信息时重开工单、生成新的 run 与审批。模型不会拥有审批工具或真实支付能力。

工单状态、run 状态与审批状态各自独立。例如 `run.status=completed` 与 `ticket.status=awaiting_approval` 是正常组合。更多时序和限制见 [架构文档](../docs/架构与验收.md)。

## 开发验证与排错

从仓库根目录依次执行。最后一条命令需要 Git 历史中的基线提交 `62e7d43`。

```bash
(cd backend && ../.venv/bin/python -m pytest -q)
.venv/bin/python scripts/replay_reviews.py
.venv/bin/python backend/evaluate.py --output runs/eval-demo.json
.venv/bin/python backend/evaluate_recovery.py --case guard_saved
.venv/bin/python scripts/compare_handoffs.py --output runs/comparison
```

上述命令都使用临时数据库。[工作台接口测试](tests/test_workbench.py)覆盖审批、只读核对与商家对账。`replay_reviews.py` 对比 8 张审批卡的读取次数和解码后的 JSON 大小，不测延迟。

后三条命令检查历史入口 `app.main:app`。`evaluate.py` 默认用离线 demo，省略 `--output` 会覆盖 `backend/evidence/eval-demo.json`。真实模型需显式指定 `--provider configured --allow-model-network`，见[评测清单](../docs/真实模型评测清单.md)。`evaluate_recovery.py` 与 `compare_handoffs.py` 检查中断后运行、审批和本地账本的状态。

| 现象 | 优先检查 |
|---|---|
| 登录失败 | 是否启用了种子数据、使用了正确数据库；账号邮件域名为 `.demo` |
| 订单以前能退、现在不能退 | 是否已累计退款、预算已占用，或签收时间随日期超过 30 天 |
| 工单编辑返回 409 | 刷新最新版本；检查是否正在运行或仍有待审批方案 |
| 政策变更后批准失败 | 拒绝旧方案，重开工单，再按当前政策生成新方案 |
| 真实模型运行失败 | 模型名、端点、Key、工具协议支持和服务端网络；查看脱敏错误与工具轨迹 |
| 代理环境可访问供应商，服务却失败 | HTTP client 不读取系统代理；使用后端可直接访问的配置端点 |
| 测试端口占用 | E2E 独占 8001 / 5174，不会复用已运行测试服务 |

真实模型失败内容不直接回显供应商响应正文，但工单和合法工具参数会进入本地历史记录；数据保留与生产脱敏策略尚需另行设计。
