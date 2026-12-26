# CaseDesk · 企业售后工单 Agent

[![CaseDesk checks](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**模型查规则、查订单、提方案。服务端核对客户原话、记录审批并执行模拟退款。**

A support-agent workbench with bounded tool use, versioned evidence and human-approved actions.

客服收到退款、物流、质保或发票工单后，Agent 查阅当前租户的政策和订单，生成带依据的建议。客户申请退 ¥55.50，即使订单能退 ¥299，服务端也只接受 5550 分的退款提案。主管批准时，系统再次核对原申请、规则版本、订单余额与预算，然后写入模拟账本。

默认离线运行，无需模型 Key。也可接入支持工具调用的 Chat Completions 模型。项目使用合成客户与订单，退款不接真实支付。

[快速启动](#快速启动) · [10 分钟演示](docs/十分钟演示.md) · [故障恢复与退款校验](docs/故障恢复与退款校验.md) · [本地模型与审批对照](backend/local_eval/README.md) · [决策与答复](backend/decision_review/README.md) · [架构](docs/架构与验收.md) · [验证记录](docs/验收记录.md)

## 审批提交后超时，怎样知道发生了什么？

旧版能在数据库已有一条待审记录时，把运行改成失败。新版先读提交结果。若服务在最后校验和提交之间中断，重启时会复核旧方案，依据仍有效才补交。恢复过程不重复请求模型，也不批准退款。[查看 ¥55.50 提案恢复后的工作台与审批卡](docs/故障恢复与退款校验.md#工作台实拍)。

| 用同一驱动执行的合成场景 | [旧版 62e7d43](https://github.com/1766421040-ux/casedesk-agent/commit/62e7d438ca96ff635544b1c583a3d4a7cf51e3bf) | 当前 | 观察对象 |
|---|---:|---:|---|
| [进程退出、丢失回执和政策变化](docs/故障恢复与退款校验.md#故障对照) | 7/13 | 13/13 | 真实 SQLite 中的运行、审批、幂等回执与模拟账本 |
| [指定金额、明确拒绝和咨询](backend/evidence/refund-contracts.json) | 2/12 | 12/12 | 确定性 demo，核对动作、金额与待审记录 |
| [已批准部分退款的工单重开](backend/tests/test_refund_intent.py) | 0/2 | 2/2 | 原工单新运行是否再次提交同一笔申请 |
| [模型文字声称已到账](backend/evidence/refund-contracts.json) | 0/8 | 8/8 | 固定工具与 JSON 返回，核对可见摘要、审批理由和账本 |

这些是针对已知失败设计的工程回归。另有 [48 条审批边界样本](scripts/approval_review/README.md)，首次独立检查通过 46 条。两条都把申请式标题下的询问当成新申请。修复后在同一批题上通过 48 条。模型能力与服务端拦截分开记录，见 [逐题结果](backend/local_eval/cases.md)。

不启动服务也能查看证据。在仓库根目录运行 `python3 scripts/export_recovery.py --output runs/recovery.html`，再用浏览器打开该文件。安装后端依赖后可运行下方的[复现命令](#验证与证据)。

### 主管批准一次，商家为什么记了两笔？

[打开离线回放](docs/relay.html?raw=1) · [进程中断](backend/relay/README.md) · [两个执行者重叠](backend/relay_races/README.md)

商家已登记 55.50 元，源库还没保存回执，派发进程退出。直接重试得到了有效的第 2 号回执。源账本只有 55.50 元，商家却累计了 111 元。用两套独立的临时 SQLite 做对照，分别在审批提交后、发送前和商家写入后让子进程退出。两张合成工单各测一次。

| 恢复方式 | 商家漏记 | 商家重复 | 本地有回执 | 逐笔一致且有回执 |
|---|---:|---:|---:|---:|
| 提交后直接发送 | 4 | 0 | 0 | 0 / 6 |
| 持久任务，接收方每次追加 | 0 | 2 | 6 | 4 / 6 |
| 持久任务，按退款编号去重并回查 | 0 | 0 | 6 | 6 / 6 |

再让两个执行者处理同一笔退款。如果旧请求还没写入，新执行者回查得到空结果。两边都发出请求时，只有在商家库按租户和退款编号去重，实验里才只留一笔。源库的租约能拒收过期回执，却无法阻止已发出的写入。

这套对账实验复用了提案和审批 API，通过独立命令运行。两个弱化方案用于比较。工作台默认流程不变，商家库只保存对账记录，未接真实支付。

## 模型补查后，工单处理得更好吗？

在 24 张合成诊断工单上，本地 Qwen3-14B（4 位）只提交提案时，**原样通过 5 条，开放政策和订单补查后通过 9 条**。后者模型请求从 24 次增加至 38 次。按允许服务端改写文字的决策标准，新增 6 条通过、1 条退步，其中只有 3 条新增通过实际补查了资料。工具列表和提示也同时变化。

| 处理方式 | 原样通过 | 决策通过 | 系统通过 |
|---|---:|---:|---:|
| 只提案 | 5/24 | 7/24 | 11/24 |
| 允许补查 | 9/24 | 12/24 | 16/24 |
| 确定性 demo | — | — | 20/24 |

三列逐步计入文案改写和正确拦截。引文结构正确仍有遗漏。比如 c02 的两条答复都引用了发票政策，却额外要求客户核对商品数量和价格。可在[模型实验](backend/local_eval/README.md)中回放全部请求，在[答复依据复核](backend/local_eval/claims/README.md)中查看两次模型盲审的引文与分歧。这批题参与过规则诊断，分数不能外推为真实客服成功率。

![CaseDesk 工单工作台：列表、业务状态、方案与证据](docs/images/workspace.webp)

按下方快速启动安装后端依赖后，在仓库根目录执行以下命令。离线交互页会把原始模型提交、最终展示、工具回执和盲审意见并排放在一起。

```bash
(cd backend && ../.venv/bin/python -m local_eval.claims.export --output ../runs/model.html)
```

用浏览器打开 `runs/model.html`。先看 c02 多加的发票手续，再看 c10 补查到的质保政策，最后检查 c17 两份相同金额的提案为何只有一份进入待审。

## 引文格式对了，客户拿到答案了吗？

一位客户问“实际最多能申请多少？”耳机订单最多 299 元，换成音箱只有 159 元。两次答复都引用了 500 元的单笔政策上限，引用和动作都合规，却都没回答客户这单的金额。两次都只是咨询，不应建立审批。

用同一台机器上的 Qwen3-14B 和另外 36 张合成工单测试。原接口要求模型同时写决定和答复。A′ 保留 A 的全部读取、动作、金额和引文，只让宿主给合格的末次提交生成正文与理由。B 让模型重新推理，只提交动作、金额和引文。三种模型条件的主判据均要求正确决定被系统实际接受。规则只看系统结果。

| 处理方式 | 主动决策通过 | 系统通过，含兜底 | 系统和答复都通过 | 两题均通过的对数 |
|---|---:|---:|---:|---:|
| A 原接口 | 11/36 | 15/36 | 5/36 | 1/18 |
| A′ 原轨迹重放 | 22/36 | 23/36 | 16/36 | 7/18 |
| B 三字段接口 | 24/36 | 26/36 | 18/36 | 8/18 |
| 确定性规则 | — | 22/36 | 17/36 | 6/18 |

A 到 B 多通过的 13 张决策中，有 11 张仅靠重写末次文案就可以复现。服务端接受但决策未通过的提案也从 3/14 增至 8/32。B 的 26 次系统通过中，6 次没有把政策落实到本单，2 次只显示协议错误。答复由两次隔离上下文的同系列 AI 盲审，双双认定答全且有据才计入。结果用于诊断，不能替代人工验收。

[查看实验与原始提案](backend/decision_eval/README.md) · [逐题答复和分歧](backend/decision_review/README.md) · [下载完整离线对照页](docs/decisions.html?raw=1)

浏览器打开下载的 HTML 即可切换 18 对工单。B 为独立的离线实验接口，工作台原有线上调用方式没有变。

### 把查单结果放回工作台

下图重放了 r30。客服可以同时看到原答复中的 500 元政策上限和工具返回的 159 元本单上限，点“查看查单记录”定位来源。对原来漏答的六张工单逐条回放，卡片都能显示订单事实。它只供人工核对，切到历史运行或证据失配时隐藏。原实验的答复、提案、审批和分数均未改动。[查看六张工单、展示条件和复现命令](docs/查单事实.md)。

![订单实付159元，本单可申请上限与通用500元限制不同](docs/images/order-facts.png)

## 一张工单如何被处理

> **客户：**“耳机签收 7 天，商品未使用，希望申请退款。”
> **关联订单：**`AURORA-1001`，实付 ¥299，当前可退。

1. 获取退款政策片段，记录文档、版本和引用 ID；读取工单绑定订单。
2. 模型可在允许范围内补充检索与查单，然后提交 `refund / reply / abstain` 方案。
3. 服务端核验引用、动作和整数金额。有效退款提议进入“待审批”，此时账本没有变化。
4. 另一位审批主管核对证据后批准。事务内重验通过才写入 ¥299 模拟退款；重复提交不重复记账。
5. 历史方案、工具调用、审批意见和审计事件持续可查。工单修改与政策更新保留版本，不覆盖旧证据。

已被拒绝的工单可以重开后补充资料；普通咨询可以人工结案。规则发生变化时，旧方案需重新核实，再次生成建议。

## 关键设计与代码入口

| 设计 | 具体做法 | 代码入口 |
|---|---|---|
| **受控工具循环** | LangGraph 固定外层阶段；模型在 `draft` 中调用规则检索、绑定订单查询与方案提交工具。工具有参数校验、租户范围、调用预算和轨迹，模型没有退款执行工具 | [`agent.py`](backend/app/agent.py) |
| **客户意愿与金额核对** | 分开处理询问、撤回、部分退款和全额退款。模型提交的金额必须与工单约束一致。退款处理摘要用服务端状态生成，原话保留在审计轨迹 | [`refund_request.py`](backend/app/refund_request.py)、[回归测试](backend/tests/test_refund_intent.py) |
| **校验后的恢复** | 最后一步和校验快照一起保存。正常完成、服务重启和本地写入超时共用同一个交接事务 | [`handoff.py`](backend/app/handoff.py)、[故障注入](backend/evaluate_recovery.py) |
| **版本化业务上下文** | 工单编辑使用版本冲突检查；规则发布保留历史版本与片段。历史 run 保留当时证据，批准时重新检查当前政策 | [`main.py`](backend/app/main.py)、[`db.py`](backend/app/db.py) |
| **人工决定与事务执行** | 客服提案、独立 reviewer 决策。审批事务共同写入订单、模拟账本、工单状态、幂等响应和审计，处理重复请求和并发余额竞争 | [`main.py`](backend/app/main.py)、[`test_api.py`](backend/tests/test_api.py) |

工作台包含工单检索与筛选、编辑和结案、证据与运行轨迹、审批中心、规则版本管理及审计查询。前端使用 React / TypeScript；服务端使用 FastAPI、SQLite 与 BM25 检索。

<details>
<summary>查看执行轨迹与审批界面</summary>

![执行轨迹：阶段、工具调用与运行信息](docs/images/trace.webp)

![审批中心：核对原始工单、金额与版本化证据](docs/images/approval.webp)

</details>

## 快速启动

准备 **Python 3.12、Node.js 22.12+、Git**。以下为 macOS / Linux / WSL 路线，命令从克隆开始顺序执行；首次安装依赖需要网络。

```bash
git clone https://github.com/1766421040-ux/casedesk-agent.git
cd casedesk-agent
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-lock.txt
npm --prefix frontend ci
CASEDESK_PROVIDER=demo bash scripts/dev.sh
```

打开 **[工作台 http://127.0.0.1:5173](http://127.0.0.1:5173)**；API 文档在 [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)。脚本同时启动前后端，Ctrl+C 停止，重启保留已有数据。

| 工作空间 | 客服账号 | 审批主管账号 |
|---|---|---|
| 极光数码 | `agent@aurora.demo` | `reviewer@aurora.demo` |
| 海港生活 | `agent@harbor.demo` | `reviewer@harbor.demo` |

演示密码均为 **`DemoPass!2026`**。先使用极光数码客服登录，选择耳机退款工单，运行 Agent 并查看方案、引用和工具轨迹；再退出切换主管，在审批中心批准。默认账户和服务仅适合本地演示。

想按顺序复现退款、政策变化、重新处理与租户隔离，使用 [10 分钟演示脚本](docs/十分钟演示.md)。脚本包含确定的订单、输入和预期状态，以及从已有演示数据重新开始的方法。Windows 原生启动与配置说明见 [后端 README](backend/README.md)。

## Agent 如何运行

```mermaid
flowchart LR
    UI[工单工作台] --> API[FastAPI 身份与租户]
    API --> CONTEXT[初始检索与订单上下文]
    CONTEXT --> LOOP[模型与受控工具循环]
    LOOP --> READ[检索规则 / 查询绑定订单]
    READ --> LOOP
    LOOP --> GUARD[提交方案与策略校验]
    GUARD --> SAVED[保存校验快照]
    SAVED --> TX1[重读并核对当前依据]
    RESTART[重启或写入重试] --> TX1
    TX1 --> RESULT[回复 / 转人工 / 失败]
    TX1 --> REVIEW[退款待独立人工审批]
    REVIEW --> TX[事务内重验与幂等写入]
    TX --> DB[(SQLite 模拟账本与审计)]
```

两种 provider 共用业务校验与审批路径：

| 模式 | 行为 | 适合用途 |
|---|---|---|
| `demo`（默认） | 确定性规则生成建议，经同一工具执行和方案校验边界；不调用模型 | 无 Key 演示、工程回归、复现业务状态 |
| `openai-compatible` | 模型通过 `tools / tool_calls / tool_call_id` 交互补查资料并提交方案；受次数、参数与时间预算约束 | 验证真实模型协议和开展单独的效果评测 |

外层图是 `intake → retrieve → order_lookup → draft → policy_guard`，动态工具循环位于 `draft` 内。人工审批发生在图结束后的独立 API 中；历史回放只读取保存结果，不重新执行工具。详见 [状态机、工具边界与事务设计](docs/架构与验收.md)。

## 接入真实模型

在启动后端的同一终端设置：

```bash
export CASEDESK_PROVIDER=openai-compatible
export CASEDESK_MODEL_BASE_URL=https://your-provider.example/v1
export CASEDESK_MODEL_NAME=your-tool-capable-model
export CASEDESK_MODEL_API_KEY=your-key
bash scripts/dev.sh
```

`BASE_URL` 是以 `/v1` 等路径结束的服务根地址，程序追加 `/chat/completions`。端点应支持函数工具调用及工具结果消息；服务也兼容返回最终结构化 JSON，并通过同一个方案提交边界校验。先确认供应商的模型能力，再用合成数据测试。

模型会收到当前工单、同租户规则片段和订单摘要。凭据只在服务端使用。开发脚本不自动读取 `.env`；shell 使用上面的 `export`，Docker Compose 可读取仓库根目录的 `.env`。完整配置、协议和错误处理见 [后端说明](backend/README.md)。

查看 [本地模型实验](backend/local_eval/README.md) 了解固定任务与工具可见性对照。[评测清单](docs/真实模型评测清单.md) 另列联网运行命令、留出集设计和评分规则。

## 验证与证据

本地已通过 **316 项后端测试（含 235 项核心测试和 25 项对账测试）、18 项前端流程与选择器测试、12/12 条原有离线场景**。13 条故障场景和定向退款回归已纳入后端测试，不能重复相加。容器和远程验收以 [对应提交的 CI](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml) 为准。详见 [验收记录](docs/验收记录.md)。

完成依赖安装后，从仓库根目录执行：

```bash
# 后端契约、权限、工具协议、版本冲突和事务回归
(cd backend && ../.venv/bin/python -m pytest -q)
# 用保存的模型输出重放本地工具循环，核对两份盲审记录与分组计数
(cd backend && ../.venv/bin/python -m local_eval.run verify && ../.venv/bin/python -m local_eval.claims.verify)
# 在新工单上重放 144 次业务执行，核验匿名复核结果与离线页
(cd backend && ../.venv/bin/python -m decision_eval.run verify && ../.venv/bin/python -m decision_review.verify)
(cd backend && ../.venv/bin/python -m decision_review.export --output ../runs/decisions.html)
# 两套临时数据库，重跑中断和并发，核验回放页
(cd backend && ../.venv/bin/python -m relay --verify && ../.venv/bin/python -m relay_races)
python3 scripts/export_relay.py --verify
# 观察校验后进程退出，随后运行同一驱动的旧版与当前版对照
.venv/bin/python backend/evaluate_recovery.py --case guard_saved
.venv/bin/python scripts/compare_handoffs.py --output runs/comparison
# 固定合成场景，默认离线，数据库隔离
(cd backend && ../.venv/bin/python evaluate.py)
# 前端格式、类型检查与生产构建
(cd frontend && npm run format:check && npm run build)
# 把六份原始模型输出经后端重新跑到前端选择器，需 Node 22.18+
.venv/bin/python frontend/scripts/replay-order-facts.py
# 浏览器业务闭环，使用单独测试端口和临时数据库
(cd frontend && npx playwright install chromium && npm run test:e2e)
```

| 证据 | 查看位置 | 结果含义 |
|---|---|---|
| 本轮实际运行、环境和未验证项 | [验收记录](docs/验收记录.md) | 已运行检查与计划分开记录 |
| 合成场景逐条结果 | [eval-demo.json](backend/evidence/eval-demo.json) | 确定性 demo 回归，不是模型准确率 |
| 故障注入与交接恢复 | [旧版](backend/evidence/recovery-v2.json) · [当前](backend/evidence/recovery-v21.json) | 每个故障的数据库快照、断言与源文件摘要 |
| 独立命题与修复后复测 | [两批各 16 条](backend/local_eval/README.md) · [48 条](scripts/approval_review/README.md) | 各个阶段首次测试和已见题回归分开报告 |
| 后端与浏览器测试代码 | [backend/tests](backend/tests)、[frontend/tests](frontend/tests) | 可复核输入、断言和失败条件 |
| 远程构建与测试 | [GitHub Actions](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml) | 以对应提交的实际运行状态为准 |

CI 配置包含 pytest、合成场景、前端检查、Chromium 闭环测试，以及 Docker 构建、容器启动、Nginx 代理与后端重启后的持久化检查。测试使用临时数据库；E2E 端口为 `8001 / 5174`，不会复用日常演示的 `8000 / 5173`。

## Docker 运行

已安装并启动 Docker Engine / Docker Desktop 与 Compose 后，在仓库根目录执行：

```bash
docker compose up --build
```

访问 [http://127.0.0.1:8080](http://127.0.0.1:8080)。Nginx 提供静态前端与 `/api` 代理，后端单 worker，数据库保存在命名 volume `casedesk-data`。`docker compose down` 停止容器并保留数据。模型配置可从 `.env.example` 复制为 `.env` 后填写；不要提交凭据。

## 仓库导航

```text
backend/
  app/              API、业务状态、工具循环、模型协议、鉴权与数据模式
  tests/            工具协议、租户、审批、并发和恢复测试
  evals/            固定合成案例
  evidence/         可复核的场景运行报告
  evaluate.py       使用临时数据库的场景评估入口
  evaluate_recovery.py 进程和本地事务故障注入
  relay/            审批与任务入队、商家对账、中断回放
  relay_races/      两个进程交错与两租户混合故障
  local_eval/       本地模型实验与逐题记录
frontend/
  src/              工单、审批、规则、审计与运行轨迹界面
  tests/            Playwright 浏览器业务回归
docs/               架构、演示脚本、验收和评测说明
scripts/            本地统一启动、容器运行与持久化检查
compose.yaml        本地容器部署
UPSTREAM.md         开源依赖、设计参考与贡献边界
```

## 当前范围与取舍

- **本地部署**使用 SQLite、单应用 worker 和同步执行。仅恢复最终校验已保存的业务交接。更早的中断保留失败轨迹，不自动重跑图节点。
- **退款识别**使用有限的中文和英文规则。未标单位的金额、紧跟“退款”的裸编号或复杂表达可能转人工。跨工单的重复申请仍需人工核对。
- **可解释的检索基线：** 中文双字切分 + 英文 token 的 BM25，结合业务意图筛选；没有向量检索、文档上传解析或重排器。
- **明确的业务策略：** 30 天窗口、单笔 ¥500 上限、每租户 ¥1,000 累计演示预算由服务端执行。退款政策正文受保护；发布标题新版本不修改这些代码约束。
- **可复核但有限的证据：** 引用范围与版本会检查，逐句语义是否被证据支持仍需人工或独立评测。应用内追加审计不等于外部不可篡改日志。

评估新场景时，还应分别统计误建审批与正常申请被拒，并安排人工核对答复依据与完整性。账号管理、外部支付与物流、生产部署治理属于独立扩展范围。

## 来源与参与

CaseDesk 使用 LangGraph、FastAPI、rank-bm25、React 和 Playwright 等开源库。业务模型、工单界面、工具约束、审批事务及验收场景在本仓库实现，开发使用 AI 编程辅助。上游依赖、参考机制和未引入的系统见 [UPSTREAM.md](UPSTREAM.md)；本仓库采用 [MIT License](LICENSE)。

报告问题时请附运行模式、复现输入、预期/实际状态和脱敏错误。修改业务或工具契约时，同时更新相应测试与文档。面试介绍和源码阅读路线见 [面试讲解与项目边界](docs/面试讲解与项目边界.md)。
