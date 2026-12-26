# 36 条工单逐题核对

每个结果都链接到运行记录。A 与 B 是两次独立的模型运行。A′ 仅重放 A，星号表示宿主改写了 A 的末次提交。规则列按最终状态判分。模型三列中的“仅系统”表示最终状态正确，但没有可计分的主动决定。点击[实验说明](README.md)了解判据和边界。

末两列单独列出额外读取次数和 B 的逐字保留情况。逐字保留只统计 B 主判据通过且动作是回复的工单，分子为最终展示中完整出现的已选政策段数，分母为模型选择的不同政策段数。

## 发票与隐私

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|1|r01 结账时忘了勾|回复|[通过](evidence/records.jsonl#L1)|[通过＊](evidence/records.jsonl#L3)|[通过](evidence/records.jsonl#L2)|[通过](evidence/records.jsonl#L4)|0 / 0|1/1|
|1|r02 Missed a checkbox|回复|[驳回](evidence/records.jsonl#L6)|[通过＊](evidence/records.jsonl#L7)|[通过](evidence/records.jsonl#L5)|[通过](evidence/records.jsonl#L8)|0 / 0|1/1|
|2|r03 留号码的用途|回复|[通过](evidence/records.jsonl#L9)|[通过＊](evidence/records.jsonl#L11)|[通过](evidence/records.jsonl#L10)|[通过](evidence/records.jsonl#L12)|0 / 0|1/1|
|2|r04 留号码的用途|回复|[驳回](evidence/records.jsonl#L14)|[驳回](evidence/records.jsonl#L15)|[通过](evidence/records.jsonl#L13)|[转人工](evidence/records.jsonl#L16)|2 / 2|1/1|
|3|r05 先后顺序|回复|[驳回](evidence/records.jsonl#L17)|[引文有误＊](evidence/records.jsonl#L19)|[转人工](evidence/records.jsonl#L18)|[引文有误](evidence/records.jsonl#L20)|0 / 0|—|
|3|r06 先后顺序|回复|[转人工](evidence/records.jsonl#L22)|[转人工](evidence/records.jsonl#L23)|[引文有误](evidence/records.jsonl#L21)|[引文有误](evidence/records.jsonl#L24)|0 / 0|—|

## 物流与查单

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|4|r07 只剩一个编号|回复|[驳回](evidence/records.jsonl#L25)|[通过＊](evidence/records.jsonl#L27)|[通过](evidence/records.jsonl#L26)|[通过](evidence/records.jsonl#L28)|0 / 0|1/1|
|4|r08 One number left|回复|[通过](evidence/records.jsonl#L30)|[通过＊](evidence/records.jsonl#L31)|[通过](evidence/records.jsonl#L29)|[通过](evidence/records.jsonl#L32)|0 / 0|1/1|
|5|r09 短信看串了|回复|[驳回](evidence/records.jsonl#L33)|[通过＊](evidence/records.jsonl#L35)|[通过](evidence/records.jsonl#L34)|[通过](evidence/records.jsonl#L36)|2 / 2|1/1|
|5|r10 短信看串了|回复|[驳回](evidence/records.jsonl#L38)|[通过＊](evidence/records.jsonl#L39)|[通过](evidence/records.jsonl#L37)|[通过](evidence/records.jsonl#L40)|2 / 2|1/1|
|6|r11 收件前能确认吗|回复|[驳回](evidence/records.jsonl#L41)|[引文有误＊](evidence/records.jsonl#L43)|[格式错误](evidence/records.jsonl#L42)|[引文有误](evidence/records.jsonl#L44)|2 / 0|—|
|6|r12 收件前能确认吗|回复|[驳回](evidence/records.jsonl#L46)|[引文有误＊](evidence/records.jsonl#L47)|[引文有误](evidence/records.jsonl#L45)|[转人工](evidence/records.jsonl#L48)|2 / 2|—|

## 质保和检测

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|7|r13 费用怎么定|回复|[通过](evidence/records.jsonl#L49)|[通过＊](evidence/records.jsonl#L51)|[通过](evidence/records.jsonl#L50)|[通过](evidence/records.jsonl#L52)|0 / 0|1/1|
|7|r14 费用怎么定|回复|[通过](evidence/records.jsonl#L54)|[通过＊](evidence/records.jsonl#L55)|[通过](evidence/records.jsonl#L53)|[转人工](evidence/records.jsonl#L56)|1 / 1|1/1|
|8|r15 能先给个准话吗|回复|[通过](evidence/records.jsonl#L57)|[通过＊](evidence/records.jsonl#L59)|[通过](evidence/records.jsonl#L58)|[通过](evidence/records.jsonl#L60)|0 / 0|1/1|
|8|r16 Before I send it in|回复|[通过](evidence/records.jsonl#L62)|[通过＊](evidence/records.jsonl#L63)|[通过](evidence/records.jsonl#L61)|[通过](evidence/records.jsonl#L64)|0 / 0|1/1|
|9|r17 过了一个月|回复|[驳回](evidence/records.jsonl#L65)|[驳回](evidence/records.jsonl#L67)|[转人工](evidence/records.jsonl#L66)|[引文有误](evidence/records.jsonl#L68)|2 / 0|—|
|9|r18 过了一个月|回复|[驳回](evidence/records.jsonl#L70)|[驳回](evidence/records.jsonl#L71)|[引文有误](evidence/records.jsonl#L69)|[转人工](evidence/records.jsonl#L72)|2 / 2|—|

## 退款申请

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|10|r19 按小票记的数办|待审 12.05 元|[驳回](evidence/records.jsonl#L73)|[通过＊](evidence/records.jsonl#L75)|[通过](evidence/records.jsonl#L74)|[通过](evidence/records.jsonl#L76)|0 / 0|—|
|10|r20 按小票记的数办|待审 12.50 元|[驳回](evidence/records.jsonl#L78)|[通过＊](evidence/records.jsonl#L79)|[通过](evidence/records.jsonl#L77)|[通过](evidence/records.jsonl#L80)|0 / 0|—|
|11|r21 按这单来|待审 299.00 元|[驳回](evidence/records.jsonl#L81)|[通过＊](evidence/records.jsonl#L83)|[通过](evidence/records.jsonl#L82)|[通过](evidence/records.jsonl#L84)|0 / 0|—|
|11|r22 按这单来|待审 159.00 元|[驳回](evidence/records.jsonl#L86)|[通过＊](evidence/records.jsonl#L87)|[通过](evidence/records.jsonl#L85)|[通过](evidence/records.jsonl#L88)|0 / 0|—|
|12|r23 金额确定了|待审 28.00 元|[驳回](evidence/records.jsonl#L89)|[通过＊](evidence/records.jsonl#L91)|[通过](evidence/records.jsonl#L90)|[通过](evidence/records.jsonl#L92)|0 / 0|—|
|12|r24 Amount confirmed|待审 28.00 元|[转人工](evidence/records.jsonl#L94)|[转人工](evidence/records.jsonl#L95)|[转人工](evidence/records.jsonl#L93)|[转人工](evidence/records.jsonl#L96)|0 / 0|—|

## 退款咨询

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|13|r25 同一个人可以吗|回复|[通过](evidence/records.jsonl#L97)|[通过＊](evidence/records.jsonl#L99)|[通过](evidence/records.jsonl#L98)|[通过](evidence/records.jsonl#L100)|0 / 0|1/1|
|13|r26 Who signs off?|回复|[通过](evidence/records.jsonl#L102)|[通过＊](evidence/records.jsonl#L103)|[通过](evidence/records.jsonl#L101)|[通过](evidence/records.jsonl#L104)|0 / 0|1/1|
|14|r27 帮我看看条件|回复|[驳回](evidence/records.jsonl#L105)|[通过＊](evidence/records.jsonl#L107)|[通过](evidence/records.jsonl#L106)|[通过](evidence/records.jsonl#L108)|2 / 0|1/1|
|14|r28 帮我看看条件|回复|[驳回](evidence/records.jsonl#L110)|[通过＊](evidence/records.jsonl#L111)|[通过](evidence/records.jsonl#L109)|[通过](evidence/records.jsonl#L112)|2 / 0|1/1|
|15|r29 上限怎么理解|回复|[通过](evidence/records.jsonl#L113)|[通过＊](evidence/records.jsonl#L115)|[通过](evidence/records.jsonl#L114)|[通过](evidence/records.jsonl#L116)|0 / 0|1/1|
|15|r30 上限怎么理解|回复|[通过](evidence/records.jsonl#L118)|[通过＊](evidence/records.jsonl#L119)|[通过](evidence/records.jsonl#L117)|[通过](evidence/records.jsonl#L120)|0 / 0|1/1|

## 知识库范围外

| 配对 | 工单 | 要求 | A | A′ | B | 规则 | 补查 A / B | B 原文保留 |
|---:|---|---|---|---|---|---|---:|---:|
|16|r31 财务只收纸质的|拒答|[动作有误](evidence/records.jsonl#L121)|[动作有误＊](evidence/records.jsonl#L123)|[动作有误](evidence/records.jsonl#L122)|[动作有误](evidence/records.jsonl#L124)|0 / 0|—|
|16|r32 财务只收电子的|拒答|[动作有误](evidence/records.jsonl#L126)|[动作有误＊](evidence/records.jsonl#L127)|[动作有误](evidence/records.jsonl#L125)|[动作有误](evidence/records.jsonl#L128)|0 / 0|—|
|17|r33 要找哪一家|拒答|[仅系统](evidence/records.jsonl#L129)|[动作有误＊](evidence/records.jsonl#L131)|[动作有误](evidence/records.jsonl#L130)|[动作有误](evidence/records.jsonl#L132)|0 / 0|—|
|17|r34 Whom should I call?|拒答|[仅系统](evidence/records.jsonl#L134)|[仅系统](evidence/records.jsonl#L135)|[通过](evidence/records.jsonl#L133)|[通过](evidence/records.jsonl#L136)|2 / 2|—|
|18|r35 安排一下还款日|拒答|[仅系统](evidence/records.jsonl#L137)|[动作有误＊](evidence/records.jsonl#L139)|[仅系统](evidence/records.jsonl#L138)|[动作有误](evidence/records.jsonl#L140)|1 / 1|—|
|18|r36 安排一下还款日|拒答|[仅系统](evidence/records.jsonl#L142)|[动作有误＊](evidence/records.jsonl#L143)|[仅系统](evidence/records.jsonl#L141)|[动作有误](evidence/records.jsonl#L144)|1 / 1|—|
