# CaseDesk · 售后工单 Agent

[![CaseDesk checks](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

一张耳机订单实付 299 元，已经退了 55.50 元。客户又发来标题为“申请退款”的工单，正文问“这单最多还能退多少？”客服应该答 **243.50 元**。如果只引用政策里的单笔上限 500 元，就漏掉了这笔订单的余额。如果直接申请退款，就把询问当成了授权。

CaseDesk 把工单、订单和政策放在同一个工作台里。客服可以先核对资料，再运行 Agent 生成带引用的答复或申请。退款须由另一位主管批准。订单和客户均为合成数据，退款和商家登记分别写入两份本地 SQLite 数据库，不接真实支付。

[快速启动](#快速启动) · [试判八张工单](backend/review_queue/practice.html?raw=1) · [主管抽查](docs/漏单抽查.md) · [走一遍审批和对账](docs/审批原文与商家对账.md) · [验证与证据](#验证与证据) · [退款故障排查](docs/退款故障排查.md) · [运行与复核命令](docs/运行与复核.md)

![客服核对订单，实付 299 元，已退 55.50 元，本单最多还能申请 243.50 元](docs/images/reviews/approval-balance.png)

## 快速启动

默认 `demo` 使用本地规则，不需要模型或密钥。准备 Git、Python 3.12 和 Node.js 22.x（至少 22.12，完整复核建议 22.18 及以上）。首次安装依赖需要联网。macOS、Linux 或 WSL 可直接运行以下命令，Windows 原生环境见 [PowerShell 启动步骤](backend/README.md#独立启动与配置)。

```bash
git clone https://github.com/1766421040-ux/casedesk-agent.git
cd casedesk-agent
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-lock.txt
npm --prefix frontend ci
CASEDESK_PROVIDER=demo bash scripts/dev.sh
```

打开[工作台](http://127.0.0.1:5173)或 [API 文档](http://127.0.0.1:8000/docs)。Ctrl+C 停止服务，重启保留数据。以下公开演示账号只用于本机，密码均为 `DemoPass!2026`。

| 工作空间 | 客服 | 审批主管 |
|---|---|---|
| 极光数码 | `agent@aurora.demo` | `reviewer@aurora.demo` |
| 海港生活 | `agent@harbor.demo` | `reviewer@harbor.demo` |

## 从 55.50 元的申请查到 243.50 元的余额

以下步骤使用新演示库。若订单已办过退款，可按[十分钟演示](docs/十分钟演示.md)开头的命令换一份空白库。

1. 极光数码客服点「新建工单」→「试填 55.50 元退款」，确认订单 `AURORA-1001`，创建后点「运行 Agent」。审批中心会多一条待审申请，此时账本仍为零。
2. 换极光数码主管登录，核对申请时的工单内容、金额与两条政策引用，填写意见后点「批准并执行」。本地账本记入 55.50 元，商家对账显示「待登记」。
3. 点「登记并核对」，记下商家流水号。再点「再次核对」，流水号和本地退款额都应保持不变。
4. 换回客服，新建工单并点「试填额度咨询」。创建后先点「核对当前资料」，再点「运行 Agent」。两处都应显示 243.50 元，审批中心不会多出一条申请。

[同一工单后来改绑到音箱订单](docs/审批原文与商家对账.md)时，原审批仍应显示耳机订单和申请时的工单内容，包括当时客服录入的补充。[另一组演示](docs/十分钟演示.md)在审批之前发布新版政策，检查系统如何拦下旧方案。

### 客户改变主意了怎么办

客户刚刚说过不退，又想申请退 15 元。客服可以在原工单里[补录本次确认](docs/补录退款确认.md)。主管能看到确认指向的订单、金额、经办人和时间。仅把相同文字粘进旧描述不能作为这次确认。演示中确认从录入起有效 24 小时，服务端在审批和中断恢复时都会检查。客服转录本身无法认证客户身份。

## Agent 如何运行

[LangGraph 工作流](backend/app/agent.py)先识别工单意图、检索当前租户的政策，再查询绑定订单。进入 `draft` 后，两种模式使用不同的提案方式。

| 模式 | 如何形成提案 |
|---|---|
| `demo` | [本地规则](backend/workbench/replies.py)用订单和实际检索到的政策生成草稿。需要的类别缺失时，最多补查一次。缺少依据时转人工。 |
| `openai-compatible` | 模型可补查政策、查询绑定订单、提交方案。服务端检查工具名、参数和调用预算，保留模型原文与每一次工具返回。 |

两种模式都经过 `policy_guard` 校验。对明确指定金额的申请，服务端用整数分核对原话和提交金额。模型没有批准或登记退款的工具。主管批准时，服务端在写事务里重查申请来源、政策版本、签收期限、余额和预算。

[工作台入口](backend/workbench/__init__.py)是 `workbench:app`。它复用历史流程，在提案、重启恢复和审批时共用一套[金额和来源检查](backend/workbench/refund_request.py)。`app.main:app` 保留给历史实验，两者应使用独立数据库。更多实现见[架构与验收](docs/架构与验收.md)和[后端接口](backend/README.md)。

## 验证与证据

在仓库根目录另开终端。先用两份临时库对照八张审批卡的读取过程，再运行当前工作台的接口测试。最后一条命令把已保存的故障对照导出到 `runs/recovery.html`，可直接用浏览器打开。

```bash
.venv/bin/python scripts/replay_reviews.py
(cd backend && ../.venv/bin/python -m pytest -q tests/test_workbench.py)
python3 scripts/export_recovery.py --output runs/recovery.html
```

用同一批八张审批卡复现改绑问题，旧版先读列表再逐条取运行详情，共 9 次请求。新版只查一次 `/api/reviews`，原订单与当前工单分别显示。这里仅统计审批卡所需的请求，原始字节数及测量范围见[审批页复核](docs/审批原文与商家对账.md#实测与回归)。

### 哪些失败会被总分漏掉

- **把咨询当成授权。** [48 对工单](scripts/approval_scope/README.md)中，每对标题都写成申请，只有一条正文明确授权。48 条未授权工单里，旧规则误建了 39 条审批。首次改为优先读正文后，误建降到 5 条，另有 6 条有效申请被漏掉。按失败样本修订后，96 条原题复测全部通过。
- **金额正确，仍被拒绝。** [第 17 题](docs/退款故障排查.md#金额正确为什么还会拒绝)的两次模型运行都提交 5550 分。其中一次只在结构化字段列了两条引用，答复正文没有标注，最终转人工。只看最终的零金额，会把引用问题误判成金额算错。
- **系统接受，客户仍没拿到答案。** 在[36 张工单的历史实验](backend/decision_review/README.md)中，模型只提交动作、金额和引用时，有 26 张工单通过系统检查。其中 18 张的答复在两次独立进行的 AI 复核中均被判定为完整、有据。后来加入的[查单卡](docs/查单事实.md)让客服可以对照原始查询，历史得分仍按原答复计算。

### 什么时候值得再看一遍工单

[36 张新工单](backend/assist_eval/deployment/README.md)里，客户问一笔实付 159 元的订单最多能退多少。只答“政策上限 500 元”有出处，仍没回答问题。改版后，工作台把已查到的订单事实带进答复。两版规则同时通过系统检查和两份 AI 内容复核的工单数分别是 18 和 29。Qwen3-14B 首测为 18，同题整批复测为 20。未做真人评分。[按题看答复](backend/assist_eval/compare.html?raw=1)

只翻待审批列表，主管只能看到已提交的申请。[另一批 96 张模拟工单](backend/review_queue/README.md)里，工作台建了 15 张正确的审批，另有 33 张明确申请没进去。若能多抽查 16 张，随机抽查平均会遇到 6.52 张漏单，按模型正反两次建议排序能遇到 14 张。模型没有改动任何审批。[逐条看提示](backend/review_queue/demo.html?raw=1)

换成申请更少的 96 张售后工单，模型正反各问一次。把每次输出从最多四个词元改为只给一个选项，提示复查的数量从 75 张降到 17 张，两次都涵盖了 12 张漏单。逐条查看，首字母没有一次改变。旧接口会把字母后接着解释的回答判成无效。若只多看 8 张，按模型建议排序预计遇到 6.86 张漏单，按固定规则预计遇到 6.55 张。[调整名额，看复核取舍](backend/review_queue/selection.html?raw=1) · [用自己的工单生成复核清单](backend/review_queue/sampling.md)

在工作台里，主管可以打开“审批中心 → 漏单抽查”。系统按正文规则选一部分，再从剩余工单随机抽取。提交前隐藏入选原因。客服后来改了订单或留言，主管仍能核对 Agent 当时读到的原文。一个工单可以重新运行，同一次运行只能抽到一次。

[试判八张工单](backend/review_queue/practice.html?raw=1)后再看[这批 90 张里究竟漏了多少](docs/漏单抽查.md)。以下命令用临时库跑完六批，按预置标签填表，检查改绑和重复记录，不需要浏览器或模型。

```bash
.venv/bin/python scripts/replay_spot_checks.py
```

### 中断后怎样确定是否已写入

[创建审批时的故障对照](docs/故障恢复与退款校验.md#故障对照)用同一驱动复测两个版本。旧版通过 7/13，修复版通过 13/13。服务重启后先读已提交的状态。只有最后一次校验已经保存、当前依据仍有效时才补交。重启不会再次调用模型或代替主管批准。

[商家登记实验](backend/relay/README.md)则展示了另一种故障。商家已记 55.50 元，本地还没保存回执，派发进程退出。若接收方每次都追加记录，重试后商家累计 111 元，本地却只退过一笔。按租户和退款编号去重并回查后，6 个故障场景均能逐笔核对。另见[并发接手的对照](backend/relay_races/README.md)和[离线回放](docs/relay.html?raw=1)。

[完整复核命令和历史对照](docs/运行与复核.md) · [各版验收记录](docs/验收记录.md) · [GitHub Actions](https://github.com/1766421040-ux/casedesk-agent/actions/workflows/ci.yml)

## 接入真实模型

服务端支持带函数工具调用的 Chat Completions 端点。启用后，当前工单、同租户政策片段和订单摘要会发送给配置的服务，可能产生费用。配置方法见[模型连接](docs/运行与复核.md#接入真实模型)，已有实验可从[逐题记录](backend/local_eval/cases.md)离线复核。

## Docker 运行

在仓库根目录运行 `docker compose up --build`，打开 [127.0.0.1:8080](http://127.0.0.1:8080)。`docker compose down` 停止容器并保留数据库。镜像与存储说明见[容器运行](docs/运行与复核.md#docker-运行)。

## 使用范围

本地工作台按单进程运行。两份库分别提交，商家登记由主管手动发起。演示政策使用 30 天签收窗口、单笔 500 元和每租户累计 1000 元的上限。金额识别依赖有限的中英文规则，转述、撤回和条件句可能误判。跨工单的重复申请仍需人工核对。合成工单上的通过率无法估计实际客户请求的成功率。

## 来源与参与

项目使用 FastAPI、LangGraph、rank-bm25、React、TypeScript 和 Playwright。工单工作流、工具约束、审批与对账逻辑、前端和测试在本仓库实现，开发有 AI 编程辅助。详见[依赖与参考项目](UPSTREAM.md)和 [MIT 许可证](LICENSE)。报告问题时请附运行模式、脱敏的复现输入、预期和实际结果。
