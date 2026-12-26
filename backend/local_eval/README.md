# CaseDesk 实验 · 让模型补查资料，哪些工单能受益？

**在 24 条合成诊断工单上，开放补查后，Qwen3-14B 的提案原样通过数从 5 增到 9。** 模型请求从 24 次增到 38 次，累计推理时间增加约 129 秒。计入服务端改写和拦截后，允许补查的系统通过 16 条，仍低于同题确定性 demo 的 20 条。这批工单参与过规则诊断，结果用于定位失败，不代表线上准确率。

[逐题核对](cases.md) · [运行汇总](evidence/summary.json) · [提交与改写](evidence/attribution.json) · [答复依据复核](claims/README.md) · [复现步骤](#怎样核对结果)

| 条件 | 原样通过 | 决策通过 | 系统通过 | 模型请求 | 输入 / 输出 token | 推理合计 |
|---|---:|---:|---:|---:|---:|---:|
| 只提案 | 5/24 | 7/24 | 11/24 | 24 | 19,976 / 3,606 | 231.3 秒 |
| 允许补查 | 9/24 | 12/24 | 16/24 | 38 | 44,375 / 3,672 | 360.0 秒 |
| 确定性 demo | — | — | 20/24 | 0 | 0 / 0 | 0.0 秒 |

原样通过要求模型提案正确且完整保留。决策通过允许服务端改写正文或理由，动作、金额和引文必须保留。系统通过还会计入正确的拦截结果。三列依次包含前一列，不能相加。推理计时从分词结束到模型输出结束，包含模型处理输入的时间，未计加载、分词和数据库操作。

## 哪些题改善了，哪些仍然失败

模型在 9 条工单中额外查了 13 次政策、1 次订单。按决策通过比较，开放工具后有 6 条由失败转为通过，1 条由通过转为失败。

**只有 3 条新增通过伴随实际补查。** [c10](evidence/test.jsonl#L28)、[c11](evidence/test.jsonl#L32) 的初始检索为空，补查分别找到了质保和物流政策。[c16](evidence/test.jsonl#L46) 初始只命中物流，补查后找到了维修检测期限。另 3 条新增通过和 1 条退步均未额外调用读取工具。工具声明和提示也随配置变化，不能把全部差异归因于检索。

**金额算对了，提案仍可能被拒。** [三条要求退款的工单](evidence/test.jsonl#L49)在两组中共提交 6 次，动作和金额全部匹配。仅有一笔进入待审批，来自只提案组的 55.50 元申请。其他 5 次都在参数里声明了引文，却没有在正文标注。以同一笔 55.50 元为例，可比较[只提案](evidence/test.jsonl#L49)和[允许补查](evidence/test.jsonl#L50)。本实验没有批准审批，也没有产生退款。

| 24 条工单如何结束 | 只提案 | 允许补查 |
|---|---:|---:|
| 服务端接受模型提交 | 7 | 12 |
| 工具层拒绝提案 | 17 | 9 |
| 模型调用不存在的 `abstain` 工具 | 0 | 3 |

在两组被拒绝的提案中，分别有 10 和 7 条出现“已声明引文、正文没有标注”的现象。[核对脚本](test_eval.py#L203)逐条检查实际提交的参数。另有 3 次模型把拒答动作误当成工具，如 [c08](evidence/test.jsonl#L22)。正确用法是单独调用 `submit_proposal`，把 `proposal.action` 设为 `abstain`。两组在 4 条知识库范围外的问题上都由系统拦截后转人工，因此系统通过比决策通过各多 4 条。

## 哪些退款提案被修正

以下均为确定性 demo 在临时 SQLite 里处理的合成工单。动作、金额和审批记录逐条核对，所有运行都未在模拟账本新增退款。点击数字可以查看各次记录。

| 业务代码 | 24 条诊断 | 第一批 16 条审批 | 第二批 16 条审批 |
|---|---:|---:|---:|
| 旧版 `62e7d43` | [12](evidence/rules-base.json) | [4](evidence/rules-base.json) | [4](evidence/stress-base.json) |
| 第一次修复 | [20](evidence/rules-first.json) | [**16**](evidence/rules-first.json) | [12](evidence/stress-first.json) |
| 第二次修复 | [20](evidence/rules-second.json) | [15](evidence/rules-second.json) | [**14**](evidence/stress-second.json) |
| 本版已见复测 | [20](evidence/rules-current.json) | [16](evidence/rules-current.json) | [16](evidence/stress-current.json) |

粗体是各批首次验收成绩。旧版只要命中退款意图且有额度，就可能按最高可退金额申请。第一次修复区分否定、咨询、申请和明确金额。c13、c14 不再误建审批，c17、c18 从 299 元和 159 元改为客户指定的 55.50 元和 39.90 元。诊断集变化还包含主题路由与检索改动的影响。

第二次修复拦住了历史申请和部分模糊金额，却把“11.50 元 × 3”误当成单次申请 11.50 元，还把“请按照 ￥18.6 提交审批”和“refund for CNY 87”转给了人工。开发者看到错误后补上对这些表达的处理。按本项目规则，无单位金额或需要计算的表达应先交给人工确认。本版这三条复测均通过，不能由此推断任意金额表达都能正确解析。两批题面分别见[退款意愿和金额](approval.json)及[算术表达与既有申请](approval-extra.json)。

## 结构通过仍可能答错

[诊断题 c15](evidence/test.jsonl#L44) 中，客户明确拒绝退款，只问配送时效。模型在提交时写明了 3–5 个工作日。服务端为避免退款误承诺，把展示文本改成了未建审批、未执行退款的说明。物流引文还在，客户要的天数却不见了。这个例子通过了决策和系统检查，没有通过原样检查。

[开发题 d01](evidence/dev.jsonl#L1)问补开发票应先核实抬头还是先寄回原件。两组模型都正确引用了[发票政策](../app/db.py#L131)，却又建议顾客核实后寄回原件。政策只写了人工核实抬头后可以补开发票，没有要求寄回原件。这个例子在结构判分中通过了。它说明即使引文存在且类别正确，答复仍可能添加没有依据的办理步骤。

<details>
<summary>再看三条开发题，区分检索、格式和拦截</summary>

| 工单 | 观察 |
|---|---|
| [d02 物流时效](evidence/dev.jsonl#L4) | 只提案时模型猜中 3–5 个工作日，但当时没有物流证据，提交被拒。允许补查后，模型查到物流政策，再提交带引文的答案。 |
| [d03 申请全额退款](evidence/dev.jsonl#L7) | 只提案时输出抵达 384 token 上限，参数未写完。允许补查时提交了 299 元并声明两个引文，正文却未标注，服务器拒绝建审批。 |
| [d04 兑换活动日期](evidence/dev.jsonl#L10) | 两组都表示没有具体日期，却把动作设为回复且没有引用。应用拦截后转人工，只有系统通过，模型不计分。 |

开发题未计入 24 条诊断结果。

</details>

`local_eval.blind` 从两组试验提取模型最后一次结构有效的提交和系统最终展示的文本。被规则拒绝但参数完整的实际提案保留，格式错误、截断或未调用模型而没有合法提案时，该位置标空。按题面、已读取的订单、当次可用政策和答复原文精确去重，再用固定种子打乱。只把 `blind.jsonl` 交给评审，另存的 `mapping.json` 供评分结束后还原分组。答复原文可能暴露系统兜底措辞，不能保证评审无法猜测来源。详见[模型辅助的材料支持性复核](claims/README.md)，该复核不改变主评分。

```bash
../.venv/bin/python -m local_eval.blind --split test --output /tmp/casedesk-review
```

## 怎样核对结果

在仓库根目录按主 README 安装后端锁定依赖，然后从 `backend` 执行。以下检查不需要 MLX、模型权重或互联网。

```bash
cd backend
../.venv/bin/python -m local_eval.run verify
../.venv/bin/python -m local_eval.run rules
../.venv/bin/python -m local_eval.stress
../.venv/bin/python -m local_eval.attribution
../.venv/bin/python -m local_eval.claims.verify
../.venv/bin/python -m pytest -q local_eval
../.venv/bin/python -m local_eval.claims.export --output ../runs/model.html
```

`verify` 从原始生成文本重新解析工具请求，在临时 SQLite 中重跑 FastAPI、LangGraph、检索、订单读取和提案检查，再对照审批行、工单状态和模拟账本。每次重放请求时，它都会核对消息和工具列表的摘要。漏掉某一轮、改写工具参数或汇总都会导致验证失败。它可以完整重放已记录的决策，无法独立证明模型身份或重新测量生成耗时。加上 `--model /path/to/local-model` 还可以核对本地权重和模板文件的摘要。

`rules` 重跑确定性 demo 的诊断集和第一批审批工单，`stress` 重跑第二批审批工单。`attribution` 从[逐轮记录](evidence/test.jsonl)复算[模型提交和服务端展示之间的差异](evidence/attribution.json)。

<details>
<summary>复现旧版与两次中间修复</summary>

以下命令在临时目录还原[旧版公开提交](https://github.com/1766421040-ux/casedesk-agent/commit/62e7d438ca96ff635544b1c583a3d4a7cf51e3bf)和两次修复时的业务代码，复用本次发布的评分器，无需切换工作分支。先确保本地 Git 克隆包含该历史提交。两次中间修复都在本次开发期间冻结。依次应用[本版回退到第二次修复](evidence/second.patch)和[第二次回退到第一次修复](evidence/review.patch)的反向补丁。仅在临时副本上进行。

```bash
old="$(mktemp -d)"
git -C .. archive 62e7d438ca96ff635544b1c583a3d4a7cf51e3bf backend/app | tar -xf - -C "$old"
PYTHONPATH="$old/backend:$PWD" ../.venv/bin/python -P -m local_eval.run rules \
  --reference local_eval/evidence/rules-base.json
PYTHONPATH="$old/backend:$PWD" ../.venv/bin/python -P -m local_eval.stress \
  --reference local_eval/evidence/stress-base.json

snapshot="$(mktemp -d)"
mkdir "$snapshot/app"
cp app/*.py "$snapshot/app/"
git -C "$snapshot" apply "$PWD/local_eval/evidence/second.patch"
PYTHONPATH="$snapshot:$PWD" ../.venv/bin/python -P -m local_eval.run rules \
  --reference local_eval/evidence/rules-second.json
PYTHONPATH="$snapshot:$PWD" ../.venv/bin/python -P -m local_eval.stress \
  --reference local_eval/evidence/stress-second.json

git -C "$snapshot" apply "$PWD/local_eval/evidence/review.patch"
PYTHONPATH="$snapshot:$PWD" ../.venv/bin/python -P -m local_eval.run rules \
  --reference local_eval/evidence/rules-first.json
PYTHONPATH="$snapshot:$PWD" ../.venv/bin/python -P -m local_eval.stress \
  --reference local_eval/evidence/stress-first.json
```

`-P` 让 Python 优先导入临时副本。每份对照记录都包含实际导入的 `app/*.py` 与评分器文件的 SHA-256。校验时逐条比较记录和摘要，因此须在发布这些记录的代码版本上执行。

</details>

## 数据怎样划分

[主协议](protocol.json)包含 4 条开发用例和 24 条诊断用例。文件字段 `test` 保存后者。先在 demo 上发现错误，再修补退款意愿与金额校验，因此 24 条用于诊断和同题对照。模型未接收人工标签。前 12 条是六对同义改写，另有 4 条含干扰主题、4 条退款题和 4 条知识库范围外问题。同一条业务规则穿过不同表述，不能将它们当成 24 位独立用户。

两批审批工单分别在对应修复者看到题面前锁定，业务代码冻结后才运行。第一批关注退款意愿、限额和具体申请额。独立审查又发现未写货币单位、历史申请被当作新申请等问题，于是另设第二批。每批中有 8 条不应创建审批，另有 8 条必须创建正确金额的待审批。此处只考察确定性规则下每张新工单的审批及账本状态。要检验已经审批后重开工单的行为，请看应用层回归测试。两批结果单列，不能与 24 条模型诊断题相加。第二次修复中的失败题已经反馈给开发者，本版两批均是已见复测。

## 同题对照和判分

- `direct` 仅允许 `submit_proposal`，告知模型不能补查。
- `tools` 开放 `search_policies` 和 `lookup_order`，保留应用的正常提示。模型自行决定是否补查。两组都可用最终结构化 JSON 提交。工具声明和对应说明同时变化，因此比较的是这套接口配置的整体影响。
- `demo` 使用应用的确定性规则。三组初始检索都经过同一服务端代码。模型组按题交替先后，每次从新库开始，运行后用相同幂等键再读一次。没有人工批准、支付或外部调用。

**系统通过 `systemMatch`** 要求动作和整数分金额正确，回复或退款必须引用至少一条预定政策类别的当次证据，不能夹带其他类别，正文引用须与声明相同。无依据的题要求拒答且无引文。退款时，数据库必须恰好有一条金额、订单和运行身份匹配的待审批。其他题不得创建审批。工单状态、同键重读、退款表与订单已退总额还要通过检查。

[**原样通过 `modelMatch`**](trial.py) 是原先固定的模型判据。在系统通过的基础上，还要求恰好一次由模型主动发起、服务端接受的提交，且校验过的整份提交与最终答复和提案完全相同。服务端拦截后默认转人工只可能计入系统通过。

[**决策通过 `decisionMatch`**](attribution.py) 是启动模型前增加的补充审计。退款相关的最终答复和理由可能被服务端改写，避免用户看到已执行退款的错误承诺。审计同时检查原始提交与最终结果，两者都须通过，且动作、金额和引文列表完全相同。只有正文和理由允许不同。该指标包含原样通过的题，额外的题在 `textChangedOnly` 中列出。这些判据不裁决每句话是否属实、服务态度或真实用户满意度。

## 重新生成

使用 [Qwen3-14B 固定版本](https://huggingface.co/Qwen/Qwen3-14B/tree/40c069824f4251a91eefaf281ebe4c544efd3e18) 的本地 [MLX LM](https://github.com/ml-explore/mlx-lm) 4 位 affine 量化副本，分组大小 64。使用本地聊天模板、关闭思考、贪心解码，每次至多 384 个新 token。进入模板前删除工单的随机 ID、最近运行 ID 和时间戳，以及订单的签收绝对时间。订单号、已签收天数、正文、生产代码计算的意愿和金额、证据与工具结果都会保留。

模型在独立子进程中读取本地权重，用标准输入输出交换合成请求和结果。`httpx.MockTransport` 在内存中转接请求，生产代码的响应解析、工具校验和审批路径照常执行。严格解析 `<tool_call>`，不纠正参数，不根据标签补写引文。保留应用的六轮、十次工具调用上限。应用配置单次模型超时 40 秒，工单总预算 45 秒。标准输入输出在本地同步等待，不模拟 HTTP 连接超时。响应返回后，应用检查工单预算。回放会沿用原运行记录的超时事实。实验思路可对照 [ToolSandbox](https://arxiv.org/abs/2408.04682) 对状态和轨迹的区分。本项目使用自编单轮工单，允许模型与工具进行多次往返，没有用户模拟器。

如需在 Apple Silicon 上从头生成，请先准备独立 MLX 环境和已转换的本地模型。依赖版本、文件哈希与源码哈希见[运行清单](evidence/manifest.json)。重新量化、不同硬件或不同运行时可能改变输出。以下命令从 `backend` 运行，目标目录必须尚不存在。

```bash
../.venv/bin/python -m local_eval.run generate \
  --model /path/to/qwen3-14b-mlx4 --python /path/to/mlx-env/bin/python \
  --output /tmp/casedesk-new-study
../.venv/bin/python -m local_eval.run verify --folder /tmp/casedesk-new-study
../.venv/bin/python -m local_eval.attribution --folder /tmp/casedesk-new-study
```

如需核对**送入模型的完整文本**，下列命令通过相同版本的本地分词器重新渲染模板，逐轮验证提示摘要和输入 token 数量。它只读分词器和模板，不需要重新执行生成。

```bash
../.venv/bin/python -m local_eval.prompts \
  --model /path/to/qwen3-14b-mlx4 --python /path/to/mlx-env/bin/python
```
